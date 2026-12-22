# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import datetime as dt
import enum
import logging
import time
from typing import TYPE_CHECKING, ClassVar, Final, assert_never, override

from crossbench.benchmarks.web_power.base import (
  DEFAULT_VERSION,
  WebPowerBenchmarkBase,
  WebPowerSiteConfig,
  WebPowerStory,
  WebPowerStoryFilter,
  WebPowerVersion,
  _value_or,
)
from crossbench.benchmarks.web_power.media_player_layout import (
  MediaPlayerLayout,
)
from crossbench.benchmarks.web_power.volume_helper import (
  AndroidVolumeController,
  VolumeMode,
)
from crossbench.parse import DurationParser, NumberParser

if TYPE_CHECKING:
  from crossbench.cli.parser import CBArgumentParser
  from crossbench.runner.actions import Actions
  from crossbench.runner.run import Run


class AmbientMode(enum.StrEnum):
  ON = "on"
  OFF = "off"
  UNCHANGED = "unchanged"


class WebPowerMediaPlaybackStory(WebPowerStory):
  IS_SCENARIO_CLASS = True
  REQUIRES_AUTOPLAY: ClassVar[bool] = True
  DEFAULT_DURATION: ClassVar[dt.timedelta] = dt.timedelta(seconds=120)
  DEFAULT_STATS: ClassVar[bool] = False
  DEFAULT_VOLUME: ClassVar[VolumeMode] = VolumeMode.ON
  DEFAULT_AMBIENT_MODE: ClassVar[AmbientMode] = AmbientMode.OFF
  _FULLSCREEN_INLINE_RATIO: ClassVar[float] = 0.0
  _PARTIAL_INLINE_RATIO: ClassVar[float] = 0.55

  @classmethod
  def default_inline_ratio(
    cls, version: WebPowerVersion = DEFAULT_VERSION
  ) -> float:
    match version:
      case WebPowerVersion.V1_1:
        return cls._FULLSCREEN_INLINE_RATIO
      case WebPowerVersion.V2_0:
        return cls._PARTIAL_INLINE_RATIO
    assert_never(version)

  @classmethod
  @override
  def story_name_cls(cls) -> str:
    return "media-playback"

  @classmethod
  @override
  def all_story_names(cls) -> tuple[str, ...]:
    return ("youtube",)

  @classmethod
  def parse_inline_ratio(cls, value: object) -> float:
    """Parses the fraction of playback to spend inline, between 0 and 1."""
    return NumberParser.float_range(0.0, 1.0, name="inline-ratio")(value)

  def __init__(
    self,
    name_suffix: str,
    site_config: WebPowerSiteConfig,
    duration: dt.timedelta | None = None,
    stabilization_time: dt.timedelta | None = None,
    stats: bool | None = None,
    volume: VolumeMode | None = None,
    ambient_mode: AmbientMode | None = None,
    inline_ratio: float | None = None,
    web_power_version: WebPowerVersion = DEFAULT_VERSION,
  ) -> None:
    self.playback_duration: Final[dt.timedelta] = _value_or(
      duration, self.DEFAULT_DURATION
    )
    stabilization_time = _value_or(
      stabilization_time, site_config.default_stabilization_time
    )
    self.stats: Final[bool] = _value_or(stats, self.DEFAULT_STATS)
    self.volume: Final[VolumeMode] = _value_or(volume, self.DEFAULT_VOLUME)
    self.ambient_mode: Final[AmbientMode] = _value_or(
      ambient_mode, self.DEFAULT_AMBIENT_MODE
    )
    self.inline_ratio: Final[float] = self.parse_inline_ratio(
      _value_or(inline_ratio, self.default_inline_ratio(web_power_version))
    )
    self.fullscreen: Final[bool] = self.inline_ratio == 0.0

    total_duration = (
      stabilization_time
      + self.setup_max_duration
      + self.playback_duration
      + WebPowerStory.DEFAULT_GRACE_PERIOD
    )
    super().__init__(
      name_suffix, site_config, total_duration, stabilization_time
    )
    self._layout: MediaPlayerLayout | None = None

  # This property guesstimates the maximum total duration of setup.
  # The alternative would have been to construct a self._recipe that consists
  # of commands, each with a run() method and a max_duration property.
  # However, that'd have been overkill (and less readable).
  @property
  def setup_max_duration(self) -> dt.timedelta:
    return dt.timedelta(seconds=20)

  @override
  def setup(self, run: Run) -> None:
    if self.volume != VolumeMode.UNCHANGED:
      if not run.browser_platform.is_android:
        raise ValueError(
          f"The --volume={self.volume} option is only supported on Android, "
          f"but the active platform is {run.browser_platform}."
        )
      AndroidVolumeController(run.browser_platform).configure_volume(
        self.volume
      )

    super().setup(run)

    with run.actions("Consent_Banner", verbose=True) as actions:
      MediaPlayerLayout.accept_consent(actions)

    # The player layout depends on the loaded page (e.g. a mobile or a desktop
    # recorded WPR archive). It is detected after the consent reload, so it
    # inspects the page that is played back.
    with run.actions("Detect_Layout", verbose=True) as actions:
      self._layout = MediaPlayerLayout.detect(actions)

    with run.actions("Focus_Tap", verbose=True) as actions:
      self._layout.focus_player(actions)

    with run.actions("Pause_Video", verbose=True) as actions:
      self._layout.pause(actions)

    if self.fullscreen:
      with run.actions("Full_Screen", verbose=True) as actions:
        self._layout.enter_fullscreen(actions, run.browser)

    if self.stats:
      with run.actions("Stats_For_Nerds", verbose=True) as actions:
        self._layout.enable_stats(actions)

    with run.actions("Set_Quality", verbose=True) as actions:
      self._layout.set_quality(actions, "1080p")

    if self.ambient_mode != AmbientMode.UNCHANGED:
      assert self.ambient_mode in (AmbientMode.OFF, AmbientMode.ON)
      is_on = self.ambient_mode == AmbientMode.ON
      with run.actions("Set_Ambient_Mode", verbose=True) as actions:
        self._layout.set_ambient_mode(actions, is_on)

    with run.actions("Seek_To_Start", verbose=True) as actions:
      self._layout.seek(actions, 0)

    with run.actions("Resume_Playback", verbose=True) as actions:
      self._layout.resume(actions)

  @override
  def run(self, run: Run) -> None:
    with run.actions(
      "Media_Playback",
      verbose=True,
      performance_mark=WebPowerStory.MEASUREMENT_MARK,
    ) as actions:
      if 0.0 < self.inline_ratio < 1.0:
        self._play_inline_then_fullscreen(run, actions)
      else:
        actions.wait(self.playback_duration)

  def _play_inline_then_fullscreen(self, run: Run, actions: Actions) -> None:
    assert isinstance(self._layout, MediaPlayerLayout), (
      "Media player layout must be detected"
    )
    inline_duration = self.playback_duration * self.inline_ratio
    actions.wait(inline_duration)
    # Keep the measured window at exactly playback_duration: the time it takes
    # to enter fullscreen comes out of the fullscreen part. Convert with the
    # same time unit as actions.wait(), unlike actions.wait_until(), which
    # uses the timeout unit.
    fullscreen_duration = actions.timing.timedelta(
      self.playback_duration - inline_duration
    )
    fullscreen_end = time.monotonic() + fullscreen_duration.total_seconds()
    self._layout.enter_fullscreen(actions, run.browser)
    time_left = fullscreen_end - time.monotonic()
    if time_left <= 0:
      logging.warning(
        "Entering fullscreen took longer than the fullscreen part (%s).",
        fullscreen_duration,
      )
      return
    actions.wait(dt.timedelta(seconds=time_left), absolute_time=True)


class WebPowerMediaPlaybackStoryFilter(
  WebPowerStoryFilter[WebPowerMediaPlaybackStory]
):
  """Story filter for Web Power media-playback stories."""

  IS_SCENARIO_CLASS = True
  STORY_CLS = WebPowerMediaPlaybackStory


class WebPowerMediaPlaybackBenchmark(WebPowerBenchmarkBase):
  """Benchmark runner for Power Media Playback scenario."""

  IS_SCENARIO_CLASS = True
  NAME: ClassVar = f"{WebPowerBenchmarkBase.NAME}-media-playback"
  DEFAULT_STORY_CLS: ClassVar[type[WebPowerMediaPlaybackStory]] = (
    WebPowerMediaPlaybackStory
  )
  STORY_FILTER_CLS: ClassVar = WebPowerMediaPlaybackStoryFilter
  SITE_REQUIRED: ClassVar[bool] = False

  @classmethod
  @override
  def add_cli_arguments(cls, parser: CBArgumentParser) -> CBArgumentParser:
    parser = super().add_cli_arguments(parser)
    story_cls = cls.DEFAULT_STORY_CLS
    parser.set_defaults(duration=story_cls.DEFAULT_DURATION)
    return parser

  @classmethod
  @override
  def add_scenario_cli_arguments(
    cls, parser: CBArgumentParser
  ) -> CBArgumentParser:
    story_cls = cls.DEFAULT_STORY_CLS
    # TODO(eladalon): Avoid accessing private option_string_actions.
    actions = parser._option_string_actions  # noqa: SLF001

    parser.add_argument(
      "--ambient-mode",
      type=AmbientMode,
      choices=tuple(AmbientMode),
      default=story_cls.DEFAULT_AMBIENT_MODE,
      help="Configure YouTube ambient mode setting. "
      f"(Default: {story_cls.DEFAULT_AMBIENT_MODE})",
    )
    if "--duration" not in actions:
      parser.add_argument(
        "--duration",
        type=DurationParser.positive_duration,
        help="How long to play the video for.",
      )
    parser.add_argument(
      "--stats",
      action="store_true",
      default=story_cls.DEFAULT_STATS,
      help="Enable 'Stats for Nerds' overlay during playback. "
      f"(Default: {str(story_cls.DEFAULT_STATS).lower()})",
    )
    parser.add_argument(
      "--volume",
      type=VolumeMode,
      choices=tuple(VolumeMode),
      default=story_cls.DEFAULT_VOLUME,
      help="Configure device music stream volume. "
      f"(Default: {story_cls.DEFAULT_VOLUME})",
    )
    inline_defaults = WebPowerVersion.format_defaults(
      story_cls.default_inline_ratio
    )
    parser.add_argument(
      "--inline-ratio",
      default=None,
      type=story_cls.parse_inline_ratio,
      help="Fraction of playback duration to spend inline before switching "
      "to fullscreen (0.0 = always fullscreen, 1.0 = always inline). "
      f"(Default: {inline_defaults})",
    )
    return parser
