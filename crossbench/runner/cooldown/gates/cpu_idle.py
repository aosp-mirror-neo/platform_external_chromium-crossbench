# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import datetime as dt
import logging
from typing import TYPE_CHECKING, ClassVar, Final, override

from crossbench.runner.cooldown.gates.base import CooldownCheck
from crossbench.runner.cooldown.gates.gate_type import CooldownGateType
from crossbench.runner.cooldown.gates.posix import PosixCooldownGate

if TYPE_CHECKING:
  from crossbench.plt.base import CpuTicks, Platform

_CPU_IDLE_SCHEDULE: Final[tuple[tuple[dt.timedelta, float], ...]] = (
  (dt.timedelta(seconds=24), 0.05),
  (dt.timedelta(seconds=48), 0.0875),
  (dt.timedelta(seconds=72), 0.125),
  (dt.timedelta(seconds=96), 0.1625),
)
_CPU_IDLE_MAX_THRESHOLD: Final[float] = 0.20


class CpuIdleCheck(CooldownCheck):
  """Waits for aggregate CPU busy ratio to drop below a relaxing schedule."""

  def __init__(self) -> None:
    super().__init__()
    self._prev_ticks: CpuTicks | None = None

  @classmethod
  def threshold_for_elapsed(cls, elapsed: dt.timedelta) -> float:
    for max_duration, threshold in _CPU_IDLE_SCHEDULE:
      if elapsed <= max_duration:
        return threshold
    return _CPU_IDLE_MAX_THRESHOLD

  @override
  def evaluate(self, elapsed: dt.timedelta, platform: Platform) -> None:
    ticks = platform.cpu_ticks()
    if ticks is None:
      logging.warning(
        "COOLDOWN: /proc/stat unreadable; skipping CPU idle check"
      )
      self.mark_done()
      return
    if self._prev_ticks is None:
      self._prev_ticks = ticks
      return
    delta_busy = ticks.busy - self._prev_ticks.busy
    delta_total = ticks.total - self._prev_ticks.total
    self._prev_ticks = ticks
    if delta_total <= 0 or delta_busy < 0:
      return

    usage = delta_busy / delta_total
    threshold = self.threshold_for_elapsed(elapsed)
    logging.debug(
      "CPU usage: %.2f%% (threshold: %.2f%%)",
      usage * 100,
      threshold * 100,
    )
    if usage < threshold:
      logging.info(
        "COOLDOWN: CPU idle reached (%.2f%% < %.2f%%) after %s",
        usage * 100,
        threshold * 100,
        elapsed,
      )
      self.mark_done()


@dataclasses.dataclass(frozen=True)
class CpuIdleGate(PosixCooldownGate):
  """Gate waiting for aggregate /proc/stat CPU utilization to settle."""

  TYPE: ClassVar[CooldownGateType] = CooldownGateType.CPU_IDLE

  @override
  def create_check(self) -> CooldownCheck:
    return CpuIdleCheck()
