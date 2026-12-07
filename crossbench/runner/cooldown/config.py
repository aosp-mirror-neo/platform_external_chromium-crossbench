# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import dataclasses
import datetime as dt
import enum
from typing import Final, Self, override

from crossbench.config import ConfigEnum, ConfigObject, ConfigParser
from crossbench.parse import DurationParser, ObjectParser
from crossbench.plt.thermal import ThermalStatus
from crossbench.runner.cooldown.gates import (
  CooldownGate,
  OsThrottledGate,
  ThermalStatusGate,
)

DEFAULT_COOLDOWN_GATES: Final[tuple[CooldownGate, ...]] = (OsThrottledGate(),)


@enum.unique
class CooldownTiming(ConfigEnum):
  BEFORE_BROWSER = (
    "before_browser",
    "Run cooldown during run setup before launching the browser (default).",
  )
  AFTER_BROWSER = (
    "after_browser",
    "Run cooldown after browser startup and splash screen, before probes and "
    "story setup.",
  )


@dataclasses.dataclass(frozen=True)
class CooldownConfig(ConfigObject):
  """Unified configuration for pre-run device cooldown.

  Combines an optional fixed initial delay (`min_delay`) with a list of
  polymorphic cooldown `gates` (e.g. `os_throttled`, `thermal_status`,
  `thermal_steady`, `cpu_idle`, `io_idle`) and optional `fan_boost`, bounded by
  `timeout` and sampled every `poll_interval`, executed at the lifecycle phase
  configured by `when`.

  Supported CLI / config inputs:
  - Duration or interactive prompt string: e.g. `"5s"`, `"3"`, `"input"`
    (mapped to the default `min_delay` argument with default `gates`).
  - Android thermal status name: e.g. `"light"`, `"moderate"`
    (configures a single `thermal_status` gate with that threshold).
  - Inline HJSON, dictionary (optionally wrapped under `"cooldown"`), or a
    `.hjson` config file path (see `config/doc/cooldown.config.hjson`).
  """

  when: CooldownTiming = CooldownTiming.BEFORE_BROWSER
  min_delay: dt.timedelta = dt.timedelta()
  timeout: dt.timedelta = dt.timedelta(minutes=5)
  poll_interval: dt.timedelta = dt.timedelta(seconds=1)
  fan_boost: bool = False
  gates: tuple[CooldownGate, ...] = DEFAULT_COOLDOWN_GATES

  @override
  def validate(self) -> None:
    super().validate()
    if self.poll_interval > self.timeout:
      raise argparse.ArgumentTypeError(
        f"CooldownConfig poll_interval ({self.poll_interval}) cannot exceed "
        f"timeout ({self.timeout})"
      )
    for gate in self.gates:
      gate.validate_for_config(self)

  @classmethod
  def default(cls) -> Self:
    return cls()

  @classmethod
  def from_delay(cls, delay: object) -> Self:
    parsed_delay = DurationParser.duration_or_user_input(delay, "cool-down")
    return cls(min_delay=parsed_delay, gates=DEFAULT_COOLDOWN_GATES)

  @classmethod
  def from_threshold(cls, threshold: object) -> Self:
    parsed_threshold = ThermalStatus.parse_positive(threshold)
    return cls(gates=(ThermalStatusGate(threshold=parsed_threshold),))

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    if not value:
      raise argparse.ArgumentTypeError("Cannot parse empty cooldown config")
    if (status := ThermalStatus.maybe_parse_str(value)) is not None:
      return cls.from_threshold(status)
    return cls.config_parser().parse_str(value)

  @classmethod
  @override
  def parse_dict(cls, config: dict[str, object], **kwargs: object) -> Self:
    if "cooldown" in config:
      config = ObjectParser.dict(config["cooldown"], "cooldown")
    return super().parse_dict(config, **kwargs)

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    parser = ConfigParser(cls, default=cls.default())
    parser.add_argument(
      "when",
      type=CooldownTiming,
      default=CooldownTiming.BEFORE_BROWSER,
      choices=CooldownTiming,
      help="Lifecycle phase when cooldown executes.",
    )
    parser.add_default_argument(
      "min_delay",
      aliases=("delay", "cool_down_time"),
      type=DurationParser.duration_or_user_input,
      default=dt.timedelta(),
      help="Fixed delay before evaluating cooldown gates.",
    )
    parser.add_argument(
      "timeout",
      type=DurationParser.positive_duration,
      default=dt.timedelta(minutes=5),
      help="Maximum time to wait for cooldown gates.",
    )
    parser.add_argument(
      "poll_interval",
      type=DurationParser.positive_duration,
      default=dt.timedelta(seconds=1),
      help="Polling interval between device state checks.",
    )
    parser.add_argument(
      "fan_boost",
      type=ObjectParser.bool,
      default=False,
      help="Drive fans to max duty via ectool during cooldown when supported.",
    )
    parser.add_argument(
      "gates",
      aliases=("checks",),
      type=CooldownGate,
      is_list=True,
      default=DEFAULT_COOLDOWN_GATES,
      help=(
        "List of cooldown gates that must all latch before starting a run. "
        "Each entry may be a gate type name string or a dict with 'type'."
      ),
    )
    return parser
