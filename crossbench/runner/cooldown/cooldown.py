# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import datetime as dt
import logging
import time
from typing import TYPE_CHECKING, Final

from crossbench.cli.ui import ui
from crossbench.runner.cooldown.config import CooldownConfig

if TYPE_CHECKING:
  from crossbench.plt.base import Platform
  from crossbench.runner.cooldown.gates import CooldownCheck
  from crossbench.runner.runner import Runner


class CooldownRunner:
  """Executes unified fixed-delay + dynamic polling cooldown."""

  def __init__(self, config: CooldownConfig | None = None) -> None:
    self._config: Final[CooldownConfig] = config or CooldownConfig.default()

  @property
  def config(self) -> CooldownConfig:
    return self._config

  def validate_platform(self, platform: Platform) -> None:
    for gate in self._config.gates:
      gate.validate_platform(platform)

  def _wait_min_delay(self, runner: Runner) -> None:
    if not self._config.min_delay:
      return
    with ui.countdown(self._config.min_delay, msg="Cooling down"):
      runner.wait(self._config.min_delay, absolute_time=True)

  def _build_checks(self) -> list[CooldownCheck]:
    return [gate.create_check() for gate in self._config.gates]

  def wait(self, runner: Runner, platform: Platform) -> None:
    self._wait_min_delay(runner)

    checks = self._build_checks()
    if not checks:
      return

    start_mono = time.monotonic()
    deadline_mono = start_mono + self._config.timeout.total_seconds()
    tick = 0

    while True:
      elapsed = dt.timedelta(seconds=time.monotonic() - start_mono)
      for check in checks:
        if not check.is_done:
          check.evaluate(elapsed, platform)

      if all(check.is_done for check in checks):
        if tick > 0:
          logging.info("COOLDOWN: complete after %s", elapsed)
        return

      remaining = deadline_mono - time.monotonic()
      if remaining <= 0:
        break

      if tick == 0:
        logging.info("COOLDOWN")
      tick += 1
      sleep_duration = min(
        self._config.poll_interval, dt.timedelta(seconds=remaining)
      )
      platform.sleep(sleep_duration)

    failed = [
      type(check).__name__ for check in checks if not check.on_timeout()
    ]
    if failed:
      logging.error(
        "COOLDOWN: timed out after %s; unsatisfied checks: %s",
        self._config.timeout,
        ", ".join(failed),
      )
