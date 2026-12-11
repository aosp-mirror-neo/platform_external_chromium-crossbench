# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import json
import logging
from typing import TYPE_CHECKING, ClassVar, Final, Iterable, override

from crossbench.cli.config.thermal_sensor_lookup import ThermalSensorResolver
from crossbench.plt.thermal import ThermalSensorPattern, ThermalStatus
from crossbench.probes.internal.base import (
  InternalJsonResultProbe,
  InternalJsonResultProbeContext,
)
from crossbench.probes.results import EmptyProbeResult, LocalProbeResult

if TYPE_CHECKING:
  from crossbench.browsers.browser import Browser
  from crossbench.env.runner_env import RunnerEnv
  from crossbench.plt.base import Platform
  from crossbench.probes.probe_context import ProbeContext
  from crossbench.probes.results import ProbeResult, ProbeResultDict
  from crossbench.runner.actions import Actions
  from crossbench.runner.groups.base import RunGroup
  from crossbench.runner.groups.browsers import BrowsersRunGroup
  from crossbench.runner.groups.repetitions import RepetitionsRunGroup
  from crossbench.runner.groups.stories import StoriesRunGroup
  from crossbench.runner.run import Run
  from crossbench.types import Json


class ThermalMonitorProbe(InternalJsonResultProbe):
  """Internal probe to passively monitor device thermal status."""

  NAME: ClassVar = "cb.thermal_monitor"

  def __init__(self) -> None:
    super().__init__()
    self._sensor_resolver: Final[ThermalSensorResolver] = (
      ThermalSensorResolver()
    )

  def resolve_hal_sensor_pattern(
    self, platform: Platform
  ) -> ThermalSensorPattern:
    return self._sensor_resolver.resolve(platform)

  @override
  def validate_browser(self, env: RunnerEnv, browser: Browser) -> None:
    super().validate_browser(env, browser)
    # Resolve on the main thread so a bad sensor mapping fails before runs
    # start and run threads only read the cache.
    if browser.platform.is_android:
      self._sensor_resolver.resolve(browser.platform)

  @property
  @override
  def result_path_name(self) -> str:
    return "cb.thermal_monitor.json"

  def to_json(self, actions: Actions) -> Json:
    raise NotImplementedError("Should not be called, data comes from context")

  @override
  def merge_repetitions(self, group: RepetitionsRunGroup) -> ProbeResult:
    return self._merge_group(group, (run.results for run in group.runs))

  @override
  def merge_stories(self, group: StoriesRunGroup) -> ProbeResult:
    return self._merge_group(
      group, (rep_group.results for rep_group in group.repetitions_groups)
    )

  @override
  def merge_browsers(self, group: BrowsersRunGroup) -> ProbeResult:
    return self._merge_group(
      group, (story_group.results for story_group in group.story_groups)
    )

  def _merge_group(
    self, group: RunGroup, results_iter: Iterable[ProbeResultDict]
  ) -> ProbeResult:
    group_max_status: ThermalStatus = ThermalStatus.UNAVAILABLE
    has_results: bool = False
    for results in results_iter:
      result = results[self]
      if not result:
        continue
      with result.json.open(encoding="utf-8") as f:
        thermals = json.load(f)
        if "max_observed_status" not in thermals:
          continue
        repetition_max_status = ThermalStatus(thermals["max_observed_status"])
        group_max_status = max(group_max_status, repetition_max_status)
        has_results = True

    if not has_results:
      return EmptyProbeResult()

    # Merged group results intentionally aggregate only max_observed_status;
    # per-run HAL temperatures stay in each individual run's JSON.
    merged_path = group.get_local_probe_result_path(self)
    with merged_path.open("w", encoding="utf-8") as f:
      json.dump({"max_observed_status": group_max_status}, f, indent=2)

    return LocalProbeResult(json=(merged_path,))

  @override
  def log_browsers_result(self, group: BrowsersRunGroup) -> None:
    if self not in group.results:
      return
    result = group.results[self]
    if not result:
      return

    with result.json.open(encoding="utf-8") as f:
      thermals = json.load(f)
      max_observed_status = ThermalStatus(thermals["max_observed_status"])

    if max_observed_status == ThermalStatus.LIGHT:
      logging.info("-" * 80)
      logging.error(
        "Light thermal throttling detected during execution, "
        "scores may be affected."
      )
    elif max_observed_status > ThermalStatus.LIGHT:
      logging.info("-" * 80)
      logging.error(
        "Significant thermal throttling detected during execution, "
        "scores are not representative of the device performance."
      )

  @override
  def create_context(self, run: Run) -> ProbeContext:
    if run.browser.platform.is_android:
      return AndroidThermalMonitorProbeContext(self, run)
    return ThermalMonitorProbeContext(self, run)


class ThermalMonitorProbeContext(
  InternalJsonResultProbeContext[ThermalMonitorProbe]
):
  @override
  def to_json(self, actions: Actions) -> Json:
    del actions
    return {}


class AndroidThermalMonitorProbeContext(ThermalMonitorProbeContext):
  def __init__(self, probe: ThermalMonitorProbe, run: Run) -> None:
    super().__init__(probe, run)
    self._sensor_pattern: Final[ThermalSensorPattern] = (
      probe.resolve_hal_sensor_pattern(run.browser.platform)
    )
    self._max_observed_status: ThermalStatus = ThermalStatus.UNAVAILABLE
    self._pre_run_soc_temp_c: float | None = None
    self._post_run_soc_temp_c: float | None = None

  def _record_thermal_state(self, phase: str) -> float | None:
    current_status, soc_temp_c = self.browser_platform.get_thermal_state(
      self._sensor_pattern
    )
    self._max_observed_status = max(self._max_observed_status, current_status)
    logging.debug("Thermal throttling %s run: %s", phase, current_status.name)
    return soc_temp_c

  @override
  def start(self) -> None:
    super().start()
    self._pre_run_soc_temp_c = self._record_thermal_state("before")

  @override
  def teardown(self) -> ProbeResult:
    self._post_run_soc_temp_c = self._record_thermal_state("after")
    # TODO(crbug.com/374737038): After crbug.com/374737038 is done, raise an
    # exception here if max status was at threshold or higher. This will
    # register the run as a failure to process it correctly later.
    return super().teardown()

  @override
  def to_json(self, actions: Actions) -> Json:
    del actions
    result: dict[str, Json] = {
      "max_observed_status": self._max_observed_status.value,
      "thermal_sensor": self._sensor_pattern.pattern,
    }
    if self._pre_run_soc_temp_c is not None:
      result["pre_run_soc_temp_c"] = self._pre_run_soc_temp_c
    if self._post_run_soc_temp_c is not None:
      result["post_run_soc_temp_c"] = self._post_run_soc_temp_c
    return result
