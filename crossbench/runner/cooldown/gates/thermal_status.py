# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import logging
from typing import TYPE_CHECKING, ClassVar, Final, Self, override

from crossbench.plt.thermal import ThermalStatus
from crossbench.runner.cooldown.gates.base import CooldownCheck, CooldownGate
from crossbench.runner.cooldown.gates.gate_type import CooldownGateType

if TYPE_CHECKING:
  import datetime as dt

  from crossbench.config import ConfigParser
  from crossbench.plt.base import Platform


class ThermalStatusCheck(CooldownCheck):
  """Waits until Android thermalservice status drops below threshold."""

  def __init__(self, threshold: ThermalStatus) -> None:
    super().__init__()
    self._threshold: Final[ThermalStatus] = threshold

  @override
  def evaluate(self, elapsed: dt.timedelta, platform: Platform) -> None:
    del elapsed
    status = platform.thermal_status()
    logging.debug("Thermal status: %s", status.name)
    if status == ThermalStatus.UNAVAILABLE:
      logging.warning(
        "COOLDOWN: thermal status unavailable; skipping thermal_status gate"
      )
      self.mark_done()
      return
    if status < self._threshold:
      self.mark_done()


@dataclasses.dataclass(frozen=True)
class ThermalStatusGate(CooldownGate):
  """Android gate waiting for thermalservice status to drop below threshold."""

  TYPE: ClassVar[CooldownGateType] = CooldownGateType.THERMAL_STATUS

  threshold: ThermalStatus

  @override
  def validate(self) -> None:
    super().validate()
    ThermalStatus.parse_positive(self.threshold)

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    return cls.config_parser().parse_str(value)

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    parser = super().config_parser()
    parser.add_default_argument(
      "threshold",
      type=ThermalStatus.parse_positive,
      required=True,
      help="Android thermalservice status threshold to drop below.",
    )
    return parser

  @override
  def validate_platform(self, platform: Platform) -> None:
    if not platform.is_android:
      raise ValueError(
        "Thermal status threshold is only supported on Android, "
        f"got {platform.name}"
      )

  @override
  def create_check(self) -> CooldownCheck:
    return ThermalStatusCheck(self.threshold)
