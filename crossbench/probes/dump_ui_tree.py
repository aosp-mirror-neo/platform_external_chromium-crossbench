# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import datetime as dt
import logging
from typing import TYPE_CHECKING, ClassVar, Final, override

from crossbench import path as pth
from crossbench.parse import ObjectParser
from crossbench.probes.probe import Probe, ProbeContext

if TYPE_CHECKING:
  from crossbench import exception
  from crossbench.probes.results import ProbeResult
  from crossbench.runner.run import Run


class DumpUiTreeProbe(Probe):
  """
  General-purpose probe that dumps the platform UI hierarchy tree (such as
  Android UIAutomator XML).

  Starts the UI hierarchy service lazily only when explicitly invoked via a
  `probe` action or when a run fails, helping test authors inspect selectors
  without adding overhead to passing runs.
  """

  NAME: ClassVar = "dump_ui_tree"

  @override
  def get_context_cls(self) -> type[DumpUiTreeProbeContext]:
    return DumpUiTreeProbeContext


class DumpUiTreeProbeContext(ProbeContext[DumpUiTreeProbe]):
  def __init__(self, probe: DumpUiTreeProbe, run: Run) -> None:
    super().__init__(probe, run)
    self._results: Final[list[pth.LocalPath]] = []
    self._dumped_on_failure: bool = False

  @override
  def start(self) -> None:
    pass

  @override
  def stop(self) -> None:
    if self.run.is_success or self._dumped_on_failure:
      return
    self._dumped_on_failure = True
    try:
      self._dump(info_stack=(), suffix="failure")
    except NotImplementedError as e:
      logging.debug("Skipping UI tree dump on failure: %s", e)

  @override
  def invoke(
    self, info_stack: exception.TInfoStack, timeout: dt.timedelta, **kwargs
  ) -> None:
    del timeout
    if "failure" in info_stack:
      self._dumped_on_failure = True
    self._dump(info_stack, **kwargs)

  def _dump(
    self,
    info_stack: exception.TInfoStack,
    suffix: str | None = None,
    compressed: bool = False,
    **kwargs,
  ) -> pth.LocalPath:
    self.expect_no_extra_kwargs(kwargs)
    if suffix is None:
      resolved_suffix = dt.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    else:
      resolved_suffix = ObjectParser.non_empty_str(suffix, "suffix")

    use_compressed = ObjectParser.bool(compressed, "compressed")

    xml_content = self.browser_platform.dump_ui_tree(compressed=use_compressed)
    self.host_platform.mkdir(self.local_result_path)
    path = self._unique_dump_path(info_stack, resolved_suffix)
    self.host_platform.write_text(path, xml_content)
    self._results.append(path)
    logging.info("Dumped UI tree to %s", path)
    return path

  def _unique_dump_path(
    self, info_stack: exception.TInfoStack, suffix: str
  ) -> pth.LocalPath:
    label = pth.safe_filename("_".join((*info_stack, suffix))) or "ui_tree"
    candidate = self.local_result_path / f"{label}.xml"
    index = 1
    while candidate in self._results:
      candidate = self.local_result_path / f"{label}_{index}.xml"
      index += 1
    return candidate

  @override
  def teardown(self) -> ProbeResult:
    if not self._results:
      return self.empty_result()
    return self.local_result(file=tuple(self._results))
