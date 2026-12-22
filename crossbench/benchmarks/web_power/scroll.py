# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import atexit
import dataclasses
import logging
import tempfile
from typing import TYPE_CHECKING, ClassVar, Final, assert_never, override

from crossbench import path as pth
from crossbench.benchmarks.web_power.base import (
  DEFAULT_VERSION,
  WebPowerBenchmarkBase,
  WebPowerSiteConfig,
  WebPowerStory,
  WebPowerStoryFilter,
  WebPowerVersion,
  _value_or,
)
from crossbench.benchmarks.web_power.scroll_gen import ScrollSequence
from crossbench.benchmarks.web_power.touch_replay.recording import (
  TouchRecording,
)
from crossbench.benchmarks.web_power.touch_replay.wda_replay import (
  WdaTouchReplayer,
)
from crossbench.parse import NumberParser
from crossbench.plt.ios import IOSPlatform

if TYPE_CHECKING:
  import argparse
  import datetime as dt

  from crossbench.cli.parser import CBArgumentParser
  from crossbench.runner.run import Run
  from crossbench.runner.runner import Runner


@dataclasses.dataclass(frozen=True)
class _StagedEvemuFiles:
  local_file: pth.LocalPath
  remote_file: pth.AnyPath


class _UnstagedEvemu:
  pass


_UNSTAGED_EVEMU: Final[_UnstagedEvemu] = _UnstagedEvemu()


class ScrollSession(abc.ABC):
  """Per-story execution strategy for synthetic or recorded scroll runs."""

  def __init__(self, active_duration: dt.timedelta) -> None:
    self.active_duration: Final[dt.timedelta] = active_duration

  def validate_runner(self, runner: Runner) -> None:
    del runner

  def validate_ios_support(self) -> None:
    """Raises ValueError if this session configuration is unsupported on iOS.

    No-op by default for sessions that are always supported on iOS.
    """

  @abc.abstractmethod
  def setup(self, story: WebPowerScrollStory, run: Run) -> None: ...

  @abc.abstractmethod
  def run(self, run: Run) -> None: ...

  def teardown(self, run: Run) -> None:
    del run


class SyntheticScrollSession(ScrollSession):
  """Default uniform synthetic swipes on Android uinput or iOS WDA."""

  REMOTE_EVEMU_PATH: ClassVar[str] = "/data/local/tmp/scrolling_sequence.evemu"

  def __init__(self, sequence: ScrollSequence) -> None:
    super().__init__(sequence.sequence_duration())
    self.sequence: Final[ScrollSequence] = sequence
    self._staged: _StagedEvemuFiles | _UnstagedEvemu = _UNSTAGED_EVEMU

  @property
  def local_file(self) -> pth.LocalPath | None:
    if isinstance(self._staged, _StagedEvemuFiles):
      return self._staged.local_file
    return None

  @property
  def remote_file(self) -> pth.AnyPath | None:
    if isinstance(self._staged, _StagedEvemuFiles):
      return self._staged.remote_file
    return None

  @override
  def validate_ios_support(self) -> None:
    if self.sequence.has_flings:
      raise ValueError(
        "--fling-count > 0 is not yet supported on iOS; WebDriverAgent does "
        "not currently apply easing curves to synthetic swipes."
      )

  @override
  def setup(self, story: WebPowerScrollStory, run: Run) -> None:
    if isinstance(run.browser_platform, IOSPlatform):
      if self.sequence.input_rate != WebPowerScrollStory.DEFAULT_INPUT_RATE:
        logging.warning(
          "--input-rate=%d is ignored on iOS; WebDriverAgent synthesizes "
          "touches at a fixed rate.",
          self.sequence.input_rate,
        )
      with run.actions("Init_WDA", verbose=True):
        run.browser_platform.wda.ensure_session()
      story.show_url(run)
      story.stabilize(run)
      return

    assert isinstance(self._staged, _UnstagedEvemu)
    if not run.browser_platform.is_android:
      raise RuntimeError(
        "The web-power-scroll benchmark is only supported on Android and iOS."
      )

    # Register cleanup at exit, in case an exception is raised in between
    # setup() and run() being called.
    atexit.register(self.teardown, run)

    try:
      with run.actions("Generate_Scrolls", verbose=True):
        display_res = run.browser_platform.display_resolution()
        evemu_data = self.sequence.generate_commands(display_res)
        with tempfile.NamedTemporaryFile(
          mode="w", encoding="utf-8", suffix=".evemu", delete=False
        ) as f:
          f.write(evemu_data)
          local_file = pth.LocalPath(f.name)

      with run.actions("Push_Scrolls", verbose=True):
        remote_file = run.browser_platform.path(self.REMOTE_EVEMU_PATH)
        self._staged = _StagedEvemuFiles(local_file, remote_file)
        run.browser_platform.push(local_file, remote_file)
    except Exception:
      self.teardown(run)
      raise

    story.show_url(run)
    story.stabilize(run)

  @override
  def run(self, run: Run) -> None:
    if isinstance(run.browser_platform, IOSPlatform):
      with run.actions(
        "Run", verbose=True, performance_mark=WebPowerStory.MEASUREMENT_MARK
      ):
        with run.actions("Scroll"):
          self._run_ios_scroll(run.browser_platform)
      return

    assert isinstance(self._staged, _StagedEvemuFiles)
    try:
      with run.actions(
        "Run", verbose=True, performance_mark=WebPowerStory.MEASUREMENT_MARK
      ):
        with run.actions("Scroll"):
          run.browser_platform.sh("uinput", self._staged.remote_file)
    finally:
      self.teardown(run)

  def _run_ios_scroll(self, platform: IOSPlatform) -> None:
    (cfg,) = self.sequence.configs
    res = platform.display_resolution()
    fixed_x = int(0.5 * res.width)
    y_top, y_bottom = cfg.y_bounds(res.height)

    swipe_down = (fixed_x, y_bottom, fixed_x, y_top)
    swipe_up = (fixed_x, y_top, fixed_x, y_bottom)
    cycle_swipes = [swipe_down] * cfg.swipes_per_direction + [
      swipe_up
    ] * cfg.swipes_per_direction
    platform.wda.swipe_sequence(
      cycle_swipes * cfg.scroll_count,
      duration=cfg.swipe_duration,
      settle_duration=cfg.settle_duration,
      lift_duration=cfg.lift_duration,
    )

  @override
  def teardown(self, run: Run) -> None:
    atexit.unregister(self.teardown)
    if isinstance(self._staged, _StagedEvemuFiles):
      self._staged.local_file.unlink(missing_ok=True)
      run.browser_platform.rm(self._staged.remote_file, missing_ok=True)
      self._staged = _UNSTAGED_EVEMU


class ReplayTouchScrollSession(ScrollSession):
  """Replays a recorded TouchRecording on iOS via WdaTouchReplayer."""

  def __init__(self, recording: TouchRecording) -> None:
    super().__init__(recording.duration)
    self._replayer: Final[WdaTouchReplayer] = WdaTouchReplayer(recording)

  @override
  def validate_runner(self, runner: Runner) -> None:
    for browser in runner.browsers:
      if not isinstance(browser.platform, IOSPlatform):
        raise RuntimeError(
          "--replay-scroll is currently only supported on iOS browsers, "
          f"got {browser.platform}."
        )

  @override
  def setup(self, story: WebPowerScrollStory, run: Run) -> None:
    if not isinstance(run.browser_platform, IOSPlatform):
      raise RuntimeError(
        "--replay-scroll is currently only supported on iOS browsers, "
        f"got {run.browser_platform}."
      )
    with run.actions("Init_WDA", verbose=True):
      run.browser_platform.wda.ensure_session()
    story.show_url(run)
    with run.actions("Prepare_Scrolls", verbose=True):
      self._replayer.setup(
        run.browser_platform.wda,
        run.browser_platform.display_resolution(),
      )
    story.stabilize(run)

  @override
  def run(self, run: Run) -> None:
    assert isinstance(run.browser_platform, IOSPlatform)
    with run.actions(
      "Run", verbose=True, performance_mark=WebPowerStory.MEASUREMENT_MARK
    ):
      with run.actions("Scroll") as actions:
        self._replayer.run(run.browser_platform.wda, actions.wait)


class ScrollMode(abc.ABC):
  """Benchmark-level scroll mode selecting the per-story ScrollSession."""

  @abc.abstractmethod
  def create_session(self, sequence: ScrollSequence) -> ScrollSession: ...


class SyntheticScrollMode(ScrollMode):
  """Default mode running uniform synthetic swipes."""

  @override
  def create_session(self, sequence: ScrollSequence) -> ScrollSession:
    return SyntheticScrollSession(sequence)


@dataclasses.dataclass(frozen=True)
class ReplayTouchScrollMode(ScrollMode):
  """Mode replaying a recorded TouchRecording via WdaTouchReplayer."""

  recording: TouchRecording

  @override
  def create_session(self, sequence: ScrollSequence) -> ScrollSession:
    del sequence
    return ReplayTouchScrollSession(self.recording)


SYNTHETIC_SCROLL_MODE: Final[SyntheticScrollMode] = SyntheticScrollMode()


class WebPowerScrollStory(WebPowerStory):
  IS_SCENARIO_CLASS = True
  REQUIRES_IOS_WDA = True
  DEFAULT_INPUT_RATE: ClassVar[int] = 240

  @classmethod
  def default_scroll_count(
    cls, version: WebPowerVersion = DEFAULT_VERSION
  ) -> int:
    match version:
      case WebPowerVersion.V1_1:
        return 5
      case WebPowerVersion.V2_0:
        return 1
    assert_never(version)

  @classmethod
  def default_fling_count(
    cls, version: WebPowerVersion = DEFAULT_VERSION
  ) -> int:
    match version:
      case WebPowerVersion.V1_1:
        return 0
      case WebPowerVersion.V2_0:
        return 4
    assert_never(version)

  @classmethod
  @override
  def story_name_cls(cls) -> str:
    return "scroll"

  @property
  def scroll_count(self) -> int:
    return self.sequence.scroll_count

  @property
  def fling_count(self) -> int:
    return self.sequence.fling_count

  @property
  def input_rate(self) -> int:
    return self.sequence.input_rate

  @property
  def local_file(self) -> pth.LocalPath | None:
    if isinstance(self._session, SyntheticScrollSession):
      return self._session.local_file
    return None

  @property
  def remote_file(self) -> pth.AnyPath | None:
    if isinstance(self._session, SyntheticScrollSession):
      return self._session.remote_file
    return None

  def __init__(
    self,
    name_suffix: str,
    site_config: WebPowerSiteConfig,
    scroll_count: int | None = None,
    fling_count: int | None = None,
    input_rate: int | None = None,
    stabilization_time: dt.timedelta | None = None,
    replay_scroll: TouchRecording | None = None,
    scroll_mode: ScrollMode = SYNTHETIC_SCROLL_MODE,
    web_power_version: WebPowerVersion = DEFAULT_VERSION,
  ) -> None:
    if replay_scroll is not None and scroll_mode is not SYNTHETIC_SCROLL_MODE:
      raise ValueError(
        "Cannot specify both replay_scroll and a non-default scroll_mode."
      )
    self.sequence: Final[ScrollSequence] = ScrollSequence(
      input_rate=_value_or(input_rate, self.DEFAULT_INPUT_RATE),
      scroll_count=_value_or(
        scroll_count, self.default_scroll_count(web_power_version)
      ),
      fling_count=_value_or(
        fling_count, self.default_fling_count(web_power_version)
      ),
    )
    if replay_scroll is not None:
      resolved_mode: ScrollMode = ReplayTouchScrollMode(replay_scroll)
    else:
      resolved_mode = scroll_mode
    self._scroll_mode: Final[ScrollMode] = resolved_mode
    self._session: Final[ScrollSession] = resolved_mode.create_session(
      self.sequence
    )
    stabilization_time = _value_or(
      stabilization_time, site_config.default_stabilization_time
    )

    total_duration = (
      self._session.active_duration
      + stabilization_time
      + WebPowerStory.DEFAULT_GRACE_PERIOD
    )
    super().__init__(
      name_suffix, site_config, total_duration, stabilization_time
    )

  @override
  def validate_runner(self, runner: Runner) -> None:
    self._session.validate_runner(runner)

  @override
  def validate_ios_support(self) -> None:
    self._session.validate_ios_support()

  @override
  def setup(self, run: Run) -> None:
    self._session.setup(self, run)

  @override
  def run(self, run: Run) -> None:
    self._session.run(run)

  @override
  def teardown(self, run: Run) -> None:
    self._session.teardown(run)
    super().teardown(run)

  def clear_files(self, run: Run) -> None:
    self._session.teardown(run)


class WebPowerScrollStoryFilter(WebPowerStoryFilter[WebPowerScrollStory]):
  """Story filter for Web Power scroll stories."""

  IS_SCENARIO_CLASS = True
  STORY_CLS = WebPowerScrollStory


class WebPowerScrollBenchmark(WebPowerBenchmarkBase):
  """Benchmark runner for Web Power Scroll scenario."""

  IS_SCENARIO_CLASS = True
  NAME: ClassVar = f"{WebPowerBenchmarkBase.NAME}-scroll"
  DEFAULT_STORY_CLS: ClassVar[type[WebPowerScrollStory]] = WebPowerScrollStory
  STORY_FILTER_CLS: ClassVar = WebPowerScrollStoryFilter

  @classmethod
  @override
  def add_scenario_cli_arguments(
    cls, parser: CBArgumentParser
  ) -> CBArgumentParser:
    story_cls = cls.DEFAULT_STORY_CLS
    parser.add_argument(
      "--scrolls",
      "--scroll-count",
      dest="scroll_count",
      type=NumberParser.positive_zero_int,
      default=None,
      help=(
        "Number of scroll passes (5 swipes down and 5 up) per run (Default: "
        f"{WebPowerVersion.format_defaults(story_cls.default_scroll_count)})"
      ),
    )
    parser.add_argument(
      "--flings",
      "--fling-count",
      dest="fling_count",
      type=NumberParser.positive_zero_int,
      default=None,
      help=(
        "Number of fling passes (5 swipes down and 5 up) per run (Default: "
        f"{WebPowerVersion.format_defaults(story_cls.default_fling_count)})"
      ),
    )
    parser.add_argument(
      "--input-rate",
      "--rate",
      dest="input_rate",
      type=NumberParser.positive_int,
      default=None,
      help="Frequency of synthetic scroll touch events in Hz. "
      f"(Default: {story_cls.DEFAULT_INPUT_RATE}Hz)",
    )
    parser.add_argument(
      "--replay-scroll",
      type=TouchRecording.parse,
      default=None,
      help=(
        "Replay a recorded TouchRecording JSON file instead of uniform "
        "synthetic swipes."
      ),
    )
    return parser

  @classmethod
  @override
  def validate_scenario_cli_args(cls, args: argparse.Namespace) -> None:
    if args.replay_scroll is None:
      return
    if (
      args.scroll_count is not None
      or args.fling_count is not None
      or args.input_rate is not None
    ):
      raise ValueError(
        "--replay-scroll cannot be combined with --scroll-count, "
        "--fling-count, or --input-rate."
      )

  @classmethod
  def fast_scroll_count(cls, version: WebPowerVersion) -> int:
    """--fast runs at most one scroll pass, staying 0 if unused by version."""
    return min(cls.DEFAULT_STORY_CLS.default_scroll_count(version), 1)

  @classmethod
  def fast_fling_count(cls, version: WebPowerVersion) -> int:
    """--fast runs at most one fling pass, staying 0 if unused by version."""
    return min(cls.DEFAULT_STORY_CLS.default_fling_count(version), 1)

  @classmethod
  @override
  def apply_scenario_fast_defaults(cls, args: argparse.Namespace) -> None:
    if args.replay_scroll is not None:
      return
    version = args.web_power_version
    if args.scroll_count is None:
      args.scroll_count = cls.fast_scroll_count(version)
    if args.fling_count is None:
      args.fling_count = cls.fast_fling_count(version)
