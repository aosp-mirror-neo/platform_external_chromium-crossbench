# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import datetime as dt
import time
from typing import Final, override
from unittest import mock

from crossbench.benchmarks.web_power.base import WebPowerSiteConfig
from crossbench.benchmarks.web_power.media_playback import (
  AmbientMode,
  WebPowerMediaPlaybackBenchmark,
  WebPowerMediaPlaybackStory,
)
from crossbench.benchmarks.web_power.volume_helper import VolumeMode
from crossbench.runner.timing import Timing
from tests import test_helper
from tests.crossbench.base import BaseCrossbenchTestCase
from tests.crossbench.benchmarks.web_power.test_base import (
  BaseWebPowerBenchmarkTestCase,
)

_PLAYBACK: Final[dt.timedelta] = dt.timedelta(seconds=100)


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

  def play(self, story: WebPowerMediaPlaybackStory) -> None:
    """Runs the story's measured playback against this page."""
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
    page = _PlaybackPage()
    page.play(_create_story(inline_ratio=0.55))
    self.assertEqual([kind for kind, _ in page.events], ["wait", "tap", "wait"])
    self.assertEqual(page.events[0], ("wait", _PLAYBACK * 0.55))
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
    page = _PlaybackPage(fullscreen_works=False)
    with self.assertRaises(TimeoutError):
      page.play(_create_story(inline_ratio=0.55))

  def test_evaluate_with_gesture_delegates_to_browser(self) -> None:
    story = WebPowerMediaPlaybackStory(
      name_suffix="test",
      site_config=WebPowerSiteConfig(url="https://youtube.com"),
    )
    browser = mock.Mock()
    story._evaluate_with_gesture(browser, "button.click();")
    browser.js_with_user_gesture.assert_called_once_with("button.click();")

  def test_has_ambient_mode(self) -> None:
    story = WebPowerMediaPlaybackStory(
      name_suffix="test",
      site_config=WebPowerSiteConfig(url="https://youtube.com"),
    )
    mock_actions = mock.MagicMock()
    mock_actions.js.return_value = True
    self.assertTrue(story._has_ambient_mode(mock_actions))
    mock_actions.js.return_value = False
    self.assertFalse(story._has_ambient_mode(mock_actions))

  def test_is_ambient_mode_on(self) -> None:
    story = WebPowerMediaPlaybackStory(
      name_suffix="test",
      site_config=WebPowerSiteConfig(url="https://youtube.com"),
    )
    mock_actions = mock.MagicMock()
    mock_actions.js.return_value = True
    self.assertTrue(story._is_ambient_mode_on(mock_actions))
    mock_actions.js.return_value = False
    self.assertFalse(story._is_ambient_mode_on(mock_actions))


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

  def test_kwargs_from_cli_inline_ratio_without_value(self) -> None:
    story = self._story_from_cli("--site=youtube", "--inline-ratio")
    self.assertEqual(
      story.inline_ratio, WebPowerMediaPlaybackStory.ENABLED_INLINE_RATIO
    )
    self.assertFalse(story.fullscreen)

  def test_kwargs_from_cli_inline_ratio_without_value_before_site(
    self,
  ) -> None:
    story = self._story_from_cli("--inline-ratio", "--site=youtube")
    self.assertEqual(
      story.inline_ratio, WebPowerMediaPlaybackStory.ENABLED_INLINE_RATIO
    )

  def test_kwargs_from_cli_inline_ratio_value(self) -> None:
    story = self._story_from_cli("--site=youtube", "--inline-ratio=0.4")
    self.assertEqual(story.inline_ratio, 0.4)
    self.assertFalse(story.fullscreen)

  def test_kwargs_from_cli_inline_ratio_0_is_fullscreen(self) -> None:
    story = self._story_from_cli("--site=youtube", "--inline-ratio=0")
    self.assertEqual(story.inline_ratio, 0.0)
    self.assertTrue(story.fullscreen)

  def test_kwargs_from_cli_inline_ratio_1_is_inline(self) -> None:
    story = self._story_from_cli("--site=youtube", "--inline-ratio=1")
    self.assertEqual(story.inline_ratio, 1.0)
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
