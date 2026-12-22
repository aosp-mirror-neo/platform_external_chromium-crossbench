# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import datetime as dt
import time
from typing import TYPE_CHECKING, Final, Sequence, override
from unittest import mock

from crossbench.benchmarks.web_power import media_playback
from crossbench.benchmarks.web_power.base import (
  WebPowerSiteConfig,
  WebPowerVersion,
)
from crossbench.benchmarks.web_power.media_playback import (
  AmbientMode,
  WebPowerMediaPlaybackBenchmark,
  WebPowerMediaPlaybackStory,
)
from crossbench.benchmarks.web_power.media_player_layout import (
  DesktopMediaPlayerLayout,
  MediaPlayerLayout,
  MobileMediaPlayerLayout,
)
from crossbench.benchmarks.web_power.volume_helper import VolumeMode
from crossbench.runner.timing import Timing
from tests import test_helper
from tests.crossbench.base import BaseCrossbenchTestCase
from tests.crossbench.benchmarks.web_power.test_base import (
  BaseWebPowerBenchmarkTestCase,
)

if TYPE_CHECKING:
  from tests.crossbench.mock_browser import MockBrowser

_PLAYBACK: Final[dt.timedelta] = dt.timedelta(seconds=100)
# Each layout, with the fullscreen button that it taps.
_FULLSCREEN_BUTTONS: Final[tuple[tuple[MediaPlayerLayout, str], ...]] = (
  (
    MobileMediaPlayerLayout(),
    MobileMediaPlayerLayout._by_aria_label("button", "screen"),
  ),
  (DesktopMediaPlayerLayout(), DesktopMediaPlayerLayout._FULLSCREEN),
)


def _create_story(
  inline_ratio: float | None = None,
) -> WebPowerMediaPlaybackStory:
  return WebPowerMediaPlaybackStory(
    name_suffix="test",
    site_config=WebPowerSiteConfig(url="https://youtube.com"),
    duration=_PLAYBACK,
    inline_ratio=inline_ratio,
  )


class _PlaybackPage:
  """A fake page that records the waits and user taps of a story's run().

  Taps (JS run with a user gesture) take tap_duration on the page's clock and
  put the page into fullscreen, unless fullscreen_works is False.
  """

  def __init__(
    self,
    fullscreen_works: bool = True,
    tap_duration: dt.timedelta = dt.timedelta(),
    timing: Timing | None = None,
  ) -> None:
    self.events: list[tuple[str, object]] = []
    self.waits: list[dt.timedelta] = []
    self.is_fullscreen: bool = False
    self._fullscreen_works: bool = fullscreen_works
    self._tap_duration: dt.timedelta = tap_duration
    self._now: float = 1000.0
    self.actions = mock.MagicMock()
    self.actions.timing = timing or Timing()
    # The player controls are already visible.
    self.actions.js.return_value = False
    self.actions.wait.side_effect = self._wait
    self.actions.wait_js_condition.side_effect = self._wait_js_condition
    self.run = mock.MagicMock()
    self.run.actions.return_value.__enter__.return_value = self.actions
    self.run.browser.js_with_user_gesture.side_effect = self._tap

  def play(
    self,
    story: WebPowerMediaPlaybackStory,
    layout: MediaPlayerLayout | None = None,
  ) -> None:
    """Runs the story's measured playback against this page.

    The page has the given layout (mobile by default), as if story.setup()
    had detected it.
    """
    story._layout = layout or MobileMediaPlayerLayout()
    with mock.patch.object(time, "monotonic", self._monotonic):
      story.run(self.run)

  def _monotonic(self) -> float:
    return self._now

  def _wait(self, duration: dt.timedelta, absolute_time: bool = False) -> None:
    scaled = self.actions.timing.timedelta(
      duration, absolute_time=absolute_time
    )
    self.events.append(("wait", scaled))
    self.waits.append(scaled)
    self._now += scaled.total_seconds()

  def _tap(self, js_code: str) -> None:
    self.events.append(("tap", js_code))
    self._now += self._tap_duration.total_seconds()
    self.is_fullscreen = self._fullscreen_works

  def _wait_js_condition(self, js_code: str, **kwargs: object) -> None:
    del kwargs
    if "fullscreenElement" in js_code and not self.is_fullscreen:
      raise TimeoutError("Timed out waiting for fullscreen")


_URL: Final[str] = "https://youtube.com"

# The tests below answer the JS run by story.setup() in call order. Every JS
# wait is met on the first poll, and None answers JS whose result is unused.
_MET: Final[bool] = True
# Waits for an element, then clicks it.
_CLICK: Final[tuple[object, ...]] = (_MET, None)
# Waits for the video, then calls pause(), play() or sets currentTime.
_VIDEO_CONTROL: Final[tuple[object, ...]] = (_MET, None)
# Waits for the load, flags the reload, clicks 'Accept', waits for the reload.
_CONSENT: Final[tuple[object, ...]] = (_MET, None, *_CLICK, _MET, _MET)


def _detect(root_tag: str) -> tuple[object, ...]:
  """Waits for a known root element, then lists the roots."""
  return (_MET, [root_tag])


# A mobile page with visible controls and ambient mode on.
_MOBILE_SETUP_JS_RESULTS: Final[tuple[object, ...]] = (
  *_CONSENT,
  *_detect("ytm-app"),
  *_CLICK,  # Focus_Tap
  *_VIDEO_CONTROL,  # Pause_Video
  False,  # Full_Screen: the controls are visible.
  _MET,  # Full_Screen: the button is found, then clicked with a gesture.
  _MET,  # Full_Screen: the page is in fullscreen.
  False,  # Set_Quality: the controls are visible.
  *_CLICK,  # Settings
  *_CLICK,  # Quality
  *_CLICK,  # 1080p
  False,  # Set_Ambient_Mode: the controls are visible.
  *_CLICK,  # Settings
  True,  # The ambient mode toggle exists.
  _MET,
  True,  # Ambient mode is on.
  *_CLICK,  # Ambient mode toggle
  False,  # Seek_To_Start: the controls are visible.
  *_VIDEO_CONTROL,  # Seek_To_Start
  *_VIDEO_CONTROL,  # Resume_Playback
)

# A desktop page with a Premium quality upsell and ambient mode off.
_DESKTOP_SETUP_JS_RESULTS: Final[tuple[object, ...]] = (
  *_CONSENT,
  *_detect("ytd-app"),
  *_CLICK,  # Focus_Tap
  *_VIDEO_CONTROL,  # Pause_Video
  _MET,  # Full_Screen: the button is found, then clicked with a gesture.
  _MET,  # Full_Screen: the page is in fullscreen.
  _MET,  # Stats_For_Nerds: the player is found.
  None,  # The context menu is opened.
  *_CLICK,  # Stats for nerds
  False,  # Set_Quality: the settings menu is closed.
  *_CLICK,  # Settings
  _MET,  # The settings menu is visible.
  *_CLICK,  # Quality
  _MET,  # The quality submenu is rendered.
  ["1080p Premium Enhanced bitrate", "1080p HD"],
  *_CLICK,  # 1080p HD
  False,  # Set_Ambient_Mode: the settings menu is closed.
  *_CLICK,  # Settings
  _MET,  # The settings menu is visible.
  True,  # The ambient mode toggle exists.
  _MET,
  False,  # Ambient mode is off.
  *_CLICK,  # Ambient mode toggle
  *_CLICK,  # Settings, to close the menu.
  *_VIDEO_CONTROL,  # Seek_To_Start
  *_VIDEO_CONTROL,  # Resume_Playback
)


def _page_actions(browser: MockBrowser) -> list[str]:
  """Returns the invoked JS that acts on the page, skipping JS queries."""
  scripts = [js.script for js in browser.invoked_js]
  return [
    script
    for script in scripts
    if isinstance(script, str)
    and not script.lstrip().startswith(("return", "let ", "const "))
  ]


def _click(selector: str) -> str:
  return f"({selector}).click();"


class WebPowerMediaPlaybackStoryTestCase(BaseCrossbenchTestCase):
  def test_instantiate_default(self) -> None:
    story = WebPowerMediaPlaybackStory(
      name_suffix="test",
      site_config=WebPowerSiteConfig(url="https://youtube.com"),
    )
    self.assertEqual(story.url, "https://youtube.com")
    self.assertEqual(story.playback_duration, story.DEFAULT_DURATION)
    self.assertEqual(
      story.stabilization_time, story.site_config.default_stabilization_time
    )
    self.assertEqual(story.stats, story.DEFAULT_STATS)
    self.assertEqual(story.volume, story.DEFAULT_VOLUME)
    self.assertEqual(story.ambient_mode, story.DEFAULT_AMBIENT_MODE)
    self.assertTrue(story.fullscreen)
    self.assertEqual(story.inline_ratio, 0.0)

  def test_instantiate_custom(self) -> None:
    duration = dt.timedelta(seconds=30)
    stabilization = dt.timedelta(seconds=5)
    story = WebPowerMediaPlaybackStory(
      name_suffix="test",
      site_config=WebPowerSiteConfig(url="https://youtube.com"),
      duration=duration,
      stabilization_time=stabilization,
      stats=True,
      volume=VolumeMode.OFF,
      ambient_mode=AmbientMode.UNCHANGED,
    )
    self.assertEqual(story.url, "https://youtube.com")
    self.assertEqual(story.playback_duration, duration)
    self.assertEqual(story.stabilization_time, stabilization)
    self.assertTrue(story.stats)
    self.assertEqual(story.volume, VolumeMode.OFF)
    self.assertEqual(story.ambient_mode, AmbientMode.UNCHANGED)

  def test_instantiate_inline_ratio_between_0_and_1(self) -> None:
    story = _create_story(inline_ratio=0.55)
    self.assertEqual(story.inline_ratio, 0.55)
    self.assertFalse(story.fullscreen)

  def test_instantiate_inline_ratio_0_is_fullscreen(self) -> None:
    story = _create_story(inline_ratio=0.0)
    self.assertEqual(story.inline_ratio, 0.0)
    self.assertTrue(story.fullscreen)

  def test_instantiate_inline_ratio_1_is_inline(self) -> None:
    story = _create_story(inline_ratio=1.0)
    self.assertEqual(story.inline_ratio, 1.0)
    self.assertFalse(story.fullscreen)

  def test_instantiate_inline_ratio_out_of_range(self) -> None:
    for inline_ratio in (-0.1, 1.1):
      with (
        self.subTest(inline_ratio=inline_ratio),
        self.assertRaises(argparse.ArgumentTypeError),
      ):
        _create_story(inline_ratio=inline_ratio)

  def test_parse_inline_ratio(self) -> None:
    for value, expected in (("0", 0.0), ("0.55", 0.55), (1, 1.0)):
      with self.subTest(value=value):
        self.assertEqual(
          WebPowerMediaPlaybackStory.parse_inline_ratio(value), expected
        )

  def test_parse_inline_ratio_invalid(self) -> None:
    for value in (-0.1, 1.1, "half"):
      with (
        self.subTest(value=value),
        self.assertRaisesRegex(argparse.ArgumentTypeError, "inline-ratio"),
      ):
        WebPowerMediaPlaybackStory.parse_inline_ratio(value)

  def test_run_without_transition_only_waits(self) -> None:
    for inline_ratio in (0.0, 1.0):
      with self.subTest(inline_ratio=inline_ratio):
        page = _PlaybackPage()
        page.play(_create_story(inline_ratio=inline_ratio))
        self.assertEqual(page.events, [("wait", _PLAYBACK)])

  def test_run_inline_ratio_enters_fullscreen_part_way(self) -> None:
    for layout, button in _FULLSCREEN_BUTTONS:
      with self.subTest(layout=type(layout).__name__):
        page = _PlaybackPage()
        page.play(_create_story(inline_ratio=0.55), layout)
        self.assertEqual(
          page.events,
          [
            ("wait", _PLAYBACK * 0.55),
            ("tap", _click(button)),
            ("wait", _PLAYBACK * 0.45),
          ],
        )
        self.assertTrue(page.is_fullscreen)

  def test_run_inline_ratio_keeps_playback_duration(self) -> None:
    # Entering fullscreen takes time, which must come out of the fullscreen
    # part rather than extend the measured window.
    tap_duration = dt.timedelta(seconds=2)
    page = _PlaybackPage(tap_duration=tap_duration)
    page.play(_create_story(inline_ratio=0.55))
    waited = sum(page.waits, dt.timedelta())
    self.assertAlmostEqual(
      waited.total_seconds(), (_PLAYBACK - tap_duration).total_seconds(), 3
    )

  def test_run_inline_ratio_respects_timing_unit(self) -> None:
    timing = Timing(unit=dt.timedelta(seconds=2))
    tap_duration = dt.timedelta(seconds=2)
    page = _PlaybackPage(tap_duration=tap_duration, timing=timing)
    page.play(_create_story(inline_ratio=0.55))
    expected_total = timing.timedelta(_PLAYBACK) - tap_duration
    waited = sum(page.waits, dt.timedelta())
    self.assertAlmostEqual(
      waited.total_seconds(), expected_total.total_seconds(), 3
    )

  def test_run_inline_ratio_overrun_warns_and_skips_fullscreen_wait(
    self,
  ) -> None:
    fullscreen_budget = _PLAYBACK * 0.45
    for tap_duration in (
      fullscreen_budget,
      fullscreen_budget + dt.timedelta(seconds=1),
    ):
      with self.subTest(tap_duration=str(tap_duration)):
        page = _PlaybackPage(tap_duration=tap_duration)
        with self.assertLogs(level="WARNING") as logs:
          page.play(_create_story(inline_ratio=0.55))
        self.assertEqual([kind for kind, _ in page.events], ["wait", "tap"])
        self.assertEqual(page.waits, [_PLAYBACK * 0.55])
        self.assertTrue(
          any("longer than the fullscreen part" in msg for msg in logs.output)
        )

  def test_run_inline_ratio_fails_if_fullscreen_does_not_start(self) -> None:
    for layout, _ in _FULLSCREEN_BUTTONS:
      with self.subTest(layout=type(layout).__name__):
        page = _PlaybackPage(fullscreen_works=False)
        with self.assertRaises(TimeoutError):
          page.play(_create_story(inline_ratio=0.55), layout)

  def test_setup_drives_detected_layout(self) -> None:
    story = WebPowerMediaPlaybackStory(
      name_suffix="test",
      site_config=WebPowerSiteConfig(url="https://youtube.com"),
      stats=True,
      ambient_mode=AmbientMode.ON,
    )
    layout = mock.create_autospec(DesktopMediaPlayerLayout, instance=True)
    run = mock.MagicMock()
    run.browser_platform.is_android = True
    with (
      mock.patch.object(media_playback, "AndroidVolumeController"),
      mock.patch.object(MediaPlayerLayout, "detect", return_value=layout),
    ):
      story.setup(run)

    block_names = [call.args[0] for call in run.actions.call_args_list]
    self.assertEqual(
      block_names,
      [
        "Show URL",
        "Stabilization",
        "Consent_Banner",
        "Detect_Layout",
        "Focus_Tap",
        "Pause_Video",
        "Full_Screen",
        "Stats_For_Nerds",
        "Set_Quality",
        "Set_Ambient_Mode",
        "Seek_To_Start",
        "Resume_Playback",
      ],
    )
    self.assertEqual(
      [call[0] for call in layout.method_calls],
      [
        "focus_player",
        "pause",
        "enter_fullscreen",
        "enable_stats",
        "set_quality",
        "set_ambient_mode",
        "seek",
        "resume",
      ],
    )
    layout.enter_fullscreen.assert_called_once_with(mock.ANY, run.browser)
    layout.set_quality.assert_called_once_with(mock.ANY, "1080p")
    layout.set_ambient_mode.assert_called_once_with(mock.ANY, True)
    layout.seek.assert_called_once_with(mock.ANY, 0)

  def _run_setup(
    self, story: WebPowerMediaPlaybackStory, js_results: Sequence[object]
  ) -> tuple[MockBrowser, mock.MagicMock]:
    """Runs story.setup() on a mock browser that answers with js_results."""
    browser = self.browsers[0]
    mock_run = self.mock_run(browser=browser)
    for result in js_results:
      browser.expect_js(result=result)
    with mock.patch.object(browser, "js_with_user_gesture") as gesture:
      story.setup(mock_run)
    self.assertSequenceEqual(browser.expected_js, [])
    self.assertEqual(browser.url_list, [_URL])
    # The layout is detected on the page reloaded after accepting consent.
    scripts = [js.script for js in browser.invoked_js]
    reload_index = scripts.index("return !window.__waiting_for_reload;")
    detect_index = scripts.index(
      "return arguments[0].some(tag => !!document.querySelector(tag));"
    )
    self.assertGreater(detect_index, reload_index)
    return browser, gesture

  def test_setup_on_mobile_page(self) -> None:
    story = WebPowerMediaPlaybackStory(
      name_suffix="test",
      site_config=WebPowerSiteConfig(url=_URL),
      volume=VolumeMode.UNCHANGED,
      ambient_mode=AmbientMode.OFF,
    )
    browser, gesture = self._run_setup(story, _MOBILE_SETUP_JS_RESULTS)

    layout = MobileMediaPlayerLayout()
    video = layout._VIDEO_SELECTOR
    settings = _click(layout._settings_button())
    gesture.assert_called_once_with(
      _click(layout._by_aria_label("button", "screen"))
    )
    self.assertEqual(
      _page_actions(browser),
      [
        "window.__waiting_for_reload = true;",
        _click(layout._by_aria_label("button", "Accept")),
        _click(video),
        f"{video}.pause();",
        settings,
        _click(layout._by_selector_and_text("span", "Quality")),
        _click(layout._by_selector_and_text("span", "1080p")),
        settings,
        _click(layout._ambient_mode_toggle()),
        f"{video}.currentTime = 0;",
        f"{video}.play();",
      ],
    )

  def test_setup_on_desktop_page(self) -> None:
    story = WebPowerMediaPlaybackStory(
      name_suffix="test",
      site_config=WebPowerSiteConfig(url=_URL),
      stats=True,
      volume=VolumeMode.UNCHANGED,
      ambient_mode=AmbientMode.ON,
    )
    browser, gesture = self._run_setup(story, _DESKTOP_SETUP_JS_RESULTS)

    layout = DesktopMediaPlayerLayout()
    video = layout._VIDEO_SELECTOR
    settings = _click(layout._SETTINGS)
    gesture.assert_called_once_with(_click(layout._FULLSCREEN))
    self.assertEqual(
      _page_actions(browser),
      [
        "window.__waiting_for_reload = true;",
        _click(layout._by_aria_label("button", "Accept")),
        _click(video),
        f"{video}.pause();",
        f"({layout._PLAYER}).dispatchEvent(new MouseEvent('contextmenu', "
        "{bubbles: true, cancelable: true}));",
        _click(
          layout._by_selector_and_text(
            layout._CONTEXT_MENU_LABEL, "Stats for nerds"
          )
        ),
        settings,
        _click(layout._menu_label("Quality")),
        _click(layout._menu_label("1080p HD")),
        settings,
        _click(layout._ambient_mode_toggle()),
        settings,
        f"{video}.currentTime = 0;",
        f"{video}.play();",
      ],
    )


class WebPowerMediaPlaybackBenchmarkTestCase(BaseWebPowerBenchmarkTestCase):
  @property
  @override
  def benchmark_cls(self) -> type[WebPowerMediaPlaybackBenchmark]:
    return WebPowerMediaPlaybackBenchmark

  def test_kwargs_from_cli_defaults(self) -> None:
    args = self.parse_args("--site", "youtube")
    kwargs = WebPowerMediaPlaybackBenchmark.kwargs_from_cli(args)
    story = self.extract_single_story(kwargs, WebPowerMediaPlaybackStory)
    self.assertEqual(story.url, "https://www.youtube.com/watch?v=XITHbsUUlYI")
    self.assertEqual(story.volume, "on")
    self.assertEqual(
      story.playback_duration, WebPowerMediaPlaybackStory.DEFAULT_DURATION
    )
    self.assertEqual(
      story.stabilization_time, story.site_config.default_stabilization_time
    )
    self.assertFalse(story.stats)
    self.assertEqual(story.ambient_mode, AmbientMode.OFF)
    self.assertEqual(story.inline_ratio, 0.0)
    self.assertTrue(story.fullscreen)

  def test_kwargs_from_cli_custom(self) -> None:
    args = self.parse_args(
      "--site=youtube",
      "--volume=off",
      "--duration=45s",
      "--stabilization-time=15s",
      "--stats",
      "--ambient-mode=unchanged",
    )
    kwargs = WebPowerMediaPlaybackBenchmark.kwargs_from_cli(args)
    story = self.extract_single_story(kwargs, WebPowerMediaPlaybackStory)
    self.assertEqual(story.url, "https://www.youtube.com/watch?v=XITHbsUUlYI")
    self.assertEqual(story.volume, "off")
    self.assertEqual(story.playback_duration, dt.timedelta(seconds=45))
    self.assertEqual(story.stabilization_time, dt.timedelta(seconds=15))
    self.assertTrue(story.stats)
    self.assertEqual(story.ambient_mode, AmbientMode.UNCHANGED)

  def _story_from_cli(self, *args: str) -> WebPowerMediaPlaybackStory:
    kwargs = WebPowerMediaPlaybackBenchmark.kwargs_from_cli(
      self.parse_args(*args)
    )
    return self.extract_single_story(kwargs, WebPowerMediaPlaybackStory)

  def test_kwargs_from_cli_inline_ratio_value(self) -> None:
    story = self._story_from_cli("--site=youtube", "--inline-ratio=0.4")
    self.assertEqual(story.inline_ratio, 0.4)
    self.assertFalse(story.fullscreen)

  def test_kwargs_from_cli_inline_ratio_0_is_fullscreen(self) -> None:
    for version in WebPowerVersion:
      with self.subTest(version=version.value):
        story = self._story_from_cli(
          "--site=youtube",
          f"--web-power-version={version.value}",
          "--inline-ratio=0",
        )
        self.assertEqual(story.inline_ratio, 0.0)
        self.assertTrue(story.fullscreen)

  def test_kwargs_from_cli_inline_ratio_1_is_inline(self) -> None:
    story = self._story_from_cli("--site=youtube", "--inline-ratio=1")
    self.assertEqual(story.inline_ratio, 1.0)
    self.assertFalse(story.fullscreen)

  def test_kwargs_from_cli_v1_inline_ratio_default(self) -> None:
    story = self._story_from_cli("--site=youtube", "--web-power-version=1.1")
    self.assertEqual(
      story.inline_ratio,
      WebPowerMediaPlaybackStory.default_inline_ratio(WebPowerVersion.V1_1),
    )
    self.assertTrue(story.fullscreen)

  def test_kwargs_from_cli_v2_inline_ratio_default(self) -> None:
    story = self._story_from_cli("--site=youtube", "--web-power-version=2")
    self.assertEqual(
      story.inline_ratio,
      WebPowerMediaPlaybackStory.default_inline_ratio(WebPowerVersion.V2_0),
    )
    self.assertFalse(story.fullscreen)

  def test_kwargs_from_cli_ambient_mode(self) -> None:
    for mode_str, mode_enum in (
      ("on", AmbientMode.ON),
      ("off", AmbientMode.OFF),
      ("unchanged", AmbientMode.UNCHANGED),
    ):
      args = self.parse_args("--site=youtube", f"--ambient-mode={mode_str}")
      kwargs = WebPowerMediaPlaybackBenchmark.kwargs_from_cli(args)
      story = self.extract_single_story(kwargs, WebPowerMediaPlaybackStory)
      self.assertEqual(story.ambient_mode, mode_enum)

  def test_kwargs_from_cli_volume(self) -> None:
    for vol, expected_vol in (
      ("off", VolumeMode.OFF),
      ("on", VolumeMode.ON),
      ("unchanged", VolumeMode.UNCHANGED),
    ):
      args = self.parse_args("--site=youtube", f"--volume={vol}")
      kwargs = WebPowerMediaPlaybackBenchmark.kwargs_from_cli(args)
      story = self.extract_single_story(kwargs, WebPowerMediaPlaybackStory)
      self.assertEqual(story.volume, expected_vol)

  def test_kwargs_from_cli_invalid(self) -> None:
    with self.assertRaisesRegex(argparse.ArgumentError, "--ambient-mode"):
      self.parse_args("--ambient-mode=invalid")
    with self.assertRaisesRegex(argparse.ArgumentError, "--volume"):
      self.parse_args("--volume=invalid")
    with self.assertRaisesRegex(argparse.ArgumentError, "--duration"):
      self.parse_args("--duration=-1s")
    with self.assertRaisesRegex(argparse.ArgumentError, "--duration"):
      self.parse_args("--duration=0s")
    with self.assertRaisesRegex(argparse.ArgumentError, "--inline-ratio"):
      self.parse_args("--inline-ratio")
    with self.assertRaisesRegex(argparse.ArgumentError, "--inline-ratio"):
      self.parse_args("--inline-ratio=-0.1")
    with self.assertRaisesRegex(argparse.ArgumentError, "--inline-ratio"):
      self.parse_args("--inline-ratio=1.1")
    with self.assertRaisesRegex(argparse.ArgumentError, "--inline-ratio"):
      self.parse_args("--inline-ratio=invalid")

  def test_from_cli_args(self) -> None:
    args = self.parse_args(
      "--site=youtube",
      "--stats",
      "--volume=off",
      "--ambient-mode=on",
      "--inline-ratio=1",
      "--duration=30s",
    )
    benchmark = WebPowerMediaPlaybackBenchmark.from_cli_args(args)
    self.assertEqual(len(benchmark.stories), 1)
    story = benchmark.stories[0]
    self.assertIsInstance(story, WebPowerMediaPlaybackStory)
    self.assertTrue(story.stats)
    self.assertEqual(story.volume, VolumeMode.OFF)
    self.assertEqual(story.ambient_mode, AmbientMode.ON)
    self.assertEqual(story.inline_ratio, 1.0)
    self.assertFalse(story.fullscreen)
    self.assertEqual(story.playback_duration, dt.timedelta(seconds=30))


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
