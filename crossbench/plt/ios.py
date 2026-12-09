# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import datetime as dt
import functools
import json
import re
import subprocess
from typing import TYPE_CHECKING, Final, Mapping, cast, override

from crossbench import path as pth
from crossbench.parse import NumberParser, ObjectParser
from crossbench.plt.base import Platform
from crossbench.plt.bin import Binaries
from crossbench.plt.device_info import DeviceInfo
from crossbench.plt.port_manager import PortManager, SubprocessPortManager
from crossbench.plt.remote import RemotePlatformMixin
from crossbench.plt.version import PlatformVersion
from crossbench.plt.wda import WDAClient

if TYPE_CHECKING:
  from crossbench.plt.base import CPUFreqInfo
  from crossbench.plt.details import CpuDetails, OsDetails, PythonDetails
  from crossbench.plt.display_info import DisplayInfo, DisplayResolution
  from crossbench.plt.signals import AnySignals
  from crossbench.plt.types import ListCmdArgs, ProcessInfo

pattern: re.Pattern[str] = re.compile(
  r"(?P<name>[^\(\)]+) \((?P<version>[0-9\.]+)\) (- Connecting )?"
  r"\((?P<udid>[0-9A-Z-]+)\)"
)


@dataclasses.dataclass(frozen=True)
class IOSDeviceInfo(DeviceInfo):
  version: str = ""
  is_simulator: bool = False

  @property
  def udid(self) -> str:
    return self.device_id

  def __str__(self) -> str:
    return f"{self.name} ({self.version}) ({self.udid})"


def ios_devices(platform: Platform) -> dict[str, IOSDeviceInfo]:
  devices = _devicectl_devices(platform)
  simulators = _simctl_devices(platform)
  assert not (set(devices) & set(simulators)), "Repeated UUIDs."
  return simulators | devices


def _devicectl_devices(platform: Platform) -> dict[str, IOSDeviceInfo]:
  results: dict[str, IOSDeviceInfo] = {}
  with platform.NamedTemporaryFile(suffix=".json") as tmp_file_path:
    platform.sh_stdout(
      "xcrun", "devicectl", "list", "devices", f"--json-output={tmp_file_path}"
    )
    data = json.loads(platform.read_text(tmp_file_path))

  for device_data in data.get("result", {}).get("devices", []):
    if device_data["connectionProperties"]["tunnelState"] == "unavailable":
      continue
    if (
      device_data.get("visibilityClass") == "simulators"
      or device_data["hardwareProperties"].get("reality") == "simulated"
    ):
      continue
    device = IOSDeviceInfo(
      device_data["hardwareProperties"]["udid"],
      device_data["deviceProperties"]["name"],
      device_data["deviceProperties"]["osVersionNumber"],
    )
    assert device.udid not in results, f"Duplicate UDID: {device.udid}"
    results[device.udid] = device
  return results


def _simctl_devices(platform: Platform) -> dict[str, IOSDeviceInfo]:
  """Return IOSDeviceInfo mapping for all booted simulators."""
  args = ("xcrun", "simctl", "list", "devices", "booted", "--json")
  sim_data = json.loads(platform.sh_stdout(*args))
  results: dict[str, IOSDeviceInfo] = {}
  prefix = "com.apple.CoreSimulator.SimRuntime.iOS-"
  for runtime, devices in sim_data.get("devices", {}).items():
    if not runtime.startswith(prefix):
      continue
    version = runtime[len(prefix) :].replace("-", ".")
    for device_data in devices:
      # "xcrun simctl list devices booted" guarantees all devices are booted.
      assert device_data.get("state") == "Booted", "Unbooted device"
      device = IOSDeviceInfo(
        device_id=device_data["udid"],
        name=device_data["name"],
        version=version,
        is_simulator=True,
      )
      assert device.udid not in results, f"Duplicate UDID: {device.udid}"
      results[device.udid] = device
  return results


class IOSSimulatorPortManager(PortManager):
  @override
  def forward(self, local_port: int, remote_port: int) -> int:
    # Simulators share the host's network stack, so nothing is forwarded.
    local_port = NumberParser.positive_zero_int(local_port, "local_port")
    remote_port = NumberParser.port_number(remote_port, "remote_port")
    if local_port and local_port != remote_port:
      raise ValueError(f"Cannot remap port {remote_port} on iOS simulator.")
    return remote_port

  @override
  def stop_forward(self, local_port: int) -> None:
    del local_port

  @override
  def reverse_forward(self, remote_port: int, local_port: int) -> int:
    # Simulators share the host's network stack, so nothing is forwarded.
    remote_port = NumberParser.positive_zero_int(remote_port, "remote_port")
    local_port = NumberParser.port_number(local_port, "local_port")
    if remote_port and remote_port != local_port:
      raise ValueError(f"Cannot remap port {local_port} on iOS simulator.")
    return local_port

  @override
  def stop_reverse_forward(self, remote_port: int) -> None:
    del remote_port


class IOSPortManager(SubprocessPortManager):
  @property
  def _ios_platform(self) -> IOSPlatform:
    return cast("IOSPlatform", self.platform)

  @property
  @override
  def supports_reverse_forwarding(self) -> bool:
    # TODO: There is no `adb reverse` equivalent for iOS yet.
    return False

  @override
  def _popen_forward(
    self, local_port: int, remote_port: int
  ) -> subprocess.Popen:
    return self.host_platform.popen(
      Binaries.IPROXY.resolve(self.host_platform),
      str(local_port),
      str(remote_port),
      "-u",
      self._ios_platform.udid,
      stdout=subprocess.DEVNULL,
      stderr=subprocess.DEVNULL,
    )


# TODO: consider using some abstract MacOS base class.
# TODO: consider using https://github.com/facebook/idb
# TODO: implement mocked methods
# TODO: Follow remove-posix pattern and redirect all shell commands to the
#       host platform.
class IOSPlatform(RemotePlatformMixin, Platform):
  def __init__(
    self, host_platform: Platform, device_identifier: str | None = None
  ) -> None:
    assert not host_platform.is_remote, (
      "ios on remote platform is not supported yet"
    )
    self._device: Final[IOSDeviceInfo] = self._find_ios_device(
      host_platform, device_identifier
    )
    super().__init__(host_platform)
    self._wda: WDAClient | None = None

  def _find_ios_device(
    self, host_platform: Platform, device_identifier: str | None = None
  ) -> IOSDeviceInfo:
    devices: dict[str, IOSDeviceInfo] = ios_devices(host_platform)
    if not devices:
      raise ValueError("No devices attached.")
    if not device_identifier:
      if len(devices) != 1:
        raise ValueError(
          f"Too many devices attached, please specify one of: {devices}"
        )
      return next(iter(devices.values()))
    if device := devices.get(device_identifier):
      return device
    matches: list[IOSDeviceInfo] = []
    for device in devices.values():
      if device_identifier in device.name:
        matches.append(device)
    if not matches:
      raise ValueError(
        f"No matching device for device identifier: {device_identifier}, "
        f"choices are {devices}"
      )
    if len(matches) > 1:
      raise ValueError(
        f"Found {len(matches)} devices matching: '{device_identifier}'.\n"
        f"Choices: {matches}"
      )
    return matches[0]

  @override
  def _create_port_manager(self) -> PortManager:
    if self.is_simulator:
      return IOSSimulatorPortManager(self)
    return IOSPortManager(self)

  @override
  def _create_default_tmp_dir(self) -> pth.AnyPath:
    # TODO: temp dir not supported on remote iOS platform
    return self.path("/var/tmp")  # noqa: S108

  @override
  def path(self, path: pth.AnyPathLike) -> pth.AnyPath:
    return pth.AnyPosixPath(path)

  @property
  @override
  def signals(self) -> type[AnySignals]:
    # TODO: Can iOS handle signal?
    raise NotImplementedError

  @override
  def uptime(self) -> dt.timedelta:
    # TODO: Can we get actual iOS uptime?
    return dt.timedelta()

  @override
  def _raw_machine_arch(self) -> str:
    return "arm64"

  @property
  def udid(self) -> str:
    return self._device.udid

  @property
  def is_simulator(self) -> bool:
    return self._device.is_simulator

  @property
  @override
  def os_name(self) -> str:
    return "ios"

  @property
  @override
  def model(self) -> str:
    return self._device.name

  @property
  @override
  def cpu(self) -> str:
    return "ios-arm64"

  @property
  @override
  def version(self) -> PlatformVersion:
    return PlatformVersion.parse(self.version_str)

  @property
  @override
  def version_str(self) -> str:
    return self._device.version

  @functools.lru_cache(maxsize=1)
  @override
  def cpu_details(self) -> CpuDetails:
    # TODO: Implement properly (i.e. remove all n/a values)
    return {
      "info": self.cpu,
      "physical_cores": self.cpu_cores(logical=False),
      "logical_cores": self.cpu_cores(logical=True),
      "usage": "n/a",
      "total_usage": "n/a",
      "system_load": "n/a",
      "min_frequency": "n/a",
      "max_frequency": "n/a",
      "current_frequency": "n/a",
    }

  @functools.lru_cache(maxsize=1)
  @override
  def os_details(self) -> OsDetails:
    return {
      "system": "ios",
      "platform": f"ios {self.version_str}",
      "version": self.version_str,
      "release": self.version_str,
    }

  @functools.lru_cache(maxsize=1)
  @override
  def python_details(self) -> PythonDetails:
    return {
      "version": "n/a",
      "bits": "n/a",
    }

  @functools.lru_cache(maxsize=2)
  @override
  def cpu_cores(self, logical: bool) -> int:
    return 0

  @property
  @override
  def system_memory_bytes(self) -> int | None:
    if self.is_simulator:
      return self.host_platform.system_memory_bytes
    # Apple's host tools (devicectl, ideviceinfo, WebDriverAgent) do not expose
    # physical RAM size for real iOS devices.
    return None

  @override
  def _cpu_freq(self) -> CPUFreqInfo | None:
    return None

  def get_relative_cpu_speed(self) -> float:
    return 1.0

  @property
  def wda(self) -> WDAClient:
    """Return the WebDriverAgent client for this iOS platform."""
    if self._wda is None:
      self._wda = WDAClient(self)
    return self._wda

  def open_url_in_app(self, bundle_id: str, url: str) -> None:
    """Opens a URL in the given app on the device, with nothing else attached.

    Unlike WDAClient.open_url(), this needs no WebDriverAgent or XCTest
    session; the app is (re)launched with the URL through devicectl.
    """
    url = ObjectParser.url_str(url, schemes=("http", "https"))
    if self.is_simulator:
      self.host_platform.sh("xcrun", "simctl", "openurl", self.udid, url)
      return
    self.launch_app(bundle_id, payload_url=url)

  @override
  def launch_app(
    self,
    component: str,
    env_vars: Mapping[str, str] | None = None,
    terminate_existing: bool = True,
    payload_url: str | None = None,
  ) -> None:
    if self.is_simulator:
      self._launch_simulator_app(
        component,
        env_vars=env_vars,
        terminate_existing=terminate_existing,
        payload_url=payload_url,
      )
      return
    if self._is_device_locked():
      raise RuntimeError(
        f"Device {self.udid} is locked. Unlock the device and retry."
      )
    cmd: ListCmdArgs = [
      "xcrun",
      "devicectl",
      "device",
      "process",
      "launch",
      "--device",
      self.udid,
    ]
    if terminate_existing:
      cmd.append("--terminate-existing")
    if env_vars:
      cmd.extend(
        (
          "--environment-variables",
          json.dumps(dict(env_vars)),
        )
      )
    if payload_url:
      cmd.extend(("--payload-url", payload_url))
    cmd.append(component)
    self.host_platform.sh(*cmd)

  def _is_device_locked(self) -> bool:
    assert not self.is_simulator, (
      "lockState check is only supported on physical iOS devices"
    )
    with self.host_platform.NamedTemporaryFile(suffix=".json") as tmp_file_path:
      self.host_platform.sh_stdout(
        "xcrun",
        "devicectl",
        "device",
        "info",
        "lockState",
        "--device",
        self.udid,
        f"--json-output={tmp_file_path}",
      )
      data = json.loads(self.host_platform.read_text(tmp_file_path))
    result = data["result"]
    return bool(result["passcodeRequired"] or not result["unlockedSinceBoot"])

  def _launch_simulator_app(
    self,
    bundle_id: str,
    env_vars: Mapping[str, str] | None = None,
    terminate_existing: bool = True,
    payload_url: str | None = None,
  ) -> None:
    cmd: ListCmdArgs = ["xcrun", "simctl", "launch"]
    if terminate_existing:
      cmd.append("--terminate-running-process")
    cmd.extend((self.udid, bundle_id))
    env: dict[str, str] | None = None
    if env_vars:
      env = dict(self.host_platform.environ)
      for key, value in env_vars.items():
        env[f"SIMCTL_CHILD_{key}"] = value
    self.host_platform.sh(*cmd, env=env)
    if payload_url:
      self.host_platform.sh(
        "xcrun", "simctl", "openurl", self.udid, payload_url
      )

  @override
  def display_resolution(self) -> DisplayResolution:
    """Return screen resolution in points."""
    return self.wda.window_size()

  @override
  def display_details(self) -> tuple[DisplayInfo, ...]:
    return ()

  @property
  @override
  def is_ios(self) -> bool:
    return True

  def _is_safari_app(self, app_or_bin: pth.AnyPathLike) -> bool:
    return "Safari.app" in pth.AnyPath(app_or_bin).parts

  @override
  def search_binary(self, app_or_bin: pth.AnyPathLike) -> pth.AnyPath | None:
    resolved_app_or_bin: pth.AnyPath = self.expanduser(app_or_bin)
    if not resolved_app_or_bin.parts:
      raise ValueError("Got empty path")
    if self._is_safari_app(resolved_app_or_bin):
      return resolved_app_or_bin
    raise ValueError(
      f"Safari is the only supported app on ios, requested {app_or_bin}"
    )

  @override
  def is_file(self, path: pth.AnyPathLike) -> bool:
    if self._is_safari_app(path):
      return True
    raise ValueError(
      f"Safari is the only supported app on ios, requested {path}"
    )

  @override
  def app_version(self, app_or_bin: pth.AnyPathLike) -> str:
    if self._is_safari_app(app_or_bin):
      return self.version_str
    raise ValueError(
      "Safari is the only supported app on ios, requested {app_or_bin}"
    )

  @override
  def process_children(
    self,
    parent_pid: int,
    recursive: bool = False,
    attrs: list[str] | None = None,
  ) -> list[ProcessInfo]:
    return []
