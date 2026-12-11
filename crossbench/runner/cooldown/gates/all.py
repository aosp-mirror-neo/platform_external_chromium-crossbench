# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import Final

from crossbench.runner.cooldown.gates.base import COOLDOWN_GATES, CooldownGate
from crossbench.runner.cooldown.gates.cpu_idle import CpuIdleGate
from crossbench.runner.cooldown.gates.hal_temperature import HalTemperatureGate
from crossbench.runner.cooldown.gates.io_idle import IoIdleGate
from crossbench.runner.cooldown.gates.os_throttled import OsThrottledGate
from crossbench.runner.cooldown.gates.thermal_status import ThermalStatusGate
from crossbench.runner.cooldown.gates.thermal_steady import ThermalSteadyGate

COOLDOWN_GATES_TUPLE: Final[tuple[type[CooldownGate], ...]] = (
  OsThrottledGate,
  ThermalStatusGate,
  ThermalSteadyGate,
  CpuIdleGate,
  IoIdleGate,
  HalTemperatureGate,
)

for gate_cls in COOLDOWN_GATES_TUPLE:
  COOLDOWN_GATES[gate_cls.TYPE] = gate_cls

assert len(COOLDOWN_GATES_TUPLE) == len(COOLDOWN_GATES), (
  "Non unique CooldownGate.TYPE present"
)
