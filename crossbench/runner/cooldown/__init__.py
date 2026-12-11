# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from crossbench.runner.cooldown.config import (
  DEFAULT_COOLDOWN_GATES,
  CooldownConfig,
  CooldownTiming,
)
from crossbench.runner.cooldown.cooldown import CooldownRunner
from crossbench.runner.cooldown.gates import (
  COOLDOWN_GATES,
  COOLDOWN_GATES_TUPLE,
  CooldownCheck,
  CooldownGate,
  CooldownGateType,
  CpuIdleCheck,
  CpuIdleGate,
  HalTemperatureCheck,
  HalTemperatureGate,
  IoIdleCheck,
  IoIdleGate,
  OsThrottledCheck,
  OsThrottledGate,
  PosixCooldownGate,
  ThermalStatusCheck,
  ThermalStatusGate,
  ThermalSteadyCheck,
  ThermalSteadyGate,
)

__all__ = [
  "COOLDOWN_GATES",
  "COOLDOWN_GATES_TUPLE",
  "DEFAULT_COOLDOWN_GATES",
  "CooldownCheck",
  "CooldownConfig",
  "CooldownGate",
  "CooldownGateType",
  "CooldownRunner",
  "CooldownTiming",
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
