# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import contextlib
import dataclasses
import datetime as dt
import functools
import logging
import math
import sys
import time
from typing import (
  TYPE_CHECKING,
  Callable,
  Final,
  Iterable,
  Iterator,
  Sequence,
  TypedDict,
  cast,
)

import numpy as np

from crossbench import exception
from crossbench import path as pth
from crossbench.action_runner.action.enums import (
  ButtonClick,
  ScrollMode,
  WindowTarget,
)
from crossbench.action_runner.action_runner_listener import ActionRunnerListener
from crossbench.action_runner.agent_driver import AgentDriver
from crossbench.action_runner.bond_action_runner import BondActionRunner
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
from crossbench.action_runner.keyboard_layout import US_KEYBOARD_LAYOUT
from crossbench.action_runner.screenshot_annotation import (
  ScreenshotPointAnnotation,
  ScreenshotRectAnnotation,
)
from crossbench.action_runner.viewport_info import ViewportInfo
from crossbench.action_runner.virtual_device.mouse import (
  DEFAULT_MOUSE_POLLING_RATE_HZ,
)
from crossbench.action_runner.virtual_device.pointing import (
  PointingVirtualDeviceConfig,
)
from crossbench.action_runner.virtual_device.touchscreen import (
  DEFAULT_TOUCH_POLLING_RATE_HZ,
)
from crossbench.benchmarks.loading.input_source import InputSource
from crossbench.benchmarks.loading.point import Point
from crossbench.browsers.chromium.devtools import (
  DevToolsInBrowserClient as DevToolsClient,
)
from crossbench.cli.ui import ui
from crossbench.probes.screenshot import ScreenshotProbe, ScreenshotProbeContext
from crossbench.runner.probe_context_lookup_error import ProbeContextLookupError

if TYPE_CHECKING:
  from crossbench.action_runner.action import all as i_action
  from crossbench.action_runner.action.base_probe import BaseProbeAction
  from crossbench.action_runner.action.position import (
    SelectorConfig,
    UiSelectorConfig,
  )
  from crossbench.action_runner.screenshot_annotation import (
    ScreenshotAnnotation,
  )
  from crossbench.action_runner.virtual_device.virtual_device_config import (
    VirtualDeviceConfig,
  )
  from crossbench.benchmarks.loading.config.login.base import BaseLoginBlock
  from crossbench.benchmarks.loading.config.pages import ActionBlock
  from crossbench.benchmarks.loading.page.base import Page
  from crossbench.benchmarks.loading.page.combined import CombinedPage
  from crossbench.benchmarks.loading.page.interactive import InteractivePage
  from crossbench.benchmarks.loading.tab_controller import TabController
  from crossbench.browsers.browser import Browser
  from crossbench.plt.base import Platform
  from crossbench.runner.actions import Actions
  from crossbench.runner.run import Run

SCRIPTS_DIR: Final[pth.LocalPath] = (
  pth.ROOT_DIR / "crossbench" / "action_runner" / "scripts"
)


class ElementRectResult(TypedDict):
  left: int
  top: int
  width: int
  height: int


class SelectElementResult(TypedDict):
  count: int
  scrollTop: float
  device_pixel_ratio: float
  window_outer_width: int
  window_outer_height: int
  window_inner_width: float
  window_inner_height: float
  screen_width: int
  screen_height: int
  screen_avail_width: int
  screen_avail_height: int
  window_offset_x: int
  window_offset_y: int
  element_rect: ElementRectResult | None


class InputSourceNotImplementedError(NotImplementedError):
  def __init__(
    self,
    runner: ActionRunner,
    action: i_action.Action,
    input_source: InputSource,
    msg_context: str = "",
  ) -> None:
    self.runner: Final[ActionRunner] = runner
    self.action: Final[i_action.Action] = action
    if msg_context:
      msg_context = f", context: {msg_context}"
    message = (
      f"{action.TYPE!s}-action "
      f"not implemented in {type(runner).__name__}: "
      f"Source {input_source!r} not implemented{msg_context}"
    )
    super().__init__(message)


class ActionRunner:
  """Executes interactive page actions via JavaScript, WebDriver, or
  platform-level input event injection.
  """

  # Relative timing weights used to distribute `action.duration` across the
  # various phases of keyboard input. Each character receives a total weight of
  # 10 units, ensuring uniform typing speed across characters.
  #
  # Example: For a typing rate of 200ms per character (5 chars in 1 second):
  #   - Unshifted character ('a'):
  #       KeyDown(KeyA) -> 80ms (40%) -> KeyUp(KeyA) -> 120ms (60%)
  #   - Shifted character ('A'):
  #       KeyDown(ShiftLeft) -> 20ms (10%)
  #       KeyDown(KeyA)      -> 60ms (30%)
  #       KeyUp(KeyA)        -> 20ms (10%)
  #       KeyUp(ShiftLeft)   -> 100ms (50%)
  KEY_HOLD_WEIGHT: Final[int] = 4
  KEY_GAP_WEIGHT: Final[int] = 6

  SHIFT_PRE_DWELL_WEIGHT: Final[int] = 1
  SHIFT_KEY_HOLD_WEIGHT: Final[int] = 3
  SHIFT_POST_DWELL_WEIGHT: Final[int] = 1
  SHIFT_GAP_WEIGHT: Final[int] = 5

  _bond: BondActionRunner | None = None

  def __init__(
    self,
    run: Run,
    virtual_devices: tuple[VirtualDeviceConfig, ...] = (),
    step_by_step_mode: bool = False,
  ) -> None:
    self._run: Final[Run] = run
    self._listener = ActionRunnerListener()
    self._info_stack: exception.TInfoStack | None = None
    self._agent_episode_count: int = 0
    self._step_by_step_mode: Final[bool] = step_by_step_mode
    self._failure_screenshot_annotations: list[ScreenshotAnnotation] = []
    self._pending_browser_logins: list[
      tuple[InteractivePage, BaseLoginBlock]
    ] = []
    self._virtual_devices: Final[tuple[VirtualDeviceConfig, ...]] = (
      virtual_devices
    )

  def setup(self) -> None:
    self.browser_platform.setup_virtual_devices(self._virtual_devices)

  @functools.cached_property
  def _select_element_script(self) -> str:
    return (SCRIPTS_DIR / "select_element.js").read_text()

  def _select_element(
    self,
    actions: Actions,
    selector: str | None,
    scroll_into_view: bool | None = None,
    click: bool = False,
    scroll_to: float | None = None,
  ) -> SelectElementResult:
    args: dict[str, object] = {"selector": selector}
    if scroll_into_view is not None:
      args["scrollIntoView"] = scroll_into_view
    if click:
      args["click"] = True
    if scroll_to is not None:
      args["scrollTo"] = scroll_to
    res = actions.js(self._select_element_script, arguments=[args])
    assert isinstance(res, dict)
    return cast(SelectElementResult, res)

  @property
  def run(self) -> Run:
    return self._run

  @property
  def browser(self) -> Browser:
    return self.run.browser

  @property
  def host_platform(self) -> Platform:
    return self.run.host_platform

  @property
  def browser_platform(self) -> Platform:
    return self.run.browser_platform

  def actions(
    self, name: str, verbose: bool = False, measure: bool = True
  ) -> Actions:
    return self.run.actions(name, verbose=verbose, measure=measure)

  def set_listener(self, listener: ActionRunnerListener) -> None:
    self._listener = listener

  # info_stack is a unique identifier for the currently running or most recently
  # run action.
  @property
  def info_stack(self) -> exception.TInfoStack:
    if not self._info_stack:
      raise RuntimeError("info_stack can not be called before run_blocks")
    return self._info_stack

  def current_info_stack(self) -> exception.TInfoStack:
    return self._info_stack or ()

  def next_agent_episode_index(self) -> int:
    index = self._agent_episode_count
    self._agent_episode_count += 1
    return index

  @property
  def bond(self) -> BondActionRunner:
    if not self._bond:
      self._bond = BondActionRunner(self)
    return self._bond

  def teardown(self) -> None:
    self._pending_browser_logins.clear()
    if self._bond:
      self._bond.teardown()

  def run_blocks(self, blocks: Iterable[ActionBlock]) -> None:
    for block in blocks:
      block.run_with(self)

  def run_block(self, block: ActionBlock) -> None:
    block_index = block.index
    # TODO: Instead maybe just pass context down.
    # Or pass unique path to every action __init__
    with exception.annotate(f"block {block_index}: {block.label}"):
      with self._info_stack_annotate(f"block_{block_index}"):
        for action_index, action in enumerate(block, start=1):
          with self._info_stack_annotate(f"action_{action_index}"):
            with exception.annotate(f"action {action_index}: {action!s}"):
              self._run_action_step(action)

  def _run_action_step(self, action: i_action.Action) -> None:
    if self._step_by_step_mode:
      logging.critical("[STEP-BY-STEP MODE] Next step: %s", action.to_json())
      ui.prompt("[STEP-BY-STEP MODE] Press Enter to continue")
    self._failure_screenshot_annotations = []
    self.run_action(action)

  def run_action(self, action: i_action.Action) -> None:
    message: str = action.TYPE.name
    with self.run.exceptions.annotate(message):
      sys.stdout.write(f"   {message.ljust(30)}\r")
      action.run_with(self)

  def wait(self, action: i_action.WaitAction) -> None:
    with self.actions("WaitAction", measure=False) as actions:
      actions.wait(action.duration)

  def js(self, action: i_action.JsAction) -> None:
    with self.actions("JS", measure=False) as actions:
      actions.js(action.script, action.timeout)

  def click(self, action: i_action.ClickAction) -> None:
    input_source = action.input_source
    if input_source is InputSource.JS:
      do_click = self.click_js
    elif input_source is InputSource.TOUCH:
      do_click = self.click_touch
    elif input_source is InputSource.MOUSE:
      do_click = self.click_mouse
    elif input_source is InputSource.DRIVER:
      do_click = self.click_driver
    else:
      raise RuntimeError(f"Unsupported input source: '{input_source}'")

    for i in range(action.attempts):
      try:
        do_click(action)
        return
      except Exception as e:
        if i + 1 < action.attempts:
          logging.warning(
            "Click failed with %d attempts left: %s", action.attempts - i, e
          )
          continue
        raise e

  def scroll(
    self,
    *actions: i_action.ScrollAction,
    lift_duration: dt.timedelta = dt.timedelta(),
  ) -> None:
    """Executes one or more ScrollActions sharing the same `input_source`.

    For `InputSource.TOUCH`, all actions are batched into a single input
    injection separated by `lift_duration`; see `scroll_touch()` for shared
    `selector`/`source_device` constraints and `required=True` semantics.
    """
    if not actions:
      raise ValueError("Expected at least one ScrollAction")
    input_source = actions[0].input_source
    if any(action.input_source is not input_source for action in actions):
      raise ValueError("All ScrollActions must use the same input_source")
    match input_source:
      case InputSource.JS:
        if lift_duration:
          raise ValueError("lift_duration cannot be used with JS scroll source")
        self.scroll_js(*actions)
      case InputSource.TOUCH:
        self.scroll_touch(*actions, lift_duration=lift_duration)
      case InputSource.DRIVER:
        if lift_duration:
          raise ValueError(
            "lift_duration cannot be used with DRIVER scroll source"
          )
        self.scroll_driver(*actions)
      case _:
        raise RuntimeError(f"Unsupported input source: '{input_source}'")

  def get(self, action: i_action.GetAction) -> None:
    with self.actions(f"Get {action.url}", measure=False) as actions:
      with actions.wait_until(action.duration):
        actions.show_url(
          action.url, action.target, action.ready_state, action.timeout
        )

  def clear_cache(self, action: i_action.ClearCacheAction) -> None:
    del action
    with self.actions("ClearCacheAction", measure=False):
      self.browser.clear_cache()

  def text_input(self, action: i_action.TextInputAction) -> None:
    input_source = action.input_source
    if input_source is InputSource.KEYBOARD:
      self.text_input_keyboard(action)
    elif input_source is InputSource.JS:
      self.text_input_js(action)
    elif input_source is InputSource.DRIVER:
      self.text_input_driver(action)
    else:
      raise RuntimeError(f"Unsupported input source: '{input_source}'")

  def click_js(self, action: i_action.ClickAction) -> None:
    if action.duration > dt.timedelta():
      raise InputSourceNotImplementedError(
        self,
        action,
        action.input_source,
        "Non-zero duration not implemented",
      )
    selector_config = action.position.selector
    if not selector_config:
      raise RuntimeError("Missing selector")

    with self.actions("ClickAction", measure=False) as actions:
      self._wait_for_selector_impl(
        actions, selector_config, timeout=action.timeout
      )
      res: SelectElementResult = self._select_element(
        actions,
        selector=selector_config.selector,
        scroll_into_view=selector_config.scroll_into_view,
        click=True,
      )
      if not res["count"] and selector_config.required:
        raise ElementNotFoundError(selector_config.selector)

      if action.verify:
        self.wait_for_element_impl(
          actions, selector=action.verify, timeout=action.timeout
        )

  def click_touch(self, action: i_action.ClickAction) -> None:
    self._inject_click(action, self._get_touch_click_events)

  def click_mouse(self, action: i_action.ClickAction) -> None:
    self._inject_click(action, self._get_mouse_click_events)

  def _get_touch_click_events(
    self, click_location: Point, duration: dt.timedelta
  ) -> tuple[InputEvent, ...]:
    return (
      TouchEvent(position=click_location, is_down=True),
      WaitEvent(duration=duration),
      TouchEvent(position=click_location, is_down=False),
    )

  def _get_mouse_click_events(
    self, click_location: Point, duration: dt.timedelta
  ) -> tuple[InputEvent, ...]:
    return (
      MouseMoveEvent(position=click_location),
      MouseButtonEvent(button=ButtonClick.LEFT, is_down=True),
      WaitEvent(duration=duration),
      MouseButtonEvent(button=ButtonClick.LEFT, is_down=False),
    )

  def _inject_click(
    self,
    action: i_action.ClickAction,
    events_fn: Callable[[Point, dt.timedelta], Sequence[InputEvent]],
  ) -> None:
    with self.actions("ClickAction", measure=False) as actions:
      click_location = self._get_click_location(actions, action)
      if not click_location:
        return

      duration = action.duration or DEFAULT_CLICK_DURATION
      events = events_fn(click_location, duration)

      assert action.source_device
      self.browser_platform.inject_input_events(action.source_device, events)

      if action.verify:
        self.wait_for_element_impl(
          actions,
          selector=action.verify,
          timeout=action.timeout,
          check_element_rect=True,
        )

  def _get_click_location(
    self, actions: Actions, action: i_action.ClickAction
  ) -> Point | None:
    if selector_config := action.position.selector:
      click_location = self._get_selector_click_location(
        actions, action, selector_config
      )
    elif coordinates_config := action.position.coordinates:
      click_location = coordinates_config.point()
    elif ui_selector := action.position.ui_selector:
      click_location = self._get_ui_selector_click_location(action, ui_selector)
    else:
      raise RuntimeError("Missing coordinates")

    if click_location:
      self.add_failure_screenshot_annotation(
        ScreenshotPointAnnotation(label="click", point=click_location)
      )
    return click_location

  def _get_selector_click_location(
    self,
    actions: Actions,
    action: i_action.ClickAction,
    selector_config: SelectorConfig,
  ) -> Point | None:
    self._wait_for_selector_impl(
      actions,
      selector=selector_config,
      timeout=action.timeout,
      check_element_rect=True,
    )

    viewport_info = self._get_viewport_info(
      actions, selector_config.selector, selector_config.scroll_into_view
    )
    element_rect = viewport_info.element_rect
    if not element_rect:
      if selector_config.required:
        raise ElementNotFoundError(selector_config.selector)
      return None
    self.add_failure_screenshot_annotation(
      ScreenshotRectAnnotation(
        label=selector_config.selector, rect=element_rect
      )
    )
    return element_rect.middle

  def _get_ui_selector_click_location(
    self, action: i_action.ClickAction, ui_selector: UiSelectorConfig
  ) -> Point | None:
    try:
      element_rect = self.browser_platform.get_ui_element_rect(
        ui_selector, action.timeout
      )
    except ElementNotFoundError:
      if ui_selector.required:
        raise
      return None
    self.add_failure_screenshot_annotation(
      ScreenshotRectAnnotation(
        label=str(ui_selector.to_json()), rect=element_rect
      )
    )
    return element_rect.middle

  def _get_viewport_info(
    self, actions: Actions, selector: str | None, scroll_into_view: bool = False
  ) -> ViewportInfo:
    res: SelectElementResult = self._select_element(
      actions,
      selector=selector,
      scroll_into_view=scroll_into_view,
    )
    element_rect: DisplayRectangle | None = None
    if rect := res["element_rect"]:
      element_rect = DisplayRectangle(
        Point(rect["left"], rect["top"]), rect["width"], rect["height"]
      )
    return ViewportInfo(
      device_pixel_ratio=res["device_pixel_ratio"],
      window_outer_width=res["window_outer_width"],
      window_outer_height=res["window_outer_height"],
      window_inner_width=res["window_inner_width"],
      window_inner_height=res["window_inner_height"],
      screen_width=res["screen_width"],
      screen_height=res["screen_height"],
      screen_avail_width=res["screen_avail_width"],
      screen_avail_height=res["screen_avail_height"],
      window_offset_x=res["window_offset_x"],
      window_offset_y=res["window_offset_y"],
      element_rect=element_rect,
    )

  def click_driver(self, action: i_action.ClickAction) -> None:
    if action.duration > dt.timedelta():
      raise InputSourceNotImplementedError(
        self, action, action.input_source, "Non-zero duration not implemented"
      )
    selector_config = action.position.selector
    if not selector_config:
      raise RuntimeError("Missing selector")

    with self.actions("ClickAction (Driver)", measure=False) as actions:
      self._wait_for_selector_impl(
        actions, selector_config, timeout=action.timeout
      )

      self.browser.trusted_click(selector_config.selector)

      if action.verify:
        self.wait_for_element_impl(
          actions, selector=action.verify, timeout=action.timeout
        )

  def scroll_js(self, *actions: i_action.ScrollAction) -> None:
    if not actions:
      raise ValueError("Expected at least one ScrollAction")
    for action in actions:
      self._scroll_js_single(action)

  def _scroll_js_single(self, action: i_action.ScrollAction) -> None:
    with self.actions("ScrollAction", measure=False) as actions:
      selector: str | None = None
      scroll_into_view: bool | None = None
      if selector_config := action.selector:
        self._wait_for_selector_impl(
          actions, selector_config, timeout=action.timeout
        )
        selector = selector_config.selector
        if selector_config.scroll_into_view:
          scroll_into_view = True

      res: SelectElementResult = self._select_element(
        actions, selector=selector, scroll_into_view=scroll_into_view
      )

      if not res["count"]:
        if action.required:
          raise ElementNotFoundError(selector or "")
        return

      initial_scroll_y = res["scrollTop"]

      duration_s = action.duration.total_seconds()
      distance = action.distance

      start_time = time.time()
      # TODO: use the chrome.gpuBenchmarking.smoothScrollBy extension
      # if available.
      while True:
        time_delta = time.time() - start_time
        if time_delta >= duration_s:
          break
        scroll_y = initial_scroll_y + time_delta / duration_s * distance
        self._select_element(actions, selector=selector, scroll_to=scroll_y)
        actions.wait(0.2)
      scroll_y = initial_scroll_y + distance
      self._select_element(actions, selector=selector, scroll_to=scroll_y)

  @staticmethod
  def _touch_scroll_selector_key(
    selector: SelectorConfig | None,
  ) -> tuple[str, bool, bool] | None:
    if selector is None:
      return None
    return (selector.selector, selector.scroll_into_view, selector.wait)

  def scroll_touch(
    self,
    *actions: i_action.ScrollAction,
    lift_duration: dt.timedelta = dt.timedelta(),
  ) -> None:
    """Executes one or more touch ScrollActions in a single input injection.

    All actions in a batch must share the same `selector` and `source_device`.
    Target element lookup is performed once upfront before any input events are
    injected: if *any* action in `actions` has `required=True`, a missing
    `selector` raises `ElementNotFoundError` for the entire batch; otherwise a
    missing `selector` causes the entire batch to return without injecting
    events.
    """
    if not actions:
      raise ValueError("Expected at least one ScrollAction")
    first_action = actions[0]
    first_selector = first_action.selector
    selector_key = self._touch_scroll_selector_key(first_selector)
    source_device = first_action.source_device
    assert source_device
    if any(
      self._touch_scroll_selector_key(action.selector) != selector_key
      or action.source_device != source_device
      for action in actions
    ):
      raise ValueError(
        "Batched touch ScrollActions must share selector and source_device"
      )

    with self.actions("ScrollAction", measure=False) as actions_ctx:
      selector_str: str | None = None
      scroll_into_view: bool = False
      batch_selector: SelectorConfig | None = None
      if first_selector is not None:
        batch_selector = dataclasses.replace(
          first_selector, required=any(action.required for action in actions)
        )
        self._wait_for_selector_impl(
          actions_ctx,
          selector=batch_selector,
          timeout=max(action.timeout for action in actions),
          check_element_rect=True,
        )
        selector_str = batch_selector.selector
        scroll_into_view = batch_selector.scroll_into_view

      viewport_info = self._get_viewport_info(
        actions_ctx, selector_str, scroll_into_view
      )
      scroll_area = self._get_scroll_area(viewport_info, batch_selector)
      if not scroll_area:
        return

      polling_rate_hz = self._get_polling_rate_hz(source_device)
      events: list[InputEvent] = []
      for action in actions:
        if events and lift_duration:
          events.append(WaitEvent(duration=lift_duration))
        total_scroll_distance = viewport_info.css_to_native_distance(
          action.distance
        )
        events.extend(
          self._get_scroll_swipe_events(
            scroll_area,
            total_scroll_distance,
            action.duration,
            polling_rate_hz,
            settle_duration=action.settle_duration,
            scroll_mode=action.scroll_mode,
            lift_duration=lift_duration,
          )
        )

      self.browser_platform.inject_input_events(source_device, events)

  def _get_scroll_swipe_events(
    self,
    scroll_area: DisplayRectangle,
    total_scroll_distance: float,
    total_duration: dt.timedelta,
    polling_rate_hz: int,
    settle_duration: dt.timedelta = dt.timedelta(),
    scroll_mode: ScrollMode = ScrollMode.LINEAR,
    lift_duration: dt.timedelta = dt.timedelta(),
  ) -> list[InputEvent]:
    # get_scrollable_area will apply a non-scrollable border around the
    # rectangle to avoid issues with swiping on the very edge of windows.
    (scrollable_top, scrollable_bottom, max_swipe_distance) = (
      scroll_area.get_scrollable_area()
    )
    mid_x = scroll_area.mid_x
    total_distance = abs(total_scroll_distance)
    remaining_distance = total_distance
    events: list[InputEvent] = []

    while remaining_distance > 0:
      if events and lift_duration:
        events.append(WaitEvent(duration=lift_duration))
      current_distance = min(max_swipe_distance, remaining_distance)
      current_duration = (current_distance / total_distance) * total_duration
      y_start, y_end = self._get_scroll_swipe_y_range(
        total_scroll_distance,
        current_distance,
        scrollable_top,
        scrollable_bottom,
      )
      events.extend(
        self._get_swipe_events(
          start_x=mid_x,
          start_y=y_start,
          end_x=mid_x,
          end_y=y_end,
          duration=current_duration,
          polling_rate_hz=polling_rate_hz,
          settle_duration=settle_duration,
          scroll_mode=scroll_mode,
        )
      )
      remaining_distance -= current_distance

    return events

  def _get_scroll_swipe_y_range(
    self,
    total_scroll_distance: float,
    current_distance: float,
    scrollable_top: int,
    scrollable_bottom: int,
  ) -> tuple[int, int]:
    if total_scroll_distance < 0:
      return scrollable_top, round(scrollable_top + current_distance)
    return scrollable_bottom, round(scrollable_bottom - current_distance)

  def _get_scroll_area(
    self, viewport_info: ViewportInfo, selector: SelectorConfig | None
  ) -> DisplayRectangle | None:
    if not selector:
      return viewport_info.browser_viewable
    if element_rect := viewport_info.element_rect:
      return element_rect
    if selector.required:
      raise ElementNotFoundError(selector.selector)
    return None

  def scroll_driver(self, *actions: i_action.ScrollAction) -> None:
    if not actions:
      raise ValueError("Expected at least one ScrollAction")
    for action in actions:
      self._scroll_driver_single(action)

  def _scroll_driver_single(self, action: i_action.ScrollAction) -> None:
    with self.actions("ScrollAction (Driver)", measure=False) as actions:
      position = self._get_driver_scroll_position(actions, action)
      if not position:
        return
      self.browser.trusted_scroll(position, action.distance, action.duration)

  def _get_driver_scroll_position(
    self, actions: Actions, action: i_action.ScrollAction
  ) -> Point | None:
    # Returns the wheel target in CSS pixels relative to the viewport.
    # The position is resolved once upfront rather than using a WebDriver
    # element origin, which would re-evaluate JS in the page for every wheel
    # tick and couple the input pacing to the renderer main thread.
    selector: str | None = None
    scroll_into_view: bool = False
    if selector_config := action.selector:
      self._wait_for_selector_impl(
        actions,
        selector=selector_config,
        timeout=action.timeout,
        check_element_rect=True,
      )
      selector = selector_config.selector
      scroll_into_view = selector_config.scroll_into_view

    res: SelectElementResult = self._select_element(
      actions, selector=selector, scroll_into_view=scroll_into_view
    )
    viewport = DisplayRectangle(
      Point(0, 0),
      max(0, int(res["window_inner_width"])),
      max(0, int(res["window_inner_height"])),
    )
    if not selector_config:
      if not viewport:
        return None
      return self._floor_middle(viewport)
    if rect := res["element_rect"]:
      element_rect = DisplayRectangle(
        Point(rect["left"], rect["top"]), rect["width"], rect["height"]
      )
      if visible_rect := element_rect.intersection(viewport):
        return self._floor_middle(visible_rect)
    if action.required:
      raise ElementNotFoundError(selector_config.selector)
    return None

  def _floor_middle(self, rect: DisplayRectangle) -> Point:
    # Unlike DisplayRectangle.middle, flooring keeps the point strictly
    # inside the viewport (0 <= x < width) even for 1px slivers at the edge,
    # which the driver would otherwise reject as out of bounds.
    return Point(
      math.floor(rect.left + rect.width / 2),
      math.floor(rect.top + rect.height / 2),
    )

  def text_input_js(self, action: i_action.TextInputAction) -> None:
    assert action.text is not None
    with self.actions("TextInput", measure=False) as actions:
      actions.js(
        "document.activeElement.value = arguments[0]",
        arguments=[action.text * action.repeat],
      )

  def text_input_driver(self, action: i_action.TextInputAction) -> None:
    # Types into the currently focused element, like a physical keyboard.
    assert action.text, "Missing text"
    text = action.text * action.repeat
    with self.actions("TextInput (Driver)", measure=False) as actions:
      if not action.duration:
        self.browser.trusted_text_input(text)
        return

      # Pace each character to an equal share of action.duration; wait_until
      # sleeps for the remaining slice after the WebDriver call returns.
      char_duration = action.duration / len(text)
      for char in text:
        with actions.wait_until(char_duration):
          self.browser.trusted_text_input(char)

  def _text_to_weighted_events(self, text: str) -> list[KeyEvent | int]:
    events: list[KeyEvent | int] = []
    for char in text:
      mapping = US_KEYBOARD_LAYOUT.get(char)
      if not mapping:
        raise ValueError(
          f"Character {char!r} is not supported "
          "in the standard US keyboard layout."
        )

      if mapping.has_shift:
        events.append(KeyEvent("ShiftLeft", is_down=True))
        events.append(self.SHIFT_PRE_DWELL_WEIGHT)
        events.append(KeyEvent(mapping.code, is_down=True))
        events.append(self.SHIFT_KEY_HOLD_WEIGHT)
        events.append(KeyEvent(mapping.code, is_down=False))
        events.append(self.SHIFT_POST_DWELL_WEIGHT)
        events.append(KeyEvent("ShiftLeft", is_down=False))
        events.append(self.SHIFT_GAP_WEIGHT)
      else:
        events.append(KeyEvent(mapping.code, is_down=True))
        events.append(self.KEY_HOLD_WEIGHT)
        events.append(KeyEvent(mapping.code, is_down=False))
        events.append(self.KEY_GAP_WEIGHT)

    return events

  def text_input_keyboard(self, action: i_action.TextInputAction) -> None:
    with self.actions("TextInput", measure=False):
      events_with_weights: list[KeyEvent | int] = []
      if text := action.text:
        events_with_weights.extend(
          self._text_to_weighted_events(text * action.repeat)
        )
      elif keyevent := action.keyevent:
        events_with_weights.extend(
          [
            KeyEvent(key_code=keyevent, is_down=True),
            self.KEY_HOLD_WEIGHT,
            KeyEvent(key_code=keyevent, is_down=False),
            self.KEY_GAP_WEIGHT,
          ]
          * action.repeat
        )

      if not events_with_weights:
        return

      source_device = action.source_device
      assert isinstance(source_device, str)

      if not action.duration:
        input_events = [
          e for e in events_with_weights if isinstance(e, KeyEvent)
        ]
        self.browser_platform.inject_input_events(source_device, input_events)
        return

      total_weight = sum(w for w in events_with_weights if isinstance(w, int))
      total_duration_us = int(action.duration.total_seconds() * 1_000_000)
      cumulative_weight = 0
      previous_cumulative_us = 0

      timed_events: list[InputEvent] = []
      for item in events_with_weights:
        if isinstance(item, KeyEvent):
          timed_events.append(item)
        else:
          cumulative_weight += item
          target_cumulative_us = (
            total_duration_us * cumulative_weight
          ) // total_weight
          wait_us = target_cumulative_us - previous_cumulative_us
          previous_cumulative_us = target_cumulative_us
          if wait_us > 0:
            timed_events.append(
              WaitEvent(duration=dt.timedelta(microseconds=wait_us))
            )

      self.browser_platform.inject_input_events(source_device, timed_events)

  def swipe(self, action: i_action.SwipeAction) -> None:
    with self.actions("SwipeAction", measure=False):
      self._inject_swipe(
        start_x=action.start_x,
        start_y=action.start_y,
        end_x=action.end_x,
        end_y=action.end_y,
        duration=action.duration,
        source_device=action.source_device,
      )

  def mouse_move(self, action: i_action.MouseMoveAction) -> None:
    with self.actions("MouseMoveAction", measure=False):
      self._inject_mouse_move(
        waypoints=action.waypoints,
        duration=action.duration,
        source_device=action.source_device,
        button=action.button,
      )

  def raw_input(self, action: i_action.RawInputAction) -> None:
    with self.actions("RawInputAction", measure=False):
      self.browser_platform.inject_input_events(
        action.source_device, action.events
      )

  def _inject_swipe(
    self,
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    duration: dt.timedelta,
    source_device: str,
  ) -> None:
    polling_rate_hz = self._get_polling_rate_hz(source_device)
    events = self._get_swipe_events(
      start_x, start_y, end_x, end_y, duration, polling_rate_hz
    )
    self.browser_platform.inject_input_events(source_device, events)

  def _inject_mouse_move(
    self,
    waypoints: Sequence[Point],
    duration: dt.timedelta,
    source_device: str,
    button: ButtonClick | None = None,
  ) -> None:
    polling_rate_hz = self._get_polling_rate_hz(
      source_device, default_rate_hz=DEFAULT_MOUSE_POLLING_RATE_HZ
    )
    events = self._get_mouse_move_events(
      waypoints, duration, polling_rate_hz, button=button
    )
    self.browser_platform.inject_input_events(source_device, events)

  def _get_polling_rate_hz(
    self,
    source_device: str,
    default_rate_hz: int = DEFAULT_TOUCH_POLLING_RATE_HZ,
  ) -> int:
    device = self.browser_platform.virtual_devices.get(source_device)
    if isinstance(device, PointingVirtualDeviceConfig):
      return device.polling_rate_hz
    return default_rate_hz

  def _get_mouse_move_events(
    self,
    waypoints: Sequence[Point],
    duration: dt.timedelta,
    polling_rate_hz: int,
    button: ButtonClick | None = None,
  ) -> list[InputEvent]:
    assert len(waypoints) >= 1, "Expected at least 1 waypoint"
    if len(waypoints) == 1:
      events: list[InputEvent] = [MouseMoveEvent(position=waypoints[0])]
      if button is None:
        events.append(WaitEvent(duration=duration))
        return events

      events.append(WaitEvent(duration=DEFAULT_CLICK_DURATION))
      events.append(MouseButtonEvent(button=button, is_down=True))
      events.append(WaitEvent(duration=duration))
      events.append(WaitEvent(duration=DEFAULT_CLICK_DURATION))
      events.append(MouseButtonEvent(button=button, is_down=False))
      return events

    points = np.array([(p.x, p.y) for p in waypoints], dtype=float)
    deltas = np.diff(points, axis=0)
    segment_distances = np.hypot(deltas[:, 0], deltas[:, 1])
    cumulative_distances = np.concatenate(([0.0], np.cumsum(segment_distances)))

    num_steps = max(1, round(duration.total_seconds() * polling_rate_hz))
    sample_distances = np.linspace(0.0, cumulative_distances[-1], num_steps + 1)
    xs = np.round(
      np.interp(sample_distances, cumulative_distances, points[:, 0])
    ).astype(int)
    ys = np.round(
      np.interp(sample_distances, cumulative_distances, points[:, 1])
    ).astype(int)

    prev_time = dt.timedelta()
    events: list[InputEvent] = [MouseMoveEvent(position=waypoints[0])]
    if button is not None:
      events.append(WaitEvent(duration=DEFAULT_CLICK_DURATION))
      events.append(MouseButtonEvent(button=button, is_down=True))
    for step in range(1, num_steps + 1):
      target_time = (duration * step) // num_steps
      if wait := target_time - prev_time:
        events.append(WaitEvent(duration=wait))
      prev_time = target_time
      events.append(
        MouseMoveEvent(position=Point(int(xs[step]), int(ys[step])))
      )
    if button is not None:
      events.append(WaitEvent(duration=DEFAULT_CLICK_DURATION))
      events.append(MouseButtonEvent(button=button, is_down=False))

    return events

  def _get_swipe_events(
    self,
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    duration: dt.timedelta,
    polling_rate_hz: int,
    settle_duration: dt.timedelta = dt.timedelta(),
    scroll_mode: ScrollMode = ScrollMode.LINEAR,
  ) -> list[InputEvent]:
    start_point = Point(start_x, start_y)
    end_point = Point(end_x, end_y)
    num_steps = max(1, round(duration.total_seconds() * polling_rate_hz))
    total_duration_us = int(duration.total_seconds() * 1_000_000)
    previous_cumulative_us = 0

    events: list[InputEvent] = [TouchEvent(position=start_point, is_down=True)]
    for step in range(1, num_steps + 1):
      target_cumulative_us = (total_duration_us * step) // num_steps
      if (wait_us := target_cumulative_us - previous_cumulative_us) > 0:
        events.append(WaitEvent(duration=dt.timedelta(microseconds=wait_us)))
      previous_cumulative_us = target_cumulative_us

      fraction = step / num_steps
      cur_x = self._interpolate(
        start_x, end_x, fraction, scroll_mode=scroll_mode
      )
      cur_y = self._interpolate(
        start_y, end_y, fraction, scroll_mode=scroll_mode
      )
      events.append(TouchEvent(position=Point(cur_x, cur_y), is_down=True))

    if settle_duration:
      events.append(WaitEvent(duration=settle_duration))
    events.append(TouchEvent(position=end_point, is_down=False))
    return events

  def _interpolate(
    self,
    start: int,
    end: int,
    fraction: float,
    scroll_mode: ScrollMode = ScrollMode.LINEAR,
  ) -> int:
    if scroll_mode is ScrollMode.COSINE_EASING:
      fraction = (1 - math.cos(math.pi * fraction)) / 2
    return round(start + (end - start) * fraction)

  def wait_for_condition(self, action: i_action.WaitForConditionAction) -> None:
    with self.actions("WaitForConditionAction", measure=False) as actions:
      actions.wait_js_condition(
        action.condition, min_interval=0.1, timeout=action.timeout
      )

  def wait_for_url_matches(
    self, action: i_action.WaitForUrlMatchesAction
  ) -> None:
    with self.actions("WaitForUrlMatchesAction", measure=False) as actions:
      actions.wait_for_url_matches(
        action.url_pattern, min_interval=0.1, timeout=action.timeout
      )

  def wait_for_element_impl(
    self,
    actions: Actions,
    selector: str,
    timeout: dt.timedelta,
    expected_count: int = 1,
    or_more: bool = False,
    scroll_into_view: bool = False,
    check_element_rect: bool = False,
    required: bool = True,
  ) -> None:
    # TODO: if check_element_rect, we should wait for the position to be the
    # same

    def _exact_match(js_result: SelectElementResult) -> bool:
      return js_result["count"] == expected_count

    def _or_more_match(js_result: SelectElementResult) -> bool:
      return js_result["count"] >= expected_count

    success_condition = _exact_match

    if or_more:
      success_condition = _or_more_match

    try:
      actions.wait_js_condition(
        self._select_element_script,
        min_interval=0.2,
        timeout=timeout,
        arguments=(
          {
            "selector": selector,
            "scrollIntoView": scroll_into_view,
            "checkRect": check_element_rect,
          },
        ),
        success_condition=success_condition,
      )
    except (TimeoutError, ValueError) as e:
      if required:
        raise
      logging.debug("Element %s not found: %s", selector, e)

  def wait_for_element(self, action: i_action.WaitForElementAction) -> None:
    with self.actions("WaitForElementAction", measure=False) as actions:
      self.wait_for_element_impl(
        actions=actions,
        selector=action.selector,
        expected_count=action.expected_count,
        or_more=action.or_more,
        timeout=action.timeout,
        check_element_rect=action.check_rect,
      )

  def _wait_for_selector_impl(
    self,
    actions: Actions,
    selector: SelectorConfig,
    timeout: dt.timedelta,
    expected_count: int = 1,
    or_more: bool = False,
    check_element_rect: bool = False,
  ) -> None:
    if not selector.wait:
      return
    self.wait_for_element_impl(
      actions=actions,
      selector=selector.selector,
      timeout=timeout,
      expected_count=expected_count,
      or_more=or_more,
      scroll_into_view=selector.scroll_into_view,
      check_element_rect=check_element_rect,
      required=selector.required,
    )

  def wait_for_ready_state(
    self, action: i_action.WaitForReadyStateAction
  ) -> None:
    with self.actions(
      f"Wait for ready state {action.ready_state}", measure=False
    ) as actions:
      actions.wait_for_ready_state(action.ready_state, action.timeout)

  def inject_new_document_script(
    self, action: i_action.InjectNewDocumentScriptAction
  ) -> None:
    self.browser.run_script_on_new_document(action.script)

  def invoke_probe(self, action: BaseProbeAction) -> None:
    ctx = self.run.get_probe_context(action.probe_cls)
    if ctx is None:
      raise ProbeContextLookupError(action.probe_cls)

    with self.actions(f"Invoke Probe ({action.probe_cls.NAME})", measure=False):
      ctx.invoke(
        info_stack=self.info_stack, timeout=action.timeout, **action.kwargs
      )

  def open_devtools(self, action: i_action.OpenDevToolsAction) -> None:
    logging.info("Opening DevTools panel '%s'...", action.panel_name)
    DevToolsClient().open_frontend(self.browser, action.panel_name)

  def agent(self, action: i_action.AgentAction) -> None:
    with self.actions("AgentAction", measure=False):
      driver = AgentDriver(self, self.run, action)
      driver.execute()

  def screenshot_impl(
    self,
    suffix: str,
    annotations: Sequence[ScreenshotAnnotation] | None = None,
  ) -> None:
    ctx = self.run.get_probe_context(ScreenshotProbe)
    if not ctx:
      logging.debug(
        "No screenshot probe for screenshot on %s", repr(self.info_stack)
      )
      return
    assert isinstance(ctx, ScreenshotProbeContext)
    ctx.screenshot("_".join(self.info_stack) + f"_{suffix}", annotations)

  def add_failure_screenshot_annotation(
    self, annotation: ScreenshotAnnotation
  ) -> None:
    self._failure_screenshot_annotations.append(annotation)

  def failure_screenshot(self, suffix: str) -> None:
    self.screenshot_impl(suffix, self._failure_screenshot_annotations)

  def _maybe_navigate_to_about_blank(self, page: Page) -> None:
    if duration := page.about_blank_duration:
      self.browser.show_url("about:blank")
      self.run.runner.wait(duration)

  def run_page_multiple_tabs(
    self, tabs: TabController, pages: Iterable[Page]
  ) -> None:
    # TODO: refactor possible logics to TabController.
    for _ in tabs:
      try:
        for i, page in enumerate(pages):
          # Create a new tab for the multiple_tab case.
          if i > 0:
            self.browser.switch_to_new_tab()
            self._listener.handle_new_tab(self.run)
          page.run_with(self, False)
          self._listener.handle_page_run(self.run)
        self.browser.switch_to_new_tab()
        self._listener.handle_new_tab(self.run)
      except Exception as e:
        self._listener.handle_error(self.run, e)
        raise

  def run_combined_page(self, page: CombinedPage, multiple_tabs: bool) -> None:
    if multiple_tabs:
      self.run_page_multiple_tabs(page.tabs, page.pages)
    else:
      for sub_page in page.pages:
        sub_page.run_with(self, False)

  def run_interactive_page_once(self, page: InteractivePage) -> None:
    try:
      self.run_blocks(page.blocks)
      self._maybe_navigate_to_about_blank(page)
    except Exception:
      with self._info_stack_annotate("failure"):
        page.create_failure_artifacts(self.run)
      raise

  def run_interactive_page(
    self, page: InteractivePage, multiple_tabs: bool
  ) -> None:
    if multiple_tabs:
      self.run_page_multiple_tabs(page.tabs, [page])
    else:
      self.run_interactive_page_once(page)

  def run_login(self, page: InteractivePage, login: BaseLoginBlock) -> None:
    if self.browser.is_running or login.has_start_browser_action:
      with (
        page.performance_mark_scope(self.run, "login"),
        self._management_block_scope(page, "login"),
        self.browser.network.traffic_shaper.pause(),
      ):
        login.run_with(self)
      return

    with (
      self._management_block_scope(page, "login"),
      self.browser.network.traffic_shaper.pause(),
    ):
      login.run_os_login(self)
    self._pending_browser_logins.append((page, login))

  def run_setup(self, page: InteractivePage, setup: ActionBlock) -> None:
    with self._management_block_scope(page, "setup"):
      setup.run_with(self)

  def run_teardown(self, page: InteractivePage, teardown: ActionBlock) -> None:
    with self._management_block_scope(page, "teardown"):
      teardown.run_with(self)

  @contextlib.contextmanager
  def playback_iteration(self, i: int) -> Iterator[None]:
    assert self._info_stack is None, (
      f"Got unexpected info stack {self._info_stack}"
    )
    with self._info_stack_annotate(f"playback_{i}"):
      yield

  @contextlib.contextmanager
  def info_stack_annotate(self, name: str) -> Iterator[None]:
    with self._info_stack_annotate(name):
      yield

  @contextlib.contextmanager
  def _info_stack_annotate(self, name: str) -> Iterator[None]:
    parent_info_stack = self._info_stack
    try:
      if self._info_stack is not None:
        self._info_stack = (*self._info_stack, name)
      else:
        self._info_stack = (name,)
      yield
    finally:
      self._info_stack = parent_info_stack

  @contextlib.contextmanager
  def _management_block_scope(
    self, page: InteractivePage, name: str
  ) -> Iterator[None]:
    try:
      with exception.annotate(name):
        with self._info_stack_annotate(name):
          yield
    except Exception:
      with self._info_stack_annotate("failure"):
        page.create_failure_artifacts(self.run, "failure")
      raise

  def switch_tab(self, action: i_action.SwitchTabAction) -> None:
    with self.actions("SwitchTabAction", measure=False):
      self.browser.switch_tab(
        action.title,
        action.url,
        action.tab_index,
        action.relative_tab_index,
        action.timeout,
      )

  def switch_frame(self, action: i_action.SwitchFrameAction) -> None:
    with self.actions("SwitchFrameAction", measure=False):
      self.browser.switch_frame(action.selector)

  def close_tab(self, action: i_action.CloseTabAction) -> None:
    with self.actions("CloseTabAction", measure=False):
      self.browser.close_tab(
        action.title,
        action.url,
        action.tab_index,
        action.relative_tab_index,
        action.timeout,
      )

  def launch_app(self, action: i_action.LaunchAppAction) -> None:
    with self.actions(f"LaunchApp {action.component}", measure=False):
      self.browser_platform.launch_app(action.component, url=action.url)

  def close_app(self, action: i_action.CloseAppAction) -> None:
    with self.actions(f"CloseApp {action.package}", measure=False):
      self.browser_platform.close_app(action.package)

  def close_all_apps(self, action: i_action.CloseAllAppsAction) -> None:
    del action
    with self.actions("CloseAllAppsAction", measure=False):
      if self.browser.is_running:
        self.run.browser_session.stop_browser()
      self.browser_platform.close_all_apps()

  def rotate(self, action: i_action.RotateAction) -> None:
    with self.actions(f"Rotate {action.rotation.degrees}", measure=False):
      self.browser_platform.set_screen_rotation(action.rotation.degrees)

  def close_all_tabs(self, action: i_action.CloseAllTabsAction) -> None:
    del action
    with self.actions("CloseAllTabsAction", measure=False):
      self.browser.close_all_tabs()

  def start_browser(self, action: i_action.StartBrowserAction) -> None:
    if not self._pending_browser_logins:
      with self.actions("StartBrowserAction", measure=False):
        self.run.browser_session.start_browser(action.startup_urls)
      return

    pending_logins = tuple(self._pending_browser_logins)
    self._pending_browser_logins.clear()
    with self.actions("StartBrowserAction", measure=False):
      self.run.browser_session.start_browser()
    for page, login in pending_logins:
      with (
        page.performance_mark_scope(self.run, "login"),
        exception.annotate("login"),
        self._info_stack_annotate("login"),
        self.browser.network.traffic_shaper.pause(),
      ):
        login.run_browser_login(self)
    if startup_urls := action.startup_urls:
      with self.actions("StartBrowserUrls", measure=False) as actions:
        actions.show_url(startup_urls[0], target=WindowTarget.SELF)
        for url in startup_urls[1:]:
          actions.show_url(url, target=WindowTarget.NEW_TAB)

  def stop_browser(self, action: i_action.StopBrowserAction) -> None:
    del action
    with self.actions("StopBrowserAction", measure=False):
      self.run.browser_session.stop_browser()
