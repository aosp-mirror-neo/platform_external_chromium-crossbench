# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import datetime as dt
import inspect
import re
import unittest
from typing import Any, Final, cast

from crossbench.action_runner.action.action import (
  ACTION_TIMEOUT,
  ACTIONS,
  Action,
)
from crossbench.action_runner.action.action_type import ActionType
from crossbench.action_runner.action.agent import (
  AgentAction,
  AgentControllerConfig,
  AgentControllerType,
  GeminiAgentControllerConfig,
)
from crossbench.action_runner.action.all import ACTIONS_TUPLE
from crossbench.action_runner.action.click import ClickAction
from crossbench.action_runner.action.close_all_apps import CloseAllAppsAction
from crossbench.action_runner.action.close_all_tabs import CloseAllTabsAction
from crossbench.action_runner.action.close_app import CloseAppAction
from crossbench.action_runner.action.close_tab import CloseTabAction
from crossbench.action_runner.action.dump_html import DumpHtmlAction
from crossbench.action_runner.action.enums import (
  ButtonClick,
  ReadyState,
  ScrollMode,
  WindowTarget,
)
from crossbench.action_runner.action.get import GetAction
from crossbench.action_runner.action.inject_new_document_script import (
  InjectNewDocumentScriptAction,
)
from crossbench.action_runner.action.js import JsAction
from crossbench.action_runner.action.launch_app import LaunchAppAction
from crossbench.action_runner.action.meminfo import MeminfoAction
from crossbench.action_runner.action.mouse_move import MouseMoveAction
from crossbench.action_runner.action.position import (
  CoordinatesConfig,
  PositionConfig,
  SelectorConfig,
)
from crossbench.action_runner.action.probe import ProbeAction
from crossbench.action_runner.action.raw_input import RawInputAction
from crossbench.action_runner.action.rotate import RotateAction
from crossbench.action_runner.action.screenshot import ScreenshotAction
from crossbench.action_runner.action.scroll import ScrollAction
from crossbench.action_runner.action.start_browser import StartBrowserAction
from crossbench.action_runner.action.stop_browser import StopBrowserAction
from crossbench.action_runner.action.swipe import SwipeAction
from crossbench.action_runner.action.switch_frame import SwitchFrameAction
from crossbench.action_runner.action.switch_tab import SwitchTabAction
from crossbench.action_runner.action.text_input import TextInputAction
from crossbench.action_runner.action.wait import WaitAction
from crossbench.action_runner.action.wait_for_condition import (
  WaitForConditionAction,
)
from crossbench.action_runner.action.wait_for_element import (
  WaitForElementAction,
)
from crossbench.action_runner.action.wait_for_ready_state import (
  WaitForReadyStateAction,
)
from crossbench.action_runner.action.wait_for_url_matches import (
  WaitForUrlMatchesAction,
)
from crossbench.action_runner.input_events import (
  INPUT_EVENTS,
  INPUT_EVENTS_TUPLE,
  InputEvent,
  InputEventType,
  KeyEvent,
  MouseButtonEvent,
  MouseMoveEvent,
  TouchEvent,
  WaitEvent,
)
from crossbench.benchmarks.loading.config.pages import PagesConfig
from crossbench.benchmarks.loading.input_source import InputSource
from crossbench.benchmarks.loading.point import Point
from crossbench.config import config_dir
from crossbench.probes.dump_html import DumpHtmlProbe
from crossbench.probes.dump_ui_tree import DumpUiTreeProbe
from crossbench.probes.js import JSProbe
from crossbench.probes.meminfo import MeminfoProbe
from crossbench.probes.screenshot import ScreenshotProbe
from tests import test_helper
from tests.crossbench.base import CrossbenchFakeFsTestCase

_MOCK_CLASS_RE: Final[re.Pattern[str]] = re.compile(r"^Mock|Mock$")


class ActionTestCase(CrossbenchFakeFsTestCase):
  def test_all_configs(self):
    actions_config_path = config_dir() / "doc/action/action.config.hjson"
    self.fs.add_real_directory(actions_config_path.parent)
    actions_test_config = PagesConfig.parse(actions_config_path)
    parsed_actions: set[ActionType] = set()
    for page in actions_test_config.pages:
      for action in page.actions():
        parsed_actions.add(action.TYPE)
    self.assertGreater(len(parsed_actions), 1)
    self.assertSetEqual(
      set(ActionType),
      parsed_actions,
      f"Missing example action config in {actions_config_path}",
    )

  def test_action_type_lookup(self):
    for action_type in ActionType:
      action_cls = ACTIONS[action_type]
      self.assertTrue(issubclass(action_cls, Action))
      # Ensure that all Action subclasses have cached config_parser for
      # efficiently parsing larger page configs with many actions:
      # - Use  @functools.cache for base classes
      # - Use  @functools.lru_cache(maxsize=1) for leaf classes
      self.assertIs(action_cls.config_parser().cls, action_cls)
      self.assertIs(
        action_cls.config_parser(),
        action_cls.config_parser(),
        f"{action_cls}: missing "
        "@functools.lru_cache decorator on config_parser() method",
      )
      self.assertIs(action_cls.TYPE, action_type)

  def _get_concrete_action_classes(self) -> list[type[Action]]:

    def all_subclasses(cls: type[Any]):
      for sub_cls in cls.__subclasses__():
        if _MOCK_CLASS_RE.search(sub_cls.__name__):
          continue
        yield from all_subclasses(sub_cls)
        if inspect.isabstract(sub_cls):
          continue
        yield sub_cls

    return list(all_subclasses(Action))

  def test_all_actions_are_frozen_dataclasses(self):
    action_classes = self._get_concrete_action_classes()
    self.assertGreater(len(action_classes), 0)
    for action_cls in action_classes:
      with self.subTest(action_cls=action_cls.__name__):
        self.assertTrue(
          dataclasses.is_dataclass(action_cls),
          f"{action_cls.__name__} must be a dataclass",
        )
        self.assertTrue(
          cast(Any, action_cls).__dataclass_params__.frozen,
          f"{action_cls.__name__} must be a frozen dataclass",
        )

  def test_all_actions_have_unique_type(self):
    action_classes = self._get_concrete_action_classes()
    seen_types: set[ActionType] = set()
    for action_cls in action_classes:
      with self.subTest(action_cls=action_cls.__name__):
        self.assertIn(
          "TYPE",
          action_cls.__dict__,
          f"{action_cls.__name__} must define a TYPE ClassVar",
        )
        action_type = action_cls.TYPE
        self.assertIsInstance(
          action_type,
          ActionType,
          f"{action_cls.__name__}.TYPE must be an ActionType enum value",
        )
        self.assertNotIn(
          action_type,
          seen_types,
          f"{action_cls.__name__}.TYPE {action_type} is already used",
        )
        seen_types.add(action_type)

  def test_all_actions_registered_in_actions_tuple(self):
    action_classes = set(self._get_concrete_action_classes())
    self.assertEqual(action_classes, set(ACTIONS_TUPLE))

  def test_input_event_type_lookup(self) -> None:
    for event_type in InputEventType:
      event_cls = INPUT_EVENTS[event_type]
      self.assertTrue(issubclass(event_cls, InputEvent))
      self.assertIs(event_cls.config_parser().cls, event_cls)
      self.assertIs(
        event_cls.config_parser(),
        event_cls.config_parser(),
        f"{event_cls}: missing "
        "@functools.lru_cache decorator on config_parser() method",
      )
      self.assertIs(event_cls.TYPE, event_type)
    self.assertEqual(set(InputEvent.__subclasses__()), set(INPUT_EVENTS_TUPLE))

  def test_parse_point(self) -> None:
    self.assertEqual(Point.parse("10,20"), Point(10, 20))
    self.assertEqual(Point.parse(" -5, 15 "), Point(-5, 15))
    self.assertEqual(Point.parse({"x": 10, "y": 20}), Point(10, 20))
    self.assertEqual(Point(10, 20).to_json(), {"x": 10, "y": 20})
    with self.assertRaises(ValueError):
      Point.parse("")
    with self.assertRaises(ValueError):
      Point.parse("10")
    with self.assertRaises(ValueError):
      Point.parse("10,20,30")
    with self.assertRaises(ValueError):
      Point.parse("a,b")

  def test_parse_get_default(self):
    config_dict: dict[str, object] = {
      "action": "get",
      "url": "http://crossben.ch",
    }
    action = GetAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.GET)
    self.assertEqual(action.url, "http://crossben.ch")
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.duration, dt.timedelta())
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = GetAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_get_all(self):
    config_dict: dict[str, object] = {
      "action": "get",
      "url": "http://crossben.ch",
      "duration": "12s",
      "timeout": "34s",
      "ready_state": "any",
      "target": "_top",
    }
    action = GetAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.GET)
    self.assertEqual(action.url, "http://crossben.ch")
    self.assertEqual(action.timeout, dt.timedelta(seconds=34))
    self.assertEqual(action.duration, dt.timedelta(seconds=12))
    self.assertEqual(action.ready_state, ReadyState.ANY)
    self.assertEqual(action.target, WindowTarget.TOP)
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = GetAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_get_new_tab(self):
    config_dict: dict[str, object] = {
      "action": "get",
      "url": "http://crossben.ch",
      "target": "_new_tab",
    }
    action = GetAction.parse_dict(config_dict)
    self.assertEqual(action.target, WindowTarget.NEW_TAB)
    action.validate()

    action_2 = GetAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_get_new_window(self):
    config_dict: dict[str, object] = {
      "action": "get",
      "url": "http://crossben.ch",
      "target": "_new_window",
    }
    action = GetAction.parse_dict(config_dict)
    self.assertEqual(action.target, WindowTarget.NEW_WINDOW)
    action.validate()

    action_2 = GetAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_get_invalid_url(self):
    with self.assertRaises(ValueError) as cm:
      GetAction.parse_dict(
        {
          "action": "get",
          "url": "",
        }
      )
    self.assertIn("url", str(cm.exception))

  def test_parse_get_invalid_duration(self):
    with self.assertRaises(ValueError) as cm:
      GetAction.parse_dict(
        {
          "action": "get",
          "url": "http://crossben.ch",
          "duration": "-12s",
        }
      )
    self.assertIn("duration", str(cm.exception))

  def test_parse_get_invalid_duration_for_ready_state(self):
    with self.assertRaises(ValueError):
      GetAction.parse_dict(
        {
          "action": "get",
          "url": "http://crossben.ch",
          "ready_state": "interactive",
          "duration": "12s",
        }
      )

  def test_parse_wait_default(self):
    config_dict: dict[str, object] = {"action": "wait", "duration": "12s"}
    action = WaitAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT)
    self.assertEqual(action.duration, dt.timedelta(seconds=12))
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = WaitAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_wait_missing_duration(self):
    with self.assertRaises(ValueError) as cm:
      WaitAction.parse_dict({"action": "wait"})
    self.assertIn("duration", str(cm.exception))

  def test_parse_scroll_default(self):
    config_dict: dict[str, object] = {"action": "scroll"}
    action = ScrollAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.SCROLL)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.duration, dt.timedelta(seconds=1))
    self.assertEqual(action.distance, 500)
    self.assertEqual(action.input_source, InputSource.JS)
    self.assertIsNone(action.source_device)
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = ScrollAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_scroll_all(self):
    config_dict: dict[str, object] = {
      "action": "scroll",
      "distance": "123",
      "timeout": "12s",
      "duration": "34s",
      "source": "js",
      "selector": "#button",
    }
    action = ScrollAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.SCROLL)
    self.assertEqual(action.timeout, dt.timedelta(seconds=12))
    self.assertEqual(action.duration, dt.timedelta(seconds=34))
    self.assertEqual(action.distance, 123)
    self.assertEqual(action.input_source, InputSource.JS)
    self.assertTrue(action.required)
    self.assertIsNotNone(action.selector)
    self.assertEqual(action.selector.selector, "#button")
    self.assertTrue(action.selector.required)
    self.assertFalse(action.selector.scroll_into_view)
    self.assertFalse(action.selector.wait)
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = ScrollAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_scroll_invalid_source(self):
    config_dict: dict[str, object] = {
      "action": "scroll",
      "source": "invalid source",
    }

    with self.assertRaises(ValueError) as cm:
      ScrollAction.parse_dict(config_dict)

    self.assertIn("source", str(cm.exception))

  def test_parse_scroll_valid_but_unsupported_source(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(
        {
          "action": "scroll",
          "source": "keyboard",
        }
      )
    self.assertIn("source", str(cm.exception))

  def test_parse_scroll_source_device(self):
    config_dict: dict[str, object] = {
      "action": "scroll",
      "source_device": "my_touch_device",
    }
    action = ScrollAction.parse_dict(config_dict)
    self.assertEqual(action.source_device, "my_touch_device")
    self.assertEqual(action.input_source, InputSource.JS)
    action_2 = ScrollAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)

  def test_parse_scroll_required_missing_selector(self):
    config_dict: dict[str, object] = {
      "action": "scroll",
      "required": "true",
    }
    with self.assertRaises(ValueError) as cm:
      ScrollAction.parse_dict(config_dict)
    self.assertIn("required", str(cm.exception))

  def test_parse_scroll_selector_config_dict(self):
    config_dict: dict[str, object] = {
      "action": "scroll",
      "distance": "200",
      "selector": {
        "selector": "#content",
        "required": False,
        "scroll_into_view": True,
        "wait": True,
      },
    }
    action = ScrollAction.parse_dict(config_dict)
    self.assertEqual(action.TYPE, ActionType.SCROLL)
    self.assertEqual(action.distance, 200)
    self.assertFalse(action.required)
    self.assertIsNotNone(action.selector)
    self.assertEqual(action.selector.selector, "#content")
    self.assertFalse(action.selector.required)
    self.assertTrue(action.selector.scroll_into_view)
    self.assertTrue(action.selector.wait)
    action.validate()

    action_2 = ScrollAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_scroll_create_selector_config(self):
    selector = SelectorConfig(
      selector="#box", required=True, scroll_into_view=True, wait=True
    )
    action = ScrollAction.create(selector=selector)
    self.assertEqual(action.selector, selector)
    self.assertTrue(action.required)

    action_override = ScrollAction.create(selector="#box", required=False)
    self.assertEqual(
      action_override.selector,
      SelectorConfig(
        selector="#box", required=False, scroll_into_view=False, wait=False
      ),
    )
    self.assertFalse(action_override.required)

    with self.assertRaisesRegex(ValueError, "required"):
      ScrollAction.create(required=True)

  def test_parse_scroll_selector_required_override(self):
    for required in (False, True):
      with self.subTest(required=required):
        action = ScrollAction.parse_dict(
          {
            "action": "scroll",
            "selector": "#button",
            "required": required,
          }
        )
        self.assertEqual(action.required, required)
        self.assertIsNotNone(action.selector)
        self.assertEqual(action.selector.selector, "#button")
        self.assertEqual(action.selector.required, required)
        action.validate()
        action_2 = ScrollAction.parse_dict(dict(action.to_json()))
        self.assertEqual(action, action_2)

  def test_scroll_invalid_distance(self):
    with self.assertRaises(ValueError) as cm:
      ScrollAction.parse_dict({"action": "scroll", "distance": ""})
    self.assertIn("distance", str(cm.exception))
    with self.assertRaises(ValueError) as cm:
      ScrollAction.parse_dict({"action": "scroll", "distance": "0"})
    self.assertIn("distance", str(cm.exception))

  def test_parse_scroll_touch_settle_duration_and_scroll_mode(self):
    config_dict: dict[str, object] = {
      "action": "scroll",
      "source": "touch",
      "distance": 500,
      "duration": "750ms",
      "settle_duration": "150ms",
      "scroll_mode": "cosine_easing",
    }
    action = ScrollAction.parse_dict(config_dict)
    self.assertEqual(action.input_source, InputSource.TOUCH)
    self.assertEqual(action.settle_duration, dt.timedelta(milliseconds=150))
    self.assertEqual(action.scroll_mode, ScrollMode.COSINE_EASING)
    action.validate()

    action_2 = ScrollAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_scroll_rejects_settle_duration_and_scroll_mode(self):
    for source in ("js", "driver"):
      with self.subTest(source=source):
        with self.assertRaisesRegex(
          ValueError, "settle_duration cannot be used with .* scroll source"
        ):
          ScrollAction.parse_dict(
            {
              "action": "scroll",
              "source": source,
              "settle_duration": "150ms",
            }
          )
        with self.assertRaisesRegex(
          ValueError, "scroll_mode cannot be used with .* scroll source"
        ):
          ScrollAction.parse_dict(
            {
              "action": "scroll",
              "source": source,
              "scroll_mode": "cosine_easing",
            }
          )

  def test_parse_scroll_driver(self):
    action = ScrollAction.parse_dict(
      {
        "action": "scroll",
        "source": "driver",
        "distance": -750,
        "duration": "2s",
        "selector": "#box",
        "required": True,
      }
    )
    self.assertEqual(action.input_source, InputSource.DRIVER)
    self.assertEqual(action.distance, -750)
    self.assertEqual(action.duration, dt.timedelta(seconds=2))
    self.assertIsNotNone(action.selector)
    self.assertEqual(action.selector.selector, "#box")
    self.assertTrue(action.required)
    action_2 = ScrollAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)

  def test_parse_scroll_driver_rejects_sub_pixel_distance(self):
    for distance in (0.4, -0.4):
      with self.assertRaisesRegex(ValueError, "at least 1px"):
        ScrollAction.parse_dict(
          {"action": "scroll", "source": "driver", "distance": distance}
        )

  def test_parse_click_minimal_selector(self):
    config_dict: dict[str, object] = {"action": "click", "selector": "#button"}
    action = ClickAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.CLICK)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.input_source, InputSource.JS)
    self.assertIsNone(action.source_device)
    self.assertIsNotNone(action.position.selector)
    self.assertEqual(action.position.selector.selector, "#button")
    self.assertTrue(action.position.selector.required)
    self.assertFalse(action.position.selector.scroll_into_view)
    self.assertIsNone(action.position.coordinates)
    self.assertTrue(action.has_timeout)
    self.assertIsNone(action.verify)
    self.assertEqual(action.attempts, 1)
    action.validate()

    action_2 = ClickAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_click_minimal_coordinates(self):
    config_dict: dict[str, object] = {
      "action": "click",
      "source": "touch",
      "position": {
        "x": 1,
        "y": 2,
      },
    }
    action = ClickAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.CLICK)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.input_source, InputSource.TOUCH)
    self.assertEqual(action.source_device, "default_touchscreen")
    self.assertIsNone(action.position.selector)
    self.assertIsNotNone(action.position.coordinates)
    self.assertEqual(action.position.coordinates.x, 1)
    self.assertEqual(action.position.coordinates.y, 2)
    self.assertTrue(action.has_timeout)
    self.assertIsNone(action.verify)
    self.assertEqual(action.attempts, 1)
    action.validate()

    self.assertEqual(action.to_json()["source"], "touch")
    action_2 = ClickAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_click_selector_all(self):
    config_dict: dict[str, object] = {
      "action": "click",
      "source": "js",
      "position": {
        "selector": "#button",
        "required": True,
        "scroll_into_view": True,
        "wait": True,
      },
      "verify": "#id",
      "attempts": 7,
      "timeout": "12s",
    }
    action = ClickAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.CLICK)
    self.assertEqual(action.timeout, dt.timedelta(seconds=12))
    self.assertEqual(action.input_source, InputSource.JS)
    self.assertIsNotNone(action.position.selector)
    self.assertEqual(action.position.selector.selector, "#button")
    self.assertTrue(action.position.selector.required)
    self.assertTrue(action.position.selector.scroll_into_view)
    self.assertTrue(action.position.selector.wait)
    self.assertTrue(action.has_timeout)
    self.assertEqual(action.verify, "#id")
    self.assertEqual(action.attempts, 7)
    action.validate()

    action_2 = ClickAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_click_css_selector_hjson(self):
    action = ClickAction.parse("{action:'click',selector:'#button'}")
    self.assertEqual(action.selector.selector, "#button")

  def test_parse_click_xpath_selector_hjson(self):
    action = ClickAction.parse(
      "{action:'click',selector:'//*[@id=\"rso\"]/div[2]/div[1]'}"
    )
    self.assertEqual(action.selector.selector, '//*[@id="rso"]/div[2]/div[1]')

  def test_parse_click_invalid_source(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(
        {
          "action": "click",
          "source": "invalid_source",
          "selector": "#button",
        }
      )
    self.assertIn("source", str(cm.exception))

  def test_parse_click_valid_but_unsupported_source(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(
        {
          "action": "click",
          "source": "keyboard",
          "selector": "#button",
        }
      )
    self.assertIn("source", str(cm.exception))

  def test_parse_click_source_device(self):
    action = ClickAction.parse_dict(
      {
        "action": "click",
        "source": "touch",
        "source_device": "my_touchscreen",
        "position": {
          "x": 1,
          "y": 2,
        },
      }
    )
    self.assertEqual(action.source_device, "my_touchscreen")
    self.assertEqual(action.input_source, InputSource.TOUCH)
    action_2 = ClickAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)

  def test_parse_click_invalid_selector(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict({"action": "click", "selector": ""})
    self.assertIn("Non-empty", str(cm.exception))

    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict({"action": "click", "position": {"selector": ""}})
    self.assertIn("Non-empty string value expected", str(cm.exception))

  def test_parse_click_selector_and_coordinates(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(
        {
          "action": "click",
          "source": "TOUCH",
          "position": {
            "selector": "#button",
            "x": 0,
            "y": 0,
          },
        }
      )
    self.assertIn("contains unused properties", str(cm.exception))

  def test_parse_click_incomplete_coordinates(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(
        {
          "action": "click",
          "source": "TOUCH",
          "position": {
            "x": 0,
          },
        }
      )
    self.assertIn("is not a valid coordinate or selector", str(cm.exception))

  def test_parse_click_coordinates_with_js(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(
        {
          "action": "click",
          "source": "JS",
          "position": {
            "x": 0,
            "y": 0,
          },
        }
      )
    self.assertIn("JS", str(cm.exception))

  def test_parse_click_ui_selector_with_js(self):
    with self.assertRaisesRegex(ValueError, "JS"):
      ClickAction.parse_dict(
        {
          "action": "click",
          "source": "JS",
          "position": {
            "res": "button_id",
          },
        }
      )

  def test_parse_click_coordinates_with_driver(self):
    with self.assertRaisesRegex(ValueError, "DRIVER"):
      ClickAction.parse_dict(
        {
          "action": "click",
          "source": "DRIVER",
          "position": {
            "x": 0,
            "y": 0,
          },
        }
      )

  def test_parse_click_ui_selector_with_driver(self):
    with self.assertRaisesRegex(ValueError, "DRIVER"):
      ClickAction.parse_dict(
        {
          "action": "click",
          "source": "DRIVER",
          "position": {
            "res": "button_id",
          },
        }
      )

  def test_parse_click_missing_position(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict({"action": "click", "source": "TOUCH"})
    self.assertIn("required config option 'position'", str(cm.exception))

  def test_parse_click_missing_coordinates_and_selector(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(
        {
          "action": "click",
          "source": "TOUCH",
          "position": {},
        }
      )
    self.assertIn("coordinate or selector", str(cm.exception))

  def test_parse_swipe(self) -> None:
    config_dict: dict[str, object] = {
      "action": "swipe",
      "startx": 100,
      "starty": 200,
      "endx": 110,
      "endy": 220,
      "duration": "12s",
    }
    action = SwipeAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.SWIPE)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.duration, dt.timedelta(seconds=12))
    self.assertEqual(action.start_x, 100)
    self.assertEqual(action.start_y, 200)
    self.assertEqual(action.end_x, 110)
    self.assertEqual(action.end_y, 220)
    self.assertEqual(action.source_device, "default_touchscreen")
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = SwipeAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_swipe_source_device(self) -> None:
    config_dict: dict[str, object] = {
      "action": "swipe",
      "start_x": 10,
      "start_y": 20,
      "end_x": 30,
      "end_y": 40,
      "source_device": "custom_touch",
    }
    action = SwipeAction.parse_dict(config_dict)
    self.assertEqual(action.source_device, "custom_touch")
    action.validate()

    action_2 = SwipeAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)

  def test_parse_text_input_minimal(self):
    config_dict: dict[str, object] = {
      "action": "text_input",
      "duration": "10s",
      "text": "some text",
    }
    action = TextInputAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.TEXT_INPUT)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.input_source, InputSource.JS)
    self.assertIsNone(action.source_device)
    self.assertEqual(action.text, "some text")
    self.assertEqual(action.duration, dt.timedelta(seconds=10))
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = TextInputAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_text_input_non_default_source(self):
    config_dict: dict[str, object] = {
      "action": "text_input",
      "duration": "1s",
      "source": "keyboard",
      "text": "some text",
    }
    action = TextInputAction.parse_dict(config_dict)

    self.assertEqual(action.input_source, InputSource.KEYBOARD)
    self.assertEqual(action.source_device, "default_keyboard")

  def test_parse_text_input_invalid_source(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(
        {
          "action": "text_input",
          "duration": "1s",
          "source": "invalid_source",
          "text": "some text",
        }
      )
    self.assertIn("source", str(cm.exception))

  def test_parse_text_input_valid_but_unsupported_source(self):
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(
        {
          "action": "text_input",
          "duration": "1s",
          "source": "mouse",
          "text": "some text",
        }
      )
    self.assertIn("source", str(cm.exception))

  def test_parse_text_input_source_device(self):
    action = TextInputAction.parse_dict(
      {
        "action": "text_input",
        "duration": "1s",
        "source": "keyboard",
        "source_device": "my_keyboard",
        "text": "some text",
      }
    )
    self.assertEqual(action.source_device, "my_keyboard")
    self.assertEqual(action.input_source, InputSource.KEYBOARD)
    action_2 = TextInputAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)

  def test_parse_text_input_driver(self):
    action = TextInputAction.parse_dict(
      {
        "action": "text_input",
        "duration": "1s",
        "source": "driver",
        "text": "some text",
        "repeat": 2,
      }
    )
    self.assertEqual(action.input_source, InputSource.DRIVER)
    self.assertIsNone(action.source_device)
    self.assertEqual(action.text, "some text")
    self.assertEqual(action.repeat, 2)
    self.assertEqual(action.duration, dt.timedelta(seconds=1))
    action_2 = TextInputAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)

  def test_parse_text_input_driver_keyevent(self):
    with self.assertRaisesRegex(ValueError, "DRIVER"):
      TextInputAction.parse_dict(
        {
          "action": "text_input",
          "source": "driver",
          "keyevent": "Enter",
        }
      )

  def test_parse_text_input_negative_duration(self):
    config_dict: dict[str, object] = {
      "action": "text_input",
      "text": "some text",
      "duration": "-1s",
    }
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(config_dict)
    self.assertIn("duration", str(cm.exception))

  def test_parse_text_input_missing_text(self):
    config_dict: dict[str, object] = {"action": "text_input", "duration": "1s"}
    with self.assertRaises(ValueError) as cm:
      ClickAction.parse_dict(config_dict)
    self.assertIn("text", str(cm.exception))

  def test_parse_text_input_keyevent(self):
    config_dict: dict[str, object] = {
      "action": "text_input",
      "source": "keyboard",
      "duration": "1s",
      "keyevent": "KEYCODE_BACK",
    }
    action = TextInputAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.TEXT_INPUT)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.input_source, InputSource.KEYBOARD)
    self.assertIsNone(action.text)
    self.assertEqual(action.keyevent, "KEYCODE_BACK")
    self.assertEqual(action.repeat, 1)
    self.assertEqual(action.duration, dt.timedelta(seconds=1))
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = TextInputAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_text_input_keyevent_repeat(self):
    config_dict: dict[str, object] = {
      "action": "text_input",
      "source": "keyboard",
      "keyevent": "Backspace",
      "repeat": 15,
    }
    action = TextInputAction.parse_dict(config_dict)
    self.assertEqual(action.keyevent, "Backspace")
    self.assertEqual(action.repeat, 15)
    action.validate()

    action_2 = TextInputAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    self.assertEqual(action_2.repeat, 15)

  def test_parse_text_input_text_repeat(self):
    config_dict: dict[str, object] = {
      "action": "text_input",
      "source": "keyboard",
      "text": "abc",
      "repeat": 2,
    }
    action = TextInputAction.parse_dict(config_dict)
    self.assertEqual(action.text, "abc")
    self.assertEqual(action.repeat, 2)
    action.validate()

    action_2 = TextInputAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    self.assertEqual(action_2.repeat, 2)

  def test_parse_text_input_both(self):
    config_dict: dict[str, object] = {
      "action": "text_input",
      "source": "keyboard",
      "duration": "1s",
      "text": "some text",
      "keyevent": "KEYCODE_BACK",
    }
    with self.assertRaisesRegex(ValueError, "Exactly one"):
      TextInputAction.parse_dict(config_dict)

  def test_parse_text_input_keyevent_with_js(self):
    config_dict: dict[str, object] = {
      "action": "text_input",
      "source": "js",
      "duration": "1s",
      "keyevent": "KEYCODE_BACK",
    }
    with self.assertRaisesRegex(ValueError, "keyevent"):
      TextInputAction.parse_dict(config_dict)

  def test_parse_raw_input_keyboard(self) -> None:
    config_dict: dict[str, object] = {
      "action": "raw_input",
      "events": [
        {
          "type": "key",
          "key_code": "ControlLeft",
          "is_down": True,
        },
        {
          "type": "key",
          "key_code": "KeyW",
          "is_down": True,
        },
        {
          "type": "wait",
          "duration": "50ms",
        },
        {
          "type": "key",
          "key_code": "KeyW",
          "is_down": False,
        },
        {
          "type": "key",
          "key_code": "ControlLeft",
          "is_down": False,
        },
      ],
    }
    action = RawInputAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.RAW_INPUT)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.input_source, InputSource.KEYBOARD)
    self.assertEqual(action.source_device, "default_keyboard")
    self.assertEqual(action.duration, dt.timedelta(milliseconds=50))
    self.assertEqual(
      action.events,
      (
        KeyEvent("ControlLeft", is_down=True),
        KeyEvent("KeyW", is_down=True),
        WaitEvent(dt.timedelta(milliseconds=50)),
        KeyEvent("KeyW", is_down=False),
        KeyEvent("ControlLeft", is_down=False),
      ),
    )
    action.validate()

    action_2 = RawInputAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_raw_input_touch(self) -> None:
    config_dict: dict[str, object] = {
      "action": "raw_input",
      "events": [
        {
          "type": "touch",
          "position": {
            "x": 10,
            "y": 20,
          },
          "is_down": True,
          "slot": 1,
        },
        {
          "type": "touch",
          "position": {
            "x": 10,
            "y": 20,
          },
          "is_down": False,
          "slot": 1,
        },
      ],
    }
    action = RawInputAction.parse_dict(config_dict)

    self.assertEqual(action.input_source, InputSource.TOUCH)
    self.assertEqual(action.source_device, "default_touchscreen")
    self.assertEqual(
      action.events,
      (
        TouchEvent(Point(10, 20), is_down=True, slot=1),
        TouchEvent(Point(10, 20), is_down=False, slot=1),
      ),
    )
    action.validate()

    action_2 = RawInputAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_raw_input_mouse(self) -> None:
    config_dict: dict[str, object] = {
      "action": "raw_input",
      "source_device": "custom_mouse",
      "events": [
        {
          "type": "mouse_move",
          "position": {
            "x": 100,
            "y": 200,
          },
        },
        {
          "type": "mouse_button",
          "button": "left",
          "is_down": True,
        },
        {
          "type": "mouse_button",
          "button": "left",
          "is_down": False,
        },
      ],
    }
    action = RawInputAction.parse_dict(config_dict)

    self.assertEqual(action.input_source, InputSource.MOUSE)
    self.assertEqual(action.source_device, "custom_mouse")
    self.assertEqual(
      action.events,
      (
        MouseMoveEvent(Point(100, 200)),
        MouseButtonEvent(ButtonClick.LEFT, is_down=True),
        MouseButtonEvent(ButtonClick.LEFT, is_down=False),
      ),
    )
    action.validate()

    action_2 = RawInputAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_raw_input_invalid(self) -> None:
    with self.assertRaises(ValueError):
      RawInputAction.parse_dict({"action": "raw_input", "events": []})

    with self.assertRaises(ValueError):
      RawInputAction.parse_dict(
        {
          "action": "raw_input",
          "source": "js",
          "events": [
            {
              "type": "key",
              "key_code": "KeyA",
              "is_down": True,
            }
          ],
        }
      )

    with self.assertRaises(ValueError):
      RawInputAction.parse_dict(
        {
          "action": "raw_input",
          "source": "touch",
          "events": [
            {
              "type": "key",
              "key_code": "KeyA",
              "is_down": True,
            }
          ],
        }
      )

    with self.assertRaises(ValueError):
      RawInputAction.parse_dict(
        {
          "action": "raw_input",
          "events": [
            {
              "type": "key",
              "key_code": "KeyA",
              "is_down": True,
            },
            {
              "type": "touch",
              "position": {
                "x": 10,
                "y": 20,
              },
              "is_down": True,
            },
          ],
        }
      )

  def test_parse_wait_for_condition(self):
    config_dict: dict[str, object] = {
      "action": "wait_for_condition",
      "condition": "return maybe",
    }
    action = WaitForConditionAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT_FOR_CONDITION)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.condition, "return maybe")
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = WaitForConditionAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_wait_for_element(self):
    config_dict: dict[str, object] = {
      "action": "wait_for_element",
      "selector": "#button",
    }
    action = WaitForElementAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT_FOR_ELEMENT)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.selector, "#button")
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = WaitForElementAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_wait_for_element_timeout(self):
    config_dict: dict[str, object] = {
      "action": "wait_for_element",
      "selector": "#button",
      "timeout": "12s",
    }
    action = WaitForElementAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT_FOR_ELEMENT)
    self.assertEqual(action.timeout, dt.timedelta(seconds=12))
    self.assertEqual(action.selector, "#button")
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = WaitForElementAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_wait_for_element_expected_count(self):
    config_dict: dict[str, object] = {
      "action": "wait_for_element",
      "selector": "#button",
      "expected_count": "5",
    }
    action = WaitForElementAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT_FOR_ELEMENT)
    self.assertEqual(action.selector, "#button")
    self.assertEqual(action.expected_count, 5)
    self.assertFalse(action.or_more)
    action.validate()

    action_2 = WaitForElementAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_wait_for_element_expected_count_or_more(self):
    config_dict: dict[str, object] = {
      "action": "wait_for_element",
      "selector": "#button",
      "expected_count": "15",
      "or_more": True,
    }
    action = WaitForElementAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT_FOR_ELEMENT)
    self.assertEqual(action.selector, "#button")
    self.assertEqual(action.expected_count, 15)
    self.assertTrue(action.or_more)
    action.validate()

    action_2 = WaitForElementAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_wait_for_element_check_rect(self):
    config_dict: dict[str, object] = {
      "action": "wait_for_element",
      "selector": "#button",
      "check_rect": True,
    }
    action = WaitForElementAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT_FOR_ELEMENT)
    self.assertEqual(action.selector, "#button")
    self.assertTrue(action.check_rect)
    action.validate()

    action_2 = WaitForElementAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_js_script(self):
    config_dict: dict[str, object] = {
      "action": "js",
      "script": "alert(1)",
    }
    action = JsAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.JS)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.script, "alert(1)")
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = JsAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_js_script_path(self):
    path = self.create_file("/foo/bar.js", contents="alert(2)")
    config_dict: dict[str, object] = {
      "action": "js",
      "script_path": str(path),
    }
    action = JsAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.JS)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.script, "alert(2)")
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = JsAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_js_script_path_with_replacements(self):
    path = self.create_file("/foo/bar.js", contents="alert($ALERT$)")
    config_dict: dict[str, object] = {
      "action": "js",
      "script_path": str(path),
      "replace": {
        "$ALERT$": "'something'",
      },
    }
    action = JsAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.JS)
    self.assertEqual(action.script, "alert('something')")
    action.validate()

    action_2 = JsAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_js_script_invalid(self):
    config_dict: dict[str, object] = {
      "action": "js",
      "script": "",
    }
    with self.assertRaises(ValueError) as cm:
      JsAction.parse_dict(config_dict)
    self.assertIn("script", str(cm.exception))

  def test_js_script_invalid_path(self):
    config_dict = {
      "action": "js",
      "script_path": "",
    }
    with self.assertRaises(ValueError) as cm:
      JsAction.parse_dict(config_dict)
    self.assertIn("script_path", str(cm.exception))

    config_dict: dict[str, object] = {
      "action": "js",
      "script_path": "/does/not/exist.js",
    }
    with self.assertRaises(ValueError) as cm:
      JsAction.parse_dict(config_dict)
    self.assertIn("script_path", str(cm.exception))

  def test_js_script_invalid_script_xor_path(self):
    path = self.create_file("/foo/bar.js", contents="alert(2)")
    config_dict: dict[str, object] = {
      "action": "js",
      "script": "alert(1)",
      "script_path": str(path),
    }
    with self.assertRaises(ValueError) as cm:
      JsAction.parse_dict(config_dict)
    self.assertIn("script_path", str(cm.exception))

  def test_js_script_invalid_replacements(self):
    path = self.create_file("/foo/bar.js", contents="alert(2)")
    config_dict: dict[str, object] = {
      "action": "js",
      "script_path": str(path),
      "replacements": {
        1: 1,
        "one": 1,
      },
    }
    with self.assertRaises(ValueError) as cm:
      JsAction.parse_dict(config_dict)
    self.assertIn("replacements", str(cm.exception))

  def test_inject_new_document_script_script(self):
    config_dict: dict[str, object] = {
      "action": "inject_new_document_script",
      "script": "alert(1)",
    }
    action = InjectNewDocumentScriptAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.INJECT_NEW_DOCUMENT_SCRIPT)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.script, "alert(1)")
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = InjectNewDocumentScriptAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_inject_new_document_script_script_path(self):
    path = self.create_file("/foo/bar.js", contents="alert(2)")
    config_dict: dict[str, object] = {
      "action": "inject_new_document_script",
      "script_path": str(path),
    }
    action = InjectNewDocumentScriptAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.INJECT_NEW_DOCUMENT_SCRIPT)
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    self.assertEqual(action.script, "alert(2)")
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = InjectNewDocumentScriptAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_inject_new_document_script_path_with_replacements(self):
    path = self.create_file("/foo/bar.js", contents="alert($ALERT$)")
    config_dict: dict[str, object] = {
      "action": "inject_new_document_script",
      "script_path": str(path),
      "replace": {
        "$ALERT$": "'something'",
      },
    }
    action = InjectNewDocumentScriptAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.INJECT_NEW_DOCUMENT_SCRIPT)
    self.assertEqual(action.script, "alert('something')")
    action.validate()

    action_2 = InjectNewDocumentScriptAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_inject_new_document_script_invalid(self):
    config_dict: dict[str, object] = {
      "action": "inject_new_document_script",
      "script": "",
    }
    with self.assertRaises(ValueError) as cm:
      InjectNewDocumentScriptAction.parse_dict(config_dict)
    self.assertIn("script", str(cm.exception))

  def test_inject_new_document_script_invalid_path(self):
    config_dict = {
      "action": "inject_new_document_script",
      "script_path": "",
    }
    with self.assertRaises(ValueError) as cm:
      InjectNewDocumentScriptAction.parse_dict(config_dict)
    self.assertIn("script_path", str(cm.exception))

    config_dict: dict[str, object] = {
      "action": "inject_new_document_script",
      "script_path": "/does/not/exist.js",
    }
    with self.assertRaises(ValueError) as cm:
      InjectNewDocumentScriptAction.parse_dict(config_dict)
    self.assertIn("script_path", str(cm.exception))

  def test_inject_new_document_script_invalid_script_xor_path(self):
    path = self.create_file("/foo/bar.js", contents="alert(2)")
    config_dict: dict[str, object] = {
      "action": "inject_new_document_script",
      "script": "alert(1)",
      "script_path": str(path),
    }
    with self.assertRaises(ValueError) as cm:
      InjectNewDocumentScriptAction.parse_dict(config_dict)
    self.assertIn("script_path", str(cm.exception))

  def test_inject_new_document_script_invalid_replacements(self):
    path = self.create_file("/foo/bar.js", contents="alert(2)")
    config_dict: dict[str, object] = {
      "action": "inject_new_document_script",
      "script_path": str(path),
      "replacements": {
        1: 1,
        "one": 1,
      },
    }
    with self.assertRaises(ValueError) as cm:
      InjectNewDocumentScriptAction.parse_dict(config_dict)
    self.assertIn("replacements", str(cm.exception))

  def test_parse_switch_tab_all_args(self):
    config_dict: dict[str, object] = {
      "action": "switch_tab",
      "tab_index": 17,
      "title": "^Example.*",
      "url": "http(s)?://example.com",
    }
    action = SwitchTabAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.SWITCH_TAB)
    self.assertEqual(action.tab_index, 17)
    self.assertIsNotNone(action.title)
    self.assertIsNotNone(action.url)
    self.assertEqual(action.title.pattern, "^Example.*")
    self.assertEqual(action.url.pattern, "http(s)?://example.com")
    action.validate()

    action_2 = SwitchTabAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_switch_tab_no_args(self):
    config_dict: dict[str, object] = {
      "action": "switch_tab",
    }
    with self.assertRaisesRegex(ValueError, "tab_index, title, or url"):
      SwitchTabAction.parse_dict(config_dict)

  def test_parse_switch_tab_relative_tab_index(self):
    config_dict: dict[str, object] = {
      "action": "switch_tab",
      "relative_tab_index": 17,
      "title": "^Example.*",
      "url": "http(s)?://example.com",
    }
    action = SwitchTabAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.SWITCH_TAB)
    self.assertEqual(action.relative_tab_index, 17)
    self.assertIsNotNone(action.title)
    self.assertIsNotNone(action.url)
    self.assertEqual(action.title.pattern, "^Example.*")
    self.assertEqual(action.url.pattern, "http(s)?://example.com")
    action.validate()

    action_2 = SwitchTabAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_switch_tab_both_tab_index_raises(self):
    config_dict: dict[str, object] = {
      "action": "switch_tab",
      "relative_tab_index": 17,
      "tab_index": 17,
    }
    with self.assertRaises(ValueError):
      SwitchTabAction.parse_dict(config_dict)

  def test_parse_switch_tab_only_relative_tab_index(self):
    config_dict: dict[str, object] = {
      "action": "switch_tab",
      "relative_tab_index": 17,
    }
    action = SwitchTabAction.parse_dict(config_dict)

    self.assertEqual(action.relative_tab_index, 17)

  def test_parse_switch_frame_default(self):
    config_dict: dict[str, object] = {"action": "switch_frame"}
    action = SwitchFrameAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.SWITCH_FRAME)
    self.assertEqual(action.selector, "")
    self.assertEqual(action.timeout, ACTION_TIMEOUT)
    action.validate()

    action_2 = SwitchFrameAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_switch_frame_all(self):
    config_dict: dict[str, object] = {
      "action": "switch_frame",
      "selector": "iframe#viewer",
      "timeout": "15s",
    }
    action = SwitchFrameAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.SWITCH_FRAME)
    self.assertEqual(action.selector, "iframe#viewer")
    self.assertEqual(action.timeout, dt.timedelta(seconds=15))
    action.validate()

    action_2 = SwitchFrameAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_close_all_tabs(self):
    config_dict = {"action": "close_all_tabs"}

    action = CloseAllTabsAction.parse(config_dict)

    self.assertEqual(action.TYPE, ActionType.CLOSE_ALL_TABS)

  def test_parse_start_browser(self) -> None:
    config_dict: dict[str, object] = {"action": "start_browser"}
    action = StartBrowserAction.parse(config_dict)
    self.assertEqual(action.TYPE, ActionType.START_BROWSER)
    self.assertEqual(action.startup_urls, ())
    action.validate()

    action_single_url = StartBrowserAction.parse(
      {
        "action": "start_browser",
        "startup_urls": ["https://www.google.com/"],
      }
    )
    self.assertEqual(
      action_single_url.startup_urls, ("https://www.google.com/",)
    )
    action_single_url.validate()

    action_roundtrip = StartBrowserAction.parse_dict(
      dict(action_single_url.to_json())
    )
    self.assertEqual(action_single_url, action_roundtrip)

    action_multi_urls = StartBrowserAction.parse(
      {
        "action": "start_browser",
        "startup_urls": ["https://www.google.com/", "about:blank"],
      }
    )
    self.assertEqual(
      action_multi_urls.startup_urls, ("https://www.google.com/", "about:blank")
    )
    action_multi_urls.validate()

    action_str_url = StartBrowserAction.parse(
      {
        "action": "start_browser",
        "startup_urls": "https://www.google.com/",
      }
    )
    self.assertEqual(action_str_url.startup_urls, ("https://www.google.com/",))

    with self.assertRaisesRegex(ValueError, "empty URL"):
      StartBrowserAction(startup_urls=("",))

  def test_parse_stop_browser(self) -> None:
    config_dict = {"action": "stop_browser"}
    action = StopBrowserAction.parse(config_dict)
    self.assertEqual(action.TYPE, ActionType.STOP_BROWSER)

  def test_parse_launch_app(self) -> None:
    config_dict: dict[str, object] = {
      "action": "launch_app",
      "component": "com.android.settings/.Settings",
    }
    action = LaunchAppAction.parse_dict(config_dict)
    self.assertEqual(action.TYPE, ActionType.LAUNCH_APP)
    self.assertEqual(action.component, "com.android.settings/.Settings")
    action.validate()

    action_2 = LaunchAppAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_launch_app_aliases(self) -> None:
    for alias in ("app", "activity"):
      with self.subTest(alias=alias):
        action = LaunchAppAction.parse_dict(
          {
            "action": "launch_app",
            alias: "com.android.settings/.Settings",
          }
        )
        self.assertEqual(action.component, "com.android.settings/.Settings")

  def test_parse_launch_app_invalid(self) -> None:
    with self.assertRaises(ValueError):
      LaunchAppAction.parse_dict({"action": "launch_app"})
    with self.assertRaises(ValueError):
      LaunchAppAction.parse_dict({"action": "launch_app", "component": ""})

  def test_parse_launch_app_with_url(self) -> None:
    component = "com.android.chrome/com.google.android.apps.chrome.Main"
    action = LaunchAppAction.parse_dict(
      {
        "action": "launch_app",
        "component": component,
        "url": "https://example.com",
      }
    )
    self.assertEqual(action.component, component)
    self.assertEqual(action.url, "https://example.com")
    action.validate()
    round_trip = LaunchAppAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, round_trip)

  def test_parse_rotate(self) -> None:
    action = RotateAction.parse_dict({"action": "rotate", "rotation": 90})
    self.assertEqual(action.TYPE, ActionType.ROTATE)
    self.assertEqual(action.rotation.degrees, 90)
    action.validate()
    round_trip = RotateAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, round_trip)
    with self.assertRaises(ValueError):
      RotateAction.parse_dict({"action": "rotate", "rotation": 45})
    with self.assertRaises(ValueError):
      RotateAction.parse_dict({"action": "rotate", "rotation": False})
  def test_parse_mouse_move(self) -> None:
    config_dict: dict[str, object] = {
      "action": "mouse_move",
      "waypoints": [
        {
          "x": 100,
          "y": 200,
        },
        {
          "x": 300,
          "y": 400,
        },
        {
          "x": 100,
          "y": 200,
        },
      ],
      "duration": "500ms",
    }
    action = MouseMoveAction.parse_dict(config_dict)
    self.assertEqual(action.TYPE, ActionType.MOUSE_MOVE)
    self.assertEqual(
      action.waypoints,
      (Point(100, 200), Point(300, 400), Point(100, 200)),
    )
    self.assertIsNone(action.button)
    self.assertNotIn("button", action.to_json())
    self.assertEqual(action.duration, dt.timedelta(milliseconds=500))
    self.assertEqual(action.source_device, "default_mouse")
    action.validate()

    action_2 = MouseMoveAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_mouse_move_with_button(self) -> None:
    for button in (ButtonClick.LEFT, ButtonClick.RIGHT, ButtonClick.MIDDLE):
      with self.subTest(button=str(button)):
        action = MouseMoveAction.parse_dict(
          {
            "action": "mouse_move",
            "button": str(button),
            "waypoints": [{"x": 100, "y": 200}, {"x": 300, "y": 400}],
            "duration": "500ms",
          }
        )
        self.assertEqual(action.button, button)
        self.assertEqual(action.to_json()["button"], str(button))
        action_2 = MouseMoveAction.parse_dict(dict(action.to_json()))
        self.assertEqual(action, action_2)

  def test_parse_mouse_move_aliases(self) -> None:
    for alias in ("points", "positions", "path", "coordinates"):
      with self.subTest(alias=alias):
        action = MouseMoveAction.parse_dict(
          {
            "action": "mouse_move",
            alias: [
              {
                "x": 10,
                "y": 20,
              },
              {
                "x": 30,
                "y": 40,
              },
            ],
            "duration": "500ms",
          }
        )
        self.assertEqual(action.waypoints, (Point(10, 20), Point(30, 40)))

  def test_parse_mouse_move_single_waypoint(self) -> None:
    action = MouseMoveAction.parse_dict(
      {
        "action": "mouse_move",
        "waypoints": [{"x": 10, "y": 20}],
        "duration": "500ms",
      }
    )
    self.assertEqual(action.waypoints, (Point(10, 20),))
    self.assertEqual(action.duration, dt.timedelta(milliseconds=500))
    self.assertIsNone(action.button)
    action.validate()
    self.assertEqual(action, MouseMoveAction.parse_dict(dict(action.to_json())))

  def test_parse_mouse_move_invalid(self) -> None:
    with self.assertRaises(ValueError):
      MouseMoveAction.parse_dict({"action": "mouse_move"})
    with self.assertRaises(ValueError):
      MouseMoveAction.parse_dict(
        {
          "action": "mouse_move",
          "waypoints": [
            {
              "x": 10,
              "y": 20,
            },
            {
              "x": 30,
              "y": 40,
            },
          ],
        }
      )
    with self.assertRaises(ValueError):
      MouseMoveAction.parse_dict(
        {
          "action": "mouse_move",
          "waypoints": [],
          "duration": "500ms",
        }
      )
    with self.assertRaises(ValueError):
      MouseMoveAction.parse_dict(
        {
          "action": "mouse_move",
          "button": "invalid_button",
          "waypoints": [{"x": 10, "y": 20}, {"x": 30, "y": 40}],
          "duration": "500ms",
        }
      )

  def test_parse_close_app(self) -> None:
    config_dict: dict[str, object] = {
      "action": "close_app",
      "package": "com.android.settings",
    }
    action = CloseAppAction.parse_dict(config_dict)
    self.assertEqual(action.TYPE, ActionType.CLOSE_APP)
    self.assertEqual(action.package, "com.android.settings")
    action.validate()

    action_2 = CloseAppAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_close_app_aliases(self) -> None:
    for alias in ("app", "package_name"):
      with self.subTest(alias=alias):
        action = CloseAppAction.parse_dict(
          {
            "action": "close_app",
            alias: "com.android.settings",
          }
        )
        self.assertEqual(action.package, "com.android.settings")

  def test_parse_close_app_invalid(self) -> None:
    with self.assertRaises(ValueError):
      CloseAppAction.parse_dict({"action": "close_app"})
    with self.assertRaises(ValueError):
      CloseAppAction.parse_dict({"action": "close_app", "package": ""})

  def test_parse_close_all_apps(self) -> None:
    config_dict = {"action": "close_all_apps"}
    action = CloseAllAppsAction.parse(config_dict)
    self.assertEqual(action.TYPE, ActionType.CLOSE_ALL_APPS)
    action.validate()

    action_2 = CloseAllAppsAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_close_tab_all_args(self):
    config_dict: dict[str, object] = {
      "action": "close_tab",
      "tab_index": 17,
      "title": "^Example.*",
      "url": "http(s)?://example.com",
    }
    action = CloseTabAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.CLOSE_TAB)
    self.assertEqual(action.tab_index, 17)
    self.assertIsNotNone(action.title)
    self.assertIsNotNone(action.url)
    self.assertEqual(action.title.pattern, "^Example.*")
    self.assertEqual(action.url.pattern, "http(s)?://example.com")
    action.validate()

    action_2 = CloseTabAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_close_tab_no_args(self):
    config_dict: dict[str, object] = {
      "action": "close_tab",
    }
    action = CloseTabAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.CLOSE_TAB)
    self.assertFalse(action.tab_index)
    self.assertFalse(action.title)
    self.assertFalse(action.url)
    action.validate()

    action_2 = CloseTabAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_wait_for_ready_state(self):
    config_dict: dict[str, object] = {
      "action": "wait_for_ready_state",
    }
    action = WaitForReadyStateAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT_FOR_READY_STATE)
    self.assertEqual(action.ready_state, ReadyState.COMPLETE)
    action.validate()

    action_2 = WaitForReadyStateAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_wait_for_ready_state_interactive(self):
    config_dict: dict[str, object] = {
      "action": "wait_for_ready_state",
      "ready_state": "interactive",
    }
    action = WaitForReadyStateAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT_FOR_READY_STATE)
    self.assertEqual(action.ready_state, ReadyState.INTERACTIVE)
    action.validate()

    action_2 = WaitForReadyStateAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_wait_for_url_matches(self):
    config_dict: dict[str, object] = {
      "action": "wait_for_url_matches",
      "url_pattern": "example.com",
    }
    action = WaitForUrlMatchesAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT_FOR_URL_MATCHES)
    self.assertEqual(action.url_pattern.pattern, "example.com")
    action.validate()

    action_2 = WaitForUrlMatchesAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_wait_for_url_matches_timeout(self):
    config_dict: dict[str, object] = {
      "action": "wait_for_url_matches",
      "url_pattern": "example\\.com",
      "timeout": "8s",
    }
    action = WaitForUrlMatchesAction.parse_dict(config_dict)

    self.assertEqual(action.TYPE, ActionType.WAIT_FOR_URL_MATCHES)
    self.assertEqual(action.url_pattern.pattern, "example\\.com")
    self.assertEqual(action.timeout, dt.timedelta(seconds=8))
    self.assertTrue(action.has_timeout)
    action.validate()

    action_2 = WaitForUrlMatchesAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_meminfo_default(self):
    config_dict = {"action": "meminfo"}
    action = MeminfoAction.parse(config_dict)
    action.validate()
    self.assertEqual(action.TYPE, ActionType.MEMINFO)
    self.assertEqual(action.probe_cls, MeminfoProbe)
    self.assertDictEqual(
      dict(action.kwargs),
      {
        "browser": True,
        "system": False,
        "packages": (),
        "title": None,
      },
    )

    action_2 = ProbeAction.parse(action.to_json())
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_meminfo_browser(self):
    config_dict = {"action": "meminfo", "browser": True}
    action = MeminfoAction.parse(config_dict)
    action.validate()
    self.assertEqual(action.TYPE, ActionType.MEMINFO)
    self.assertDictEqual(
      dict(action.kwargs),
      {
        "browser": True,
        "system": False,
        "packages": (),
        "title": None,
      },
    )

    action_2 = ProbeAction.parse(action.to_json())
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_meminfo_title(self):
    config_dict = {"action": "meminfo", "title": "a_title"}
    action = MeminfoAction.parse(config_dict)
    action.validate()
    self.assertEqual(action.TYPE, ActionType.MEMINFO)
    self.assertDictEqual(
      dict(action.kwargs),
      {
        "browser": True,
        "system": False,
        "packages": (),
        "title": "a_title",
      },
    )

    action_2 = ProbeAction.parse(action.to_json())
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_meminfo_packages(self):
    config_dict = {
      "action": "meminfo",
      "browser": False,
      "packages": ["netflix", "minecraft"],
    }
    action = MeminfoAction.parse(config_dict)
    action.validate()
    self.assertEqual(action.TYPE, ActionType.MEMINFO)
    self.assertDictEqual(
      dict(action.kwargs),
      {
        "browser": False,
        "system": False,
        "packages": ("netflix", "minecraft"),
        "title": None,
      },
    )

    action_2 = ProbeAction.parse(action.to_json())
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_probe_no_probe(self):
    config_dict = {"action": "probe"}

    with self.assertRaisesRegex(ValueError, "No value"):
      ProbeAction.parse(config_dict)

  def test_parse_probe_invalid_probe(self):
    config_dict = {"action": "probe", "probe": "this is not a probe"}

    with self.assertRaisesRegex(ValueError, "Invalid"):
      ProbeAction.parse(config_dict)

  def test_parse_probe_no_kwargs(self):
    config_dict = {"action": "probe", "probe": "js"}

    action = ProbeAction.parse(config_dict)
    self.assertEqual(action.TYPE, ActionType.PROBE)
    self.assertEqual(action.probe_cls, JSProbe)
    self.assertFalse(action.kwargs)

  def test_parse_probe_with_kwargs(self):
    kwargs = {"arg_one": 1, "arg_two": "two"}
    config_dict = {"action": "probe", "probe": "js", "kwargs": kwargs}

    action = ProbeAction.parse(config_dict)
    self.assertEqual(action.TYPE, ActionType.PROBE)
    self.assertEqual(action.probe_cls, JSProbe)
    self.assertDictEqual(dict(action.kwargs), kwargs)

  def test_parse_screenshot(self):
    config_dict = {"action": "screenshot"}
    action = ScreenshotAction.parse(config_dict)
    self.assertEqual(action.TYPE, ActionType.SCREENSHOT)
    self.assertEqual(action.probe_cls, ScreenshotProbe)
    self.assertFalse(action.kwargs)

  def test_parse_dump_html(self):
    config_dict = {"action": "dump_html"}
    action = DumpHtmlAction.parse(config_dict)
    self.assertEqual(action.TYPE, ActionType.DUMP_HTML)
    self.assertEqual(action.probe_cls, DumpHtmlProbe)
    self.assertFalse(action.kwargs)

  def test_parse_probe_dump_ui_tree(self):
    kwargs = {"suffix": "my_step"}
    config_dict = {
      "action": "probe",
      "probe": "dump_ui_tree",
      "kwargs": kwargs,
    }
    action = ProbeAction.parse(config_dict)
    self.assertEqual(action.TYPE, ActionType.PROBE)
    self.assertEqual(action.probe_cls, DumpUiTreeProbe)
    self.assertDictEqual(dict(action.kwargs), kwargs)
    action.validate()

  def test_parse_agent_default(self) -> None:
    config_dict: dict[str, object] = {
      "action": "agent",
      "controller": {
        "type": "gemini",
        "prompt": "Navigate to example.com and click the first link",
      },
    }
    action = AgentAction.parse_dict(config_dict)
    self.assertEqual(action.TYPE, ActionType.AGENT)
    self.assertEqual(action.settle_delay, dt.timedelta(seconds=1))
    self.assertIsInstance(action.controller, GeminiAgentControllerConfig)
    controller = cast(GeminiAgentControllerConfig, action.controller)
    self.assertEqual(controller.controller_type, AgentControllerType.GEMINI)
    self.assertEqual(
      controller.prompt, "Navigate to example.com and click the first link"
    )
    self.assertEqual(controller.model, "gemini-3.8-flash")
    self.assertEqual(controller.temperature, 1.0)
    self.assertEqual(controller.max_steps, 25)
    self.assertEqual(controller.duration, dt.timedelta(minutes=5))
    self.assertTrue(controller.stop_on_done)
    self.assertEqual(controller.max_history_screenshots, 3)
    self.assertEqual(controller.thinking_budget, 256)
    action.validate()

    action_2 = AgentAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_agent_aliases(self) -> None:
    for prompt_alias in ("instructions", "goal"):
      with self.subTest(prompt_alias=prompt_alias):
        action = AgentAction.parse_dict(
          {
            "action": "agent",
            "controller": {
              "type": "gemini",
              prompt_alias: "Explore page",
              "steps": 12,
              "temp": 0.5,
              "max_screenshots": 4,
              "duration": "2m",
            },
          }
        )
        controller = cast(GeminiAgentControllerConfig, action.controller)
        self.assertEqual(controller.prompt, "Explore page")
        self.assertEqual(controller.max_steps, 12)
        self.assertEqual(controller.temperature, 0.5)
        self.assertEqual(controller.max_history_screenshots, 4)

  def test_parse_agent_shorthand(self) -> None:
    controller = AgentControllerConfig.parse("Open example.com")
    assert isinstance(controller, GeminiAgentControllerConfig)
    self.assertEqual(controller.prompt, "Open example.com")

    direct = GeminiAgentControllerConfig.parse("Open example.com")
    self.assertEqual(direct, controller)

    action = AgentAction.parse_str("Open example.com")
    self.assertEqual(action.controller, controller)

    action_from_dict = AgentAction.parse_dict(
      {"action": "agent", "controller": "Open example.com"}
    )
    self.assertEqual(action_from_dict, action)

  def test_parse_agent_missing_or_invalid_fields(self) -> None:
    with self.assertRaises(ValueError) as cm:
      AgentAction.parse_dict({"action": "agent"})
    self.assertIn("controller", str(cm.exception))

    with self.assertRaises(ValueError) as cm:
      AgentAction.parse_dict(
        {"action": "agent", "controller": {"type": "gemini"}}
      )
    self.assertIn("prompt", str(cm.exception))

    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {"action": "agent", "controller": {"type": "gemini", "prompt": ""}}
      )

    with self.assertRaises(ValueError):
      AgentAction.parse_str("")

    with self.assertRaises(ValueError):
      AgentAction.parse_str("   ")

    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {
          "action": "agent",
          "controller": {
            "type": "gemini",
            "prompt": "Zero steps",
            "max_steps": 0,
          },
        }
      )

    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {
          "action": "agent",
          "controller": {
            "type": "gemini",
            "prompt": "Zero duration",
            "duration": "0s",
          },
        }
      )

    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {
          "action": "agent",
          "controller": {
            "type": "gemini",
            "prompt": "Test",
            "thinking_budget": -2,
          },
        }
      )

  def test_parse_agent_custom(self) -> None:
    config_dict: dict[str, object] = {
      "action": "agent",
      "settle_delay": "2s",
      "controller": {
        "type": "gemini",
        "prompt": "Search for documentation",
        "model": "gemini-2.5-pro",
        "temperature": 1.6,
        "max_steps": 40,
        "duration": "10m",
        "stop_on_done": False,
        "max_history_screenshots": 5,
        "thinking_budget": 0,
      },
    }
    action = AgentAction.parse_dict(config_dict)
    self.assertEqual(action.TYPE, ActionType.AGENT)
    self.assertEqual(action.settle_delay, dt.timedelta(seconds=2))
    controller = cast(GeminiAgentControllerConfig, action.controller)
    self.assertEqual(controller.prompt, "Search for documentation")
    self.assertEqual(controller.model, "gemini-2.5-pro")
    self.assertEqual(controller.temperature, 1.6)
    self.assertEqual(controller.max_steps, 40)
    self.assertEqual(controller.duration, dt.timedelta(minutes=10))
    self.assertFalse(controller.stop_on_done)
    self.assertEqual(controller.max_history_screenshots, 5)
    self.assertEqual(controller.thinking_budget, 0)
    action.validate()

    action_2 = AgentAction.parse_dict(dict(action.to_json()))
    self.assertEqual(action, action_2)
    action_2.validate()

  def test_parse_agent_invalid_temperature(self) -> None:
    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {
          "action": "agent",
          "controller": {
            "type": "gemini",
            "prompt": "Invalid temp",
            "max_steps": 10,
            "duration": "1m",
            "temperature": 2.5,
          },
        }
      )

  def test_parse_agent_prompt_from_file(self) -> None:
    prompt_file = self.create_file(
      "/prompts/task.md", contents="# Task\nVisit example.com\n"
    )
    action = AgentAction.parse_dict(
      {
        "action": "agent",
        "controller": {
          "type": "gemini",
          "prompt": str(prompt_file),
        },
      }
    )
    controller = cast(GeminiAgentControllerConfig, action.controller)
    self.assertEqual(controller.prompt, "# Task\nVisit example.com\n")
    self.assertIsNone(controller.system_prompt)
    action.validate()

    action_json: dict[str, object] = dict(action.to_json())
    controller_json = cast(dict[str, object], action_json["controller"])
    self.assertEqual(controller_json["prompt"], "# Task\nVisit example.com\n")
    self.assertNotIn("system_prompt", controller_json)
    self.assertEqual(action, AgentAction.parse_dict(action_json))

  def test_parse_agent_system_prompt_inline_and_file(self) -> None:
    system_file = self.create_file(
      "/prompts/platform.md", contents="## Platform Rules\nUse mouse.\n"
    )
    action = AgentAction.parse_dict(
      {
        "action": "agent",
        "controller": {
          "type": "gemini",
          "system_prompt": str(system_file),
          "prompt": "Open example.com",
        },
      }
    )
    controller = cast(GeminiAgentControllerConfig, action.controller)
    self.assertEqual(controller.prompt, "Open example.com")
    self.assertEqual(
      controller.system_prompt, "## Platform Rules\nUse mouse.\n"
    )
    action.validate()

    action_json: dict[str, object] = dict(action.to_json())
    controller_json = cast(dict[str, object], action_json["controller"])
    self.assertEqual(
      controller_json["system_prompt"], "## Platform Rules\nUse mouse.\n"
    )
    self.assertEqual(action, AgentAction.parse_dict(action_json))

    inline_action = AgentAction.parse_dict(
      {
        "action": "agent",
        "controller": {
          "type": "gemini",
          "system_prompt": "Inline context",
          "prompt": "Open example.com",
        },
      }
    )
    inline_controller = cast(
      GeminiAgentControllerConfig, inline_action.controller
    )
    self.assertEqual(inline_controller.system_prompt, "Inline context")
    self.assertEqual(
      inline_action, AgentAction.parse_dict(dict(inline_action.to_json()))
    )

  def test_parse_agent_prompt_file_errors(self) -> None:
    empty_file = self.create_file("/prompts/empty.md", contents="")
    whitespace_file = self.create_file("/prompts/ws.md", contents="   \n")

    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {
          "action": "agent",
          "controller": {"type": "gemini", "prompt": str(empty_file)},
        }
      )

    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {
          "action": "agent",
          "controller": {"type": "gemini", "prompt": str(whitespace_file)},
        }
      )

    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {
          "action": "agent",
          "controller": {"type": "gemini", "prompt": "/prompts/missing.md"},
        }
      )

    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {
          "action": "agent",
          "controller": {
            "type": "gemini",
            "prompt": "Inline",
            "system_prompt": str(empty_file),
          },
        }
      )

  def test_parse_agent_relative_paths_in_page_config(self) -> None:
    self.create_file(
      "/cuj/prompts/system.md", contents="## Background\nDesktop rules.\n"
    )
    self.create_file("/cuj/prompts/task.md", contents="Open example.com\n")
    config_file = self.create_file(
      "/cuj/page-config.hjson",
      contents="""
      {
        pages: {
          demo: {
            actions: [
              {
                action: agent
                controller: {
                  type: gemini
                  system_prompt: ./prompts/system.md
                  prompt: ./prompts/task.md
                }
              }
            ]
          }
        }
      }
      """,
    )
    pages_config = PagesConfig.parse(config_file)
    action = pages_config.pages[0].blocks[0].actions[0]
    self.assertIsInstance(action, AgentAction)
    assert isinstance(action, AgentAction)
    assert isinstance(action.controller, GeminiAgentControllerConfig)
    self.assertEqual(
      action.controller.system_prompt, "## Background\nDesktop rules.\n"
    )
    self.assertEqual(action.controller.prompt, "Open example.com\n")

  def test_all_actions_validate_on_init(self):
    for action_cls in ACTIONS_TUPLE:
      with self.subTest(action_cls=action_cls.__name__):
        with self.assertRaises(ValueError):
          action_cls.config_parser().parse({"timeout": "-10s"})


class PositionConfigTestCase(unittest.TestCase):
  def test_parse_position_from_coordinates(self):
    position = PositionConfig.from_coordinates(123, 456)
    self.assertIsNone(position.selector)
    self.assertIsNotNone(position.coordinates)
    self.assertEqual(123, position.coordinates.x)
    self.assertEqual(456, position.coordinates.y)
    self.assertIsNone(position.ui_selector)

  def test_parse_position_from_selector_defaults(self):
    position = PositionConfig.from_selector("#id")
    self.assertIsNone(position.coordinates)
    self.assertIsNotNone(position.selector)
    self.assertEqual("#id", position.selector.selector)
    self.assertTrue(position.selector.required)
    self.assertFalse(position.selector.scroll_into_view)
    self.assertFalse(position.selector.wait)
    self.assertIsNone(position.ui_selector)

  def test_parse_position_from_selector_all(self):
    position = PositionConfig.from_selector(
      selector="#id", required=False, scroll_into_view=True, wait=True
    )
    self.assertIsNone(position.coordinates)
    self.assertIsNotNone(position.selector)
    self.assertEqual("#id", position.selector.selector)
    self.assertFalse(position.selector.required)
    self.assertTrue(position.selector.scroll_into_view)
    self.assertTrue(position.selector.wait)
    self.assertIsNone(position.ui_selector)

  def test_parse_position_from_ui_selector(self):
    res = "com.google.android.apps.nexuslauncher:id/search_container_hotseat"
    position = PositionConfig.from_ui_selector(res=res)
    self.assertIsNone(position.selector)
    self.assertIsNone(position.coordinates)
    self.assertIsNotNone(position.ui_selector)
    self.assertEqual(res, position.ui_selector.res)

  def test_selector_and_coordinates_raises(self):
    with self.assertRaisesRegex(ValueError, "exactly one"):
      PositionConfig(
        coordinates=CoordinatesConfig(x=123, y=456),
        selector=SelectorConfig(
          "#id", required=True, scroll_into_view=False, wait=False
        ),
      )


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
