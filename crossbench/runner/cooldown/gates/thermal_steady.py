# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import collections
import dataclasses
import logging
import statistics
from typing import TYPE_CHECKING, ClassVar, Final, Self, override

from crossbench.parse import NumberParser
from crossbench.runner.cooldown.gates.base import CooldownCheck
from crossbench.runner.cooldown.gates.gate_type import CooldownGateType
from crossbench.runner.cooldown.gates.posix import PosixCooldownGate

if TYPE_CHECKING:
  import datetime as dt

  from crossbench.config import ConfigParser
  from crossbench.plt.base import Platform
  from crossbench.runner.cooldown.config import CooldownConfig

DEFAULT_MAX_TEMP_STDDEV_C: Final[float] = 3.0
DEFAULT_MAX_TIMEOUT_TEMP_C: Final[float] = 37.5
DEFAULT_THERMAL_STEADY_WINDOW_SIZE: Final[int] = 60


class ThermalSteadyCheck(CooldownCheck):
  """Waits for sysfs CPU temperature sliding-window stddev <= threshold."""

  def __init__(
    self,
    max_stddev_c: float,
    max_timeout_temp_c: float,
    window_size: int,
  ) -> None:
    super().__init__()
    self._max_stddev_c: Final[float] = max_stddev_c
    self._max_timeout_temp_c: Final[float] = max_timeout_temp_c
    self._window_size: Final[int] = window_size
    self._samples: Final[collections.deque[float]] = collections.deque(
      maxlen=window_size
    )
    self._last_mean_c: float | None = None

  @override
  def evaluate(self, elapsed: dt.timedelta, platform: Platform) -> None:
    temp_c = platform.cpu_temperature()
    if temp_c is None:
      logging.warning(
        "COOLDOWN: no CPU thermal zone found; skipping thermal steady check"
      )
      self.mark_done()
      return
    self._samples.append(temp_c)
    if len(self._samples) < self._window_size:
      return

    mean_c = statistics.fmean(self._samples)
    stddev_c = 0.0
    if len(self._samples) > 1:
      stddev_c = statistics.stdev(self._samples, xbar=mean_c)
    self._last_mean_c = mean_c
    logging.debug(
      "Thermal window (%d samples): mean=%.2f C, stddev=%.2f C",
      self._window_size,
      mean_c,
      stddev_c,
    )
    if stddev_c <= self._max_stddev_c:
      logging.info(
        "COOLDOWN: thermal steady state reached "
        "(mean=%.2f C, stddev=%.2f C <= %.2f C) after %s",
        mean_c,
        stddev_c,
        self._max_stddev_c,
        elapsed,
      )
      self.mark_done()

  @override
  def on_timeout(self) -> bool:
    if self._is_done:
      return True
    if (
      self._last_mean_c is not None
      and self._last_mean_c <= self._max_timeout_temp_c
    ):
      logging.info(
        "COOLDOWN: thermal timeout accepted (mean=%.2f C <= %.2f C)",
        self._last_mean_c,
        self._max_timeout_temp_c,
      )
      return True
    return False


@dataclasses.dataclass(frozen=True)
class ThermalSteadyGate(PosixCooldownGate):
  """Gate waiting for CPU temperature stddev over a sliding window to settle.

  Samples `platform.cpu_temperature()` over a sliding window of `window_size`
  readings and latches once the sample standard deviation is at or below
  `max_stddev_c`. If cooldown times out before latching, the timeout is still
  accepted when the latest window mean is at or below `max_timeout_temp_c`.

  Supported config inputs:
  - Gate name string: `"thermal_steady"` (uses default thresholds).
  - Short-form string: e.g. `"2.5"` (sets `max_stddev_c`).
  - Dictionary or inline HJSON with optional `max_stddev_c`,
    `max_timeout_temp_c`, and `window_size` fields (see
    `config/doc/cooldown_steady_state.config.hjson`).
  """

  TYPE: ClassVar[CooldownGateType] = CooldownGateType.THERMAL_STEADY

  max_stddev_c: float = DEFAULT_MAX_TEMP_STDDEV_C
  max_timeout_temp_c: float = DEFAULT_MAX_TIMEOUT_TEMP_C
  window_size: int = DEFAULT_THERMAL_STEADY_WINDOW_SIZE

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    return cls.config_parser().parse_str(value)

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    parser = super().config_parser()
    parser.add_default_argument(
      "max_stddev_c",
      type=NumberParser.positive_float,
      default=DEFAULT_MAX_TEMP_STDDEV_C,
      help="Max sysfs CPU temperature stddev (C) over window_size samples.",
    )
    parser.add_argument(
      "max_timeout_temp_c",
      type=NumberParser.positive_float,
      default=DEFAULT_MAX_TIMEOUT_TEMP_C,
      help="Fallback max mean temperature (C) accepted if timeout is reached.",
    )
    parser.add_argument(
      "window_size",
      type=NumberParser.positive_int,
      default=DEFAULT_THERMAL_STEADY_WINDOW_SIZE,
      help="Sliding window size (in samples) for CPU temperature readings.",
    )
    return parser

  @override
  def validate_for_config(self, config: CooldownConfig) -> None:
    min_window_duration = config.poll_interval * self.window_size
    if min_window_duration > config.timeout:
      raise argparse.ArgumentTypeError(
        f"ThermalSteadyGate window duration ({min_window_duration}) cannot "
        f"exceed timeout ({config.timeout})"
      )

  @override
  def create_check(self) -> CooldownCheck:
    return ThermalSteadyCheck(
      max_stddev_c=self.max_stddev_c,
      max_timeout_temp_c=self.max_timeout_temp_c,
      window_size=self.window_size,
    )
