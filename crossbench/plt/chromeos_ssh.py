# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import contextlib
import functools
import json
import logging
import subprocess
from typing import TYPE_CHECKING, ClassVar, Final, Iterator, override

from crossbench import path as pth
from crossbench import plt
from crossbench.parse import NumberParser, ObjectParser
from crossbench.plt.display_info import DisplayResolution
from crossbench.plt.ec_platform_mixin import EcPlatformMixin
from crossbench.plt.linux_ssh import LinuxSshPlatform

if TYPE_CHECKING:
  from crossbench.plt.display_info import DisplayInfo
  from crossbench.plt.types import ListCmdArgs
  from crossbench.types import JsonDict


class ChromeOsSshPlatform(EcPlatformMixin, LinuxSshPlatform):
  AUTOLOGIN_PATH: Final = pth.AnyPosixPath(
    "/usr/local/autotest/bin/autologin.py"
  )
  DEVTOOLS_PORT_PATH: Final = pth.AnyPosixPath(
    "/home/chronos/DevToolsActivePort"
  )

  # ChromeOS does not support comments in EVEMU scripts and defaults
  # to a new enough evemu version where this is not needed.
  _EVEMU_VERSION_HEADER: ClassVar[bytes] = b""

  def __init__(self, *args, enable_arc: bool = False, **kwargs) -> None:
    self._enable_arc: Final[bool] = enable_arc
    self._username: str | None = None
    self._has_wakelock: bool = False
    super().__init__(*args, **kwargs)

  @override
  def _create_default_tmp_dir(self) -> pth.AnyPath:
    # `/tmp` on ChromeOS is mounted with `noexec` flag.
    # Instead, we use `/usr/local/tmp`, which allows executions of binaries.
    return self.path("/usr/local/tmp")

  @property
  @override
  def os_name(self) -> str:
    return "chromeos"

  @property
  def username(self) -> str | None:
    return self._username

  @property
  def enable_arc(self) -> bool:
    return self._enable_arc

  @property
  @override
  def is_chromeos(self) -> bool:
    return True

  @property
  @override
  def has_display(self) -> bool:
    return True

  @contextlib.contextmanager
  @override
  def wakelock(self) -> Iterator[None]:
    assert not self._has_wakelock, "Wakelock is already active"
    self._has_wakelock = True
    self._apply_wakelock()
    try:
      yield
    finally:
      self._has_wakelock = False
      self._clear_wakelock()

  def _apply_wakelock(self) -> None:
    self.sh(
      "set_power_policy",
      "--ac_screen_dim_delay=0",
      "--ac_screen_off_delay=0",
      "--ac_idle_action=do_nothing",
      "--battery_screen_dim_delay=0",
      "--battery_screen_off_delay=0",
      "--battery_idle_action=do_nothing",
      "--dim_wake_lock=1",
      "--screen_wake_lock=1",
      "--system_wake_lock=1",
    )

  def _clear_wakelock(self) -> None:
    self.sh("set_power_policy")

  def create_debugging_session(
    self,
    browser_flags: tuple[str, ...] | None = None,
    username: str | None = None,
    password: str | None = None,
  ) -> int:
    disable_extensions_flag: str = "--disable-extensions"

    flags_for_session: list[str] = []

    if browser_flags:
      flags_for_session = list(browser_flags)

    try:
      args: ListCmdArgs = [self.AUTOLOGIN_PATH]
      if self.enable_arc:
        if disable_extensions_flag in flags_for_session:
          logging.warning(
            "'%s' is not compatible with ARC. Proceeding without this flag.",
            disable_extensions_flag,
          )
          flags_for_session.remove(disable_extensions_flag)
        args.append("--arc")
      if username and password:
        self._username = username
        args.extend(("-u", username, "-p", password))
      if flags_for_session:
        args.append("--")
        args.extend(flags_for_session)
      autologin_output = self.sh(
        *args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
      ).stdout.decode("utf-8")
      logging.debug("Autologin Output:")
      logging.debug(autologin_output)
    except plt.SubprocessError as e:
      raise RuntimeError("Autologin failed.") from e
    if self._has_wakelock:
      # autologin.py restarts Chrome, which resets powerd's external policy.
      self._apply_wakelock()
    try:
      dbg_port = self.cat(self.DEVTOOLS_PORT_PATH).splitlines()[0].strip()
    except plt.SubprocessError as e:
      raise RuntimeError("Could not read remote debugging port.") from e
    return int(dbg_port)

  @override
  def screenshot(self, result_path: pth.AnyPath) -> None:
    self.sh("screenshot", result_path)

  @functools.lru_cache(maxsize=1)
  @override
  def system_details(self) -> JsonDict:
    details = super().system_details()

    details.update(
      {
        "ChromeOS": self._parse_lsb_release(),
      }
    )

    return details

  @functools.lru_cache(maxsize=1)
  def display_details(self) -> tuple[DisplayInfo, ...]:
    # TODO(405995421): add refresh rate and potentially support multiple
    # displays.
    return ({"resolution": self.display_resolution(), "refresh_rate": -1},)

  @functools.lru_cache(maxsize=1)
  @override
  def display_resolution(self) -> DisplayResolution:
    display_info_json = self.sh_stdout(
      "cros-health-tool", "telem", "--category=display"
    )
    display_info = json.loads(display_info_json)
    display_info = ObjectParser.dict(display_info, "display info")
    embedded_display = ObjectParser.dict(display_info.get("embedded_display"))
    resolution_horizontal = NumberParser.positive_int(
      embedded_display.get("resolution_horizontal"), "resolution_horizontal"
    )
    resolution_vertical = NumberParser.positive_int(
      embedded_display.get("resolution_vertical"), "resolution_vertical"
    )
    return DisplayResolution(resolution_horizontal, resolution_vertical)

  def _parse_lsb_release(self) -> dict[str, str]:
    # lsb-release has the format:
    # KEY=VALUE
    result = {}
    for line in self.cat("/etc/lsb-release").splitlines():
      if "=" not in line:
        continue
      key, value = line.split("=", 1)
      result[key.strip()] = value.strip()

    return result
