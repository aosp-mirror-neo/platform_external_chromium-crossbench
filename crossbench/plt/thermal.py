# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import re
from enum import IntEnum
from typing import Final

from crossbench.parse import ObjectParser

type ThermalSensorPattern = re.Pattern[str]
DEFAULT_HAL_SENSOR_RE: Final[ThermalSensorPattern] = re.compile(r"soc_therm")


class ThermalStatus(IntEnum):
  UNAVAILABLE = -1
  NONE = 0
  LIGHT = 1
  MODERATE = 2
  SEVERE = 3
  CRITICAL = 4
  EMERGENCY = 5
  SHUTDOWN = 6

  @classmethod
  def _missing_(cls, value: object) -> ThermalStatus | None:
    if not isinstance(value, str):
      return None
    value_upper = value.upper()
    for member in cls:
      if value_upper in (member.name, f"THERMAL_STATUS_{member.name}"):
        return member
    return None

  @classmethod
  def parse(cls, value: object) -> ThermalStatus:
    return ObjectParser.enum("ThermalStatus", cls, value, cls)

  @classmethod
  def parse_positive(cls, value: object) -> ThermalStatus:
    status = cls.parse(value)
    if status <= 0:
      raise argparse.ArgumentTypeError(
        f"ThermalStatus threshold must be > NONE, got {status.name}"
      )
    return status

  @classmethod
  def maybe_parse_str(cls, value: str) -> ThermalStatus | None:
    return cls._missing_(value)
