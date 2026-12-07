# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import datetime as dt
import itertools
import logging
from typing import TYPE_CHECKING, ClassVar, override

from crossbench.benchmarks.motionmark.motionmark_1 import (
  MotionMark1Benchmark,
  MotionMark1Probe,
  MotionMark1ProbeContext,
  MotionMark1Story,
)

if TYPE_CHECKING:
  from crossbench.benchmarks.base import VersionParts
  from crossbench.runner.actions import Actions
  from crossbench.runner.runner import Runner


class MotionMark2PreviewProbe(MotionMark1Probe):
  __doc__ = MotionMark1Probe.__doc__
  NAME: ClassVar[str] = "motionmark_2.0-preview"

  @override
  def get_context_cls(self) -> type[MotionMark2PreviewProbeContext]:
    return MotionMark2PreviewProbeContext


class MotionMark2PreviewProbeContext(MotionMark1ProbeContext):
  pass


class MotionMark2PreviewStory(MotionMark1Story):
  NAME: ClassVar[str] = "motionmark_2.0-preview"
  URL: ClassVar[str] = (
    "https://browserben.ch/motionmark/v2.0-experimental-custom/MotionMark"
  )
  URL_OFFICIAL: ClassVar[str] = (
    "https://browserben.ch/motionmark/v2.0-experimental-custom/MotionMark"
  )
  READY_TIMEOUT: ClassVar[dt.timedelta] = dt.timedelta(seconds=12)
  DEVELOPER_READY_JS: ClassVar[str] = (
    "return !(document.querySelector('#frame-rate-detection span'));"
  )
  READY_JS: ClassVar[str] = (
    "return !!("
    "   document.querySelector('#frame-rate-label')?.textContent?.trim());"
  )
  ALL_STORIES: ClassVar = {
    "MotionMark": (
      "Stories",
      "Alice",
      "Chess",
      "Map Zoomer",
      "Sheets",
      "Départements",
      "Dashboard",
      "Filtering",
    ),
    "HTML suite": MotionMark1Story.ALL_STORIES["HTML suite"],
    "Canvas suite": MotionMark1Story.ALL_STORIES["Canvas suite"],
    "SVG suite": MotionMark1Story.ALL_STORIES["SVG suite"],
    "Leaves suite": MotionMark1Story.ALL_STORIES["Leaves suite"],
    "Multiply suite": MotionMark1Story.ALL_STORIES["Multiply suite"],
    "Text suite": MotionMark1Story.ALL_STORIES["Text suite"],
    "Suits suite": MotionMark1Story.ALL_STORIES["Suits suite"],
    "3D Graphics": MotionMark1Story.ALL_STORIES["3D Graphics"],
    "Basic canvas path suite": (
      MotionMark1Story.ALL_STORIES["Basic canvas path suite"]
    ),
  }
  SUBSTORIES: ClassVar = tuple(
    itertools.chain.from_iterable(ALL_STORIES.values())
  )

  @override
  def _setup_filter_stories(self, actions: Actions) -> None:
    num_enabled = actions.js(
      """
        const benchmarks = arguments[0];
        let counter = 0;
        for (const suiteElement of window.suitesManager._suitesElements()) {
          const suiteCheckbox =
              window.suitesManager._checkboxElement(suiteElement);
          for (const testElement of suiteCheckbox.testsElements) {
            const testCheckbox =
                window.suitesManager._checkboxElement(testElement);
            testCheckbox.checked = false;
          }
        }
        for (const suiteElement of window.suitesManager._suitesElements()) {
          const suiteCheckbox =
              window.suitesManager._checkboxElement(suiteElement);
          for (const testElement of suiteCheckbox.testsElements) {
            const testCheckbox =
                window.suitesManager._checkboxElement(testElement);
            if (benchmarks.includes(testCheckbox.test.name)) {
              testCheckbox.checked = true;
              counter++;
            }
          }
          window.suitesManager._updateSuiteCheckboxState(suiteCheckbox);
        }
        window.benchmarkController.updateStartButtonState();
        return counter;
        """,
      arguments=[self._substories],
    )
    assert isinstance(num_enabled, int)
    assert num_enabled > 0, f"No tests were enabled for {self._substories}"
    actions.wait(0.1)


class MotionMark2PreviewBenchmark(MotionMark1Benchmark):
  """
  Benchmark runner for MotionMark 2.0 preview.
  """

  NAME: ClassVar[str] = "motionmark_2.0-preview"
  DEFAULT_STORY_CLS: ClassVar[type[MotionMark2PreviewStory]] = (
    MotionMark2PreviewStory
  )
  PROBES: ClassVar[tuple[type[MotionMark2PreviewProbe], ...]] = (
    MotionMark2PreviewProbe,
  )

  @classmethod
  @override
  def version(cls) -> VersionParts:
    return (2, 0)

  @classmethod
  @override
  def aliases(cls) -> tuple[str, ...]:
    return ("mm2-preview", "motionmark2-preview")

  @override
  def setup(self, runner: Runner) -> None:
    super().setup(runner)
    logging.warning(
      "%s is experimental and not officially released yet.", self.NAME
    )
