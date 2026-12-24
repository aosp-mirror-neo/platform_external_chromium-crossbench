# Copyright 2023 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import atexit
import contextlib
import dataclasses
import datetime as dt
import enum
import functools
import logging
import math
import re
import shlex
import subprocess
import time
from typing import (
  TYPE_CHECKING,
  ClassVar,
  Final,
  Iterable,
  Iterator,
  Mapping,
  Sequence,
  cast,
  override,
)
from urllib import parse as urlparse

from immutabledict import immutabledict
from mobly.controllers import android_device
from snippet_uiautomator import uiautomator

from crossbench import path as pth
from crossbench.action_runner.display_rectangle import DisplayRectangle
from crossbench.action_runner.element_not_found_error import (
  ElementNotFoundError,
)
from crossbench.action_runner.input_events import (
  DEFAULT_CLICK_DURATION,
  InputEvent,
  KeyEvent,
  TouchEvent,
  WaitEvent,
)
from crossbench.action_runner.keyboard_layout import (
  REVERSE_US_KEYBOARD_LAYOUT,
  W3C_TO_ANDROID_KEYCODE,
)
from crossbench.action_runner.virtual_device.all import (
  EVENT_DEVICE_TYPES,
)
from crossbench.action_runner.virtual_device.virtual_device_type import (
  VirtualDeviceType,
)
from crossbench.benchmarks.loading.point import Point
from crossbench.browsers.chromium.devtools import DevToolsRemoteClient
from crossbench.config import ConfigEnum
from crossbench.device_config import RequiredDeviceConfig
from crossbench.flags.base import Flags, FlagsData
from crossbench.helper.size import Size
from crossbench.helper.wait import WaitRange
from crossbench.parse import NumberParser, ObjectParser
from crossbench.plt import axml
from crossbench.plt.arch import MachineArch
from crossbench.plt.base import SubprocessError
from crossbench.plt.bin import Binaries
from crossbench.plt.device_info import DeviceInfo
from crossbench.plt.display_info import (
  DisplayRefreshRateResult,
  DisplayResolution,
)
from crossbench.plt.ec_platform_mixin import EcPlatformMixin
from crossbench.plt.evemu_platform_mixin import (
  DEVICE_SETTLE_DELAY,
  W3C_TO_LINUX,
  EvemuPlatformMixin,
  VirtualDeviceState,
)
from crossbench.plt.linux_kernel_platform_mixin import LinuxKernelPlatformMixin
from crossbench.plt.port_manager import PortManager
from crossbench.plt.posix import PosixVersion, RemotePosixPlatform
from crossbench.plt.process_meminfo import ProcessMeminfo
from crossbench.plt.thermal import (
  DEFAULT_HAL_SENSOR_RE,
  ThermalSensorPattern,
  ThermalStatus,
)
from third_party.protoc import (
  activitymanagerservice_pb2,
  battery_pb2,
  enums_pb2,
  windowmanagerservice_pb2,
)

if TYPE_CHECKING:
  from crossbench.action_runner.action.position import UiSelectorConfig
  from crossbench.action_runner.virtual_device.virtual_device_config import (
    VirtualDeviceConfig,
  )
  from crossbench.cli.config.secrets import GoogleUsernamePassword
  from crossbench.device_config import (
    DeviceConfigKeyPath,
    DeviceConfigMap,
    DeviceConfigValue,
  )
  from crossbench.plt.base import Platform
  from crossbench.plt.details import CpuDetails, PythonDetails
  from crossbench.plt.display_info import DisplayInfo
  from crossbench.plt.types import (
    CmdArg,
    ListCmdArgs,
    PlatformKey,
    ProcessInfo,
    ProcessIo,
  )
  from crossbench.types import JsonDict


class _MoblyDebugFilter(logging.Filter):
  """Filters out overly verbose debug logging from mobly/snippet_uiautomator."""

  def filter(self, record: logging.LogRecord) -> bool:
    if record.levelno <= logging.DEBUG and "mobly" in record.pathname:
      return False
    return True


logging.getLogger().addFilter(_MoblyDebugFilter())


class _CrossbenchUiAutomatorDevice(android_device.AndroidDevice):
  """Custom AndroidDevice that allows bypassing Mobly's auto-root behavior.
  This avoids restarting adbd and dropping all existing adb forward/reverse
  ports.
  """

  def __init__(self, serial: str = "", root_device: bool = True):
    self._root_device: Final[bool] = root_device
    super().__init__(serial)

  @override
  def root_adb(self) -> None:
    if not self._root_device:
      return
    super().root_adb()


# Defines the Android permissions to be granted.
# TODO(381985595): make this configurable.
ANDROID_PERMISSIONS: Final = ("POST_NOTIFICATIONS", "CAMERA", "RECORD_AUDIO")

_AAPT_PACKAGE_NAME_RE: Final = re.compile(r"^package: name='([^']+)'")
_FULL_USER_ID_RE: Final[re.Pattern[str]] = re.compile(r"\bid=(\d+)\b")
_FOUR_CORNER_EXIT_INTENT: Final[str] = (
  "com.android.setupwizard.FOUR_CORNER_EXIT"
)
_SETUP_WIZARD_PACKAGES: Final[frozenset[str]] = frozenset(
  (
    "com.android.setupwizard",
    "com.google.android.setupwizard",
    "com.google.android.desktop.setupwizard",
  )
)
_DEFAULT_FULL_USER_ID: Final[str] = "10"
_ACCOUNT_UTIL_PACKAGE: Final[str] = "com.google.android.tradefed.account"
_USER_SECTION_RE: Final[re.Pattern[str]] = re.compile(r"^User UserInfo\{(\d+):")
_GOOGLE_ACCOUNT_RE: Final[re.Pattern[str]] = re.compile(
  r"Account \{name=([^,]+),\s*type=com\.google\}"
)

# https://developer.android.com/reference/android/media/AudioManager#STREAM_MUSIC
_AUDIO_STREAM_MUSIC: Final[str] = "3"
_THERMAL_STATUS_RE: Final[re.Pattern[str]] = re.compile(
  r"Thermal Status:\s*(?P<status>-?\d+)"
)
_HAL_TEMPERATURES_HEADER: Final[str] = "Current temperatures from HAL:"
_HAL_SECTION_END_HEADERS: Final[tuple[str, ...]] = (
  "Current cooling devices",
  "Temperature static thresholds",
  "Temperature headroom thresholds",
)
_HAL_TEMPERATURE_RE: Final[re.Pattern[str]] = re.compile(
  r"Temperature\{mValue=(?P<value>[^,}]+),"
  r"\s*mType=-?\d+,\s*mName=(?P<name>[^,}]+),\s*mStatus=-?\d+[^}]*\}"
)

# android.view.Surface rotation values (quarter turns from natural).
# https://developer.android.com/reference/android/view/Surface#ROTATION_0
_ROTATION_0: Final[int] = 0
_ROTATION_90: Final[int] = 1
_ROTATION_180: Final[int] = 2
_ROTATION_270: Final[int] = 3
_DEGREES_TO_SURFACE_ROTATION: Final[dict[int, int]] = {
  0: _ROTATION_0,
  90: _ROTATION_90,
  180: _ROTATION_180,
  270: _ROTATION_270,
}
_VALID_SURFACE_ROTATIONS: Final[frozenset[str]] = frozenset(
  str(rot) for rot in _DEGREES_TO_SURFACE_ROTATION.values()
)

# Settings.System.ACCELEROMETER_ROTATION value for rotation lock.
_ACCELEROMETER_ROTATION_LOCKED: Final[int] = 0

# RequiredDeviceConfig token for an absent setting (defaults to 0 in AOSP
# DisplayRotation for both accelerometer_rotation and user_rotation).
_SETTING_UNSET: Final[str] = "null"

# Template for Perfetto config to capture Java heaps.
ANDROID_JAVA_HPROF_PERFETTO_CFG: Final = """buffers {{
  size_kb: {size_kb}
  fill_policy: DISCARD
}}

data_sources {{
  config {{
    name: "android.java_hprof"
    java_hprof_config {{
      process_cmdline: "{process_cmdline}"
      dump_smaps: true
    }}
  }}
}}

data_sources {{
  config {{
    name: "android.packages_list"
  }}
}}

data_source_stop_timeout_ms: {data_source_stop_timeout_ms}
duration_ms: 1000
"""


@enum.unique
class AndroidBuildType(ConfigEnum):
  """The build variant of an Android image, as reported by ro.build.type.

  AOSP only accepts these three variants, see
  https://source.android.com/docs/setup/create/new-device#build-variants
  and INTERNAL_VALID_VARIANTS in build/make/core/main.mk.
  """

  USER = ("user", "Production build, as shipped to end users.")
  USERDEBUG = ("userdebug", "Like 'user', but with extra debugging features.")
  ENG = ("eng", "Development build with extra tools.")

  @classmethod
  def parse_set(cls, value: object) -> frozenset[AndroidBuildType] | None:
    """Parses a comma-separated list of build types, or '*'.

    Returns None for '*', meaning no restriction: this also covers build
    types unknown to AndroidBuildType, or a missing ro.build.type.
    """
    if value == "*":
      return None
    build_types = ObjectParser.enum_list(cls.__name__, cls, value)
    if not build_types:
      raise argparse.ArgumentTypeError(
        f"Expected '*' or at least one {cls.__name__}, got {value!r}."
      )
    return frozenset(build_types)


@dataclasses.dataclass(frozen=True)
class AndroidDeviceInfo(DeviceInfo):
  model: str = ""
  product: str = ""
  transport_id: str = ""

  @property
  def serial_id(self) -> str:
    return self.device_id


def _find_adb_bin(
  platform: Platform, adb_bin: pth.AnyPath | None = None
) -> pth.AnyPath:
  if adb_bin:
    return platform.parse_binary_path(adb_bin)
  if adb_bin := Binaries.ADB.search(platform):
    return adb_bin
  raise ValueError(
    "Could not find adb binary."
    "See https://developer.android.com/tools/adb fore more details."
  )


def adb_devices(
  platform: Platform, adb_bin: pth.AnyPath | None = None
) -> dict[str, AndroidDeviceInfo]:
  adb_bin = adb_bin or _find_adb_bin(platform)
  output = platform.sh_stdout(adb_bin, "devices", "-l")
  raw_lines = output.strip().splitlines()[1:]
  result: dict[str, AndroidDeviceInfo] = {}
  for line in raw_lines:
    parts = line.split(maxsplit=1)
    if len(parts) != 2:
      continue
    serial_id, details_str = parts
    if details_str.split(maxsplit=1)[0] != "device":
      continue
    details: dict[str, str] = _parse_adb_device_info(details_str)
    device = AndroidDeviceInfo(
      device_id=serial_id.strip(),
      name=details.get("device", ""),
      model=details.get("model", ""),
      product=details.get("product", ""),
      transport_id=details.get("transport_id", ""),
    )
    result[device.serial_id] = device
  return result


def _parse_adb_device_info(value: str) -> dict[str, str]:
  """
  Convert a line from adb devices -l into a descriptive dictionary.
  `value` is a line of output, typically:
  ABCDEF01234567 device 2-1 product:shiba model:AOSP device:shiba transport_id:3

  Some older versions of adb would not contain the `2-1` part.
  """
  parts = value.strip().split(" ")
  assert parts[0], "device"
  return dict(part.split(":") for part in parts[1:] if ":" in part)


# Metadata keys emitted by `adb devices -l` (for example,
# `0a388e93 device usb:1-1 product:razor model:Nexus_7 device:flo
# transport_id:3`), which DriverConfig also accepts as `<key>:<value>`
# filters.
_ADB_DEVICE_INFO_KEYS: Final[frozenset[str]] = frozenset(
  {
    "transport_id",
    "usb",
    "product",
    "model",
    "device",
  }
)


def is_adb_tcp_endpoint(identifier: str | None) -> bool:
  """Returns True if `identifier` is a `<host>:<port>` ADB TCP endpoint.

  Examples of valid endpoints:
    - "192.168.0.5:5555" (IPv4)
    - "[::1]:5555" (bracketed IPv6)
    - "satlab-dut-host1:5555" (hostname)

  Prefixing "//" lets `urlsplit` parse `identifier` as an RFC 3986 authority
  (`netloc`) with validated port range 1..65535, while rejecting bare serials
  ("0a388e93"), full URLs ("http://host:5555", "host:5555/path"), userinfo
  ("user@host:5555"), and `adb devices -l` filters ("transport_id:3").
  """
  if not identifier or any(ch.isspace() for ch in identifier):
    return False
  try:
    parsed = urlparse.urlsplit(f"//{identifier}")
    port = parsed.port
  except ValueError:
    return False
  if parsed.netloc != identifier or parsed.username is not None:
    return False
  return bool(
    port and parsed.hostname and parsed.hostname not in _ADB_DEVICE_INFO_KEYS
  )


def adb_connect(
  platform: Platform,
  serial_id: str,
  adb_bin: pth.AnyPath | None = None,
) -> dict[str, AndroidDeviceInfo]:
  if not serial_id:
    raise ValueError("serial_id must be a non-empty string")
  resolved_adb_bin = adb_bin or _find_adb_bin(platform)
  devices: dict[str, AndroidDeviceInfo] = {}
  for _ in WaitRange(min=0.5, max=2.0, timeout=15).wait_with_backoff():
    platform.sh_stdout(resolved_adb_bin, "connect", serial_id, check=False)
    devices = adb_devices(platform, resolved_adb_bin)
    if serial_id in devices:
      return devices
    logging.debug("ADB connect to %s not ready; retrying...", serial_id)
    platform.sh_stdout(resolved_adb_bin, "disconnect", serial_id, check=False)
  return devices


class Adb:
  def __init__(
    self,
    host_platform: Platform,
    device_identifier: str | None = None,
    adb_bin: pth.AnyPath | None = None,
    bundletool: pth.AnyPath | None = None,
  ) -> None:
    self._host_platform: Final[Platform] = host_platform
    self._adb_bin: Final[pth.AnyPath] = _find_adb_bin(host_platform, adb_bin)
    parsed_bundletool: pth.AnyPath | None = None
    if bundletool:
      parsed_bundletool = host_platform.parse_binary_path(bundletool)
    self._bundletool: Final[pth.AnyPath | None] = parsed_bundletool
    serial_id, device_info = self._start(device_identifier)
    self._serial_id: Final[str] = serial_id
    self._device_info: Final[AndroidDeviceInfo] = device_info

  def _start(
    self, device_identifier: str | None = None
  ) -> tuple[str, AndroidDeviceInfo]:
    self.start_server()
    serial_id, device_info = self._find_serial_id(device_identifier)
    logging.debug("ADB Selected device: %s %s", serial_id, device_info)
    assert serial_id, "Missing serial id"
    return serial_id, device_info

  def _find_serial_id(
    self, device_identifier: str | None = None
  ) -> tuple[str, AndroidDeviceInfo]:
    devices = self.devices()
    if (
      device_identifier
      and device_identifier not in devices
      and is_adb_tcp_endpoint(device_identifier)
    ):
      devices = adb_connect(
        self._host_platform, device_identifier, self._adb_bin
      )
    if not devices:
      raise ValueError(
        "adb could not find any attached devices."
        "Connect your device and use 'adb devices' to list all."
      )
    if device_identifier is None:
      if len(devices) != 1:
        raise ValueError(
          f"Too many adb devices attached, please specify one of: {devices}"
        )
      device_identifier = next(iter(devices.keys()))
    if not device_identifier:
      raise ValueError(f"Invalid device identifier: {device_identifier!r}")
    if device_identifier in devices:
      return device_identifier, devices[device_identifier]
    matches: list[str] = []
    under_name = device_identifier.replace(" ", "_")
    for key, device in devices.items():
      if device_identifier in device.model or under_name in device.model:
        matches.append(key)
    if not matches:
      raise ValueError(
        f"Could not find adb device matching: '{device_identifier}'"
      )
    if len(matches) > 1:
      raise ValueError(
        f"Found {len(matches)} adb devices matching: '{device_identifier}'.\n"
        f"Choices: {matches}"
      )
    return matches[0], devices[matches[0]]

  def __str__(self) -> str:
    info = f"info='{self._device_info}'"
    if model := self._device_info.model:
      info = f"model={model!r}"
    return f"adb(device_id={self._serial_id!r}, {info})"

  def has_root(self) -> bool:
    return self.shell_stdout("id").startswith("uid=0(root)")

  def path(self, path: pth.AnyPathLike) -> pth.AnyPath:
    return pth.AnyPosixPath(path)

  @property
  def serial_id(self) -> str:
    return self._serial_id

  @property
  def adb_bin(self) -> pth.AnyPath:
    return self._adb_bin

  @functools.cached_property
  def sdk_version(self) -> int:
    return int(self.getprop("ro.build.version.sdk"))

  @functools.cached_property
  def build_version(self) -> int:
    return int(self.getprop("ro.build.version.release"))

  @functools.cached_property
  def build_description(self) -> str:
    return self.getprop("ro.build.description")

  @functools.cached_property
  def build_type(self) -> str:
    """Returns the raw ro.build.type, usually an AndroidBuildType value."""
    return self.getprop("ro.build.type")

  @property
  def device_info(self) -> AndroidDeviceInfo:
    return self._device_info

  def _build_adb_cmd(
    self, *args: CmdArg, use_serial_id: bool = True
  ) -> ListCmdArgs:
    adb_cmd: ListCmdArgs = [self._adb_bin]
    if use_serial_id:
      adb_cmd.extend(("-s", self._serial_id))
    adb_cmd.extend(args)
    return adb_cmd

  def _adb(
    self,
    *args: CmdArg,
    shell: bool = False,
    capture_output: bool = False,
    stdout: ProcessIo = None,
    stderr: ProcessIo = None,
    stdin: ProcessIo = None,
    input: bytes | None = None,
    quiet: bool = False,
    check: bool = True,
    use_serial_id: bool = True,
  ) -> subprocess.CompletedProcess:
    del shell
    adb_cmd = self._build_adb_cmd(*args, use_serial_id=use_serial_id)
    return self._host_platform.sh(
      *adb_cmd,
      capture_output=capture_output,
      stdout=stdout,
      stderr=stderr,
      stdin=stdin,
      input=input,
      quiet=quiet,
      check=check,
    )

  def _adb_stdout(
    self,
    *args: CmdArg,
    quiet: bool = False,
    stdin: ProcessIo = None,
    input: bytes | None = None,
    encoding: str = "utf-8",
    use_serial_id: bool = True,
    check: bool = True,
  ) -> str:
    result = self._adb_stdout_bytes(
      *args,
      quiet=quiet,
      stdin=stdin,
      input=input,
      use_serial_id=use_serial_id,
      check=check,
    )
    return result.decode(encoding)

  def _adb_stdout_bytes(
    self,
    *args: CmdArg,
    quiet: bool = False,
    stdin: ProcessIo = None,
    input: bytes | None = None,
    use_serial_id: bool = True,
    check: bool = True,
  ) -> bytes:
    adb_cmd = self._build_adb_cmd(*args, use_serial_id=use_serial_id)
    return self._host_platform.sh_stdout_bytes(
      *adb_cmd, quiet=quiet, check=check, stdin=stdin, input=input
    )

  def current_user(self) -> str | None:
    try:
      return self.shell_stdout("am", "get-current-user").strip()
    except SubprocessError as e:
      logging.info(
        "get-current-user failed, return code %d, stderr %s, stdout %s",
        e.returncode,
        e.stderr,
        e.stdout,
      )
      return None

  def build_shell_cmd(
    self,
    *args: CmdArg,
    shell: bool = False,
    env: Mapping[str, str] | None = None,
    cwd: pth.AnyPath | None = None,
  ) -> ListCmdArgs:
    if env:
      # TODO: support env with "export FOO=bar;" prefixes
      raise ValueError("ADB shell only supports an empty env for now.")
    if cwd:
      # TODO: support env with "cd foo/bar &&" prefix
      raise ValueError("ADB shell does not support custom cwd")
    self._host_platform.validate_shell_args(args, shell)
    shell_cmd: ListCmdArgs = ["shell"]
    if not shell:
      shell_cmd.append(shlex.join(map(str, args)))
    elif len(args) == 1:
      shell_cmd.append(args[0])
    else:
      raise ValueError(
        f"Expected single sh arg with shell=True, but got: {args}"
      )
    adb_shell_cmd = self._build_adb_cmd(*shell_cmd)
    return adb_shell_cmd

  def shell_stdout(
    self,
    *args: CmdArg,
    shell: bool = False,
    quiet: bool = False,
    encoding: str = "utf-8",
    stdin: ProcessIo = None,
    input: bytes | None = None,
    env: Mapping[str, str] | None = None,
    cwd: pth.AnyPath | None = None,
    check: bool = True,
  ) -> str:
    result = self.shell_stdout_bytes(
      *args,
      shell=shell,
      quiet=quiet,
      stdin=stdin,
      input=input,
      env=env,
      cwd=cwd,
      check=check,
    )
    return result.decode(encoding)

  def shell_stdout_bytes(
    self,
    *args: CmdArg,
    shell: bool = False,
    quiet: bool = False,
    stdin: ProcessIo = None,
    input: bytes | None = None,
    env: Mapping[str, str] | None = None,
    cwd: pth.AnyPath | None = None,
    check: bool = True,
  ) -> bytes:
    # -e: choose escape character, or "none"; default '~'
    # -n: don't read from stdin
    # -T: disable pty allocation
    # -t: allocate a pty if on a tty (-tt: force pty allocation)
    # -x: disable remote exit codes and stdout/stderr separation
    shell_cmd = self.build_shell_cmd(*args, shell=shell, env=env, cwd=cwd)
    return self._host_platform.sh_stdout_bytes(
      *shell_cmd, stdin=stdin, input=input, quiet=quiet, check=check
    )

  def shell(
    self,
    *args: CmdArg,
    shell: bool = False,
    capture_output: bool = False,
    stdout: ProcessIo = None,
    stderr: ProcessIo = None,
    stdin: ProcessIo = None,
    input: bytes | None = None,
    env: Mapping[str, str] | None = None,
    cwd: pth.AnyPath | None = None,
    quiet: bool = False,
    check: bool = True,
  ) -> subprocess.CompletedProcess:
    # See shell_stdout for more `adb shell` options.
    shell_cmd = self.build_shell_cmd(*args, shell=shell, env=env, cwd=cwd)
    return self._host_platform.sh(
      *shell_cmd,
      capture_output=capture_output,
      stdout=stdout,
      stderr=stderr,
      stdin=stdin,
      input=input,
      quiet=quiet,
      check=check,
    )

  def start_server(self) -> None:
    self._adb_stdout("start-server", use_serial_id=False)

  def stop_server(self) -> None:
    self.kill_server()

  def kill_server(self) -> None:
    self._adb_stdout("kill-server", use_serial_id=False)

  def _wait_after_adbd_restart(self) -> None:
    if not is_adb_tcp_endpoint(self._serial_id):
      self._adb("wait-for-device", check=False)
      return
    self._host_platform.sleep(1.0)
    adb_connect(self._host_platform, self._serial_id, self._adb_bin)

  def root(self) -> None:
    if self.has_root():
      return
    self._adb("root", check=False)
    self._wait_after_adbd_restart()

  def unroot(self) -> None:
    if not self.has_root():
      return
    self._adb("unroot", check=False)
    self._wait_after_adbd_restart()

  def devices(self) -> dict[str, AndroidDeviceInfo]:
    return adb_devices(self._host_platform, self._adb_bin)

  def forward(
    self,
    local: int,
    remote: int | str,
    local_protocol: str = "tcp",
    remote_protocol: str = "tcp",
    flags_data: FlagsData = None,
  ) -> int:
    cmd_args: ListCmdArgs = ["forward"]
    if flags_data:
      parsed_flags = Flags(flags_data)
      cmd_args.extend(list(parsed_flags))
    cmd_args.append(f"{local_protocol}:{local}")
    cmd_args.append(f"{remote_protocol}:{remote}")
    stdout = self._adb_stdout(*cmd_args).strip()
    if not stdout:
      used_ports = self._adb_stdout("forward", "--list")
      raise ValueError(
        f"Could not setup port-forwarding, ports in use:\n{used_ports}"
      )
    local_port = NumberParser.port_number(stdout, "local_port")
    return local_port

  def forward_remove(self, local: int, protocol: str = "tcp") -> None:
    self._adb("forward", "--remove", f"{protocol}:{local}")

  def reverse(self, remote: int, local: int, protocol: str = "tcp") -> int:
    stdout = self._adb_stdout(
      "reverse", f"{protocol}:{remote}", f"{protocol}:{local}"
    ).strip()
    if not stdout:
      used_ports = self._adb_stdout("reverse", "--list")
      raise ValueError(
        f"Could not setup reverse port-forwarding, ports in use:\n{used_ports}"
      )
    remote_port = NumberParser.port_number(stdout, "remote_port")
    return remote_port

  def reverse_remove(self, remote: int, protocol: str = "tcp") -> None:
    self._adb("reverse", "--remove", f"{protocol}:{remote}")

  def pull(
    self, device_src_path: pth.AnyPath, local_dest_path: pth.LocalPath
  ) -> None:
    self._adb("pull", self.path(device_src_path), local_dest_path)

  def push(
    self, local_src_path: pth.LocalPath, device_dest_path: pth.AnyPath
  ) -> None:
    self._adb("push", local_src_path, self.path(device_dest_path))

  def cmd(
    self,
    *args: str,
    quiet: bool = False,
    encoding: str = "utf-8",
    check: bool = True,
  ) -> str:
    cmd: ListCmdArgs = ["cmd", *args]
    return self.shell_stdout(*cmd, quiet=quiet, encoding=encoding, check=check)

  def dumpsys(
    self, *args: str, quiet: bool = False, encoding: str = "utf-8"
  ) -> str:
    cmd: ListCmdArgs = ["dumpsys", *args]
    return self.shell_stdout(*cmd, quiet=quiet, encoding=encoding)

  def dumpsys_bytes(self, *args: str, quiet: bool = False) -> bytes:
    cmd: ListCmdArgs = ["dumpsys", *args]
    return self.shell_stdout_bytes(*cmd, quiet=quiet)

  def getprop(
    self, *args: str, quiet: bool = False, encoding: str = "utf-8"
  ) -> str:
    cmd: ListCmdArgs = ["getprop", *args]
    return self.shell_stdout(*cmd, quiet=quiet, encoding=encoding).strip()

  def services(self, quiet: bool = False, encoding: str = "utf-8") -> list[str]:
    lines = list(
      self.cmd("-l", quiet=quiet, encoding=encoding).strip().splitlines()
    )
    lines = lines[1:]
    lines.sort()
    return [line.strip() for line in lines]

  def packages(self, quiet: bool = False, encoding: str = "utf-8") -> list[str]:
    # adb shell cmd package list packages
    raw_list = (
      self.cmd("package", "list", "packages", quiet=quiet, encoding=encoding)
      .strip()
      .splitlines()
    )
    packages = [package.split(":", maxsplit=2)[1] for package in raw_list]
    packages.sort()
    return packages

  def users(self) -> list[str]:
    try:
      output = self.shell_stdout("pm", "list", "users")
      users = re.findall(r"UserInfo\{([0-9]+):", output)
      if users:
        return users
    except SubprocessError as e:
      logging.debug("pm list users failed: %s", e)

    if current_user := self.current_user():
      return [current_user]
    return []

  def force_stop(self, package_name: str) -> None:
    if not package_name:
      raise ValueError("Got empty package name")
    if users := self.users():
      for user in users:
        try:
          self.shell("am", "force-stop", "--user", user, package_name)
        except SubprocessError as e:
          logging.warning(
            "Could not force-stop %s for user %s: %s", package_name, user, e
          )
    else:
      try:
        self.shell("am", "force-stop", package_name)
      except SubprocessError as e:
        logging.warning("Could not force-stop %s: %s", package_name, e)

  def force_clear(self, package_name: str) -> None:
    if not package_name:
      raise ValueError("Got empty package name")
    users = self.users()
    if not users:
      try:
        self.shell("pm", "clear", package_name)
      except SubprocessError as e:
        logging.warning("Could not clear %s: %s", package_name, e)
    else:
      for user in users:
        try:
          self.shell("pm", "clear", "--user", user, package_name)
        except SubprocessError as e:
          logging.warning(
            "Could not clear %s for user %s: %s", package_name, user, e
          )

  def clear_debug_app(self) -> None:
    try:
      self.shell("am", "clear-debug-app")
    except SubprocessError as e:
      logging.warning("Could not clear debug app: %s", e)

  def is_installed(self, package_name: str) -> bool:
    if not package_name:
      raise ValueError("Got empty package name")
    package_path = self.shell_stdout(
      "pm", "path", package_name, check=False
    ).strip()
    return package_path.startswith("package:")

  def install(
    self,
    bundle: pth.AnyPath,
    allow_downgrade: bool = False,
    modules: str | None = None,
  ) -> None:
    if bundle.suffix == ".apks":
      self.install_apks(bundle, allow_downgrade, modules)
    if bundle.suffix == ".apk":
      self.install_apk(bundle, allow_downgrade)

  def install_apk(
    self,
    apk: pth.AnyPath,
    allow_downgrade: bool = False,
    replace: bool = False,
    grant_permissions: bool = False,
  ) -> None:
    if not self._host_platform.exists(apk):
      raise ValueError(f"APK {apk} does not exist {self._host_platform}.")
    args = ["install"]
    if replace:
      args.append("-r")
    if grant_permissions:
      args.append("-g")
    if allow_downgrade:
      args.append("-d")
    args.append(str(apk))
    self._adb(*args)

  def install_apks(
    self,
    apks: pth.AnyPath,
    allow_downgrade: bool = False,
    modules: str | None = None,
  ) -> None:
    if not self._host_platform.exists(apks):
      raise ValueError(f"APK {apks} does not exist on {self._host_platform}.")
    bundletool = self._bundletool or Binaries.BUNDLETOOL.resolve(
      self._host_platform
    )
    if bundletool.suffix.lower() == ".jar":
      java_bin = Binaries.JAVA.resolve(self._host_platform)
      binary: ListCmdArgs = [java_bin, "-jar", bundletool]
    else:
      binary = [bundletool]
    cmd: ListCmdArgs = [
      *binary,
      "install-apks",
      f"--apks={apks}",
      f"--adb={self._adb_bin}",
      f"--device-id={self._serial_id}",
    ]
    if allow_downgrade:
      cmd.append("--allow-downgrade")
    if modules:
      cmd.append(f"--modules={modules}")
    self._host_platform.sh(*cmd)

  def uninstall(self, package_name: str, missing_ok: bool = False) -> None:
    if not package_name:
      raise ValueError("Got empty package name")
    try:
      self._adb("uninstall", package_name)
    except Exception as e:  # noqa: BLE001
      if missing_ok:
        logging.debug("Could not uninstall %s: %s", package_name, e)
      else:
        raise

  def grant_permissions(self, package_name: str) -> None:
    if self.build_version < 13:
      # Notification permission setting is needed for Android 13 and above.
      # https://developer.android.com/develop/ui/views/notifications/notification-permission
      return
    if not package_name:
      raise ValueError("Got empty package name")
    user: str | None = self.current_user()
    for perm in ANDROID_PERMISSIONS:
      cmd: ListCmdArgs = ["pm", "grant"]
      if user:
        cmd.extend(["--user", user])
      cmd.extend([package_name, f"android.permission.{perm}"])
      self.shell(*cmd)

  def google_accounts(self, user: str | None = None) -> list[str]:
    if user is None:
      user = self.current_user()
    if not user:
      raise RuntimeError(f"Could not determine current user on {self}")
    in_target_user = False
    accounts: dict[str, None] = {}
    for line in self.dumpsys("account").splitlines():
      if user_match := _USER_SECTION_RE.match(line.strip()):
        in_target_user = user_match.group(1) == user
      elif in_target_user and (acct_match := _GOOGLE_ACCOUNT_RE.search(line)):
        accounts[acct_match.group(1).strip()] = None
    return list(accounts)

  def _role_cmd(self, subcommand: str, *args: str) -> str:
    cmd: list[str] = ["role", subcommand]
    if user := self.current_user():
      cmd.extend(["--user", user])
    return self.cmd(*cmd, *args)

  def get_role_holders(self, role_name: str) -> list[str]:
    if not role_name:
      raise ValueError("Got empty role name")
    output = self._role_cmd("get-role-holders", role_name).strip()
    return [holder.strip() for holder in output.split(";") if holder.strip()]

  def add_role_holder(self, role_name: str, package_name: str) -> None:
    if not role_name or not package_name:
      raise ValueError("Got empty role or package name")
    self._role_cmd("add-role-holder", role_name, package_name)

  def remove_role_holder(self, role_name: str, package_name: str) -> None:
    if not role_name or not package_name:
      raise ValueError("Got empty role or package name")
    self._role_cmd("remove-role-holder", role_name, package_name)

  FOCUSED_WINDOW_RE: Final[re.Pattern] = re.compile(
    r"mCurrentFocus=(Window\{.*\})"
  )

  def focused_window(self) -> str | None:
    activity_dump = self.dumpsys("activity", "activities")
    match = re.search(self.FOCUSED_WINDOW_RE, activity_dump)
    if match:
      return match.group(1)
    return None


class AndroidAdbPortManager(PortManager):
  def __init__(self, platform: AndroidAdbPlatform, adb: Adb) -> None:
    super().__init__(platform)
    self._adb: Final[Adb] = adb

  @property
  def host_platform(self) -> Platform:
    return self._platform.host_platform

  @override
  def forward(self, local_port: int, remote_port: int) -> int:
    local_port = NumberParser.positive_zero_int(local_port, "local_port")
    remote_port = NumberParser.port_number(remote_port, "remote_port")
    local_port = self._adb.forward(
      local_port, remote_port, local_protocol="tcp", remote_protocol="tcp"
    )
    logging.debug(
      "Forwarded Remote Port: %s:%s <= %s:%s",
      self.host_platform.name,
      local_port,
      self,
      remote_port,
    )
    return local_port

  @override
  def forward_devtools(self, local_port: int, remote_identifier: str) -> int:
    local_port = NumberParser.positive_zero_int(local_port, "local_port")
    local_port = self._adb.forward(
      local=local_port,
      remote=remote_identifier,
      local_protocol="tcp",
      remote_protocol="localabstract",
    )
    logging.debug(
      "Forwarded DevTools Port: %s:%s <= %s:%s",
      self.host_platform.name,
      local_port,
      self,
      remote_identifier,
    )
    return local_port

  @override
  def stop_forward(self, local_port: int) -> None:
    self._adb.forward_remove(local_port, protocol="tcp")

  @override
  def reverse_forward(self, remote_port: int, local_port: int) -> int:
    remote_port = NumberParser.positive_zero_int(remote_port, "remote_port")
    local_port = NumberParser.port_number(local_port, "local_port")
    remote_port = self._adb.reverse(remote_port, local_port, protocol="tcp")
    logging.debug(
      "Forwarded Local Port: %s:%s => %s:%s",
      self.host_platform,
      local_port,
      self,
      remote_port,
    )
    return remote_port

  @override
  def stop_reverse_forward(self, remote_port: int) -> None:
    self._adb.reverse_remove(remote_port, protocol="tcp")


class AndroidVersion(PosixVersion):
  pass


# Namespaces of the 'settings' tool, read and written by device config.
_SETTINGS_NAMESPACES: Final[tuple[str, ...]] = ("global", "secure", "system")


@dataclasses.dataclass(frozen=True)
class _ShellSetting:
  """A device config value read and written via an adb shell command.

  Ad-hoc shell tools (such as 'cmd <service>' or 'wm') share no uniform
  protocol to list or write values, unlike 'settings', so each supported
  setting declares its own commands.

  Attributes:
    get_args: The command that prints the current value.
    set_args: The command prefix to write a value; whitespace-separated tokens
      of the value are appended as arguments.
    pattern: Matches the output of get_args in full. Its "value" group
      captures the value, in the form that set_args accepts.
  """

  get_args: tuple[str, ...]
  set_args: tuple[str, ...]
  pattern: re.Pattern[str]


# Ad-hoc adb shell settings keyed by their device_config path under "android"
# (e.g., ("cmd", "uimode", "night") or ("wm", "user-rotation")).
_SHELL_SETTINGS: Final[Mapping[DeviceConfigKeyPath, _ShellSetting]] = (
  immutabledict(
    {
      # The dark theme: "yes", "no", or a schedule such as "auto".
      ("cmd", "uimode", "night"): _ShellSetting(
        get_args=("cmd", "uimode", "night"),
        set_args=("cmd", "uimode", "night"),
        pattern=re.compile(r"Night mode: (?P<value>\w+)"),
      ),
    }
  )
)


class _AndroidDeviceConfigReader:
  """Reads and parses configuration data from an Android device via ADB."""

  def __init__(self, adb: Adb) -> None:
    self._adb: Final[Adb] = adb

  def shell_settings(self) -> dict[str, DeviceConfigValue]:
    """Reads registered shell settings into a nested dictionary."""
    result: dict[str, DeviceConfigValue] = {}
    for key_path, setting in _SHELL_SETTINGS.items():
      assert key_path, "Shell setting key_path must not be empty."
      value = self._read_shell_setting(key_path, setting)
      if value is None:
        continue
      target: dict[str, DeviceConfigValue] = result
      for key in key_path[:-1]:
        child = target.setdefault(key, {})
        assert isinstance(child, dict), (
          f"Conflicting shell setting paths around {'.'.join(key_path)!r}."
        )
        target = child
      target[key_path[-1]] = value
    return result

  def device_config(self) -> dict[str, str]:
    """Retrieves namespaced flags from 'cmd device_config list'.

    Returns a flat dictionary mapping 'namespace/key' to value, matching
    the native 'cmd device_config list' output format.
    """
    output = self._adb.shell_stdout("cmd", "device_config", "list")
    return self._parse_key_values(output)

  def getprop(self) -> dict[str, str]:
    """Retrieves Android system properties (getprop)."""
    output = self._adb.shell_stdout("getprop")
    # Format: '[prop.name]: [value]', e.g. '[ro.product.model]: [Pixel 10]'.
    # Parsed into key-value pairs: {"ro.product.model": "Pixel 10"}.
    pattern = re.compile(r"^\[(?P<key>[^\]]+)\]: \[(?P<value>[^\]]*)\]$")
    return {
      match.group("key"): match.group("value")
      for line in output.splitlines()
      if (match := pattern.fullmatch(line.strip()))
    }

  def settings(self) -> dict[str, dict[str, str]]:
    """Retrieves Android global, secure, and system settings."""
    settings_dict: dict[str, dict[str, str]] = {}
    for namespace in _SETTINGS_NAMESPACES:
      output = self._adb.shell_stdout("settings", "list", namespace)
      settings_dict[namespace] = self._parse_key_values(output)
    return settings_dict

  def _read_shell_setting(
    self, key_path: DeviceConfigKeyPath, setting: _ShellSetting
  ) -> str | None:
    """Reads one shell setting, returning None with a warning on failure."""
    name = ".".join(key_path)
    try:
      output = self._adb.shell_stdout(*setting.get_args).strip()
    except SubprocessError as e:
      logging.warning(
        "Failed to read %s (%s): %s", name, shlex.join(setting.get_args), e
      )
      return None
    if match := setting.pattern.fullmatch(output):
      return match.group("value")
    logging.warning(
      "Unexpected output for %s (%s): %r",
      name,
      shlex.join(setting.get_args),
      output,
    )
    return None

  @classmethod
  def _parse_key_values(cls, output: str) -> dict[str, str]:
    """Parses 'key=value' lines into a dictionary."""
    result: dict[str, str] = {}
    for line in output.splitlines():
      # Partition on the first '=' because values may contain '='.
      key, sep, value = line.partition("=")
      if sep and (stripped_key := key.strip()):
        result[stripped_key] = value.strip()
    return result


class _LegacyAndroidKeyboardInjector:
  """Fallback keyboard injector using `adb shell input` on Android SDK < 37."""

  MIN_KEYCOMBINATION_SDK_VERSION: Final[int] = 33
  _SHIFT_KEYS: Final[frozenset[str]] = frozenset(("ShiftLeft", "ShiftRight"))
  _CHORD_MODIFIER_KEYS: Final[frozenset[str]] = frozenset(
    (
      "ControlLeft",
      "ControlRight",
      "AltLeft",
      "AltRight",
      "MetaLeft",
      "MetaRight",
    )
  )
  _MODIFIER_KEYS: Final[frozenset[str]] = _SHIFT_KEYS | _CHORD_MODIFIER_KEYS

  def __init__(self, platform: AndroidAdbPlatform) -> None:
    self._platform: Final[AndroidAdbPlatform] = platform
    self._text_buffer: list[str] = []
    self._text_wait: dt.timedelta = dt.timedelta()
    # Maps held modifier W3C key_code -> whether consumed by a key press.
    self._held_modifiers: dict[str, bool] = {}

  def inject(self, events: Sequence[InputEvent]) -> None:
    for event in events:
      if isinstance(event, WaitEvent):
        if self._text_buffer:
          self._text_wait += event.duration
        else:
          self._platform.sleep(event.duration)
        continue
      assert isinstance(event, KeyEvent)
      self._handle_key(event)
    self._flush_text()

  def _handle_key(self, event: KeyEvent) -> None:
    if event.key_code in self._MODIFIER_KEYS:
      self._handle_modifier_key(event)
      return
    if not event.is_down:
      return
    has_chord_mod = any(
      key in self._CHORD_MODIFIER_KEYS for key in self._held_modifiers
    )
    has_shift = any(key in self._SHIFT_KEYS for key in self._held_modifiers)
    if not has_chord_mod and (
      char := REVERSE_US_KEYBOARD_LAYOUT.get((event.key_code, has_shift))
    ):
      for mod in self._held_modifiers:
        self._held_modifiers[mod] = True
      self._text_buffer.append(char)
      return
    self._flush_text()
    keycode: str = W3C_TO_ANDROID_KEYCODE.get(event.key_code, event.key_code)
    if self._held_modifiers:
      for mod in self._held_modifiers:
        self._held_modifiers[mod] = True
      combo: list[str] = [
        W3C_TO_ANDROID_KEYCODE.get(mod, mod) for mod in self._held_modifiers
      ]
      combo.append(keycode)
      self._emit_keycombination(combo)
      return
    self._platform.sh("input", "keyevent", keycode)

  def _handle_modifier_key(self, event: KeyEvent) -> None:
    if event.is_down:
      if event.key_code in self._CHORD_MODIFIER_KEYS:
        self._flush_text()
      self._held_modifiers.setdefault(event.key_code, False)
      return
    was_used = self._held_modifiers.pop(event.key_code, True)
    if not was_used and event.key_code in self._CHORD_MODIFIER_KEYS:
      keycode: str = W3C_TO_ANDROID_KEYCODE.get(event.key_code, event.key_code)
      self._platform.sh("input", "keyevent", keycode)

  def _emit_keycombination(self, combo: Sequence[str]) -> None:
    sdk = self._platform.adb.sdk_version
    if sdk < self.MIN_KEYCOMBINATION_SDK_VERSION:
      raise NotImplementedError(
        f"Keyboard chord injection via 'input keycombination' requires "
        f"Android SDK {self.MIN_KEYCOMBINATION_SDK_VERSION}+ (got SDK {sdk})."
      )
    self._platform.sh("input", "keycombination", *combo)

  def _flush_text(self) -> None:
    if not self._text_buffer:
      return
    text = "".join(self._text_buffer)
    duration = self._text_wait
    self._text_buffer.clear()
    self._text_wait = dt.timedelta()
    if duration <= dt.timedelta():
      self._input_text(text)
      return
    character_delay_s: float = (duration / len(text)).total_seconds()
    character_expected_end_time: float = time.time()
    for char in text:
      character_expected_end_time += character_delay_s
      self._input_text(char)
      expected_end_delta: float = character_expected_end_time - time.time()
      if expected_end_delta > 0:
        self._platform.sleep(expected_end_delta)

  def _input_text(self, text: str) -> None:
    self._platform.sh("input", "keyboard", "text", text.replace(" ", "%s"))


class AndroidAdbPlatform(
  EvemuPlatformMixin,
  LinuxKernelPlatformMixin,
  EcPlatformMixin,
  RemotePosixPlatform,
):
  def __init__(
    self,
    host_platform: Platform,
    device_identifier: str | None = None,
    adb: Adb | None = None,
    bypass_oobe: bool = True,
  ) -> None:
    assert not host_platform.is_remote, (
      "adb on remote platform is not supported yet"
    )
    self._adb: Final[Adb] = adb or Adb(host_platform, device_identifier)
    self._bypass_oobe: Final[bool] = bypass_oobe
    self._devtools_client: DevToolsRemoteClient | None = None
    self._uiautomator_device_instance: android_device.AndroidDevice | None = (
      None
    )
    self._uiautomator_device_root: bool = False
    self._provisioned_account_util_apk: str | pth.LocalPath | None = None
    self._initial_user_rotation_captured: bool = False
    self._saved_user_rotation: tuple[str, ...] | None = None
    super().__init__(host_platform)

  @property
  def bypass_oobe(self) -> bool:
    return self._bypass_oobe

  def start_devtools(self) -> None:
    if not self._devtools_client:
      self._devtools_client = DevToolsRemoteClient(platform=self)
    self._devtools_client.connect()

  def stop_devtools(self) -> None:
    if self._devtools_client:
      self._devtools_client.disconnect()

  def send_cdp_command(
    self, method: str, params: JsonDict | None = None
  ) -> JsonDict:
    if not self._devtools_client:
      self.start_devtools()
    assert self._devtools_client is not None, "DevTools client not initialized"
    success, res = self._devtools_client.send_command(
      {
        "id": self._devtools_client.get_next_id(),
        "method": method,
        "params": params or {},
      }
    )
    if not success:
      raise RuntimeError(f"CDP command '{method}' failed: {res}")
    return cast("JsonDict", res)

  def switch_to_new_tab(self, url: str = "about:blank") -> None:
    if not self._devtools_client:
      self.start_devtools()
    assert self._devtools_client is not None, "DevTools client not initialized"
    self._devtools_client.switch_to_new_tab(url)

  def _create_port_manager(self) -> PortManager:
    return AndroidAdbPortManager(self, self._adb)

  MIN_UINPUT_SDK_VERSION: Final[int] = 37
  MIN_DROP_CACHES_SDK_VERSION: Final[int] = 31
  # Android-specific KeyEvent names (KEYCODE_*) not present in W3C_TO_LINUX,
  # mapped to Linux EV_KEY codes matching Android's Generic.kl.
  ANDROID_KEYCODE_TO_LINUX: Final[immutabledict[str, int]] = immutabledict(
    {
      "KEYCODE_VOLUME_MUTE": 113,
      "KEYCODE_VOLUME_DOWN": 114,
      "KEYCODE_VOLUME_UP": 115,
      "KEYCODE_BACK": 158,
      "KEYCODE_HOME": 172,
      "KEYCODE_APP_SWITCH": 580,
    }
  )
  _SUPPORTED_KEY_CODES: ClassVar[immutabledict[str, int]] = immutabledict(
    {
      **W3C_TO_LINUX,
      **ANDROID_KEYCODE_TO_LINUX,
    }
  )
  # Android's uinput (EvemuParser) remains in its header parsing state and does
  # not register the virtual device with /dev/uinput until it receives the
  # first 'E:' event line indicating the device descriptor section is complete.
  _EVEMU_HEADER_END_EVENT: Final[bytes] = b"E: 0.000000 0000 0000 0000\n"
  # Delay added by Android's EvemuParser (REGISTRATION_DELAY_NANOS = 500ms)
  # after registering a virtual device before the first E: event is injected.
  _DEVICE_REGISTRATION_DELAY: Final[dt.timedelta] = dt.timedelta(
    milliseconds=500
  )

  def _uinput_unsupported_msg(self, context: str = "") -> str:
    msg = (
      f"Virtual device uinput injection is only supported on Android SDK "
      f"{self.MIN_UINPUT_SDK_VERSION}+ (got SDK {self.adb.sdk_version})."
    )
    if context:
      return f"{msg} {context}"
    return msg

  @override
  def setup_virtual_devices(
    self, virtual_devices: tuple[VirtualDeviceConfig, ...]
  ) -> None:
    if not virtual_devices:
      return
    if self.adb.sdk_version < self.MIN_UINPUT_SDK_VERSION:
      logging.warning(
        self._uinput_unsupported_msg("Falling back to legacy input injection.")
      )
      return
    super().setup_virtual_devices(virtual_devices)

  @override
  def inject_input_events(
    self, device_name: str, events: Iterable[InputEvent]
  ) -> None:
    if self.adb.sdk_version < self.MIN_UINPUT_SDK_VERSION:
      self._legacy_inject_input_events(events)
      return
    super().inject_input_events(device_name, events)

  @staticmethod
  def _legacy_infer_device_type(
    events: Sequence[InputEvent],
  ) -> VirtualDeviceType | None:
    device_type: VirtualDeviceType | None = None
    for event in events:
      if isinstance(event, WaitEvent):
        continue
      event_device_type = EVENT_DEVICE_TYPES.get(type(event))
      if event_device_type is None:
        raise ValueError(f"Unsupported InputEvent type: {type(event)}")
      if device_type is not None and event_device_type != device_type:
        raise ValueError(
          f"Cannot interleave {device_type.value} and "
          f"{event_device_type.value} input events."
        )
      device_type = event_device_type
    return device_type

  def _legacy_inject_input_events(self, events: Iterable[InputEvent]) -> None:
    event_list = tuple(events)
    device_type = self._legacy_infer_device_type(event_list)
    match device_type:
      case None:
        for event in event_list:
          assert isinstance(event, WaitEvent)
          self.sleep(event.duration)
      case VirtualDeviceType.MOUSE:
        raise NotImplementedError(
          self._uinput_unsupported_msg(
            "Mouse input injection is not supported."
          )
        )
      case VirtualDeviceType.TOUCHSCREEN:
        self._legacy_inject_touch_sequence(event_list)
      case VirtualDeviceType.KEYBOARD:
        _LegacyAndroidKeyboardInjector(self).inject(event_list)
      case _:
        raise ValueError(f"Unsupported virtual device type: {device_type}")

  def _legacy_inject_touch_sequence(self, events: Sequence[InputEvent]) -> None:
    touch_events: list[TouchEvent] = []
    touch_wait: dt.timedelta = dt.timedelta()
    for event in events:
      if isinstance(event, WaitEvent):
        if touch_events:
          touch_wait += event.duration
        else:
          self.sleep(event.duration)
        continue
      assert isinstance(event, TouchEvent)
      touch_events.append(event)
      if not event.is_down:
        self._legacy_inject_touch_events(touch_events, touch_wait)
        touch_events.clear()
        touch_wait = dt.timedelta()
    if touch_events:
      self._legacy_inject_touch_events(touch_events, touch_wait)

  def _legacy_inject_touch_events(
    self, touch_events: Sequence[TouchEvent], duration: dt.timedelta
  ) -> None:
    start: Point = touch_events[0].position
    end: Point = touch_events[-1].position
    touch_down_count: int = sum(1 for e in touch_events if e.is_down)
    if touch_down_count == 1 and start == end:
      if duration > DEFAULT_CLICK_DURATION:
        raise NotImplementedError(
          self._uinput_unsupported_msg(
            "Non-zero click duration (long-press) is not supported."
          )
        )
      self.sh("input", "tap", str(start.x), str(start.y))
      return
    duration_millis: int = round(duration / dt.timedelta(milliseconds=1))
    self.sh(
      "input",
      "swipe",
      str(start.x),
      str(start.y),
      str(end.x),
      str(end.y),
      str(duration_millis),
    )

  @override
  def _execute_evemu_script(self, device_name: str, script: str) -> None:
    if self.adb.sdk_version < self.MIN_UINPUT_SDK_VERSION:
      raise NotImplementedError(self._uinput_unsupported_msg())
    super()._execute_evemu_script(device_name, script)

  @override
  def _create_default_tmp_dir(self) -> pth.AnyPath:
    return self.path("/data/local/tmp/")

  @override
  def _start_virtual_device(
    self, device_name: str, device_type: VirtualDeviceType, header: bytes
  ) -> None:
    proc = self.popen("uinput", "-", stdin=subprocess.PIPE)
    assert proc.stdin is not None
    try:
      proc.stdin.write(header + self._EVEMU_HEADER_END_EVENT)
      proc.stdin.flush()
    except (BrokenPipeError, OSError) as e:
      exit_code = proc.poll()
      raise RuntimeError(
        f"Failed to initialize virtual {device_type.value} "
        f"'{device_name}' (exit code: {exit_code})"
      ) from e
    # Wait for Android's EvemuParser registration delay (500ms) and OS input
    # pipeline settle time so the device is ready and the playback clock epoch
    # aligns with the device's mStartTime.
    start_time = (
      dt.timedelta(seconds=time.monotonic()) + self._DEVICE_REGISTRATION_DELAY
    )
    self.sleep(self._DEVICE_REGISTRATION_DELAY + DEVICE_SETTLE_DELAY)
    assert device_name not in self._virtual_devices, (
      f"Virtual device '{device_name}' already exists."
    )
    self._virtual_devices[device_name] = VirtualDeviceState(
      proc=proc, device_type=device_type, start_time=start_time
    )

  @property
  @override
  def is_android(self) -> bool:
    return True

  @property
  @override
  def supports_fan_control(self) -> bool:
    return self.is_desktop

  @functools.cached_property
  @override
  def _root_cmd_prefix(self) -> tuple[str, ...]:
    if self.adb.has_root():
      return ()
    su_id = self.adb.shell_stdout("su", "0", "id", check=False)
    if su_id.startswith("uid=0(root)"):
      return ("su", "0")
    return ()

  @functools.cached_property
  @override
  def is_desktop(self) -> bool:
    characteristics = self.adb.getprop("ro.build.characteristics")
    return "desktop" in characteristics.split(",")

  @property
  @override
  def os_name(self) -> str:
    return "android"

  @override
  def clear_memory_page_cache(self) -> None:
    if self.adb.sdk_version < self.MIN_DROP_CACHES_SDK_VERSION:
      logging.error(
        "Cannot clear memory page cache on Android SDK < %d (got SDK %d).",
        self.MIN_DROP_CACHES_SDK_VERSION,
        self.adb.sdk_version,
      )
      return
    self.sh("sync")
    self.sh("setprop", "perf.drop_caches", "3")
    for _ in WaitRange(0.01, timeout=5).wait_with_backoff():
      if self.adb.getprop("perf.drop_caches") == "0":
        break

  @functools.cached_property
  @override
  def version_str(self) -> str:
    return str(self.adb.build_version)

  @functools.cached_property
  @override
  def version(self) -> AndroidVersion:
    return AndroidVersion.parse(self.adb.build_description)

  @functools.cached_property
  @override
  def model(self) -> str:
    return self.adb.getprop("ro.product.model")

  @property
  def serial_id(self) -> str:
    return self._adb.serial_id

  @property
  @override
  def key(self) -> PlatformKey:
    return ("android", self.serial_id)

  @contextlib.contextmanager
  def _adb_in_path(self) -> Iterator[None]:
    adb_bin = self.adb.adb_bin
    if len(adb_bin.parts) <= 1:
      yield
      return
    adb_dir = str(adb_bin.parent)
    environ = self.host_platform.environ
    old_path = environ.get("PATH")
    if old_path and adb_dir in old_path.split(self.host_platform.pathsep):
      yield
      return
    if old_path:
      environ["PATH"] = f"{adb_dir}{self.host_platform.pathsep}{old_path}"
    else:
      environ["PATH"] = adb_dir
    try:
      yield
    finally:
      if old_path is None:
        environ.pop("PATH", None)
      else:
        environ["PATH"] = old_path

  def _cleanup_uiautomator_device(self) -> None:
    atexit.unregister(self._cleanup_uiautomator_device)
    ad = self._uiautomator_device_instance
    if ad is None:
      return
    self._uiautomator_device_instance = None
    self._uiautomator_device_root = False
    with self._adb_in_path():
      ad.services.unregister_all()

  def _uiautomator_device(
    self,
    root_device: bool = True,
  ) -> android_device.AndroidDevice:
    if self._uiautomator_device_instance is not None:
      # We are reusing the device except if it's not rooted and root is
      # required.
      if not self._uiautomator_device_root and root_device:
        self._cleanup_uiautomator_device()
      else:
        return self._uiautomator_device_instance

    ad = _CrossbenchUiAutomatorDevice(self.serial_id, root_device=root_device)
    self._uiautomator_device_instance = ad
    self._uiautomator_device_root = root_device
    atexit.register(self._cleanup_uiautomator_device)
    try:
      ad.services.register(
        uiautomator.ANDROID_SERVICE_NAME, uiautomator.UiAutomatorService
      )
    except BaseException:
      self._cleanup_uiautomator_device()
      raise
    return ad

  @contextlib.contextmanager
  def uiautomator_device(
    self,
    root_device: bool = True,
  ) -> Iterator[android_device.AndroidDevice]:
    with self._adb_in_path():
      yield self._uiautomator_device(root_device)

  @functools.cached_property
  @override
  def cpu(self) -> str:
    variant = self.adb.getprop("dalvik.vm.isa.arm.variant")
    platform = self.adb.getprop("ro.board.platform")
    cpu_str = f"{variant} {platform}"

    # Some android devices do not populate props for CPU info.
    # In that case, fallback to attempting to parse /proc/cpuinfo
    if not variant or not platform:
      return super().cpu

    if num_cores := self.cpu_cores(logical=False):
      cpu_str = f"{cpu_str} {num_cores} cores"
    return cpu_str

  def cpu_usage(self) -> float:
    return math.nan

  @property
  def adb(self) -> Adb:
    return self._adb

  @override
  def set_all_cpus_power_mode(self, mode: str | None) -> None:
    if not mode:
      return
    self.adb.shell(  # noqa: S604
      f"for f in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; "
      f"do echo {shlex.quote(mode)} > $f; done",
      shell=True,
      stderr=subprocess.DEVNULL,
    )

  @override
  def get_all_cpus_power_modes(self) -> set[str]:
    # Needs shell=True since we're reading multiple files in one go.
    output = self.adb.shell_stdout(  # noqa: S604
      "cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor", shell=True
    )
    return set(output.strip().splitlines())

  _MACHINE_ARCH_LOOKUP: Final = {
    "arm64-v8a": MachineArch.ARM_64,
    "armeabi-v7a": MachineArch.ARM_32,
    "x86": MachineArch.IA32,
    "x86_64": MachineArch.X64,
  }

  @functools.cached_property
  @override
  def machine(self) -> MachineArch:
    cpu_abi = self.adb.getprop("ro.product.cpu.abi")
    arch = self._MACHINE_ARCH_LOOKUP.get(cpu_abi, None)
    if not arch:
      raise ValueError(f"Unknown android CPU ABI: {cpu_abi}")
    return arch

  @override
  def get_relative_cpu_speed(self) -> float:
    # TODO figure out
    return 1.0

  def app_path_to_package(self, app_path: pth.AnyPathLike) -> str:
    path = self.host_platform.local_path(app_path)
    if self.host_platform.is_file(path) and path.suffix in (".apk", ".apks"):
      return self._get_package_name(path)
    parts = path.parts
    if len(parts) != 1:
      raise ValueError(f"Invalid android package name: '{path}'")
    package: str = parts[0]
    packages = self.adb.packages()
    if package not in packages:
      raise ValueError(f"Package '{package}' is not installed on {self._adb}")
    return package

  def _get_package_name(self, path: pth.LocalPath) -> str:
    if aapt_bin := Binaries.AAPT.search(self.host_platform):
      return self._get_package_name_with_aapt(aapt_bin, path)
    # Fallback to python-only code
    return axml.manifest_package_name(path)

  def _get_package_name_with_aapt(
    self, aapt_bin: pth.AnyPath, path: pth.AnyPath
  ) -> str:
    # aapt dump badging path/to/app.apk | grep package: name=
    output = self.host_platform.sh_stdout(aapt_bin, "dump", "badging", path)
    for line in output.splitlines():
      # package: name='com.android.chrome' ...
      if match := _AAPT_PACKAGE_NAME_RE.search(line):
        return match.group(1)
    raise ValueError(f"Could not find package name in aapt output for {path}")

  @override
  def search_binary(self, app_or_bin: pth.AnyPathLike) -> pth.AnyPath | None:
    app_or_bin_path: pth.AnyPath = self.path(app_or_bin)
    if result_path := self.which(app_or_bin_path):
      return result_path
    if str(app_or_bin) in self.adb.packages():
      return app_or_bin_path
    return None

  @override
  def home(self) -> pth.AnyPath:
    raise RuntimeError("Cannot access home dir on (non-rooted) android device")

  _VERSION_NAME_RE: Final[re.Pattern] = re.compile(
    r"versionName=(?P<version>.+)"
  )

  @override
  def app_version(self, app_or_bin: pth.AnyPathLike) -> str:
    # adb shell dumpsys package com.chrome.canary | grep versionName -C2
    package = self.app_path_to_package(app_or_bin)
    package_info = self.adb.dumpsys("package", str(package))
    match_result = self._VERSION_NAME_RE.search(package_info)
    if match_result is None:
      raise ValueError(
        f"Could not find version for '{package}': {package_info}"
      )
    return match_result.group("version")

  @override
  def process_children(
    self,
    parent_pid: int,
    recursive: bool = False,
    attrs: list[str] | None = None,
  ) -> list[ProcessInfo]:
    # TODO: implement
    return []

  @override
  def foreground_process(self) -> ProcessInfo | None:
    # adb shell dumpsys activity activities
    # TODO: implement
    return None

  @override
  def check_autobrightness(self) -> bool:
    # adb shell dumpsys display
    # TODO: implement.
    return True

  _BRIGHTNESS_RE: Final[re.Pattern] = re.compile(
    r"mLatestFloatBrightness=(?P<brightness>[0-9]+\.[0-9]+)"
  )

  @override
  def get_main_display_brightness(self) -> int:
    display_info: str = self.adb.dumpsys("display")
    match_result = self._BRIGHTNESS_RE.search(display_info)
    if match_result is None:
      raise ValueError("Could not parse adb display brightness.")
    return int(float(match_result.group("brightness")) * 100)

  @override
  def build_shell_cmd(
    self,
    *args: CmdArg,
    shell: bool = False,
    env: Mapping[str, str] | None = None,
    cwd: pth.AnyPath | None = None,
  ) -> ListCmdArgs:
    return self.adb.build_shell_cmd(*args, shell=shell, env=env, cwd=cwd)

  @override
  def sh(
    self,
    *args: CmdArg,
    shell: bool = False,
    capture_output: bool = False,
    stdout: ProcessIo = None,
    stderr: ProcessIo = None,
    stdin: ProcessIo = None,
    input: bytes | None = None,
    env: Mapping[str, str] | None = None,
    cwd: pth.AnyPath | None = None,
    quiet: bool = False,
    check: bool = True,
  ) -> subprocess.CompletedProcess:
    return self.adb.shell(
      *args,
      shell=shell,
      capture_output=capture_output,
      stdout=stdout,
      stderr=stderr,
      stdin=stdin,
      input=input,
      env=env,
      cwd=cwd,
      quiet=quiet,
      check=check,
    )

  @override
  def sh_stdout_bytes(
    self,
    *args: CmdArg,
    shell: bool = False,
    quiet: bool = False,
    stdin: ProcessIo = None,
    input: bytes | None = None,
    env: Mapping[str, str] | None = None,
    cwd: pth.AnyPath | None = None,
    check: bool = True,
  ) -> bytes:
    return self.adb.shell_stdout_bytes(
      *args,
      shell=shell,
      stdin=stdin,
      input=input,
      env=env,
      cwd=cwd,
      quiet=quiet,
      check=check,
    )

  @override
  def pull(
    self, from_path: pth.AnyPath, to_path: pth.LocalPath
  ) -> pth.LocalPath:
    device_path = self.path(from_path)
    if not self.exists(device_path):
      raise ValueError(f"Source file '{from_path}' does not exist on {self}")
    local_host_path = self.host_path(to_path)
    local_host_path.parent.mkdir(parents=True, exist_ok=True)
    self.adb.pull(device_path, local_host_path)
    return to_path

  @override
  def push(self, from_path: pth.LocalPath, to_path: pth.AnyPath) -> pth.AnyPath:
    to_path = self.path(to_path)
    self.adb.push(self.host_path(from_path), to_path)
    return to_path

  def _mktemp_sh(
    self,
    is_dir: bool,
    suffix: str | None = None,
    prefix: str | None = None,
    dir: pth.AnyPathLike | None = None,
  ) -> pth.AnyPath:
    temp_path = super()._mktemp_sh(is_dir, prefix=prefix, dir=dir)
    if not suffix:
      return temp_path
    # android's mktemp does not support suffix on some platforms.
    temp_path_with_suffix = temp_path.with_name(f"{temp_path.name}{suffix}")
    self.rename(temp_path, temp_path_with_suffix)
    return temp_path_with_suffix

  @override
  def killall(self, process_name: str) -> None:
    self.sh("pkill", process_name, check=False)

  @override
  def processes(self, attrs: list[str] | None = None) -> list[ProcessInfo]:
    lines = self.sh_stdout("ps", "-A", "-o", "PID,NAME").splitlines()
    if len(lines) == 1:
      return []

    res: list[ProcessInfo] = []
    for line in lines[1:]:
      tokens = line.strip().split(maxsplit=1)
      assert len(tokens) == 2, f"Got invalid process tokens: {tokens}"
      res.append({"pid": int(tokens[0]), "name": tokens[1]})
    return res

  _DUMPSYS_TIMEOUT_RE: Final[re.Pattern] = re.compile(
    rb"\*\*\* SERVICE '[^']+' DUMP TIMEOUT \(\d+ms\) EXPIRED \*\*\*"
  )

  @override
  def process_meminfo(
    self,
    process_name: str,
    timeout: dt.timedelta = dt.timedelta(seconds=10),
  ) -> list[ProcessMeminfo]:
    proto_dump = self._dumpsys_meminfo_proto(timeout, "--package", process_name)
    meminfos: list[ProcessMeminfo] = []
    has_empty_entries = False
    for app_process in proto_dump.app_processes:
      process_memory = app_process.process_memory
      if not process_memory.pid:
        has_empty_entries = True
        continue
      mem_info = process_memory.total_heap.mem_info
      has_summary = process_memory.HasField("app_summary")
      summary = process_memory.app_summary
      has_dalvik = process_memory.HasField("dalvik_heap")
      dalvik = process_memory.dalvik_heap
      has_native = process_memory.HasField("native_heap")
      native = process_memory.native_heap
      has_objects = app_process.HasField("objects")
      objects = app_process.objects
      java_pss = summary.java_heap_pss_kb if has_summary else None
      native_pss = summary.native_heap_pss_kb if has_summary else None
      graphics_pss = summary.graphics_pss_kb if has_summary else None
      dalvik_alloc = dalvik.heap_alloc_kb if has_dalvik else None
      native_alloc = native.heap_alloc_kb if has_native else None
      view_count = objects.view_instance_count if has_objects else None
      view_root = objects.view_root_instance_count if has_objects else None
      activity_count = objects.activity_instance_count if has_objects else None
      binder_count = objects.local_binder_object_count if has_objects else None
      meminfos.append(
        ProcessMeminfo(
          pid=process_memory.pid,
          name=process_memory.process_name,
          pss_total=mem_info.total_pss_kb,
          rss_total=mem_info.total_rss_kb,
          swap_total=mem_info.dirty_swap_pss_kb or mem_info.dirty_swap_kb,
          java_heap_pss_kb=java_pss,
          native_heap_pss_kb=native_pss,
          graphics_pss_kb=graphics_pss,
          dalvik_heap_alloc_kb=dalvik_alloc,
          native_heap_alloc_kb=native_alloc,
          view_instance_count=view_count,
          view_root_instance_count=view_root,
          activity_instance_count=activity_count,
          local_binder_object_count=binder_count,
        )
      )
    if has_empty_entries:
      # Chrome's native-only sandboxed processes don't implement the per-app
      # dump, and are reported as empty entries.
      known_pids = {meminfo.pid for meminfo in meminfos}
      meminfos.extend(
        meminfo
        for meminfo in self._process_meminfo_totals(process_name, timeout)
        if meminfo.pid not in known_pids
      )
    return meminfos

  def _process_meminfo_totals(
    self, process_name: str, timeout: dt.timedelta
  ) -> Iterator[ProcessMeminfo]:
    """Yields the totals of a package's processes from the system-wide dump.

    ActivityManager measures these itself, so they don't depend on the process
    answering a dump request, but have no per-heap breakdown.
    """
    proto_dump = self._dumpsys_meminfo_proto(timeout)
    for item in proto_dump.total_pss_by_process:
      if item.label == process_name or item.label.startswith(
        f"{process_name}:"
      ):
        yield ProcessMeminfo(
          pid=item.id,
          name=item.label,
          pss_total=item.pss_kb,
          rss_total=item.rss_kb,
          swap_total=item.swap_pss_kb,
        )

  def _dumpsys_meminfo_proto(
    self, timeout: dt.timedelta, *args: str
  ) -> activitymanagerservice_pb2.MemInfoDumpProto:
    timeout_ms = int(timeout / dt.timedelta(milliseconds=1))
    meminfo_output: bytes = self.adb.dumpsys_bytes(
      "-T", str(timeout_ms), "meminfo", "--proto", *args
    )
    if self._DUMPSYS_TIMEOUT_RE.search(meminfo_output):
      raise TimeoutError("dumpsys meminfo timed out")
    proto_dump = activitymanagerservice_pb2.MemInfoDumpProto()
    proto_dump.ParseFromString(meminfo_output)
    return proto_dump

  _DUMPSYS_SYSTEM_TOTAL_FREE_RE: Final[re.Pattern] = re.compile(
    rb"Total RAM: +(?P<total_ram_kb>[0-9][,0-9]*)K.*"
    rb"\n Free RAM: +[0-9][,0-9]*K \( *"
    rb"(?P<cached_pss_kb>[0-9][,0-9]*)K cached pss \+ +"
    rb"(?P<cached_kernel_kb>[0-9][,0-9]*)K cached kernel \+ +"
    rb"(?P<free_kb>[0-9][,0-9]*)K free\)"
    # Include other footer lines so we don't have to parse the whole output
    # for optional fields.
    rb".*$",
    re.DOTALL,
  )

  _DUMPSYS_SYSTEM_DMA_BUF_RE: Final[re.Pattern] = re.compile(
    rb"DMA-BUF: +(?P<dma_buf_kb>[0-9][,0-9]*)K \("
    rb" *(?P<dma_buf_mapped_kb>[0-9][,0-9]*)K mapped \+"
    rb" +(?P<dma_buf_unmapped_kb>[0-9][,0-9]*)K unmapped\)",
    re.DOTALL,
  )

  def _groupdict_to_system_meminfo(
    self, groupdict: dict[str, bytes]
  ) -> dict[str, float]:
    return {
      key: float(value.replace(b",", b"")) for [key, value] in groupdict.items()
    }

  @property
  @override
  def system_memory_bytes(self) -> int:
    meminfo = self.system_meminfo()
    if "total_ram_kb" in meminfo:
      return int(meminfo["total_ram_kb"] * Size.KiB)
    raise RuntimeError("Total RAM not found in system_meminfo")

  def system_meminfo(
    self, timeout: dt.timedelta = dt.timedelta(seconds=10)
  ) -> dict[str, float]:
    timeout_ms = int(timeout / dt.timedelta(milliseconds=1))
    # TODO: switch to proto parsing if/when DMA-BUF counters are in proto
    # output.
    meminfo_output: bytes = self.adb.dumpsys_bytes(
      "-T", str(timeout_ms), "meminfo"
    )
    if self._DUMPSYS_TIMEOUT_RE.search(meminfo_output):
      raise TimeoutError("dumpsys meminfo timed out")

    meminfo: dict[str, float] = {}
    footer_match = self._DUMPSYS_SYSTEM_TOTAL_FREE_RE.search(meminfo_output)
    if not footer_match:
      raise RuntimeError("No 'Total RAM' line found in dumpsys meminfo output")
    meminfo.update(self._groupdict_to_system_meminfo(footer_match.groupdict()))

    dma_buf_match = self._DUMPSYS_SYSTEM_DMA_BUF_RE.search(footer_match[0])
    if dma_buf_match:
      meminfo.update(
        self._groupdict_to_system_meminfo(dma_buf_match.groupdict())
      )

    return meminfo

  def dump_java_heap(
    self,
    identifier: str,
    label: str,
    trace_buffer_size_kb: int,
    timeout: dt.timedelta,
  ) -> pth.AnyPath:

    timeout_ms = int(timeout / dt.timedelta(milliseconds=1))
    cfg_path = self.path(f"/data/misc/perfetto-configs/{label}.txtpb")
    dump_path = self.path(f"/data/misc/perfetto-traces/{label}.trace.pb")
    cfg = ANDROID_JAVA_HPROF_PERFETTO_CFG.format(
      size_kb=trace_buffer_size_kb,
      process_cmdline=identifier,
      data_source_stop_timeout_ms=timeout_ms,
    )
    try:
      self.write_text(cfg_path, cfg)
      self.sh("perfetto", "--config", cfg_path, "--txt", "--out", dump_path)
    except Exception:
      self.rm(dump_path, missing_ok=True)
      raise

    self.rm(cfg_path, missing_ok=True)
    return dump_path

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
  def system_details(self) -> JsonDict:
    system_details = super().system_details()
    system_details.update(
      {
        "Android": _AndroidDeviceConfigReader(self.adb).getprop(),
      }
    )
    return system_details

  @override
  def device_config(self) -> dict[str, DeviceConfigMap]:
    reader = _AndroidDeviceConfigReader(self.adb)
    return {
      "android": {
        **reader.shell_settings(),
        "device_config": reader.device_config(),
        "getprop": reader.getprop(),
        "settings": reader.settings(),
      },
    }

  @override
  def set_device_config_value(
    self, key_path: DeviceConfigKeyPath, value: str | None
  ) -> None:
    tool: tuple[str, ...] = ()
    namespace = key = ""
    match key_path:
      case ("settings", namespace, key) if namespace in _SETTINGS_NAMESPACES:
        tool = ("settings",)
      case ("device_config", flag):
        tool = ("cmd", "device_config")
        namespace, _, key = flag.partition("/")
      case _ if (
        (setting := _SHELL_SETTINGS.get(key_path))
        and value is not None
        and (args := value.split())
      ):
        # Capture stdout so setters that print status (e.g., 'cmd uimode
        # night') do not write directly to stdout.
        self.adb.shell(*setting.set_args, *args, capture_output=True)
        return
    if not (tool and namespace and key):
      raise ValueError(f"Cannot set device config {'.'.join(key_path)!r}.")
    if value is None:
      self.adb.shell(*tool, "delete", namespace, key)
    else:
      self.adb.shell(*tool, "put", namespace, key, value)

  @functools.lru_cache(maxsize=1)
  @override
  def python_details(self) -> PythonDetails:
    # TODO: Implement properly (i.e. remove all n/a values)
    return {
      "version": "n/a",
      "bits": "n/a",
    }

  @property
  @override
  def is_battery_powered(self) -> bool:
    battery_info_bytes = self.adb.dumpsys_bytes("battery", "--proto")
    battery_info = battery_pb2.BatteryServiceDumpProto()
    battery_info.ParseFromString(battery_info_bytes)
    return (
      battery_info.plugged
      == enums_pb2.BatteryPluggedStateEnum.BATTERY_PLUGGED_NONE
    )

  @override
  def screenshot(self, result_path: pth.AnyPath) -> None:
    self.sh("screencap", "-p", result_path)

  @override
  def screenshot_bytes(self) -> bytes:
    return self.sh_stdout_bytes("screencap", "-p")

  _DUMPSYS_WINDOW_DISPLAYS_RE: Final[re.Pattern] = re.compile(
    r" cur=(?P<x>\d+)x(?P<y>\d+) "
  )

  @functools.lru_cache(maxsize=1)
  def display_details(self) -> tuple[DisplayInfo, ...]:
    return ({"resolution": self.display_resolution(), "refresh_rate": -1},)

  @override
  def display_resolution(self) -> DisplayResolution:
    displays_bytes = self.adb.dumpsys_bytes("window", "displays", "--proto")

    displays = windowmanagerservice_pb2.WindowManagerServiceDumpProto()
    displays.ParseFromString(displays_bytes)

    width = displays.root_window_container.window_container.configuration_container.full_configuration.window_configuration.max_bounds.right
    height = displays.root_window_container.window_container.configuration_container.full_configuration.window_configuration.max_bounds.bottom

    return DisplayResolution(width, height)

  @override
  def landscape_device_config(self) -> RequiredDeviceConfig:
    if self._is_naturally_landscape_display():
      landscape_rotations: tuple[int | str, ...] = (
        _ROTATION_0,
        _ROTATION_180,
        _SETTING_UNSET,
      )
    else:
      landscape_rotations = (_ROTATION_90, _ROTATION_270)
    return RequiredDeviceConfig.parse(
      {
        "android": {
          "settings": {
            "system": {
              "accelerometer_rotation": (
                _ACCELEROMETER_ROTATION_LOCKED,
                _SETTING_UNSET,
              ),
              "user_rotation": landscape_rotations,
            },
          },
        },
      }
    )

  def _is_naturally_landscape_display(self) -> bool:
    displays_bytes: bytes = self.adb.dumpsys_bytes(
      "window", "displays", "--proto"
    )
    displays: windowmanagerservice_pb2.WindowManagerServiceDumpProto = (
      windowmanagerservice_pb2.WindowManagerServiceDumpProto()
    )
    displays.ParseFromString(displays_bytes)
    display: windowmanagerservice_pb2.DisplayContentProto | None = next(
      (
        c.display_content
        for c in displays.root_window_container.window_container.children
        if c.HasField("display_content") and c.display_content.id == 0
      ),
      None,
    )
    if display is None:
      raise ValueError("Default display (id=0) not found in window displays.")
    width: int = display.display_info.logical_width
    height: int = display.display_info.logical_height
    if width <= 0 or height <= 0:
      raise ValueError(f"Invalid logical display dimensions: {width}x{height}.")
    if display.display_rotation.rotation in (_ROTATION_90, _ROTATION_270):
      width, height = height, width
    return width > height

  @override
  def get_ui_element_rect(
    self,
    ui_selector: UiSelectorConfig,
    timeout: dt.timedelta = dt.timedelta(seconds=10),
  ) -> DisplayRectangle:
    with self.uiautomator_device(root_device=False) as ad:
      selector_dict = ui_selector.to_json()
      ui_object = ad.ui(**selector_dict)
      if not ui_object.wait.exists(timeout=timeout):
        raise ElementNotFoundError(str(selector_dict))
      bounds = ui_object.visible_bounds
      return DisplayRectangle(
        Point(bounds.left, bounds.top),
        bounds.right - bounds.left,
        bounds.bottom - bounds.top,
      )

  @override
  def dump_ui_tree(self, compressed: bool = False) -> str:
    with self.uiautomator_device(root_device=False) as ad:
      # snippet_uiautomator 1.1.2 (latest release; still unfixed on upstream
      # main) references xml.dom.minidom when pretty=True without importing it,
      # so always pass pretty=False.
      return ad.ui.dump(compressed=compressed, pretty=False)

  @override
  def set_display_refresh_rate(
    self, refresh_rate: int, retry: int = 3
  ) -> DisplayRefreshRateResult:
    rate_str = str(float(refresh_rate))
    for _ in range(retry):
      self.sh("settings", "put", "system", "min_refresh_rate", rate_str)
      self.sh("settings", "put", "system", "peak_refresh_rate", rate_str)
      self.sleep(1)
      output = self.adb.dumpsys("display")
      for line in output.splitlines():
        if "mActiveRenderFrameRate" in line and "=" in line:
          val_str = line.split("=", maxsplit=1)[1].strip()
          try:
            if round(float(val_str)) == refresh_rate:
              return DisplayRefreshRateResult(
                True, f"Refresh rate successfully set to {refresh_rate}Hz"
              )
          except ValueError:
            pass
    return DisplayRefreshRateResult(
      False, f"Failed to set display refresh rate to {refresh_rate}Hz"
    )

  @override
  def reset_display_refresh_rate(self) -> None:
    self.sh("settings", "delete", "system", "min_refresh_rate", check=False)
    self.sh("settings", "delete", "system", "peak_refresh_rate", check=False)

  def user_id(self) -> int:
    return NumberParser.any_int(self.sh_stdout("am", "get-current-user"))

  @override
  def setup(self) -> None:
    self._ensure_foreground_full_user()
    if self._bypass_oobe:
      self._dismiss_setup_wizard()

  @override
  def teardown(self) -> None:
    with contextlib.ExitStack() as stack:
      stack.callback(super().teardown)
      stack.callback(self._cleanup_uiautomator_device)
      stack.callback(self._restore_screen_rotation)
      if apk_source := self._provisioned_account_util_apk:
        self._provisioned_account_util_apk = None
        self.remove_google_accounts(apk_source)

  def _is_headless_system_user_mode(self) -> bool:
    if self.adb.sdk_version >= 34:
      out = self.adb.cmd(
        "user", "is-headless-system-user-mode", check=False
      ).strip()
      if out in ("true", "false"):
        return out == "true"
    prop = self.adb.getprop("ro.fw.mu.headless_system_user").lower()
    return prop == "true"

  def _find_full_user_id(self) -> str:
    users_out = self.adb.cmd("user", "list", "-v", check=False)
    for line in users_out.splitlines():
      if "type=full" not in line and "usertype.full" not in line:
        continue
      if match := _FULL_USER_ID_RE.search(line):
        return match.group(1)
    return _DEFAULT_FULL_USER_ID

  def _ensure_foreground_full_user(self) -> None:
    current_user = self.adb.current_user()
    if current_user != "0":
      return
    if not self._is_headless_system_user_mode():
      return
    target_user = self._find_full_user_id()
    logging.info(
      "Switching active HSUM user 0 -> %s on %s", target_user, self.adb
    )
    self.adb.shell("am", "switch-user", target_user, check=False)
    active: str | None = current_user
    try:
      for _ in WaitRange(timeout=10).wait_with_backoff():
        active = self.adb.current_user()
        if active == target_user:
          break
    except TimeoutError as e:
      raise TimeoutError(
        f"Timed out waiting for foreground user {target_user} on {self.adb} "
        f"(active={active!r})"
      ) from e
    self.sleep(2.0)

  def _is_device_provisioned(self) -> bool:
    return (
      self.adb.shell_stdout(
        "settings", "get", "global", "device_provisioned", check=False
      ).strip()
      == "1"
    )

  def _dismiss_setup_wizard(self) -> None:
    if self._is_device_provisioned():
      return
    cmd: tuple[str, ...] = ("am", "start", "-a", _FOUR_CORNER_EXIT_INTENT)
    if not self.adb.has_root():
      su_id = self.adb.shell_stdout("su", "0", "id", check=False)
      if not su_id.startswith("uid=0(root)"):
        logging.warning(
          "Cannot bypass Android SetupWizard OOBE on %s: "
          "root privileges ('su') are not available.",
          self.adb,
        )
        return
      cmd = ("su", "0", *cmd)
    logging.info(
      "Bypassing Android OOBE on %s via %s", self.adb, _FOUR_CORNER_EXIT_INTENT
    )
    self.adb.shell(*cmd, check=False)
    try:
      for _ in WaitRange(timeout=20).wait_with_backoff():
        if self._is_device_provisioned():
          break
    except TimeoutError as e:
      raise TimeoutError(
        f"Timed out waiting for SetupWizard OOBE dismissal on {self.adb}",
      ) from e
    self.sleep(2.0)

  def provision_google_account(
    self, secret: GoogleUsernamePassword, force: bool = False
  ) -> None:
    if not self._bypass_oobe:
      raise ValueError(
        "Android OS account provisioning requires bypass_oobe=True."
      )
    apk_source = secret.account_util_apk
    if not apk_source:
      raise ValueError("GoogleUsernamePassword is missing account_util_apk.")
    self.setup()
    user = str(self.user_id())
    self.adb.shell(
      "settings", "put", "--user", user, "secure", "user_setup_complete", "1"
    )
    self._provisioned_account_util_apk = apk_source
    existing = self.adb.google_accounts(user)
    if not force and [acct.lower() for acct in existing] == [
      secret.username.lower()
    ]:
      logging.info(
        "Google account %s already provisioned on %s", secret.username, self.adb
      )
      return
    with self._installed_account_util(apk_source):
      if existing:
        logging.info("Removing existing Google accounts on %s", self.adb)
        self._run_account_util_instrument(user, ".RemoveAccounts")
      logging.info(
        "Provisioning OS Google account %s on %s", secret.username, self.adb
      )
      output = self._run_account_util_instrument(
        user,
        ".AddAccount",
        ("-e", "account", secret.username),
        ("-e", "password", secret.password),
        ("-e", "sync", "false"),
        ("-e", "wait-for-checkin", "true"),
        quiet=True,
        check=False,
      )
      if "result=SUCCESS" not in output:
        raise RuntimeError(
          f"Failed to provision Google account {secret.username!r} "
          f"on {self.adb}: {output.strip()}"
        )

  def remove_google_accounts(self, apk_source: str | pth.LocalPath) -> None:
    user = str(self.user_id())
    if not self.adb.google_accounts(user):
      return
    logging.info("Removing OS Google accounts on %s", self.adb)
    with self._installed_account_util(apk_source):
      self._run_account_util_instrument(user, ".RemoveAccounts")

  @contextlib.contextmanager
  def _installed_account_util(
    self, apk_source: str | pth.LocalPath
  ) -> Iterator[None]:
    with self._account_util_apk(apk_source) as local_apk:
      self.adb.shell(
        "settings", "put", "global", "verifier_verify_adb_installs", "0"
      )
      self.adb.shell(
        "settings", "put", "global", "package_verifier_enable", "0"
      )
      self.adb.install_apk(
        local_apk, allow_downgrade=True, replace=True, grant_permissions=True
      )
    try:
      yield
    finally:
      self.adb.uninstall(_ACCOUNT_UTIL_PACKAGE, missing_ok=True)

  @contextlib.contextmanager
  def _account_util_apk(
    self, apk_source: str | pth.LocalPath
  ) -> Iterator[pth.LocalPath]:
    if isinstance(apk_source, pth.LocalPath):
      yield apk_source
      return
    with self.host_platform.NamedTemporaryFile(
      prefix="account_util_", suffix=".apk"
    ) as tmp_apk:
      local_apk = self.host_platform.local_path(tmp_apk)
      logging.info("Downloading AccountUtil APK from %s", apk_source)
      self.host_platform.download_gcs_file(apk_source, local_apk)
      yield local_apk

  def _run_account_util_instrument(
    self,
    user: str,
    runner_name: str,
    *extra_pairs: tuple[str, ...],
    quiet: bool = False,
    check: bool = True,
  ) -> str:
    cmd: list[str] = ["am", "instrument", "--user", user, "-w", "-r"]
    for pair in extra_pairs:
      cmd.extend(pair)
    cmd.append(f"{_ACCOUNT_UTIL_PACKAGE}/{runner_name}")
    return self.adb.shell_stdout(*cmd, quiet=quiet, check=check)

  def _is_stay_on_enabled(self) -> bool:
    stay_on = self.adb.shell_stdout(
      "settings", "get", "global", "stay_on_while_plugged_in", check=False
    ).strip()
    try:
      return int(stay_on) > 0
    except ValueError:
      return False

  @override
  @contextlib.contextmanager
  def wakelock(self) -> Iterator[None]:
    if self._is_stay_on_enabled():
      self.adb.shell("input", "keyevent", "KEYCODE_WAKEUP")
      yield
      return
    self.adb.shell("svc", "power", "stayon", "true")
    try:
      self.adb.shell("input", "keyevent", "KEYCODE_WAKEUP")
      yield
    finally:
      self.adb.shell("svc", "power", "stayon", "false")

  @override
  @contextlib.contextmanager
  def disable_secure_windows(self) -> Iterator[None]:
    self.adb.shell(
      "settings", "put", "--user", "0", "secure", "disable_secure_windows", "1"
    )
    try:
      yield
    finally:
      self.adb.shell(
        "settings", "delete", "--user", "0", "secure", "disable_secure_windows"
      )

  def _is_music_muted(self) -> bool | None:
    output = self.adb.shell_stdout(
      "cmd", "audio", "is-stream-mute", _AUDIO_STREAM_MUSIC, check=False
    ).strip()
    match output:
      case "true":
        return True
      case "false":
        return False
      case _:
        return None

  @override
  @contextlib.contextmanager
  def mute_audio(self) -> Iterator[None]:
    is_muted = self._is_music_muted()
    if is_muted is None:
      raise NotImplementedError(
        f"Could not determine current audio mute state on {self}"
      )
    if is_muted:
      yield
      return
    self.adb.shell("cmd", "audio", "adj-mute", _AUDIO_STREAM_MUSIC)
    try:
      yield
    finally:
      self.adb.shell("cmd", "audio", "adj-unmute", _AUDIO_STREAM_MUSIC)

  @contextlib.contextmanager
  def temporary_role_holder(
    self, role_name: str, package_name: str
  ) -> Iterator[None]:
    """Temporarily grant an exclusive role (e.g. ROLE_BROWSER) to a package.

    Restores the previous role holder on exit, or removes `package_name` if
    the role was previously unassigned.
    """
    holders = tuple(self.adb.get_role_holders(role_name))
    if package_name in holders:
      yield
      return
    previous_holder: str | None = holders[0] if holders else None
    self.adb.add_role_holder(role_name, package_name)
    try:
      yield
    finally:
      try:
        if previous_holder:
          self.adb.add_role_holder(role_name, previous_holder)
        else:
          self.adb.remove_role_holder(role_name, package_name)
      except SubprocessError as e:
        logging.warning(
          "Error restoring %s role (previous=%s): %s",
          role_name,
          previous_holder,
          e,
        )

  @override
  @contextlib.contextmanager
  def low_power_mode(self) -> Iterator[None]:
    try:
      self.lock_screen()
      self.doze()
      yield
    finally:
      self.exit_doze()
      self.unlock_screen()

  def doze(self) -> None:
    self.adb.dumpsys("deviceidle", "force-idle")

  def exit_doze(self) -> None:
    self.adb.dumpsys("deviceidle", "unforce")
    self.adb.dumpsys("battery", "reset")

  def lock_screen(self) -> None:
    self.adb.shell("input", "keyevent", "KEYCODE_POWER")

  def unlock_screen(self) -> None:
    # Wake up the device
    self.adb.shell("input", "keyevent", "KEYCODE_WAKEUP")
    # Unlock the device
    self.adb.shell("input", "keyevent", "KEYCODE_MENU")

  _ACTIVITY_TYPE_STANDARD: Final[int] = 1

  def _iter_tasks(
    self,
    wc: windowmanagerservice_pb2.WindowContainerProto,
  ) -> Iterator[windowmanagerservice_pb2.TaskProto]:
    for child in wc.children:
      if child.HasField("display_content"):
        yield from self._iter_tasks(
          child.display_content.root_display_area.window_container
        )
        yield from self._iter_tasks(child.display_content.window_container)
      elif child.HasField("display_area"):
        yield from self._iter_tasks(child.display_area.window_container)
      elif child.HasField("task"):
        yield child.task
        yield from self._iter_tasks(child.task.task_fragment.window_container)
        yield from self._iter_tasks(child.task.window_container)
      elif child.HasField("task_fragment"):
        yield from self._iter_tasks(child.task_fragment.window_container)
      elif child.HasField("window_container"):
        yield from self._iter_tasks(child.window_container)

  def _list_standard_tasks(self) -> list[tuple[str, str]]:
    """Lists (task_id, package) for all running standard app tasks."""
    raw = self.adb.dumpsys_bytes("activity", "--proto", "activities")
    dump = (
      activitymanagerservice_pb2.ActivityManagerServiceDumpActivitiesProto()
    )
    dump.ParseFromString(raw)
    tasks: list[tuple[str, str]] = []
    for task in self._iter_tasks(dump.root_window_container.window_container):
      activity_type = task.activity_type or task.task_fragment.activity_type
      if activity_type != self._ACTIVITY_TYPE_STANDARD:
        continue
      if not task.real_activity:
        continue
      package, _, _ = task.real_activity.partition("/")
      if task.id and package:
        tasks.append((str(task.id), package))
    return tasks

  @override
  def launch_app(
    self,
    component: str,
    *,
    url: str | None = None,
  ) -> None:
    # -W: wait for the activity launch to complete before returning.
    # -n: specify the explicit component name (e.g. "<package>/<activity>").
    cmd: list[str] = ["am", "start", "-W", "-n", component]
    if url:
      cmd.extend(("-a", "android.intent.action.VIEW", "-d", url))
    self.sh(*cmd)

  @override
  def close_app(self, package: str) -> None:
    # 'am stack remove <task_id>' invokes ActivityTaskManager.removeTask(),
    # which finishes the task's activities and removes its window/recents entry
    # just like swiping an app away in Recents or closing its desktop window.
    for task_id, task_package in self._list_standard_tasks():
      if task_package == package:
        self.sh("am", "stack", "remove", task_id, check=False)

  @override
  def close_all_apps(self) -> None:
    if not self._bypass_oobe and not self._is_device_provisioned():
      return
    for task_id, package in self._list_standard_tasks():
      if package in _SETUP_WIZARD_PACKAGES:
        continue
      self.sh("am", "stack", "remove", task_id, check=False)

  def _capture_initial_screen_rotation(self) -> None:
    self._initial_user_rotation_captured = True
    try:
      output = self.sh_stdout("wm", "user-rotation").strip()
    except SubprocessError as e:
      logging.warning("Failed to query initial user-rotation: %s", e)
      return
    match output.split():
      case ["free"]:
        self._saved_user_rotation = ("free",)
      case ["lock", rotation] if rotation in _VALID_SURFACE_ROTATIONS:
        self._saved_user_rotation = ("lock", rotation)
      case _:
        logging.warning("Unexpected 'wm user-rotation' output: %r", output)

  def _restore_screen_rotation(self) -> None:
    saved = self._saved_user_rotation
    self._saved_user_rotation = None
    self._initial_user_rotation_captured = False
    if saved is None:
      return
    self.sh("wm", "user-rotation", *saved, check=False)

  @override
  def set_screen_rotation(self, rotation: int) -> None:
    surface_rotation = _DEGREES_TO_SURFACE_ROTATION.get(rotation)
    if surface_rotation is None:
      raise ValueError(
        f"Unsupported screen rotation {rotation}; "
        f"expected one of {tuple(_DEGREES_TO_SURFACE_ROTATION)}."
      )
    if not self._initial_user_rotation_captured:
      self._capture_initial_screen_rotation()
    # Lock display 0 directly via WindowManager so HSUM secondary users and
    # desktop-mode displays rotate reliably without accelerometer drift.
    self.sh("wm", "user-rotation", "lock", str(surface_rotation))

  @override
  def get_active_tasks(self) -> list[str]:
    return [package for _, package in self._list_standard_tasks()]

  @override
  def gpu_vram_used(self) -> dict[str, float]:
    """Queries graphics / unified memory allocation on Android."""
    # Try Qualcomm Adreno sysfs if available
    try:
      page_alloc = self.path("/sys/class/kgsl/kgsl-3d0/page_alloc")
      if self.exists(page_alloc):
        val = int(self.cat(page_alloc).strip())
        if val > 0:
          return {"adreno_gpu": val / Size.MiB}
    except Exception as e:  # noqa: BLE001
      logging.debug("Failed to read kgsl page_alloc: %s", e)

    return super().gpu_vram_used()

  def _parse_thermal_status(self, stdout: str) -> ThermalStatus:
    if match := _THERMAL_STATUS_RE.search(stdout):
      return ThermalStatus(int(match["status"]))
    return ThermalStatus.UNAVAILABLE

  def _parse_hal_temperature(
    self,
    stdout: str,
    sensor_pattern: ThermalSensorPattern | None = None,
  ) -> float | None:
    _, sep, hal_section = stdout.partition(_HAL_TEMPERATURES_HEADER)
    if not sep:
      return None
    for end_header in _HAL_SECTION_END_HEADERS:
      hal_section, _, _ = hal_section.partition(end_header)
    active_pattern = sensor_pattern or DEFAULT_HAL_SENSOR_RE
    max_temp_c: float | None = None
    for temp_match in _HAL_TEMPERATURE_RE.finditer(hal_section):
      sensor_name = temp_match["name"].strip()
      if not active_pattern.fullmatch(sensor_name):
        continue
      try:
        value = float(temp_match["value"])
      except ValueError:
        continue
      if not math.isfinite(value) or value <= 0:
        continue
      if max_temp_c is None or value > max_temp_c:
        max_temp_c = value
    return max_temp_c

  @override
  def thermal_status(self) -> ThermalStatus:
    stdout = self.sh_stdout("dumpsys", "thermalservice")
    return self._parse_thermal_status(stdout)

  @override
  def hal_temperature(
    self,
    sensor_pattern: ThermalSensorPattern | None = None,
  ) -> float | None:
    stdout = self.sh_stdout("dumpsys", "thermalservice")
    return self._parse_hal_temperature(stdout, sensor_pattern)

  @override
  def get_thermal_state(
    self,
    sensor_pattern: ThermalSensorPattern | None = None,
  ) -> tuple[ThermalStatus, float | None]:
    stdout = self.sh_stdout("dumpsys", "thermalservice")
    return (
      self._parse_thermal_status(stdout),
      self._parse_hal_temperature(stdout, sensor_pattern),
    )
