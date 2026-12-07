# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import functools
import logging
import re
from typing import Final, override

from crossbench import path as pth
from crossbench.plt.base import CpuTicks, Platform, SubprocessError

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
_PROC_STAT_PATH: Final = pth.AnyPosixPath("/proc/stat")
_PROC_DISKSTATS_PATH: Final = pth.AnyPosixPath("/proc/diskstats")
# Match whole physical block devices only (sdX, vdX, hdX, nvmeXnY, mmcblkN,
# ufsX) so partitions (e.g. sda1, nvme0n1p1) are not double-counted and
# virtual devices (loop*, ram*, zram*, dm-*) are ignored.
_WHOLE_DISK_DEV_RE: Final[re.Pattern[str]] = re.compile(
  r"^(?:[svh]d[a-z]+|nvme\d+n\d+|mmcblk\d+|ufs[a-z]*)$"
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

  def _read_proc_file(self, path: pth.AnyPath) -> str | None:
    """Reads a /proc file (using root prefix if needed), or None on error."""
    try:
      if prefix := self._root_cmd_prefix:
        return self.sh_stdout(*prefix, "cat", path)
      return self.cat(path)
    except (OSError, SubprocessError) as e:
      logging.debug("Skipping unreadable proc file %s: %s", path, e)
      return None

  @override
  def cpu_ticks(self) -> CpuTicks | None:
    """Returns aggregate CPU busy and total jiffies parsed from /proc/stat.

    Example /proc/stat contents (Linux kernel >= 2.6.33):
      #     user nice system idle iowait irq softirq steal guest guest_nice
      cpu   100  20   30     800  50     5   10      15    7     3
      cpu0   50  10   15     400  25     2    5       7    3     1

    Per proc(5), fields 8-9 (`guest`, `guest_nice`) are already accounted for
    in `user` and `nice`, so we sum only `fields[:8]` for `total` and count
    `idle` (field 3) plus optional `iowait` (field 4) as idle time. Returns
    None if /proc/stat is unreadable (e.g. SELinux-restricted Android).
    """
    content = self._read_proc_file(_PROC_STAT_PATH)
    if content is None:
      return None
    for line in content.splitlines():
      if not (parts := line.split()) or parts[0] != "cpu":
        continue
      if len(parts) < 5:
        raise ValueError(f"Unexpected /proc/stat cpu line: {line!r}")
      fields = [int(value) for value in parts[1:]]
      non_guest_fields = fields[:8]
      total = sum(non_guest_fields)
      idle = non_guest_fields[3]
      if len(non_guest_fields) > 4:
        idle += non_guest_fields[4]
      return CpuTicks(busy=total - idle, total=total)
    raise ValueError("Could not find aggregate cpu line in /proc/stat")

  @override
  def disk_io_operations(self) -> int | None:
    """Returns cumulative whole-disk read + write ops from /proc/diskstats.

    Example /proc/diskstats rows (space-separated; see kernel iostats.rst):
      # idx: 0    1  2         3(reads) 4  5    6   7(writes) ...
           259    0  nvme0n1   100      0  800  10  200       0 1600 20 ...
           259    1  nvme0n1p1  90      0  700   9  190       0 1500 19 ...
             7    0  loop0      50      0  100   0   50       0  100  0 ...

    We sum field 3 (reads completed) and field 7 (writes completed) only for
    whole physical disks matching `_WHOLE_DISK_DEV_RE`. Returns None if
    /proc/diskstats is unreadable (e.g. SELinux-restricted Android).
    """
    content = self._read_proc_file(_PROC_DISKSTATS_PATH)
    if content is None:
      return None
    total_ops = 0
    for line in content.splitlines():
      parts = line.split()
      if len(parts) < 8:
        continue
      if not _WHOLE_DISK_DEV_RE.match(parts[2]):
        continue
      total_ops += int(parts[3]) + int(parts[7])
    return total_ops
