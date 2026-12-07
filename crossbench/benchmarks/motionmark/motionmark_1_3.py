# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import datetime as dt
from typing import TYPE_CHECKING, ClassVar, override

from crossbench.benchmarks.motionmark.motionmark_1 import (
  MotionMark1Benchmark,
  MotionMark1Probe,
  MotionMark1ProbeContext,
  MotionMark1Story,
)

if TYPE_CHECKING:
  from crossbench.benchmarks.base import VersionParts


class MotionMark13Probe(MotionMark1Probe):
  __doc__ = MotionMark1Probe.__doc__
  NAME: ClassVar = "motionmark_1.3"

  @override
  def get_context_cls(self) -> type[MotionMark13ProbeContext]:
    return MotionMark13ProbeContext


class MotionMark13ProbeContext(MotionMark1ProbeContext):
  pass


class MotionMark13Story(MotionMark1Story):
  NAME: ClassVar = "motionmark_1.3"
  URL: ClassVar[str] = (
    "https://chromium-workloads.web.app/motionmark/v1.3/MotionMark"
  )
  URL_OFFICIAL: ClassVar[str] = "https://browserbench.org/MotionMark1.3"
  READY_TIMEOUT: ClassVar[dt.timedelta] = dt.timedelta(seconds=12)
  DEVELOPER_READY_JS: ClassVar[str] = (
    "return !(document.querySelector('#frame-rate-detection span'));"
  )
  READY_JS: ClassVar[str] = (
    "return !!("
    "   document.querySelector('#frame-rate-label')?.textContent?.trim());"
  )


class MotionMark13Benchmark(MotionMark1Benchmark):
  """
  Benchmark runner for MotionMark 1.3.

  See https://browserbench.org/MotionMark1.3/ for more details.
  """

  NAME: ClassVar = "motionmark_1.3"
  _VERSION: ClassVar[VersionParts] = (1, 3, 0)
  DEFAULT_STORY_CLS: ClassVar = MotionMark13Story
  PROBES: ClassVar = (MotionMark13Probe,)
