# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import TYPE_CHECKING, ClassVar, override

from crossbench.benchmarks.jetstream.jetstream_2 import (
  JetStream2Benchmark,
  JetStream2Probe,
  JetStream2ProbeContext,
  JetStream2Story,
  ProbeClsTupleT,
)

if TYPE_CHECKING:
  from crossbench.benchmarks.base import VersionParts


class JetStream22Probe(JetStream2Probe):
  __doc__ = JetStream2Probe.__doc__
  NAME: ClassVar[str] = "jetstream_2.2"

  @override
  def get_context_cls(self) -> type[JetStream22ProbeContext]:
    return JetStream22ProbeContext


class JetStream22ProbeContext(JetStream2ProbeContext):
  pass


class JetStream22Story(JetStream2Story):
  __doc__ = JetStream2Story.__doc__
  NAME: ClassVar[str] = "jetstream_2.2"
  URL: ClassVar[str] = "https://chromium-workloads.web.app/jetstream/v2.2/"
  URL_OFFICIAL: ClassVar[str] = "https://browserbench.org/JetStream2.2/"
  URL_CHROME_FORK: ClassVar[str] = (
    "https://chromium-workloads.web.app/jetstream/v2.2-custom/"
  )


class JetStream22Benchmark(JetStream2Benchmark):
  """
  Benchmark runner for JetStream 2.2.
  """

  NAME: ClassVar[str] = "jetstream_2.2"
  _VERSION: ClassVar[VersionParts] = (2, 2)
  DEFAULT_STORY_CLS: ClassVar = JetStream22Story
  PROBES: ClassVar[ProbeClsTupleT] = (JetStream22Probe,)

  @classmethod
  @override
  def aliases(cls) -> tuple[str, ...]:
    return (
      "js",
      "js-latest",
      "jetstream",
      "jetstream-latest",
      "js2",
      "js2-latest",
      "jetstream_2",
      "jetstream_2-latest",
      "jetstream2",
      "jetstream2-latest",
      *super().aliases(),
    )
