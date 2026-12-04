# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import dataclasses
from typing import TYPE_CHECKING, override

from crossbench.runner.cooldown.gates.base import CooldownGate

if TYPE_CHECKING:
  from crossbench.plt.base import Platform


@dataclasses.dataclass(frozen=True)
class PosixCooldownGate(CooldownGate, metaclass=abc.ABCMeta):
  """Base gate for sysfs/procfs cooldown conditions on Linux/Android."""

  @override
  def validate_platform(self, platform: Platform) -> None:
    if not (platform.is_android or platform.is_linux):
      raise ValueError(
        f"{type(self).__name__} is only supported on Android and "
        f"Linux/ChromeOS, got {platform.name}"
      )
