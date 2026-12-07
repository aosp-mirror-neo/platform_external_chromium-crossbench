# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import TYPE_CHECKING, ClassVar, override

from crossbench.benchmarks.speedometer.speedometer_3 import (
  Speedometer3Benchmark,
  Speedometer3BenchmarkStoryFilter,
  Speedometer3Probe,
  Speedometer3ProbeContext,
  Speedometer3Story,
)

if TYPE_CHECKING:
  import argparse

  from crossbench.benchmarks.base import VersionParts
  from crossbench.benchmarks.speedometer.speedometer import ProbeClsTupleT


class SpeedometerMainProbe(Speedometer3Probe):
  """
  Speedometer3-specific probe (compatible with the main version).
  Extracts all speedometer times and scores.
  """

  NAME: ClassVar[str] = "speedometer_main"

  @override
  def get_context_cls(self) -> type[SpeedometerMainProbeContext]:
    return SpeedometerMainProbeContext


class SpeedometerMainProbeContext(Speedometer3ProbeContext):
  pass


class SpeedometerMainBenchmarkStoryFilter(Speedometer3BenchmarkStoryFilter):
  __doc__ = Speedometer3BenchmarkStoryFilter.__doc__

  @classmethod
  @override
  def add_cli_arguments(
    cls, parser: argparse.ArgumentParser
  ) -> argparse.ArgumentParser:
    parser = super().add_cli_arguments(parser)
    parser.add_argument(
      "--measure-prepare",
      default=False,
      action="store_true",
      help="Include benchmark setup time in score.",
    )
    return parser

  @classmethod
  @override
  def url_params_from_cli(cls, args: argparse.Namespace) -> dict[str, str]:
    url_params: dict[str, str] = super().url_params_from_cli(args)
    if args.measure_prepare:
      url_params["measurePrepare"] = ""
    return url_params


class SpeedometerMainStory(Speedometer3Story):
  __doc__ = Speedometer3Story.__doc__
  NAME: ClassVar[str] = "speedometer_main"
  URL: ClassVar[str] = "https://chromium-workloads.web.app/speedometer/main/"
  URL_OFFICIAL: ClassVar[str] = (
    "https://chromium-workloads.web.app/speedometer/main/"
  )
  URL_CHROME_FORK: ClassVar[str] = (
    "https://chromium-workloads.web.app/speedometer/main-custom/"
  )


class SpeedometerMainBenchmark(Speedometer3Benchmark):
  """
  Benchmark runner for the Speedometer main version.
  """

  NAME: ClassVar[str] = "speedometer_main"
  _VERSION: ClassVar[VersionParts] = ("main",)
  DEFAULT_STORY_CLS: ClassVar[type[SpeedometerMainStory]] = SpeedometerMainStory
  PROBES: ClassVar[ProbeClsTupleT] = (SpeedometerMainProbe,)
  STORY_FILTER_CLS: ClassVar = SpeedometerMainBenchmarkStoryFilter

  @classmethod
  @override
  def aliases(cls) -> tuple[str, ...]:
    return (
      "sp4",
      "sp4-latest",
      "speedometer4",
      "speedometer4-latest",
      "speedometer_4",
      "speedometer_4-latest",
      *super().aliases(),
    )
