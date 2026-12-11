# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from crossbench.runner.cooldown.gates.all import COOLDOWN_GATES_TUPLE
from crossbench.runner.cooldown.gates.base import (
  COOLDOWN_GATES,
  CooldownCheck,
  CooldownGate,
  CooldownGateTypeConfigParser,
)
from crossbench.runner.cooldown.gates.cpu_idle import CpuIdleCheck, CpuIdleGate
from crossbench.runner.cooldown.gates.gate_type import CooldownGateType
from crossbench.runner.cooldown.gates.hal_temperature import (
  HalTemperatureCheck,
  HalTemperatureGate,
)
from crossbench.runner.cooldown.gates.io_idle import IoIdleCheck, IoIdleGate
from crossbench.runner.cooldown.gates.os_throttled import (
  OsThrottledCheck,
  OsThrottledGate,
)
from crossbench.runner.cooldown.gates.posix import PosixCooldownGate
from crossbench.runner.cooldown.gates.thermal_status import (
  ThermalStatusCheck,
  ThermalStatusGate,
)
from crossbench.runner.cooldown.gates.thermal_steady import (
  ThermalSteadyCheck,
  ThermalSteadyGate,
)

__all__ = [
  "COOLDOWN_GATES",
  "COOLDOWN_GATES_TUPLE",
  "CooldownCheck",
  "CooldownGate",
  "CooldownGateType",
  "CooldownGateTypeConfigParser",
  "CpuIdleCheck",
  "CpuIdleGate",
  "HalTemperatureCheck",
  "HalTemperatureGate",
  "IoIdleCheck",
  "IoIdleGate",
  "OsThrottledCheck",
  "OsThrottledGate",
  "PosixCooldownGate",
  "ThermalStatusCheck",
  "ThermalStatusGate",
  "ThermalSteadyCheck",
  "ThermalSteadyGate",
]
