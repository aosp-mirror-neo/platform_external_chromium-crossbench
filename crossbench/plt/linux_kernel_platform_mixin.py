# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import functools
import logging
import re
from typing import Final, override

from crossbench import path as pth
from crossbench.plt.base import Platform, SubprocessError

# Linux/Android thermal sysfs layout:
#   /sys/class/thermal/
#     thermal_zone0/
#       mode  -> "enabled" or "disabled" (optional file)
#       type  -> sensor identifier, e.g. "x86_pkg_temp", "soc-thermal", "TCPU"
#       temp  -> integer temperature in millidegrees Celsius, e.g. "39000" (39C)
#     thermal_zone1/
#       ...
_THERMAL_BASE_DIR: Final = pth.AnyPosixPath("/sys/class/thermal")
_THERMAL_ZONE_NAME_RE: Final[re.Pattern[str]] = re.compile(
  r"^thermal_zone(?P<idx>\d+)$"
)
_CPU_THERMAL_TYPE_RE: Final[re.Pattern[str]] = re.compile(
  r"^(?:x86_pkg_temp|soc-thermal|cpu_thermal|cpu0-thermal|soc_max|CPU|"
  r"acpitz\d*|TCPU|sys-therm-6)$"
)


class LinuxKernelPlatformMixin(Platform, metaclass=abc.ABCMeta):
  """Mixin for Linux-kernel platforms exposing /sys and /proc interfaces.

  Shared by LinuxPlatform (including ChromeOS) and AndroidAdbPlatform, while
  non-Linux POSIX platforms such as macOS continue to inherit Platform's
  NotImplementedError defaults.
  """

  def _list_thermal_zones(self) -> list[pth.AnyPath]:
    """Lists entries under /sys/class/thermal, using root prefix if needed."""
    try:
      if prefix := self._root_cmd_prefix:
        names = (
          self.sh_stdout(*prefix, "ls", "-1", _THERMAL_BASE_DIR)
          .rstrip("\n")
          .splitlines()
        )
        return [_THERMAL_BASE_DIR / name for name in names if name]
      if not self.is_dir(_THERMAL_BASE_DIR):
        return []
      return list(self.iterdir(_THERMAL_BASE_DIR))
    except (OSError, SubprocessError) as e:
      logging.debug(
        "Skipping unreadable thermal dir %s: %s", _THERMAL_BASE_DIR, e
      )
      return []

  def _read_thermal_file(self, path: pth.AnyPath) -> str | None:
    """Reads and strips a thermal sysfs file, or returns None if unreadable."""
    try:
      if prefix := self._root_cmd_prefix:
        return self.sh_stdout(*prefix, "cat", path).strip()
      if not self.is_file(path):
        return None
      return self.cat(path).strip()
    except (OSError, SubprocessError) as e:
      logging.debug("Skipping unreadable thermal file %s: %s", path, e)
      return None

  @functools.cached_property
  def _cpu_thermal_zone(self) -> pth.AnyPath | None:
    """Finds and caches the primary CPU thermal zone's `temp` sysfs path.

    Scans /sys/class/thermal/thermal_zone<N> in ascending numeric order of <N>
    (so thermal_zone2 is checked before thermal_zone10) and returns the first
    enabled zone whose `type` matches a known CPU sensor name and whose `temp`
    file is readable. Cached so repeated cooldown polls only read `temp`.
    """
    indexed_zones: list[tuple[int, pth.AnyPath]] = []
    for entry in self._list_thermal_zones():
      if match := _THERMAL_ZONE_NAME_RE.match(entry.name):
        indexed_zones.append((int(match["idx"]), entry))
    indexed_zones.sort(key=lambda item: item[0])

    for _, zone_dir in indexed_zones:
      if temp_path := self._probe_cpu_thermal_zone(zone_dir):
        return temp_path
    return None

  def _probe_cpu_thermal_zone(
    self, zone_dir: pth.AnyPath
  ) -> pth.AnyPath | None:
    """Returns `zone_dir / "temp"` if `zone_dir` is an enabled CPU sensor."""
    # Some thermal zones (e.g. INT3400) report a dummy temperature while
    # disabled; skip them when a `mode` file explicitly marks them disabled.
    if self._read_thermal_file(zone_dir / "mode") == "disabled":
      return None
    zone_type = self._read_thermal_file(zone_dir / "type")
    if not zone_type or not _CPU_THERMAL_TYPE_RE.match(zone_type):
      return None
    temp_path = zone_dir / "temp"
    if self._read_thermal_file(temp_path) is None:
      return None
    return temp_path

  @override
  def cpu_temperature(self) -> float | None:
    """Returns primary CPU temperature in Celsius from /sys/class/thermal.

    Sysfs reports temperatures as integer millidegrees Celsius (e.g. "39500"
    -> 39.5 C). Returns None if no matching readable CPU thermal zone exists
    (for example when SELinux denies access on an unrooted user build).
    """
    zone_temp_path = self._cpu_thermal_zone
    if zone_temp_path is None:
      return None
    raw = self._read_thermal_file(zone_temp_path)
    if raw is None:
      return None
    try:
      return int(raw) / 1000.0
    except ValueError as e:
      raise ValueError(
        f"Could not parse CPU temperature from {zone_temp_path}: {raw!r}"
      ) from e
