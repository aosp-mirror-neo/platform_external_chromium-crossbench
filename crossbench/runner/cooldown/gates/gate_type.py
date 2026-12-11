# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import enum

from crossbench.config import ConfigEnum


@enum.unique
class CooldownGateType(ConfigEnum):
  OS_THROTTLED = (
    "os_throttled",
    "Wait while platform.is_thermal_throttled() reports throttling.",
  )
  THERMAL_STATUS = (
    "thermal_status",
    "Wait until Android thermalservice status drops below threshold.",
  )
  THERMAL_STEADY = (
    "thermal_steady",
    "Wait for sysfs CPU temperature sliding-window stddev <= threshold.",
  )
  CPU_IDLE = (
    "cpu_idle",
    "Wait for aggregate /proc/stat CPU utilization to settle.",
  )
  IO_IDLE = (
    "io_idle",
    "Wait for /proc/diskstats block I/O transfers to settle.",
  )
  HAL_TEMPERATURE = (
    "hal_temperature",
    "Wait until Android HAL thermal sensor drops to or below max_temp_c.",
  )
