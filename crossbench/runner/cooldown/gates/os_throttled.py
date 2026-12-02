# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
from typing import TYPE_CHECKING, ClassVar, override

from crossbench.runner.cooldown.gates.base import CooldownCheck, CooldownGate
from crossbench.runner.cooldown.gates.gate_type import CooldownGateType

if TYPE_CHECKING:
  import datetime as dt

  from crossbench.plt.base import Platform


class OsThrottledCheck(CooldownCheck):
  """Waits until platform.is_thermal_throttled() is False."""

  @override
  def evaluate(self, elapsed: dt.timedelta, platform: Platform) -> None:
    del elapsed
    if not platform.is_thermal_throttled():
      self.mark_done()


@dataclasses.dataclass(frozen=True)
class OsThrottledGate(CooldownGate):
  """Gate that waits while platform.is_thermal_throttled() reports
  throttling."""

  TYPE: ClassVar[CooldownGateType] = CooldownGateType.OS_THROTTLED

  @override
  def create_check(self) -> CooldownCheck:
    return OsThrottledCheck()
