# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import collections
import dataclasses
import logging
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

DEFAULT_IO_IDLE_WINDOW_SIZE: Final[int] = 60


class IoIdleCheck(CooldownCheck):
  """Waits for > 50% zero-transfer intervals across a sliding window."""

  def __init__(self, window_size: int) -> None:
    super().__init__()
    self._window_size: Final[int] = window_size
    self._prev_ops: int | None = None
    self._deltas: Final[collections.deque[int]] = collections.deque(
      maxlen=window_size
    )

  @override
  def evaluate(self, elapsed: dt.timedelta, platform: Platform) -> None:
    current_ops = platform.disk_io_operations()
    if current_ops is None:
      logging.warning(
        "COOLDOWN: /proc/diskstats unreadable; skipping disk I/O idle check"
      )
      self.mark_done()
      return
    if self._prev_ops is None:
      self._prev_ops = current_ops
      return
    if current_ops >= self._prev_ops:
      self._deltas.append(current_ops - self._prev_ops)
    self._prev_ops = current_ops

    if len(self._deltas) < self._window_size:
      return
    zero_count = self._deltas.count(0)
    min_zeros = self._window_size // 2
    if zero_count > min_zeros:
      logging.info(
        "COOLDOWN: disk I/O idle (%d/%d zero-transfer intervals) after %s",
        zero_count,
        self._window_size,
        elapsed,
      )
      self.mark_done()


@dataclasses.dataclass(frozen=True)
class IoIdleGate(PosixCooldownGate):
  """Gate waiting for /proc/diskstats block I/O transfers to settle.

  Samples `platform.disk_io_operations()` deltas across a sliding window of
  `window_size` intervals and latches once strictly more than half of the
  intervals have zero completed read/write operations.

  Supported config inputs:
  - Gate name string: `"io_idle"` (uses default `window_size`).
  - Short-form string: e.g. `"20"` (sets `window_size`).
  - Dictionary or inline HJSON with optional `window_size` field (see
    `config/doc/cooldown_steady_state.config.hjson`).
  """

  TYPE: ClassVar[CooldownGateType] = CooldownGateType.IO_IDLE

  window_size: int = DEFAULT_IO_IDLE_WINDOW_SIZE

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    return cls.config_parser().parse_str(value)

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    parser = super().config_parser()
    parser.add_default_argument(
      "window_size",
      type=NumberParser.positive_int,
      default=DEFAULT_IO_IDLE_WINDOW_SIZE,
      help="Sliding window size (in samples) for disk I/O transfer deltas.",
    )
    return parser

  @override
  def validate_for_config(self, config: CooldownConfig) -> None:
    min_window_duration = config.poll_interval * self.window_size
    if min_window_duration > config.timeout:
      raise argparse.ArgumentTypeError(
        f"IoIdleGate window duration ({min_window_duration}) cannot "
        f"exceed timeout ({config.timeout})"
      )

  @override
  def create_check(self) -> CooldownCheck:
    return IoIdleCheck(window_size=self.window_size)
