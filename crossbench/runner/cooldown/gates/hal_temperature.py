# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import logging
from typing import TYPE_CHECKING, ClassVar, Final, Self, override

from crossbench.cli.config.thermal_sensor_lookup import ThermalSensorResolver
from crossbench.parse import NumberParser
from crossbench.runner.cooldown.gates.base import CooldownCheck, CooldownGate
from crossbench.runner.cooldown.gates.gate_type import CooldownGateType

if TYPE_CHECKING:
  import datetime as dt

  from crossbench.config import ConfigParser
  from crossbench.plt.base import Platform


_MAX_CONSECUTIVE_UNAVAILABLE_READS: Final[int] = 3


class HalTemperatureCheck(CooldownCheck):
  """Waits until mapped Android HAL sensor drops to or below max_temp_c."""

  def __init__(
    self,
    max_temp_c: float,
    sensor_resolver: ThermalSensorResolver | None = None,
  ) -> None:
    super().__init__()
    self._max_temp_c: Final[float] = max_temp_c
    self._consecutive_unavailable_reads: int = 0
    self._sensor_resolver: Final[ThermalSensorResolver] = (
      sensor_resolver or ThermalSensorResolver()
    )

  @override
  def evaluate(self, elapsed: dt.timedelta, platform: Platform) -> None:
    del elapsed
    sensor_pattern = self._sensor_resolver.resolve(platform)
    if (temp_c := platform.hal_temperature(sensor_pattern)) is None:
      self._consecutive_unavailable_reads += 1
      if (
        self._consecutive_unavailable_reads < _MAX_CONSECUTIVE_UNAVAILABLE_READS
      ):
        logging.debug(
          "HAL thermal sensor %s unavailable (%d/%d); retrying",
          sensor_pattern.pattern,
          self._consecutive_unavailable_reads,
          _MAX_CONSECUTIVE_UNAVAILABLE_READS,
        )
        return
      logging.warning(
        "COOLDOWN: HAL thermal sensor %s unavailable after %d consecutive "
        "reads; skipping hal_temperature gate",
        sensor_pattern.pattern,
        self._consecutive_unavailable_reads,
      )
      self.mark_done()
      return
    self._consecutive_unavailable_reads = 0
    logging.debug(
      "HAL %s temperature: %.2f C (target <= %.1f C)",
      sensor_pattern.pattern,
      temp_c,
      self._max_temp_c,
    )
    if temp_c <= self._max_temp_c:
      self.mark_done()


@dataclasses.dataclass(frozen=True)
class HalTemperatureGate(CooldownGate):
  """Android gate waiting for HAL SoC temperature to drop to or below max_temp_c.

  Supported config inputs (see `config/doc/cooldown.config.hjson`):
  - HJSON / dict: `{type: "hal_temperature", max_temp_c: 34.0}`
  - Shorthand string (via `HalTemperatureGate.parse`): `"34.0"`
  """

  TYPE: ClassVar[CooldownGateType] = CooldownGateType.HAL_TEMPERATURE

  max_temp_c: float
  _sensor_resolver: ThermalSensorResolver = dataclasses.field(
    default_factory=ThermalSensorResolver, init=False, repr=False, compare=False
  )

  @classmethod
  def _parse_temperature_c(cls, value: object) -> float:
    if isinstance(value, bool):
      raise ValueError(f"Invalid temperature in C: {value!r}")
    return NumberParser.positive_float(value, name="temperature_c")

  @override
  def validate(self) -> None:
    super().validate()
    self._parse_temperature_c(self.max_temp_c)

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    # Override CooldownGate.parse_str(), which rejects concrete subclasses.
    return cls.config_parser().parse_str(value)

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    parser = super().config_parser()
    parser.add_default_argument(
      "max_temp_c",
      type=cls._parse_temperature_c,
      required=True,
      help="Maximum allowed Android HAL temperature in Celsius.",
    )
    return parser

  @override
  def validate_platform(self, platform: Platform) -> None:
    if not platform.is_android:
      raise ValueError(
        f"HAL temperature gate is only supported on Android, got {platform.name}"
      )
    self._sensor_resolver.resolve(platform)

  @override
  def create_check(self) -> CooldownCheck:
    return HalTemperatureCheck(
      self.max_temp_c, sensor_resolver=self._sensor_resolver
    )
