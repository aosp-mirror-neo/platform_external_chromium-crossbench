# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
from datetime import datetime, timedelta
from unittest import mock

from crossbench.probes.dump_ui_tree import (
  DumpUiTreeProbe,
  DumpUiTreeProbeContext,
)
from crossbench.probes.results import EmptyProbeResult, LocalProbeResult
from tests import test_helper
from tests.crossbench.probes.helper import BaseProbeTestCase


class DumpUiTreeProbeTestCase(BaseProbeTestCase):
  def test_parse_config_default(self) -> None:
    probe = DumpUiTreeProbe.config_parser().parse({})
    self.assertIsInstance(probe, DumpUiTreeProbe)

  def test_parse_config_unknown_option_raises(self) -> None:
    with self.assertRaises(argparse.ArgumentTypeError):
      DumpUiTreeProbe.config_parser().parse({"compressed": True})

  def test_validate_browser_any_platform(self) -> None:
    probe = DumpUiTreeProbe()
    env = mock.MagicMock()
    for is_android in (True, False):
      browser = self.magic_mock_browser
      browser.platform.is_android = is_android
      probe.validate_browser(env, browser)

  def test_platform_dump_ui_tree_not_implemented_on_non_android(self) -> None:
    with self.assertRaisesRegex(
      NotImplementedError, "'dump_ui_tree' is not supported"
    ):
      self.platform.dump_ui_tree()

  def test_lazy_lifecycle_on_passing_run(self) -> None:
    probe = DumpUiTreeProbe()
    run = self.mock_run("/results/dump_ui_tree")
    run.is_success = True

    context = probe.create_context(run)
    self.assertIsInstance(context, DumpUiTreeProbeContext)
    context.setup()
    context.start()
    context.start_story_setup()
    context.start_story_run()
    context.stop_story_run()
    context.stop()
    result = context.teardown()

    run.browser_platform.dump_ui_tree.assert_not_called()
    run.browser_platform.uiautomator_device.assert_not_called()
    self.assertFalse(context.local_result_path.exists())
    self.assertIsInstance(result, EmptyProbeResult)

  @mock.patch("crossbench.probes.dump_ui_tree.dt.datetime")
  def test_invoke_default_kwargs(self, mock_datetime: mock.MagicMock) -> None:
    mock_datetime.now.return_value = datetime(year=2026, month=11, day=30)
    probe = DumpUiTreeProbe()
    run = self.mock_run("/results/dump_ui_tree")
    xml_data = '<hierarchy><node text="OK" /></hierarchy>'
    run.browser_platform.dump_ui_tree.return_value = xml_data

    context = DumpUiTreeProbeContext(probe, run)
    context.invoke(info_stack=("block_0", "action_1"), timeout=timedelta(1))

    mock_datetime.now.assert_called_once()
    run.browser_platform.dump_ui_tree.assert_called_once_with(compressed=False)
    result = context.teardown()
    self.assertIsInstance(result, LocalProbeResult)
    self.assertEqual(len(result.file_list), 1)
    self.assertEqual(result.file.name, "block_0_action_1_2026-11-30_000000.xml")
    self.assertEqual(result.file.read_text(encoding="utf-8"), xml_data)

  def test_invoke_with_kwargs(self) -> None:
    probe = DumpUiTreeProbe()
    run = self.mock_run("/results/dump_ui_tree")
    raw_xml = "<hierarchy />"
    run.browser_platform.dump_ui_tree.return_value = raw_xml

    context = DumpUiTreeProbeContext(probe, run)
    context.invoke(
      info_stack=("block_0", "action_2"),
      timeout=timedelta(seconds=5),
      suffix="before_click",
      compressed=True,
    )

    run.browser_platform.dump_ui_tree.assert_called_once_with(compressed=True)
    result = context.teardown()
    self.assertIsInstance(result, LocalProbeResult)
    self.assertEqual(result.file.name, "block_0_action_2_before_click.xml")
    self.assertEqual(result.file.read_text(encoding="utf-8"), raw_xml)

  def test_invoke_duplicate_label_deduplicates(self) -> None:
    probe = DumpUiTreeProbe()
    run = self.mock_run("/results/dump_ui_tree")
    run.browser_platform.dump_ui_tree.side_effect = ["<first />", "<second />"]

    context = DumpUiTreeProbeContext(probe, run)
    context.invoke(
      info_stack=("block_0",), timeout=timedelta(seconds=1), suffix="step"
    )
    context.invoke(
      info_stack=("block_0",), timeout=timedelta(seconds=1), suffix="step"
    )

    result = context.teardown()
    self.assertIsInstance(result, LocalProbeResult)
    self.assertEqual(
      [f.name for f in result.file_list],
      ["block_0_step.xml", "block_0_step_1.xml"],
    )
    self.assertEqual(
      result.file_list[0].read_text(encoding="utf-8"), "<first />"
    )
    self.assertEqual(
      result.file_list[1].read_text(encoding="utf-8"), "<second />"
    )

  def test_invoke_invalid_kwargs(self) -> None:
    probe = DumpUiTreeProbe()
    run = self.mock_run("/results/dump_ui_tree")
    context = DumpUiTreeProbeContext(probe, run)

    with self.assertRaisesRegex(
      RuntimeError, "Got unexpected keyword arguments"
    ):
      context.invoke(
        info_stack=("test",), timeout=timedelta(seconds=1), unknown=123
      )

    with self.assertRaises(argparse.ArgumentTypeError):
      context.invoke(
        info_stack=("test",), timeout=timedelta(seconds=1), suffix=""
      )

    with self.assertRaises(argparse.ArgumentTypeError):
      context.invoke(
        info_stack=("test",), timeout=timedelta(seconds=1), compressed="maybe"
      )

  def test_stop_dumps_on_failure_fallback(self) -> None:
    probe = DumpUiTreeProbe()
    run = self.mock_run("/results/dump_ui_tree")
    run.is_success = False
    run.browser_platform.dump_ui_tree.return_value = "<failure />"

    context = DumpUiTreeProbeContext(probe, run)
    context.start()
    run.browser_platform.dump_ui_tree.assert_not_called()
    context.stop()

    run.browser_platform.dump_ui_tree.assert_called_once_with(compressed=False)
    result = context.teardown()
    self.assertIsInstance(result, LocalProbeResult)
    self.assertEqual(result.file.name, "failure.xml")
    self.assertEqual(result.file.read_text(encoding="utf-8"), "<failure />")

  def test_stop_skips_not_implemented_on_failure(self) -> None:
    probe = DumpUiTreeProbe()
    run = self.mock_run("/results/dump_ui_tree")
    run.is_success = False
    run.browser_platform.dump_ui_tree.side_effect = NotImplementedError(
      "unsupported"
    )

    context = DumpUiTreeProbeContext(probe, run)
    context.start()
    context.stop()

    run.browser_platform.dump_ui_tree.assert_called_once_with(compressed=False)
    result = context.teardown()
    self.assertIsInstance(result, EmptyProbeResult)

  def test_invoke_failure_prevents_duplicate_dump_in_stop(self) -> None:
    probe = DumpUiTreeProbe()
    run = self.mock_run("/results/dump_ui_tree")
    run.is_success = False
    run.browser_platform.dump_ui_tree.return_value = "<failure />"

    context = DumpUiTreeProbeContext(probe, run)
    context.invoke(
      info_stack=("playback_0", "failure"),
      timeout=timedelta(seconds=1),
      suffix="failure",
    )
    context.stop()

    run.browser_platform.dump_ui_tree.assert_called_once_with(compressed=False)
    result = context.teardown()
    self.assertIsInstance(result, LocalProbeResult)
    self.assertEqual(result.file.name, "playback_0_failure_failure.xml")

  def test_invoke_failure_exception_does_not_retry_in_stop(self) -> None:
    probe = DumpUiTreeProbe()
    run = self.mock_run("/results/dump_ui_tree")
    run.is_success = False
    run.browser_platform.dump_ui_tree.side_effect = RuntimeError("adb failure")

    context = DumpUiTreeProbeContext(probe, run)
    with self.assertRaisesRegex(RuntimeError, "adb failure"):
      context.invoke(
        info_stack=("playback_0", "failure"),
        timeout=timedelta(seconds=1),
        suffix="failure",
      )

    context.stop()
    run.browser_platform.dump_ui_tree.assert_called_once()
    result = context.teardown()
    self.assertIsInstance(result, EmptyProbeResult)

  def test_invoke_and_failure_dump_both_saved(self) -> None:
    probe = DumpUiTreeProbe()
    run = self.mock_run("/results/dump_ui_tree")
    run.is_success = False
    run.browser_platform.dump_ui_tree.side_effect = [
      "<action_xml />",
      "<failure_xml />",
    ]

    context = DumpUiTreeProbeContext(probe, run)
    context.invoke(
      info_stack=("block_0", "action_0"),
      timeout=timedelta(seconds=1),
      suffix="checkpoint",
    )
    context.stop()

    self.assertEqual(run.browser_platform.dump_ui_tree.call_count, 2)
    result = context.teardown()
    self.assertIsInstance(result, LocalProbeResult)
    self.assertEqual(
      [f.name for f in result.file_list],
      ["block_0_action_0_checkpoint.xml", "failure.xml"],
    )


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
