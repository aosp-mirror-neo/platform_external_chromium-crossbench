# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import contextlib
import datetime as dt
import pathlib
import unittest
from typing import TYPE_CHECKING, Any, cast, get_type_hints
from unittest import mock
from unittest.mock import MagicMock, call

from crossbench.action_runner.action.click import ClickAction
from crossbench.action_runner.action.close_all_apps import CloseAllAppsAction
from crossbench.action_runner.action.close_app import CloseAppAction
from crossbench.action_runner.action.enums import ButtonClick, ScrollMode
from crossbench.action_runner.action.launch_app import LaunchAppAction
from crossbench.action_runner.action.mouse_move import MouseMoveAction
from crossbench.action_runner.action.position import (
  PositionConfig,
  SelectorConfig,
)
from crossbench.action_runner.action.probe import ProbeAction
from crossbench.action_runner.action.raw_input import RawInputAction
from crossbench.action_runner.action.rotate import RotateAction, ScreenRotation
from crossbench.action_runner.action.scroll import ScrollAction
from crossbench.action_runner.action.start_browser import StartBrowserAction
from crossbench.action_runner.action.swipe import SwipeAction
from crossbench.action_runner.action.text_input import TextInputAction
from crossbench.action_runner.action_runner import (
  SCRIPTS_DIR,
  ActionRunner,
  ElementRectResult,
  SelectElementResult,
)
from crossbench.action_runner.display_rectangle import DisplayRectangle
from crossbench.action_runner.element_not_found_error import (
  ElementNotFoundError,
)
from crossbench.action_runner.input_events import (
  DEFAULT_CLICK_DURATION,
  InputEvent,
  KeyEvent,
  MouseButtonEvent,
  MouseMoveEvent,
  TouchEvent,
  WaitEvent,
)
from crossbench.action_runner.virtual_device.touchscreen import (
  TouchscreenVirtualDeviceConfig,
)
from crossbench.benchmarks.loading.config.blocks import ActionBlock
from crossbench.benchmarks.loading.input_source import InputSource
from crossbench.benchmarks.loading.page.interactive import InteractivePage
from crossbench.benchmarks.loading.point import Point
from crossbench.browsers.settings import Settings
from crossbench.exception import MultiException
from crossbench.flags.base import Flags
from crossbench.probes.downloads import (
  DownloadsProbe,
  FileWatchDownloadsProbeContext,
)
from crossbench.probes.dump_html import DumpHtmlProbe
from crossbench.probes.dump_ui_tree import DumpUiTreeProbe
from crossbench.probes.meminfo import MeminfoProbe
from crossbench.probes.screenshot import ScreenshotProbe
from crossbench.probes.shell import ShellProbe
from crossbench.runner.groups.session import BrowserSessionRunGroup
from crossbench.runner.run import Run
from tests import test_helper
from tests.crossbench.action_runner.action_runner_test_case import (
  ActionRunnerTestCase,
)
from tests.crossbench.mock_browser import JsInvocation, MockChromeStable
from tests.crossbench.mock_helper import LinuxMockPlatform
from tests.crossbench.runner.helper import MockRun, MockRunner

if TYPE_CHECKING:
  from collections.abc import Iterator

  from crossbench.probes.probe import Probe, ProbeContext


class MockActionRunner(ActionRunner):
  def __init__(self, run: Run) -> None:
    super().__init__(run)
    self.click_js: MagicMock = MagicMock(name="Mock click_js")


class BaseActionRunnerTestCase(unittest.TestCase):
  def test_click_attempts_first_success(self):
    mock_run = MagicMock(name="Mock Run")
    mock_action_runner = MockActionRunner(mock_run)

    config_dict = {"action": "click", "selector": "#button", "attempts": 3}
    action = ClickAction.config_parser().parse(config_dict)

    mock_action_runner.click_js.side_effect = [None]

    mock_action_runner.click(action)

    mock_action_runner.click_js.assert_called_once_with(action)

  def test_click_attempts_last_success(self):
    mock_run = MagicMock(name="Mock Run")
    mock_action_runner = MockActionRunner(mock_run)

    config_dict = {"action": "click", "selector": "#button", "attempts": 3}
    action = ClickAction.config_parser().parse(config_dict)

    mock_action_runner.click_js.side_effect = [
      Exception("fail first"),
      Exception("and second"),
      None,
    ]

    mock_action_runner.click(action)

    mock_action_runner.click_js.assert_has_calls(
      [
        call(action),
        call(action),
        call(action),
      ]
    )

  def test_click_attempts_fail(self):
    mock_run = MagicMock(name="Mock Run")
    mock_action_runner = MockActionRunner(mock_run)

    config_dict = {"action": "click", "selector": "#button", "attempts": 3}
    action = ClickAction.config_parser().parse(config_dict)

    class TestException(Exception):
      pass

    mock_action_runner.click_js.side_effect = [
      TestException("fail first"),
      TestException("and second"),
      TestException("and third"),
    ]

    with self.assertRaises(TestException):
      mock_action_runner.click(action)

    mock_action_runner.click_js.assert_has_calls(
      [
        call(action),
        call(action),
        call(action),
      ]
    )

  def test_wait_for_element_impl_str_selector(self):
    mock_run = MagicMock(name="Mock Run")
    action_runner = ActionRunner(mock_run)
    mock_actions = MagicMock(name="Mock Actions")
    mock_actions.wait_js_condition.side_effect = TimeoutError(
      "Element timed out"
    )

    # Default required for str is True
    with self.assertRaises(TimeoutError):
      action_runner.wait_for_element_impl(
        mock_actions, selector="#target", timeout=dt.timedelta(seconds=5)
      )

    # Explicit required=False for str does not raise
    action_runner.wait_for_element_impl(
      mock_actions,
      selector="#target",
      timeout=dt.timedelta(seconds=5),
      required=False,
    )

  def test_wait_for_selector_impl(self):
    mock_run = MagicMock(name="Mock Run")
    action_runner = ActionRunner(mock_run)
    mock_actions = MagicMock(name="Mock Actions")

    selector_config = SelectorConfig(
      selector="#target", scroll_into_view=True, required=False, wait=True
    )
    action_runner._wait_for_selector_impl(
      mock_actions, selector=selector_config, timeout=dt.timedelta(seconds=5)
    )

    mock_actions.wait_js_condition.assert_called_once()
    args, kwargs = mock_actions.wait_js_condition.call_args
    self.assertEqual(
      kwargs["arguments"],
      (
        {
          "selector": "#target",
          "scrollIntoView": True,
          "checkRect": False,
        },
      ),
    )
    self.assertEqual(kwargs["timeout"], dt.timedelta(seconds=5))

  def test_wait_for_selector_impl_no_wait(self):
    mock_run = MagicMock(name="Mock Run")
    action_runner = ActionRunner(mock_run)
    mock_actions = MagicMock(name="Mock Actions")

    selector_config = SelectorConfig(
      selector="#target", scroll_into_view=True, required=True, wait=False
    )
    action_runner._wait_for_selector_impl(
      mock_actions, selector=selector_config, timeout=dt.timedelta(seconds=5)
    )

    mock_actions.wait_js_condition.assert_not_called()

  def test_wait_for_selector_impl_timeout_required_false(self):
    mock_run = MagicMock(name="Mock Run")
    action_runner = ActionRunner(mock_run)
    mock_actions = MagicMock(name="Mock Actions")
    mock_actions.wait_js_condition.side_effect = TimeoutError(
      "Element timed out"
    )

    selector_config = SelectorConfig(
      selector="#target", scroll_into_view=False, required=False, wait=True
    )
    # Should not raise TimeoutError because required=False
    action_runner._wait_for_selector_impl(
      mock_actions, selector=selector_config, timeout=dt.timedelta(seconds=5)
    )

  def test_wait_for_selector_impl_timeout_required_true(self):
    mock_run = MagicMock(name="Mock Run")
    action_runner = ActionRunner(mock_run)
    mock_actions = MagicMock(name="Mock Actions")
    mock_actions.wait_js_condition.side_effect = TimeoutError(
      "Element timed out"
    )

    selector_config = SelectorConfig(
      selector="#target", scroll_into_view=False, required=True, wait=True
    )
    with self.assertRaises(TimeoutError):
      action_runner._wait_for_selector_impl(
        mock_actions, selector=selector_config, timeout=dt.timedelta(seconds=5)
      )


class DefaultActionRunnerTestCase(ActionRunnerTestCase):
  def set_up_with_probe(
    self,
    probe: Probe,
    probe_context_cls: type[ProbeContext] | None = None,
    probe_context_args: dict[str, Any] | None = None,
  ) -> None:
    self.fs.create_file(
      "/usr/bin/google-chrome", contents="definitely a browser"
    )

    self.root_dir = pathlib.Path()
    self.platform = LinuxMockPlatform()
    self.browser = MockChromeStable(
      "mock browser", settings=Settings(platform=self.platform)
    )
    self.probe = probe
    self.runner = MockRunner(probes=[self.probe])
    self.root_dir = pathlib.Path()
    self.session = BrowserSessionRunGroup(
      self.runner.env,
      self.runner.probes,
      self.browser,
      Flags(),
      1,
      self.root_dir,
      True,
      True,
    )
    self.mock_run: Any = MockRun(
      self.runner,
      self.session,
      "run 1",
      probe=self.probe,
    )
    self.action_runner = ActionRunner(self.mock_run)
    self.mock_run.action_runner = self.action_runner

    if not probe_context_cls:
      self.probe_context = self.probe.create_context(cast(Run, self.mock_run))
    else:
      self.probe_context = probe_context_cls(
        self.probe,
        cast(Run, self.mock_run),
        **(probe_context_args if probe_context_args else {}),
      )

    self.mock_run.set_probe_context(self.probe_context)

  def test_probe_action_unsupported_probe(self):
    self.set_up_with_probe(ShellProbe(stop_cmd=("stop",)))
    action_block = ActionBlock(actions=(ProbeAction.create(probe="shell"),))

    with self.assertRaisesRegex(
      MultiException, "Invoke not implemented for probe"
    ):
      self.action_runner.run_block(action_block)

  def test_probe_action_screenshot(self):
    self.set_up_with_probe(ScreenshotProbe())
    action_block = ActionBlock(
      actions=(ProbeAction.create(probe="screenshot"),)
    )
    self.action_runner.run_block(action_block)
    self.assertEqual(len(self.platform.screenshots), 1)

  def test_probe_action_wait_for_download_missing_pattern(self):
    self.set_up_with_probe(
      DownloadsProbe(),
      FileWatchDownloadsProbeContext,
      {"downloads_dir": "/Downloads"},
    )
    action_block = ActionBlock(actions=(ProbeAction.create(probe="downloads"),))

    with self.assertRaisesRegex(MultiException, "pattern"):
      self.action_runner.run_block(action_block)

  def test_probe_action_wait_for_download(self):
    downloads_dir = pathlib.Path("/Downloads")
    downloads_dir.mkdir()
    self.set_up_with_probe(
      DownloadsProbe(),
      FileWatchDownloadsProbeContext,
      {"downloads_dir": downloads_dir},
    )
    action_block = ActionBlock(
      actions=(
        ProbeAction.create(probe="downloads", kwargs={"pattern": "a_download"}),
      )
    )

    with self.assertRaisesRegex(MultiException, "Waited for"):
      self.action_runner.run_block(action_block)

  def test_probe_action_meminfo_no_kwargs(self):
    self.set_up_with_probe(MeminfoProbe())
    action_block = ActionBlock(actions=(ProbeAction.create(probe="meminfo"),))

    self.action_runner.run_block(action_block)
    self.assertEqual(self.browser.performance_marks[-1], "crossbench-meminfo")

  def test_probe_action_meminfo_all_kwargs(self):
    self.set_up_with_probe(MeminfoProbe())
    action_block = ActionBlock(
      actions=(
        ProbeAction.create(
          probe="meminfo",
          kwargs={
            "browser": False,
            "system": False,
            "packages": [],
            "title": "",
          },
        ),
      )
    )

    self.action_runner.run_block(action_block)
    self.assertEqual(self.browser.performance_marks[-1], "crossbench-meminfo")

  def test_probe_action_dump_html(self):
    self.set_up_with_probe(DumpHtmlProbe())
    action_block = ActionBlock(actions=(ProbeAction.create(probe="dump_html"),))
    self.browser.set_default_js_return(True)
    self.action_runner.run_block(action_block)
    self.assertEqual(
      self.browser.invoked_js[-1].script,
      "return document.children[0].outerHTML",
    )

  def test_probe_action_dump_ui_tree(self) -> None:
    self.set_up_with_probe(DumpUiTreeProbe())
    self.platform.use_fs = True
    action_block = ActionBlock(
      actions=(
        ProbeAction.create(probe="dump_ui_tree", kwargs={"suffix": "step"}),
      )
    )
    with mock.patch.object(
      self.platform, "dump_ui_tree", return_value="<hierarchy />"
    ) as mock_dump_ui_tree:
      self.action_runner.run_block(action_block)
    mock_dump_ui_tree.assert_called_once_with(compressed=False)
    result = self.probe_context.teardown()
    self.assertEqual(result.file.read_text(encoding="utf-8"), "<hierarchy />")

  def test_create_failure_artifacts_dump_ui_tree(self) -> None:
    self.set_up_with_probe(DumpUiTreeProbe())
    self.platform.use_fs = True
    page = InteractivePage(
      "test_page",
      blocks=(
        ActionBlock(actions=(ProbeAction.create(probe="dump_ui_tree"),)),
      ),
    )
    self.mock_run.get_probe_context = mock.MagicMock(
      side_effect=lambda cls: (
        self.probe_context if cls is DumpUiTreeProbe else None
      )
    )
    with (
      self.action_runner.info_stack_annotate("playback_0"),
      self.action_runner.info_stack_annotate("failure"),
      mock.patch.object(
        self.platform, "dump_ui_tree", return_value="<hierarchy />"
      ) as mock_dump_ui_tree,
    ):
      page.create_failure_artifacts(cast(Run, self.mock_run), "failure")
    mock_dump_ui_tree.assert_called_once_with(compressed=False)
    self.mock_run.is_success = False
    self.probe_context.stop()
    mock_dump_ui_tree.assert_called_once()
    result = self.probe_context.teardown()
    self.assertEqual(len(result.file_list), 1)
    self.assertEqual(result.file.name, "playback_0_failure_failure.xml")

  def test_create_failure_artifacts_without_dump_ui_tree_probe(self) -> None:
    self.set_up_with_probe(DumpHtmlProbe())
    page = InteractivePage(
      "test_page",
      blocks=(ActionBlock(actions=(ProbeAction.create(probe="dump_html"),)),),
    )
    self.mock_run.get_probe_context = mock.MagicMock(return_value=None)
    with mock.patch.object(self.platform, "dump_ui_tree") as mock_dump_ui_tree:
      page.create_failure_artifacts(cast(Run, self.mock_run), "failure")
    mock_dump_ui_tree.assert_not_called()

  def test_create_failure_artifacts_dump_ui_tree_not_implemented_skipped(
    self,
  ) -> None:
    self.set_up_with_probe(DumpUiTreeProbe())
    page = InteractivePage(
      "test_page",
      blocks=(
        ActionBlock(actions=(ProbeAction.create(probe="dump_ui_tree"),)),
      ),
    )
    self.mock_run.get_probe_context = mock.MagicMock(
      side_effect=lambda cls: (
        self.probe_context if cls is DumpUiTreeProbe else None
      )
    )
    with (
      self.action_runner.info_stack_annotate("playback_0"),
      self.action_runner.info_stack_annotate("failure"),
      mock.patch.object(
        self.platform,
        "dump_ui_tree",
        side_effect=NotImplementedError("unsupported"),
      ) as mock_dump_ui_tree,
      self.assertNoLogs(level="ERROR"),
    ):
      page.create_failure_artifacts(cast(Run, self.mock_run), "failure")
    self.mock_run.is_success = False
    self.probe_context.stop()
    mock_dump_ui_tree.assert_called_once()

  def test_create_failure_artifacts_dump_ui_tree_error_logged(self) -> None:
    self.set_up_with_probe(DumpUiTreeProbe())
    page = InteractivePage(
      "test_page",
      blocks=(
        ActionBlock(actions=(ProbeAction.create(probe="dump_ui_tree"),)),
      ),
    )
    self.mock_run.get_probe_context = mock.MagicMock(
      side_effect=lambda cls: (
        self.probe_context if cls is DumpUiTreeProbe else None
      )
    )
    with (
      self.action_runner.info_stack_annotate("playback_0"),
      self.action_runner.info_stack_annotate("failure"),
      mock.patch.object(
        self.platform,
        "dump_ui_tree",
        side_effect=RuntimeError("uiautomator crash"),
      ) as mock_dump_ui_tree,
      self.assertLogs(level="ERROR") as logs,
    ):
      page.create_failure_artifacts(cast(Run, self.mock_run), "failure")
    self.assertTrue(
      any("Failed to dump UI tree on failure" in msg for msg in logs.output)
    )
    self.mock_run.is_success = False
    self.probe_context.stop()
    mock_dump_ui_tree.assert_called_once()


class ActionRunnerInputTestCase(ActionRunnerTestCase):
  _NO_ELEMENT_JS_RESULT: JsInvocation = JsInvocation(
    result={
      "count": 0,
      "scrollTop": 0,
      "device_pixel_ratio": 1,
      "window_outer_width": 1920,
      "window_outer_height": 1080,
      "window_inner_width": 1920,
      "window_inner_height": 1080,
      "screen_width": 1920,
      "screen_height": 1080,
      "screen_avail_width": 1920,
      "screen_avail_height": 1080,
      "window_offset_x": 0,
      "window_offset_y": 0,
      "element_rect": None,
    }
  )

  _FOUND_ELEMENT_JS_RESULT: JsInvocation = JsInvocation(
    result={
      "count": 1,
      "scrollTop": 0,
      "device_pixel_ratio": 1,
      "window_outer_width": 1920,
      "window_outer_height": 1080,
      "window_inner_width": 1920,
      "window_inner_height": 1080,
      "screen_width": 1920,
      "screen_height": 1080,
      "screen_avail_width": 1920,
      "screen_avail_height": 1080,
      "window_offset_x": 0,
      "window_offset_y": 0,
      "element_rect": {
        "left": 100,
        "top": 200,
        "width": 50,
        "height": 40,
      },
    }
  )

  def setUp(self) -> None:
    super().setUp()
    self.platform = LinuxMockPlatform()
    self.fs.create_file("/usr/bin/google-chrome", contents="chrome_mock")
    self.browser = MockChromeStable(
      "mock browser", settings=Settings(platform=self.platform)
    )
    self.runner = MockRunner()
    self.session = BrowserSessionRunGroup(
      self.runner.env,
      self.runner.probes,
      self.browser,
      Flags(),
      1,
      pathlib.Path(),
      True,
      True,
    )
    self.mock_run = MockRun(self.runner, self.session, "run 1")
    self.action_runner = ActionRunner(self.mock_run)
    self.mock_run.action_runner = self.action_runner

    # Mock inject_input_events on the existing platform directly
    self.inject_events_mock = mock.MagicMock()
    self.action_runner.browser_platform.inject_input_events = (
      self.inject_events_mock
    )

  def run_action(self, action) -> None:
    action.run_with(self.action_runner)

  def assert_input_events_injected(
    self,
    expected_events: list[InputEvent],
    expected_device_name: str | None = None,
  ) -> None:
    self.inject_events_mock.assert_called_once()
    actual_device_name = self.inject_events_mock.call_args[0][0]
    actual_events = self.inject_events_mock.call_args[0][1]
    if expected_device_name is None:
      if isinstance(expected_events[0], KeyEvent):
        expected_device_name = "default_keyboard"
      elif isinstance(expected_events[0], TouchEvent):
        expected_device_name = "default_touchscreen"
      else:
        expected_device_name = "default_mouse"
    self.assertEqual(actual_device_name, expected_device_name)
    self.assertSequenceEqual(actual_events, expected_events)

  def test_text_input_text_zero_duration(self) -> None:
    text_input_action = TextInputAction.create(
      InputSource.KEYBOARD, text="a", duration=dt.timedelta()
    )
    self.run_action(text_input_action)

    self.assert_input_events_injected(
      [KeyEvent("KeyA", is_down=True), KeyEvent("KeyA", is_down=False)]
    )

  def test_text_input_text_shift_modifier(self) -> None:
    text_input_action = TextInputAction.create(
      InputSource.KEYBOARD, text="A", duration=dt.timedelta()
    )
    self.run_action(text_input_action)

    self.assert_input_events_injected(
      [
        KeyEvent("ShiftLeft", is_down=True),
        KeyEvent("KeyA", is_down=True),
        KeyEvent("KeyA", is_down=False),
        KeyEvent("ShiftLeft", is_down=False),
      ]
    )

  def test_text_input_text_with_duration(self) -> None:
    # 2 seconds total for an action of length 4 ("abcd").
    # Each char has weight 10 (4 hold, 6 gap) -> 200ms hold, 300ms gap.
    text_input_action = TextInputAction.create(
      InputSource.KEYBOARD, text="abcd", duration=dt.timedelta(seconds=2)
    )
    self.run_action(text_input_action)

    self.assert_input_events_injected(
      [
        KeyEvent("KeyA", is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=200)),
        KeyEvent("KeyA", is_down=False),
        WaitEvent(duration=dt.timedelta(milliseconds=300)),
        KeyEvent("KeyB", is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=200)),
        KeyEvent("KeyB", is_down=False),
        WaitEvent(duration=dt.timedelta(milliseconds=300)),
        KeyEvent("KeyC", is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=200)),
        KeyEvent("KeyC", is_down=False),
        WaitEvent(duration=dt.timedelta(milliseconds=300)),
        KeyEvent("KeyD", is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=200)),
        KeyEvent("KeyD", is_down=False),
        WaitEvent(duration=dt.timedelta(milliseconds=300)),
      ]
    )

  def test_text_input_text_shift_with_duration(self) -> None:
    text_input_action = TextInputAction.create(
      InputSource.KEYBOARD, text="A", duration=dt.timedelta(milliseconds=100)
    )
    self.run_action(text_input_action)

    self.assert_input_events_injected(
      [
        KeyEvent("ShiftLeft", is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=10)),
        KeyEvent("KeyA", is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=30)),
        KeyEvent("KeyA", is_down=False),
        WaitEvent(duration=dt.timedelta(milliseconds=10)),
        KeyEvent("ShiftLeft", is_down=False),
        WaitEvent(duration=dt.timedelta(milliseconds=50)),
      ]
    )

  def test_text_input_keyevent_zero_duration(self) -> None:
    text_input_action = TextInputAction.create(
      InputSource.KEYBOARD, keyevent="Enter", duration=dt.timedelta()
    )
    self.run_action(text_input_action)

    self.assert_input_events_injected(
      [KeyEvent("Enter", is_down=True), KeyEvent("Enter", is_down=False)]
    )

  def test_text_input_keyevent_with_duration(self) -> None:
    text_input_action = TextInputAction.create(
      InputSource.KEYBOARD, keyevent="Enter", duration=dt.timedelta(seconds=1)
    )
    self.run_action(text_input_action)

    self.assert_input_events_injected(
      [
        KeyEvent("Enter", is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=400)),
        KeyEvent("Enter", is_down=False),
        WaitEvent(duration=dt.timedelta(milliseconds=600)),
      ]
    )

  def test_text_input_text_repeat(self) -> None:
    text_input_action = TextInputAction.create(
      InputSource.KEYBOARD, text="ab", repeat=2, duration=dt.timedelta()
    )
    self.run_action(text_input_action)

    self.assert_input_events_injected(
      [
        KeyEvent("KeyA", is_down=True),
        KeyEvent("KeyA", is_down=False),
        KeyEvent("KeyB", is_down=True),
        KeyEvent("KeyB", is_down=False),
        KeyEvent("KeyA", is_down=True),
        KeyEvent("KeyA", is_down=False),
        KeyEvent("KeyB", is_down=True),
        KeyEvent("KeyB", is_down=False),
      ]
    )

  def test_text_input_keyevent_repeat(self) -> None:
    text_input_action = TextInputAction.create(
      InputSource.KEYBOARD,
      keyevent="Backspace",
      repeat=3,
      duration=dt.timedelta(milliseconds=300),
    )
    self.run_action(text_input_action)

    self.assert_input_events_injected(
      [
        KeyEvent("Backspace", is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=40)),
        KeyEvent("Backspace", is_down=False),
        WaitEvent(duration=dt.timedelta(milliseconds=60)),
        KeyEvent("Backspace", is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=40)),
        KeyEvent("Backspace", is_down=False),
        WaitEvent(duration=dt.timedelta(milliseconds=60)),
        KeyEvent("Backspace", is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=40)),
        KeyEvent("Backspace", is_down=False),
        WaitEvent(duration=dt.timedelta(milliseconds=60)),
      ]
    )

  def test_text_input_with_source_device(self) -> None:
    text_input_action = TextInputAction.create(
      InputSource.KEYBOARD,
      duration=dt.timedelta(),
      text="a",
      source_device="my_custom_keyboard",
    )
    self.run_action(text_input_action)

    self.assert_input_events_injected(
      [KeyEvent("KeyA", is_down=True), KeyEvent("KeyA", is_down=False)],
      expected_device_name="my_custom_keyboard",
    )

  def test_text_input_driver_zero_duration(self) -> None:
    text_input_action = TextInputAction.create(
      InputSource.DRIVER, text="ab", repeat=2
    )
    with mock.patch.object(self.browser, "trusted_text_input") as input_mock:
      self.run_action(text_input_action)

    input_mock.assert_called_once_with("abab")
    self.assertListEqual(self.runner.mock_waits, [])
    self.inject_events_mock.assert_not_called()

  def test_text_input_driver_with_duration(self) -> None:
    text_input_action = TextInputAction.create(
      InputSource.DRIVER, text="ab", repeat=2, duration=dt.timedelta(seconds=2)
    )
    with mock.patch.object(self.browser, "trusted_text_input") as input_mock:
      self.run_action(text_input_action)

    self.assertSequenceEqual(
      input_mock.call_args_list, [call(char) for char in "abab"]
    )
    # Each of the 4 characters gets an equal 500ms share of the duration.
    self.assertEqual(len(self.runner.mock_waits), 4)
    for mock_wait in self.runner.mock_waits:
      self.assertTrue(mock_wait.absolute_time)
      self.assertAlmostEqual(mock_wait.time, 0.5, delta=0.1)
    self.inject_events_mock.assert_not_called()

  def test_text_input_driver_unsupported_browser(self) -> None:
    text_input_action = TextInputAction.create(InputSource.DRIVER, text="a")
    with self.assertRaisesRegex(NotImplementedError, "Trusted text input"):
      self.run_action(text_input_action)

  def test_click_touch_coordinates_default_duration(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH, position=PositionConfig.from_coordinates(x=50, y=60)
    )
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        TouchEvent(Point(50, 60), is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        TouchEvent(Point(50, 60), is_down=False),
      ]
    )

  def test_click_touch_coordinates_with_duration(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_coordinates(x=50, y=60),
      duration=dt.timedelta(milliseconds=150),
    )
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        TouchEvent(Point(50, 60), is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=150)),
        TouchEvent(Point(50, 60), is_down=False),
      ]
    )

  def test_click_touch_coordinates_with_source_device(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_coordinates(x=50, y=60),
      source_device="my_touch_device",
    )
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        TouchEvent(Point(50, 60), is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        TouchEvent(Point(50, 60), is_down=False),
      ],
      expected_device_name="my_touch_device",
    )

  def test_click_touch_selector_success(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_selector(
        selector="div#submit", required=True
      ),
    )
    self.browser.expect_js(expected_js=self._FOUND_ELEMENT_JS_RESULT)
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        TouchEvent(Point(125, 220), is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        TouchEvent(Point(125, 220), is_down=False),
      ]
    )

  def test_click_touch_selector_with_wait(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_selector(
        selector="div#submit", required=True, wait=True
      ),
    )
    self.browser.expect_js(expected_js=JsInvocation(result={"count": 1}))
    self.browser.expect_js(expected_js=self._FOUND_ELEMENT_JS_RESULT)
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        TouchEvent(Point(125, 220), is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        TouchEvent(Point(125, 220), is_down=False),
      ]
    )

  def test_click_touch_selector_non_existent_required_raises(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_selector(
        selector="div#missing", required=True
      ),
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)

    with self.assertRaisesRegex(ElementNotFoundError, "div#missing"):
      self.run_action(click_action)

    self.inject_events_mock.assert_not_called()

  def test_click_touch_selector_non_required_success(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_selector(
        selector="div#missing", required=False
      ),
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.run_action(click_action)

    self.inject_events_mock.assert_not_called()

  def test_click_touch_with_verify(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_coordinates(x=10, y=20),
      verify="#success",
    )
    self.browser.expect_js(expected_js=JsInvocation(result={"count": 1}))
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        TouchEvent(Point(10, 20), is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        TouchEvent(Point(10, 20), is_down=False),
      ]
    )

  def test_click_mouse_coordinates_default_duration(self) -> None:
    click_action = ClickAction.create(
      InputSource.MOUSE, position=PositionConfig.from_coordinates(x=50, y=60)
    )
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(50, 60)),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
      ]
    )

  def test_click_mouse_coordinates_with_duration(self) -> None:
    click_action = ClickAction.create(
      InputSource.MOUSE,
      position=PositionConfig.from_coordinates(x=50, y=60),
      duration=dt.timedelta(milliseconds=150),
    )
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(50, 60)),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=150)),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
      ]
    )

  def test_click_mouse_coordinates_with_source_device(self) -> None:
    click_action = ClickAction.create(
      InputSource.MOUSE,
      position=PositionConfig.from_coordinates(x=50, y=60),
      source_device="my_mouse_device",
    )
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(50, 60)),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
      ],
      expected_device_name="my_mouse_device",
    )

  def test_click_mouse_selector_success(self) -> None:
    click_action = ClickAction.create(
      InputSource.MOUSE,
      position=PositionConfig.from_selector(
        selector="div#submit", required=True
      ),
    )
    self.browser.expect_js(expected_js=self._FOUND_ELEMENT_JS_RESULT)
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(125, 220)),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
      ]
    )

  def test_click_mouse_selector_with_wait(self) -> None:
    click_action = ClickAction.create(
      InputSource.MOUSE,
      position=PositionConfig.from_selector(
        selector="div#submit", required=True, wait=True
      ),
    )
    self.browser.expect_js(expected_js=JsInvocation(result={"count": 1}))
    self.browser.expect_js(expected_js=self._FOUND_ELEMENT_JS_RESULT)
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(125, 220)),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
      ]
    )

  def test_click_mouse_selector_non_existent_required_raises(self) -> None:
    click_action = ClickAction.create(
      InputSource.MOUSE,
      position=PositionConfig.from_selector(
        selector="div#missing", required=True
      ),
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)

    with self.assertRaisesRegex(ElementNotFoundError, "div#missing"):
      self.run_action(click_action)

    self.inject_events_mock.assert_not_called()

  def test_click_mouse_selector_non_required_success(self) -> None:
    click_action = ClickAction.create(
      InputSource.MOUSE,
      position=PositionConfig.from_selector(
        selector="div#missing", required=False
      ),
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.run_action(click_action)

    self.inject_events_mock.assert_not_called()

  def test_click_mouse_with_verify(self) -> None:
    click_action = ClickAction.create(
      InputSource.MOUSE,
      position=PositionConfig.from_coordinates(x=10, y=20),
      verify="#success",
    )
    self.browser.expect_js(expected_js=JsInvocation(result={"count": 1}))
    self.run_action(click_action)

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(10, 20)),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
      ]
    )

  @contextlib.contextmanager
  def patch_get_ui_element_rect(
    self,
    return_value: DisplayRectangle | None = None,
    side_effect: Exception | None = None,
  ) -> Iterator[mock.MagicMock]:
    if return_value is None and side_effect is None:
      return_value = DisplayRectangle(Point(100, 200), 50, 40)
    with mock.patch.object(
      self.action_runner.browser_platform,
      "get_ui_element_rect",
      return_value=return_value,
      side_effect=side_effect,
    ) as mock_get_rect:
      yield mock_get_rect

  def test_click_touch_ui_selector_success(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_ui_selector(res="button_id"),
    )
    with self.patch_get_ui_element_rect() as mock_get_rect:
      self.run_action(click_action)
      mock_get_rect.assert_called_once()

    self.assert_input_events_injected(
      [
        TouchEvent(Point(125, 220), is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        TouchEvent(Point(125, 220), is_down=False),
      ]
    )

  def test_click_mouse_ui_selector_success(self) -> None:
    click_action = ClickAction.create(
      InputSource.MOUSE,
      position=PositionConfig.from_ui_selector(res="button_id"),
    )
    with self.patch_get_ui_element_rect() as mock_get_rect:
      self.run_action(click_action)
      mock_get_rect.assert_called_once()

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(125, 220)),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
      ]
    )

  def test_click_touch_ui_selector_with_verify(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_ui_selector(res="button_id"),
      verify="#success",
    )
    self.browser.expect_js(expected_js=JsInvocation(result={"count": 1}))
    with self.patch_get_ui_element_rect() as mock_get_rect:
      self.run_action(click_action)
      mock_get_rect.assert_called_once()

    self.assert_input_events_injected(
      [
        TouchEvent(Point(125, 220), is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        TouchEvent(Point(125, 220), is_down=False),
      ]
    )

  def test_click_mouse_ui_selector_with_verify(self) -> None:
    click_action = ClickAction.create(
      InputSource.MOUSE,
      position=PositionConfig.from_ui_selector(res="button_id"),
      verify="#success",
    )
    self.browser.expect_js(expected_js=JsInvocation(result={"count": 1}))
    with self.patch_get_ui_element_rect() as mock_get_rect:
      self.run_action(click_action)
      mock_get_rect.assert_called_once()

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(125, 220)),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
      ]
    )

  def test_click_ui_selector_not_found_required(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_ui_selector(res="button_id", required=True),
    )
    with self.patch_get_ui_element_rect(
      side_effect=ElementNotFoundError("button_id")
    ):
      with self.assertRaises(ElementNotFoundError):
        self.run_action(click_action)
    self.inject_events_mock.assert_not_called()

  def test_click_ui_selector_not_found_optional(self) -> None:
    click_action = ClickAction.create(
      InputSource.TOUCH,
      position=PositionConfig.from_ui_selector(res="button_id", required=False),
    )
    with self.patch_get_ui_element_rect(
      side_effect=ElementNotFoundError("button_id")
    ):
      self.run_action(click_action)
    self.inject_events_mock.assert_not_called()

  _EXPECTED_50MS_SWIPE_EVENTS: tuple[InputEvent, ...] = (
    TouchEvent(Point(0, 0), is_down=True),
    WaitEvent(duration=dt.timedelta(microseconds=8333)),
    TouchEvent(Point(5, 10), is_down=True),
    WaitEvent(duration=dt.timedelta(microseconds=8333)),
    TouchEvent(Point(10, 20), is_down=True),
    WaitEvent(duration=dt.timedelta(microseconds=8334)),
    TouchEvent(Point(15, 30), is_down=True),
    WaitEvent(duration=dt.timedelta(microseconds=8333)),
    TouchEvent(Point(20, 40), is_down=True),
    WaitEvent(duration=dt.timedelta(microseconds=8333)),
    TouchEvent(Point(25, 50), is_down=True),
    WaitEvent(duration=dt.timedelta(microseconds=8334)),
    TouchEvent(Point(30, 60), is_down=True),
    TouchEvent(Point(30, 60), is_down=False),
  )

  def test_swipe_minimal_duration(self) -> None:
    swipe_action = SwipeAction.create(
      10, 20, 30, 40, duration=dt.timedelta(milliseconds=1)
    )
    self.run_action(swipe_action)

    self.assert_input_events_injected(
      [
        TouchEvent(Point(10, 20), is_down=True),
        WaitEvent(duration=dt.timedelta(microseconds=1000)),
        TouchEvent(Point(30, 40), is_down=True),
        TouchEvent(Point(30, 40), is_down=False),
      ]
    )

  def test_swipe_with_duration(self) -> None:
    # 50ms at 120Hz -> 6 steps
    swipe_action = SwipeAction.create(
      0, 0, 30, 60, duration=dt.timedelta(milliseconds=50)
    )
    self.run_action(swipe_action)

    self.assert_input_events_injected(list(self._EXPECTED_50MS_SWIPE_EVENTS))

  def test_swipe_with_source_device(self) -> None:
    swipe_action = SwipeAction.create(
      0,
      0,
      30,
      60,
      duration=dt.timedelta(milliseconds=50),
      source_device="my_touch_device",
    )
    self.run_action(swipe_action)

    self.assert_input_events_injected(
      list(self._EXPECTED_50MS_SWIPE_EVENTS),
      expected_device_name="my_touch_device",
    )

  def test_swipe_custom_polling_rate(self) -> None:
    custom_ts = TouchscreenVirtualDeviceConfig(
      name="custom_ts", polling_rate_hz=40
    )
    self.action_runner = ActionRunner(
      self.mock_run, virtual_devices=(custom_ts,)
    )
    self.action_runner.setup()
    self.mock_run.action_runner = self.action_runner

    swipe_action = SwipeAction.create(
      0,
      0,
      30,
      60,
      duration=dt.timedelta(milliseconds=50),
      source_device="custom_ts",
    )
    self.run_action(swipe_action)

    self.assert_input_events_injected(
      [
        TouchEvent(Point(0, 0), is_down=True),
        WaitEvent(duration=dt.timedelta(microseconds=25000)),
        TouchEvent(Point(15, 30), is_down=True),
        WaitEvent(duration=dt.timedelta(microseconds=25000)),
        TouchEvent(Point(30, 60), is_down=True),
        TouchEvent(Point(30, 60), is_down=False),
      ],
      expected_device_name="custom_ts",
    )

  def test_mouse_move_constant_speed_across_waypoints(self) -> None:
    # 32ms at 125Hz (default_mouse) -> 4 steps (8ms each).
    # Segment 1: (0, 0) -> (100, 0), length 100 (1 step).
    # Segment 2: (100, 0) -> (100, 300), length 300 (3 steps).
    mouse_move_action = MouseMoveAction.create(
      waypoints=(Point(0, 0), Point(100, 0), Point(100, 300)),
      duration=dt.timedelta(milliseconds=32),
    )
    self.run_action(mouse_move_action)

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(0, 0)),
        WaitEvent(duration=dt.timedelta(microseconds=8000)),
        MouseMoveEvent(Point(100, 0)),
        WaitEvent(duration=dt.timedelta(microseconds=8000)),
        MouseMoveEvent(Point(100, 100)),
        WaitEvent(duration=dt.timedelta(microseconds=8000)),
        MouseMoveEvent(Point(100, 200)),
        WaitEvent(duration=dt.timedelta(microseconds=8000)),
        MouseMoveEvent(Point(100, 300)),
      ],
      expected_device_name="default_mouse",
    )

  def test_mouse_move_single_waypoint_hover(self) -> None:
    mouse_hover_action = MouseMoveAction.create(
      waypoints=(Point(100, 200),),
      duration=dt.timedelta(milliseconds=500),
    )
    self.run_action(mouse_hover_action)

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(100, 200)),
        WaitEvent(duration=dt.timedelta(milliseconds=500)),
      ],
      expected_device_name="default_mouse",
    )

  def test_mouse_move_single_waypoint_with_button(self) -> None:
    mouse_hold_action = MouseMoveAction.create(
      waypoints=(Point(100, 200),),
      duration=dt.timedelta(milliseconds=250),
      button=ButtonClick.LEFT,
    )
    self.run_action(mouse_hold_action)

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(100, 200)),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
        WaitEvent(duration=dt.timedelta(milliseconds=250)),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
      ],
      expected_device_name="default_mouse",
    )

  def test_mouse_move_with_button_click_and_drag(self) -> None:
    mouse_drag_action = MouseMoveAction.create(
      waypoints=(Point(10, 20), Point(110, 20)),
      duration=dt.timedelta(milliseconds=16),
      button=ButtonClick.LEFT,
    )
    self.run_action(mouse_drag_action)

    self.assert_input_events_injected(
      [
        MouseMoveEvent(Point(10, 20)),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
        WaitEvent(duration=dt.timedelta(microseconds=8000)),
        MouseMoveEvent(Point(60, 20)),
        WaitEvent(duration=dt.timedelta(microseconds=8000)),
        MouseMoveEvent(Point(110, 20)),
        WaitEvent(duration=DEFAULT_CLICK_DURATION),
        MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
      ],
      expected_device_name="default_mouse",
    )

  def test_scroll_touch_window_down(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.TOUCH, distance=100, duration=dt.timedelta(milliseconds=50)
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.run_action(scroll_action)

    self.inject_events_mock.assert_called_once()
    device_name, events = self.inject_events_mock.call_args[0]
    self.assertEqual(device_name, "default_touchscreen")
    self.assertEqual(events[0], TouchEvent(Point(960, 972), is_down=True))
    self.assertEqual(events[-1], TouchEvent(Point(960, 872), is_down=False))

  def test_scroll_touch_window_up(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.TOUCH, distance=-100, duration=dt.timedelta(milliseconds=50)
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.run_action(scroll_action)

    self.inject_events_mock.assert_called_once()
    device_name, events = self.inject_events_mock.call_args[0]
    self.assertEqual(device_name, "default_touchscreen")
    self.assertEqual(events[0], TouchEvent(Point(960, 108), is_down=True))
    self.assertEqual(events[-1], TouchEvent(Point(960, 208), is_down=False))

  def test_scroll_touch_scales_by_pixel_ratio(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.TOUCH, distance=100, duration=dt.timedelta(milliseconds=50)
    )
    self.browser.expect_js(
      expected_js=JsInvocation(
        result={
          "count": 0,
          "device_pixel_ratio": 2,
          "window_outer_width": 960,
          "window_outer_height": 540,
          "window_inner_width": 960,
          "window_inner_height": 540,
          "screen_width": 960,
          "screen_height": 540,
          "screen_avail_width": 960,
          "screen_avail_height": 540,
          "window_offset_x": 0,
          "window_offset_y": 0,
          "element_rect": None,
        },
        arguments=[
          {
            "selector": None,
            "scrollIntoView": False,
          }
        ],
      )
    )
    self.run_action(scroll_action)

    self.inject_events_mock.assert_called_once()
    device_name, events = self.inject_events_mock.call_args[0]
    self.assertEqual(device_name, "default_touchscreen")
    self.assertEqual(events[0], TouchEvent(Point(960, 972), is_down=True))
    self.assertEqual(events[-1], TouchEvent(Point(960, 772), is_down=False))

  def test_scroll_touch_selector_success(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.TOUCH,
      distance=10,
      selector="div#scrollable",
      required=True,
      duration=dt.timedelta(milliseconds=50),
    )
    self.browser.expect_js(
      expected_js=JsInvocation(
        result={
          "count": 1,
          "device_pixel_ratio": 1,
          "window_outer_width": 1920,
          "window_outer_height": 1080,
          "window_inner_width": 1920,
          "window_inner_height": 1080,
          "screen_width": 1920,
          "screen_height": 1080,
          "screen_avail_width": 1920,
          "screen_avail_height": 1080,
          "window_offset_x": 0,
          "window_offset_y": 0,
          "element_rect": {
            "left": 10,
            "top": 10,
            "width": 80,
            "height": 80,
          },
        },
        arguments=[
          {
            "selector": "div#scrollable",
            "scrollIntoView": False,
          }
        ],
      )
    )
    self.run_action(scroll_action)

    self.inject_events_mock.assert_called_once()
    device_name, events = self.inject_events_mock.call_args[0]
    self.assertEqual(device_name, "default_touchscreen")
    self.assertEqual(events[0], TouchEvent(Point(50, 82), is_down=True))
    self.assertEqual(events[-1], TouchEvent(Point(50, 72), is_down=False))

  def test_scroll_touch_selector_non_existent_required_raises(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.TOUCH, distance=100, selector="div#missing", required=True
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    with self.assertRaisesRegex(ElementNotFoundError, "div#missing"):
      self.run_action(scroll_action)

  def test_scroll_touch_selector_non_required_success(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.TOUCH, distance=100, selector="div#missing", required=False
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.run_action(scroll_action)
    self.inject_events_mock.assert_not_called()

  def test_scroll_touch_chunked(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.TOUCH, distance=900, duration=dt.timedelta(milliseconds=100)
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.run_action(scroll_action)

    self.inject_events_mock.assert_called_once()
    _, events = self.inject_events_mock.call_args[0]
    first_swipe_end = events.index(TouchEvent(Point(960, 108), is_down=False))
    first_events = events[: first_swipe_end + 1]
    second_events = events[first_swipe_end + 1 :]
    self.assertEqual(first_events[0], TouchEvent(Point(960, 972), is_down=True))
    self.assertEqual(
      first_events[-1], TouchEvent(Point(960, 108), is_down=False)
    )
    self.assertEqual(
      second_events[0], TouchEvent(Point(960, 972), is_down=True)
    )
    self.assertEqual(
      second_events[-1], TouchEvent(Point(960, 936), is_down=False)
    )

  def test_scroll_touch_batched_actions(self) -> None:
    lift_duration = dt.timedelta(milliseconds=100)
    scroll_down = ScrollAction.create(
      InputSource.TOUCH,
      distance=100,
      duration=dt.timedelta(milliseconds=50),
      settle_duration=dt.timedelta(milliseconds=150),
      scroll_mode=ScrollMode.COSINE_EASING,
    )
    scroll_up = ScrollAction.create(
      InputSource.TOUCH,
      distance=-100,
      duration=dt.timedelta(milliseconds=50),
      settle_duration=dt.timedelta(milliseconds=150),
      scroll_mode=ScrollMode.COSINE_EASING,
    )
    # Viewport is queried once across the entire batched sequence.
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.action_runner.scroll(
      scroll_down, scroll_up, lift_duration=lift_duration
    )

    self.inject_events_mock.assert_called_once()
    device_name, events = self.inject_events_mock.call_args[0]
    self.assertEqual(device_name, "default_touchscreen")
    down_end = events.index(TouchEvent(Point(960, 872), is_down=False))
    self.assertEqual(events[0], TouchEvent(Point(960, 972), is_down=True))
    self.assertEqual(events[2], TouchEvent(Point(960, 965), is_down=True))
    self.assertEqual(
      events[down_end - 1], WaitEvent(duration=dt.timedelta(milliseconds=150))
    )
    self.assertEqual(events[down_end + 1], WaitEvent(duration=lift_duration))
    self.assertEqual(
      events[down_end + 2], TouchEvent(Point(960, 108), is_down=True)
    )
    self.assertEqual(
      events[-2], WaitEvent(duration=dt.timedelta(milliseconds=150))
    )
    self.assertEqual(events[-1], TouchEvent(Point(960, 208), is_down=False))

  def test_scroll_touch_batched_default_lift_duration(self) -> None:
    scroll_down = ScrollAction.create(
      InputSource.TOUCH,
      distance=100,
      duration=dt.timedelta(milliseconds=50),
    )
    scroll_up = ScrollAction.create(
      InputSource.TOUCH,
      distance=-100,
      duration=dt.timedelta(milliseconds=50),
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.action_runner.scroll(scroll_down, scroll_up)

    self.inject_events_mock.assert_called_once()
    _, events = self.inject_events_mock.call_args[0]
    down_end = events.index(TouchEvent(Point(960, 872), is_down=False))
    # With the default 0ms lift_duration, no WaitEvent is inserted between
    # consecutive gestures.
    self.assertEqual(
      events[down_end + 1], TouchEvent(Point(960, 108), is_down=True)
    )
    self.assertEqual(events[-1], TouchEvent(Point(960, 208), is_down=False))

  def test_scroll_touch_batched_mixed_required_selector_missing(self) -> None:
    optional_scroll = ScrollAction.create(
      InputSource.TOUCH, distance=100, selector="div#missing", required=False
    )
    required_scroll = ScrollAction.create(
      InputSource.TOUCH, distance=-100, selector="div#missing", required=True
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    with self.assertRaisesRegex(ElementNotFoundError, "div#missing"):
      self.action_runner.scroll(optional_scroll, required_scroll)
    self.inject_events_mock.assert_not_called()

    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.action_runner.scroll(optional_scroll, optional_scroll)
    self.inject_events_mock.assert_not_called()

  def test_scroll_touch_batched_chunked_actions(self) -> None:
    lift_duration = dt.timedelta(milliseconds=100)
    scroll_down = ScrollAction.create(
      InputSource.TOUCH, distance=900, duration=dt.timedelta(milliseconds=100)
    )
    scroll_up = ScrollAction.create(
      InputSource.TOUCH, distance=-900, duration=dt.timedelta(milliseconds=100)
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.action_runner.scroll(
      scroll_down, scroll_up, lift_duration=lift_duration
    )

    self.inject_events_mock.assert_called_once()
    _, events = self.inject_events_mock.call_args[0]
    up_indices = [
      idx
      for idx, ev in enumerate(events)
      if isinstance(ev, TouchEvent) and not ev.is_down
    ]
    self.assertEqual(len(up_indices), 4)
    self.assertEqual(
      [events[idx] for idx in up_indices],
      [
        TouchEvent(Point(960, 108), is_down=False),
        TouchEvent(Point(960, 936), is_down=False),
        TouchEvent(Point(960, 972), is_down=False),
        TouchEvent(Point(960, 144), is_down=False),
      ],
    )
    # Intra-action chunk boundaries and inter-action boundary each get one lift
    # wait, and the final gesture has no trailing lift wait.
    self.assertEqual(
      events[up_indices[0] + 1], WaitEvent(duration=lift_duration)
    )
    self.assertEqual(
      events[up_indices[0] + 2], TouchEvent(Point(960, 972), is_down=True)
    )
    self.assertEqual(
      events[up_indices[1] + 1], WaitEvent(duration=lift_duration)
    )
    self.assertEqual(
      events[up_indices[1] + 2], TouchEvent(Point(960, 108), is_down=True)
    )
    self.assertEqual(
      events[up_indices[2] + 1], WaitEvent(duration=lift_duration)
    )
    self.assertEqual(
      events[up_indices[2] + 2], TouchEvent(Point(960, 108), is_down=True)
    )
    self.assertEqual(up_indices[3], len(events) - 1)

  def test_scroll_batched_validation_errors(self) -> None:
    with self.assertRaisesRegex(ValueError, "at least one ScrollAction"):
      self.action_runner.scroll()
    with self.assertRaisesRegex(ValueError, "at least one ScrollAction"):
      self.action_runner.scroll_touch()
    with self.assertRaisesRegex(ValueError, "at least one ScrollAction"):
      self.action_runner.scroll_js()
    with self.assertRaisesRegex(ValueError, "at least one ScrollAction"):
      self.action_runner.scroll_driver()

    touch_scroll = ScrollAction.create(InputSource.TOUCH, distance=100)
    js_scroll = ScrollAction.create(InputSource.JS, distance=100)
    driver_scroll = ScrollAction.create(InputSource.DRIVER, distance=100)
    with self.assertRaisesRegex(ValueError, "same input_source"):
      self.action_runner.scroll(touch_scroll, js_scroll)

    with self.assertRaisesRegex(
      ValueError, "lift_duration cannot be used with JS"
    ):
      self.action_runner.scroll(
        js_scroll, lift_duration=dt.timedelta(milliseconds=100)
      )
    with self.assertRaisesRegex(
      ValueError, "lift_duration cannot be used with DRIVER"
    ):
      self.action_runner.scroll(
        driver_scroll, lift_duration=dt.timedelta(milliseconds=100)
      )

    selector_scroll = ScrollAction.create(
      InputSource.TOUCH, distance=100, selector="div#scrollable"
    )
    with self.assertRaisesRegex(ValueError, "share selector and source_device"):
      self.action_runner.scroll(touch_scroll, selector_scroll)

    device_scroll = ScrollAction.create(
      InputSource.TOUCH, distance=100, source_device="other_ts"
    )
    with self.assertRaisesRegex(ValueError, "share selector and source_device"):
      self.action_runner.scroll(touch_scroll, device_scroll)

  def test_scroll_touch_with_source_device(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.TOUCH,
      distance=100,
      source_device="custom_ts",
      duration=dt.timedelta(milliseconds=50),
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.run_action(scroll_action)
    self.inject_events_mock.assert_called_once()
    device_name, _ = self.inject_events_mock.call_args[0]
    self.assertEqual(device_name, "custom_ts")

  def test_raw_input_keyboard(self) -> None:
    events = (
      KeyEvent("ControlLeft", is_down=True),
      KeyEvent("KeyW", is_down=True),
      KeyEvent("KeyW", is_down=False),
      KeyEvent("ControlLeft", is_down=False),
    )
    raw_input_action = RawInputAction.create(events=events)
    self.run_action(raw_input_action)

    self.assert_input_events_injected(list(events))

  def test_raw_input_custom_source_device(self) -> None:
    events = (
      TouchEvent(Point(10, 20), is_down=True),
      TouchEvent(Point(10, 20), is_down=False),
    )
    raw_input_action = RawInputAction.create(
      events=events, source_device="custom_ts"
    )
    self.run_action(raw_input_action)

    self.assert_input_events_injected(
      list(events), expected_device_name="custom_ts"
    )

  def test_scroll_touch_settle_duration_and_scroll_mode(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.TOUCH,
      distance=100,
      duration=dt.timedelta(milliseconds=50),
      settle_duration=dt.timedelta(milliseconds=150),
      scroll_mode=ScrollMode.COSINE_EASING,
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    self.run_action(scroll_action)

    self.inject_events_mock.assert_called_once()
    _, events = self.inject_events_mock.call_args[0]
    self.assertEqual(events[0], TouchEvent(Point(960, 972), is_down=True))
    # With 120Hz over 50ms (6 steps), step 1 is at fraction 1/6.
    # Linear would be round(972 - 100 * (1/6)) = 955; cosine easing is
    # round(972 - 100 * (1 - cos(pi/6)) / 2) = round(972 - 6.6987) = 965.
    self.assertEqual(events[2], TouchEvent(Point(960, 965), is_down=True))
    self.assertEqual(
      events[-2], WaitEvent(duration=dt.timedelta(milliseconds=150))
    )
    self.assertEqual(events[-1], TouchEvent(Point(960, 872), is_down=False))

  def test_click_js_selector_success(self) -> None:
    click_action = ClickAction.create(
      InputSource.JS,
      position=PositionConfig.from_selector(
        selector="div#submit", required=True, scroll_into_view=True
      ),
    )
    self.browser.expect_js(
      expected_js=JsInvocation(
        result={"count": 1},
        arguments=[
          {
            "selector": "div#submit",
            "scrollIntoView": True,
            "click": True,
          }
        ],
      )
    )
    self.run_action(click_action)

  def test_click_js_selector_not_found_required_raises(self) -> None:
    click_action = ClickAction.create(
      InputSource.JS,
      position=PositionConfig.from_selector(
        selector="div#missing", required=True
      ),
    )
    self.browser.expect_js(expected_js=JsInvocation(result={"count": 0}))
    with self.assertRaisesRegex(ElementNotFoundError, "div#missing"):
      self.run_action(click_action)

  def test_scroll_js_window(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.JS, distance=100, duration=dt.timedelta(seconds=1)
    )
    self.browser.expect_js(
      expected_js=JsInvocation(
        result={
          "count": 1,
          "scrollTop": 50,
        },
        arguments=[
          {
            "selector": None,
          }
        ],
      )
    )
    self.browser.expect_js(
      expected_js=JsInvocation(
        result={"count": 1},
        arguments=[
          {
            "selector": None,
            "scrollTo": 150,
          }
        ],
      )
    )
    with mock.patch("crossbench.action_runner.action_runner.time") as mock_time:
      mock_time.time.side_effect = [0.0, 1.0]
      self.run_action(scroll_action)

  def test_scroll_driver_window(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.DRIVER, distance=-300, duration=dt.timedelta(seconds=2)
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    with mock.patch.object(self.browser, "trusted_scroll") as scroll_mock:
      self.run_action(scroll_action)

    scroll_mock.assert_called_once_with(
      Point(960, 540), -300, dt.timedelta(seconds=2)
    )

  def test_scroll_driver_window_empty_viewport(self) -> None:
    scroll_action = ScrollAction.create(InputSource.DRIVER, distance=200)
    for width, height in ((0, 800), (1000, 0), (-1, 800)):
      with self.subTest(width=width, height=height):
        result = dict(self._NO_ELEMENT_JS_RESULT.result)
        result["window_inner_width"] = width
        result["window_inner_height"] = height
        self.browser.expect_js(expected_js=JsInvocation(result=result))
        with mock.patch.object(self.browser, "trusted_scroll") as scroll_mock:
          self.run_action(scroll_action)
        scroll_mock.assert_not_called()

  def test_scroll_driver_selector(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.DRIVER,
      distance=200,
      selector=SelectorConfig(
        selector="div#box", scroll_into_view=True, wait=True, required=True
      ),
    )
    self.browser.expect_js(
      expected_js=JsInvocation(
        result=self._FOUND_ELEMENT_JS_RESULT.result,
        arguments=[{"selector": "div#box", "scrollIntoView": True}],
      )
    )
    with (
      mock.patch.object(
        self.action_runner, "_wait_for_selector_impl"
      ) as mock_wait,
      mock.patch.object(self.browser, "trusted_scroll") as scroll_mock,
    ):
      self.run_action(scroll_action)

    mock_wait.assert_called_once()
    # Middle of the element_rect {left: 100, top: 200, width: 50, height: 40}.
    scroll_mock.assert_called_once_with(
      Point(125, 220), 200, ScrollAction.DEFAULT_DURATION
    )

  def test_scroll_driver_selector_clipped_to_viewport(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.DRIVER, distance=200, selector="div#main"
    )
    result = dict(self._FOUND_ELEMENT_JS_RESULT.result)
    result["window_inner_width"] = 1000.5
    result["window_inner_height"] = 800.5
    result["element_rect"] = {
      "left": 0,
      "top": -1000,
      "width": 1000,
      "height": 5000,
    }
    self.browser.expect_js(expected_js=JsInvocation(result=result))
    with mock.patch.object(self.browser, "trusted_scroll") as scroll_mock:
      self.run_action(scroll_action)

    # Middle of the visible part of the element within the 1000x800 viewport.
    scroll_mock.assert_called_once_with(
      Point(500, 400), 200, ScrollAction.DEFAULT_DURATION
    )

  def test_scroll_driver_selector_edge_sliver_stays_in_viewport(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.DRIVER, distance=200, selector="div#footer"
    )
    result = dict(self._FOUND_ELEMENT_JS_RESULT.result)
    result["window_inner_width"] = 1000
    result["window_inner_height"] = 800
    # Only the top 1px row of the element is visible at the bottom edge.
    result["element_rect"] = {
      "left": 999,
      "top": 799,
      "width": 100,
      "height": 100,
    }
    self.browser.expect_js(expected_js=JsInvocation(result=result))
    with mock.patch.object(self.browser, "trusted_scroll") as scroll_mock:
      self.run_action(scroll_action)

    # Rounding would yield (1000, 800), which is out of viewport bounds.
    scroll_mock.assert_called_once_with(
      Point(999, 799), 200, ScrollAction.DEFAULT_DURATION
    )

  def test_scroll_driver_selector_non_existent_required_raises(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.DRIVER, distance=100, selector="div#missing", required=True
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    with mock.patch.object(self.browser, "trusted_scroll") as scroll_mock:
      with self.assertRaisesRegex(ElementNotFoundError, "div#missing"):
        self.run_action(scroll_action)
    scroll_mock.assert_not_called()

  def test_scroll_driver_selector_non_existent_not_required(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.DRIVER, distance=100, selector="div#missing", required=False
    )
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    with mock.patch.object(self.browser, "trusted_scroll") as scroll_mock:
      self.run_action(scroll_action)
    scroll_mock.assert_not_called()

  def test_scroll_driver_unsupported_browser(self) -> None:
    scroll_action = ScrollAction.create(InputSource.DRIVER, distance=100)
    self.browser.expect_js(expected_js=self._NO_ELEMENT_JS_RESULT)
    with self.assertRaisesRegex(NotImplementedError, "Trusted scroll"):
      self.run_action(scroll_action)

  def test_scroll_js_selector_config(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.JS,
      distance=100,
      duration=dt.timedelta(seconds=1),
      selector=SelectorConfig(
        selector="div#content", scroll_into_view=True, wait=True, required=True
      ),
    )
    self.browser.expect_js(
      expected_js=JsInvocation(
        result={
          "count": 1,
          "scrollTop": 50,
        },
        arguments=[
          {
            "selector": "div#content",
            "scrollIntoView": True,
          }
        ],
      )
    )
    self.browser.expect_js(
      expected_js=JsInvocation(
        result={"count": 1},
        arguments=[
          {
            "selector": "div#content",
            "scrollTo": 150,
          }
        ],
      )
    )
    with (
      mock.patch.object(
        self.action_runner, "_wait_for_selector_impl"
      ) as mock_wait,
      mock.patch("crossbench.action_runner.action_runner.time") as mock_time,
    ):
      mock_time.time.side_effect = [0.0, 1.0]
      self.run_action(scroll_action)
    mock_wait.assert_called_once()

  def test_scroll_js_selector_not_found_required_raises(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.JS,
      distance=100,
      duration=dt.timedelta(seconds=1),
      selector=SelectorConfig(
        selector="div#missing",
        scroll_into_view=False,
        wait=False,
        required=True,
      ),
    )
    self.browser.expect_js(expected_js=JsInvocation(result={"count": 0}))
    with self.assertRaisesRegex(ElementNotFoundError, "div#missing"):
      self.run_action(scroll_action)

  def test_scroll_js_selector_not_found_not_required_success(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.JS,
      distance=100,
      duration=dt.timedelta(seconds=1),
      selector=SelectorConfig(
        selector="div#missing",
        scroll_into_view=False,
        wait=False,
        required=False,
      ),
    )
    self.browser.expect_js(expected_js=JsInvocation(result={"count": 0}))
    self.run_action(scroll_action)

  def test_scroll_touch_selector_config_wait_and_scroll_into_view(self) -> None:
    scroll_action = ScrollAction.create(
      InputSource.TOUCH,
      distance=10,
      selector=SelectorConfig(
        selector="div#scrollable",
        scroll_into_view=True,
        wait=True,
        required=True,
      ),
      duration=dt.timedelta(milliseconds=50),
    )
    self.browser.expect_js(
      expected_js=JsInvocation(
        result={
          "count": 1,
          "device_pixel_ratio": 1,
          "window_outer_width": 1920,
          "window_outer_height": 1080,
          "window_inner_width": 1920,
          "window_inner_height": 1080,
          "screen_width": 1920,
          "screen_height": 1080,
          "screen_avail_width": 1920,
          "screen_avail_height": 1080,
          "window_offset_x": 0,
          "window_offset_y": 0,
          "element_rect": {
            "left": 10,
            "top": 10,
            "width": 80,
            "height": 80,
          },
        },
        arguments=[
          {
            "selector": "div#scrollable",
            "scrollIntoView": True,
          }
        ],
      )
    )
    with mock.patch.object(
      self.action_runner, "_wait_for_selector_impl"
    ) as mock_wait:
      self.run_action(scroll_action)
    mock_wait.assert_called_once()
    self.inject_events_mock.assert_called_once()

  def test_launch_app(self) -> None:
    launch_action = LaunchAppAction(component="com.android.settings/.Settings")
    with mock.patch.object(
      self.action_runner.browser_platform, "launch_app"
    ) as mock_launch_app:
      self.run_action(launch_action)
    mock_launch_app.assert_called_once_with(
      "com.android.settings/.Settings",
      url=None,
    )

  def test_launch_app_with_url(self) -> None:
    launch_action = LaunchAppAction(
      component="com.android.chrome/com.google.android.apps.chrome.Main",
      url="https://example.com",
    )
    with mock.patch.object(
      self.action_runner.browser_platform, "launch_app"
    ) as mock_launch_app:
      self.run_action(launch_action)
    mock_launch_app.assert_called_once_with(
      "com.android.chrome/com.google.android.apps.chrome.Main",
      url="https://example.com",
    )

  def test_rotate(self) -> None:
    rotate_action = RotateAction(rotation=ScreenRotation.DEG_90)
    with mock.patch.object(
      self.action_runner.browser_platform, "set_screen_rotation"
    ) as mock_rotate:
      self.run_action(rotate_action)
    mock_rotate.assert_called_once_with(90)

  def test_rotate_not_implemented_raises(self) -> None:
    rotate_action = RotateAction(rotation=ScreenRotation.DEG_90)
    with self.assertRaisesRegex(
      NotImplementedError, "'set_screen_rotation' is not supported"
    ):
      self.run_action(rotate_action)

  def test_launch_app_not_implemented_raises(self) -> None:
    launch_action = LaunchAppAction(component="com.android.settings/.Settings")
    with self.assertRaisesRegex(
      NotImplementedError, "'launch_app' is not supported"
    ):
      self.run_action(launch_action)

  def test_close_app(self) -> None:
    close_action = CloseAppAction(package="com.android.settings")
    with mock.patch.object(
      self.action_runner.browser_platform, "close_app"
    ) as mock_close_app:
      self.run_action(close_action)
    mock_close_app.assert_called_once_with("com.android.settings")

  def test_close_app_not_implemented_raises(self) -> None:
    close_action = CloseAppAction(package="com.android.settings")
    with self.assertRaisesRegex(
      NotImplementedError, "'close_app' is not supported"
    ):
      self.run_action(close_action)

  def test_close_all_apps_stops_running_browser(self) -> None:
    action = CloseAllAppsAction()
    self.action_runner.browser._is_running = True
    with (
      mock.patch.object(
        self.action_runner.run.browser_session,
        "stop_browser",
      ) as mock_stop_browser,
      mock.patch.object(
        self.action_runner.browser_platform,
        "close_all_apps",
      ) as mock_close_all_apps,
    ):
      self.run_action(action)
    mock_stop_browser.assert_called_once_with()
    mock_close_all_apps.assert_called_once_with()

  def test_close_all_apps_when_browser_not_running(self) -> None:
    action = CloseAllAppsAction()
    self.action_runner.browser._is_running = False
    with (
      mock.patch.object(
        self.action_runner.run.browser_session,
        "stop_browser",
      ) as mock_stop_browser,
      mock.patch.object(
        self.action_runner.browser_platform,
        "close_all_apps",
      ) as mock_close_all_apps,
    ):
      self.run_action(action)
    mock_stop_browser.assert_not_called()
    mock_close_all_apps.assert_called_once_with()

  def test_close_all_apps_not_implemented_raises(self) -> None:
    action = CloseAllAppsAction()
    self.action_runner.browser._is_running = False
    with self.assertRaisesRegex(
      NotImplementedError, "'close_all_apps' is not supported"
    ):
      self.run_action(action)

  def test_start_browser_default(self) -> None:
    action = StartBrowserAction()
    with mock.patch.object(
      self.action_runner.run.browser_session,
      "start_browser",
    ) as mock_start_browser:
      self.run_action(action)
    mock_start_browser.assert_called_once_with(())

  def test_start_browser_with_startup_urls(self) -> None:
    startup_urls = ("https://www.google.com/", "about:blank")
    action = StartBrowserAction(startup_urls=startup_urls)
    with mock.patch.object(
      self.action_runner.run.browser_session,
      "start_browser",
    ) as mock_start_browser:
      self.run_action(action)
    mock_start_browser.assert_called_once_with(startup_urls)


class ScriptsDirTestCase(unittest.TestCase):
  def test_scripts_dir_exists(self) -> None:
    self.assertTrue(SCRIPTS_DIR.is_dir())
    self.assertTrue(any(SCRIPTS_DIR.iterdir()))
    self.assertTrue((SCRIPTS_DIR / "select_element.js").is_file())

  def test_select_element_result_type_hints(self) -> None:
    expected_keys = set(get_type_hints(SelectElementResult).keys())
    self.assertEqual(
      set(ActionRunnerInputTestCase._NO_ELEMENT_JS_RESULT.result.keys()),
      expected_keys,
    )
    self.assertEqual(
      set(ActionRunnerInputTestCase._FOUND_ELEMENT_JS_RESULT.result.keys()),
      expected_keys,
    )
    expected_rect_keys = set(get_type_hints(ElementRectResult).keys())
    self.assertEqual(
      set(
        ActionRunnerInputTestCase._FOUND_ELEMENT_JS_RESULT.result[
          "element_rect"
        ].keys()
      ),
      expected_rect_keys,
    )


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
