# Copyright 2023 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import TYPE_CHECKING, ClassVar, override

from crossbench.benchmarks.speedometer.speedometer import (
  ProbeClsTupleT,
  SpeedometerBenchmark,
)
from crossbench.benchmarks.speedometer.speedometer_2 import (
  Speedometer2Probe,
  Speedometer2ProbeContext,
  Speedometer2Story,
)

if TYPE_CHECKING:
  from crossbench.benchmarks.base import VersionParts


class Speedometer20Probe(Speedometer2Probe):
  NAME: ClassVar[str] = "speedometer_2.0"

  @override
  def get_context_cls(self) -> type[Speedometer20ProbeContext]:
    return Speedometer20ProbeContext


class Speedometer20ProbeContext(Speedometer2ProbeContext):
  pass


class Speedometer20Story(Speedometer2Story):
  NAME: ClassVar[str] = "speedometer_2.0"
  URL: ClassVar[str] = "https://chromium-workloads.web.app/speedometer/v2.0/"
  URL_OFFICIAL: ClassVar[str] = "https://browserbench.org/Speedometer2.0/"
  URL_CHROME_FORK: ClassVar[str] = (
    "https://chromium-workloads.web.app/speedometer/v2.0-custom/"
  )


class Speedometer20Benchmark(SpeedometerBenchmark):
  """
  Benchmark runner for Speedometer 2.0
  """

  NAME: ClassVar[str] = "speedometer_2.0"
  _VERSION: ClassVar[VersionParts] = (2, 0)
  DEFAULT_STORY_CLS: ClassVar = Speedometer20Story
  PROBES: ClassVar[ProbeClsTupleT] = (Speedometer20Probe,)
