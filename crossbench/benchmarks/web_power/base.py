# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import annotationlib
import dataclasses
import datetime as dt
import enum
import functools
import inspect
import logging
from typing import (
  TYPE_CHECKING,
  Callable,
  ClassVar,
  Final,
  Iterable,
  Mapping,
  Self,
  Sequence,
  cast,
  override,
)

from crossbench import config
from crossbench import path as pth
from crossbench.action_runner.action.enums import WindowTarget
from crossbench.benchmarks.base import (
  StoryFilter,
  SubStoryBenchmark,
  format_version,
)
from crossbench.benchmarks.web_power.probe import WebPowerProbe
from crossbench.benchmarks.web_power.screen_brightness import (
  ScreenBrightnessResolver,
)
from crossbench.benchmarks.web_power.wpr_helpers import WprBannerDismisser
from crossbench.cli.config.driver_type import BrowserDriverType
from crossbench.cli.config.network import NetworkConfig, NetworkType
from crossbench.cli.parser import CBArgumentParser
from crossbench.cli.subcommand.setup_wpr_ethernet import HOST_IP
from crossbench.device_config import RequiredDeviceConfig
from crossbench.network.replay.wpr import WprReplayNetwork
from crossbench.parse import (
  DurationParser,
  NumberParser,
  ObjectParser,
  PathParser,
)
from crossbench.plt.android_adb import AndroidAdbPlatform, AndroidBuildType
from crossbench.probes.bits import BitsProbe
from crossbench.probes.junction_temperature import (
  JunctionTemperatureProbe as JtProbe,
)
from crossbench.stories.story import Story

if TYPE_CHECKING:
  import argparse

  from crossbench.action_runner.config import ActionRunnerConfig
  from crossbench.benchmarks.base import VersionParts
  from crossbench.browsers.attributes import BrowserAttributes
  from crossbench.cli.config.browser import BrowserConfig
  from crossbench.flags.base import Flags
  from crossbench.plt.base import Platform
  from crossbench.runner.groups.session import BrowserSessionRunGroup
  from crossbench.runner.run import Run
  from crossbench.runner.runner import Runner

# The Web Power benchmarks will follow an `a.b.c` scheme, where:
# - The A portion of a.b.c refers to the year, with year one being 2026.
# - The B portion of a.b.c refers to the major revision within the year.
#   This is incremented with major, score-affecting changes to the workloads.
# - The C portion of a.b.c refers to minor, score-unaffecting changes; e.g.
#   "quality of life" improvements, changes to the cool-off period determined
#   not to affect thermals, etc.
type VersionTriple = tuple[int, int, int]


@enum.unique
class WebPowerVersion(config.ConfigEnum):
  """Web Power workload versions, selectable with --web-power-version.

  A version is only added here once all of its workloads are implemented,
  so every selectable version runs a complete, well-defined workload set.
  """

  V1_1 = ("1.1", "The 10-story Web Power 1.1 workloads.")
  V2_0 = ("2.0", "The 10-story Web Power 2.0 workloads.")

  @classmethod
  @override
  def parse(cls, value: object) -> Self:
    """Parses an "A.B" version (e.g. "1.1"), or "A" for the latest A.x.

    The full "A.B.C" version is not accepted: C changes with score-neutral
    fixes, so a pinned A.B.C would stop parsing at the next C bump.
    """
    if isinstance(value, str) and value.isdigit():
      if latest := cls._latest_with_major(int(value)):
        return latest
    return super().parse(value)

  @classmethod
  def _latest_with_major(cls, major: int) -> Self | None:
    matching = [version for version in cls if version.version_parts[0] == major]
    return max(
      matching, key=lambda version: version.version_parts, default=None
    )

  @classmethod
  def format_defaults(cls, getter: Callable[[Self], object]) -> str:
    return ", ".join(
      f"{getter(version)} on v{version.value}" for version in cls
    )

  @property
  def version_parts(self) -> VersionTriple:
    return _VERSION_PARTS[self]

  @property
  def version_str(self) -> str:
    return format_version(self.version_parts)


# Full a.b.c version for each selectable version. Shared, score-unaffecting
# fixes bump C on every version listed here.
_VERSION_PARTS: Final[Mapping[WebPowerVersion, VersionTriple]] = {
  WebPowerVersion.V1_1: (1, 1, 21),
  WebPowerVersion.V2_0: (2, 0, 0),
}

DEFAULT_VERSION: Final[WebPowerVersion] = WebPowerVersion.V1_1


# Equivalent to C++'s std::optional::value_or. The Pythonic alternative of
# `value or default` would be thrown off by 0s - hence this helper.
def _value_or[T](value: T | None, alternative: T) -> T:
  return value if value is not None else alternative


@dataclasses.dataclass(frozen=True)
class WebPowerSiteConfig:
  url: str
  archive: str | None = None
  archive_md5_hash: bytes = b""
  default_stabilization_time: dt.timedelta = dt.timedelta(seconds=10)
  response_transformations_rel_path: pth.LocalPath | None = None


class WebPowerStory(Story):
  DEFAULT_GRACE_PERIOD: ClassVar[dt.timedelta] = dt.timedelta(seconds=20)
  MEASUREMENT_MARK: ClassVar[str] = "web-power"

  IS_SCENARIO_CLASS: ClassVar[bool] = False
  REQUIRES_AUTOPLAY: ClassVar[bool] = False
  REQUIRES_IOS_WDA: ClassVar[bool] = False
  WINDOW_TARGET: ClassVar[WindowTarget] = WindowTarget.SELF

  _scenario_classes: ClassVar[list[type[WebPowerStory]]] = []

  def __init_subclass__(cls, **kwargs) -> None:
    super().__init_subclass__(**kwargs)
    if cls.IS_SCENARIO_CLASS:
      WebPowerStory._scenario_classes.append(cls)

  @classmethod
  def scenario_classes(cls) -> tuple[type[WebPowerStory], ...]:
    return tuple(cls._scenario_classes)

  _WEB_POWER_GCS = "gs://chrome-partner-loadline/power"
  _LEGACY_WPR_RECORDING = (
    f"{_WEB_POWER_GCS}/CHROME_EFFICIENCY_KPI_2026_04_03.wprgo#1775177008532597"
  )
  _LEGACY_WPR_MD5_HASH: Final[bytes] = ObjectParser.md5_hash(
    "8375843a6828b282eef16042c21e903b"
  )

  _CANONICAL_SITES: ClassVar[dict[str, WebPowerSiteConfig]] = {
    "ajnews": WebPowerSiteConfig(
      url="https://aljazeera.com",
      archive=_LEGACY_WPR_RECORDING,
      archive_md5_hash=_LEGACY_WPR_MD5_HASH,
      response_transformations_rel_path=pth.LocalPath(
        "benchmark/web_power/ajnews_rules.json"
      ),
    ),
    "cnn": WebPowerSiteConfig(
      url="https://www.cnn.com",
      archive=(f"{_WEB_POWER_GCS}/cnn_20260513.wprgo#1778683962813986"),
      archive_md5_hash=ObjectParser.md5_hash(
        "04d258d7a6c207b41c591fbb55c53397"
      ),
    ),
    "msn": WebPowerSiteConfig(
      url="https://msn.com/en-us",
      archive=_LEGACY_WPR_RECORDING,
      archive_md5_hash=_LEGACY_WPR_MD5_HASH,
      default_stabilization_time=dt.timedelta(seconds=60),
    ),
    "youtube": WebPowerSiteConfig(
      url="https://www.youtube.com/watch?v=XITHbsUUlYI",
      archive=(f"{_WEB_POWER_GCS}/youtube_2026_05_18.wprgo#1779096503585939"),
      archive_md5_hash=ObjectParser.md5_hash(
        "fcfa2979d058d5a5d8e4900cfc994570"
      ),
    ),
  }

  _NON_CANONICAL_SITES: ClassVar[dict[str, WebPowerSiteConfig]] = {
    "allrecipes": WebPowerSiteConfig(
      url="https://www.allrecipes.com",
      archive=(
        f"{_WEB_POWER_GCS}/allrecipes_2026_08_20.wprgo#1787264877985233"
      ),
      archive_md5_hash=ObjectParser.md5_hash(
        "25ce6da90f35259679183edb6c118f7c"
      ),
    ),
    "sfgate": WebPowerSiteConfig(
      url="https://www.sfgate.com",
      archive=(f"{_WEB_POWER_GCS}/sfgate_2026_09_29.wprgo#1791811360926572"),
      archive_md5_hash=ObjectParser.md5_hash(
        "5e285774f55bf5f29e7e58b196954705"
      ),
    ),
    "telegraph": WebPowerSiteConfig(
      url="https://www.telegraph.co.uk",
      archive=(f"{_WEB_POWER_GCS}/telegraph_2026_08_20.wprgo#1787267900613867"),
      archive_md5_hash=ObjectParser.md5_hash(
        "acb3bafa7081ede2c74d25d882b72c40"
      ),
    ),
    "yahoo": WebPowerSiteConfig(
      url="https://www.yahoo.com",
      archive=_LEGACY_WPR_RECORDING,
      archive_md5_hash=_LEGACY_WPR_MD5_HASH,
    ),
  }

  SITES: ClassVar[dict[str, WebPowerSiteConfig]] = {
    **_CANONICAL_SITES,
    **_NON_CANONICAL_SITES,
  }

  @classmethod
  def from_site(cls, site_key: str, *args, **kwargs) -> Self:
    if site_key not in cls.SITES:
      raise ValueError(f"Unknown web power benchmark site key: {site_key}")
    return cls(site_key, cls.SITES[site_key], *args, **kwargs)

  @classmethod
  def from_url(cls, url: str, *args, **kwargs) -> Self:
    return cls("custom", WebPowerSiteConfig(url=url), *args, **kwargs)

  def __init__(
    self,
    name_suffix: str,
    site_config: WebPowerSiteConfig,
    total_duration: dt.timedelta,
    stabilization_time: dt.timedelta,
  ) -> None:
    self.site_config: Final[WebPowerSiteConfig] = site_config
    self.stabilization_time: Final[dt.timedelta] = stabilization_time
    super().__init__(
      f"web-power-{self.story_name}-{name_suffix}", total_duration
    )

  @property
  def url(self) -> str:
    return self.site_config.url

  @classmethod
  def story_name_cls(cls) -> str:
    raise NotImplementedError("Subclasses must implement story_name_cls")

  @property
  def story_name(self) -> str:
    return self.story_name_cls()

  def validate_ios_support(self) -> None:
    """Raises ValueError if this story configuration is unsupported on iOS."""

  def show_url(self, run: Run) -> None:
    with run.actions("Show URL", verbose=True) as actions:
      actions.show_url(self.url, target=self.WINDOW_TARGET)

  def stabilize(self, run: Run) -> None:
    if self.stabilization_time.total_seconds() > 0:
      with run.actions("Stabilization", verbose=True) as actions:
        actions.wait(self.stabilization_time)

  def validate_runner(self, runner: Runner) -> None:
    del runner

  @override
  def setup(self, run: Run) -> None:
    self.show_url(run)
    self.stabilize(run)

  @override
  def run(self, run: Run) -> None:
    raise NotImplementedError

  @classmethod
  @override
  def default_story_names(cls) -> tuple[str, ...]:
    return tuple(
      name
      for name in cls.all_story_names()
      if name.rsplit("-", 1)[-1] in cls._CANONICAL_SITES
    )

  @classmethod
  @override
  def all_story_names(cls) -> tuple[str, ...]:
    if cls is not WebPowerStory:
      return tuple(sorted(site for site in cls.SITES if site != "youtube"))
    names: list[str] = []
    for story_cls in cls.scenario_classes():
      scenario = story_cls.story_name_cls()
      for site in story_cls.all_story_names():
        names.append(f"{scenario}-{site}")
    return tuple(sorted(names))

  @classmethod
  @functools.cache
  @override
  def all_tags_lookup(cls) -> Mapping[str, Iterable[str]]:
    """Returns a lookup dictionary mapping story names to their tags.

    Example return value:
    {
        "idle-msn": ["idle", "msn", "canonical"],
        "media-playback-youtube": ["media-playback", "youtube"],
    }
    """
    if cls is not WebPowerStory:
      return super().all_tags_lookup()
    lookup: dict[str, list[str]] = {}
    for name in cls.all_story_names():
      scenario, site = name.rsplit("-", 1)
      lookup[name] = [site]
      if site in cls._CANONICAL_SITES:
        lookup[name].extend([scenario, "canonical"])
    return lookup


class WebPowerStoryFilter[WebPowerStoryT: WebPowerStory](
  StoryFilter[WebPowerStoryT]
):
  """Base story filter for Web Power benchmarks."""

  STORY_CLS: ClassVar[type[WebPowerStory]] = WebPowerStory

  IS_SCENARIO_CLASS: ClassVar[bool] = False

  _scenario_filters: ClassVar[list[type[WebPowerStoryFilter]]] = []

  def __init_subclass__(cls, **kwargs) -> None:
    super().__init_subclass__(**kwargs)
    if cls.IS_SCENARIO_CLASS:
      WebPowerStoryFilter._scenario_filters.append(cls)

  @classmethod
  def scenario_filters(cls) -> tuple[type[WebPowerStoryFilter], ...]:
    return tuple(cls._scenario_filters)

  def __init__(
    self,
    story_cls: type[WebPowerStoryT],
    patterns: Sequence[str],
    args: argparse.Namespace,
    separate: bool = True,
    tags: Iterable[str] = (),
    url: str = "",
    **story_kwargs: object,
  ) -> None:
    self._url: Final[str] = url
    self._story_kwargs: Final[dict[str, object]] = story_kwargs
    super().__init__(story_cls, patterns, args, separate, tags)

  @classmethod
  @override
  def kwargs_from_cli(cls, args: argparse.Namespace) -> dict[str, object]:
    kwargs = super().kwargs_from_cli(args)
    if site := args.site:
      kwargs["patterns"] = (site,)
    kwargs.update(vars(args))
    kwargs["url"] = args.url or ""
    return kwargs

  @classmethod
  @override
  def add_cli_arguments(
    cls, parser: argparse.ArgumentParser
  ) -> argparse.ArgumentParser:
    parser = super().add_cli_arguments(parser)
    parser.set_defaults(separate=True)
    return parser

  @classmethod
  @override
  def _add_story_filtering_arguments(
    cls, group: argparse._MutuallyExclusiveGroup
  ) -> None:
    super()._add_story_filtering_arguments(group)
    group.add_argument(
      "--site",
      choices=cls.STORY_CLS.all_story_names(),
      help="Specific pre-recorded site to run (from a closed list).",
    )
    group.add_argument("--url", default="", help="Custom URL to run.")

  @override
  def filter(self) -> tuple[WebPowerStoryT, ...]:
    if self._url:
      return (self._instantiate_story_from_url(self.story_cls, self._url),)
    return super().filter()

  @override
  def stories_from_names(
    self, names: Sequence[str]
  ) -> tuple[WebPowerStoryT, ...]:
    return tuple(
      self._instantiate_story(self.story_cls, name) for name in names
    )

  def _filter_kwargs(
    self, story_cls: type[WebPowerStoryT]
  ) -> dict[str, object]:
    """Filters all parsed CLI arguments to only forward parameters accepted by
    the target story constructor (preventing TypeErrors)."""
    # Use FORWARDREF so inspect.signature does not evaluate parameter type
    # annotations imported only under `if TYPE_CHECKING:`.
    constructor_sig = inspect.signature(
      story_cls.__init__, annotation_format=annotationlib.Format.FORWARDREF
    )
    accepted_params = constructor_sig.parameters

    return {
      key: value
      for key, value in self._story_kwargs.items()
      if key in accepted_params and value is not None
    }

  def _instantiate_story(
    self, story_cls: type[WebPowerStoryT], site_name: str
  ) -> WebPowerStoryT:
    """Instantiates a story class with site-specific configurations."""
    return story_cls.from_site(site_name, **self._filter_kwargs(story_cls))

  def _instantiate_story_from_url(
    self, story_cls: type[WebPowerStoryT], url: str
  ) -> WebPowerStoryT:
    """Instantiates a story class with custom URL configuration."""
    return story_cls.from_url(url, **self._filter_kwargs(story_cls))


class WebPowerBenchmarkBase(SubStoryBenchmark):
  """Base class for Power benchmarks to share common logic."""

  IS_SCENARIO_CLASS: ClassVar[bool] = False

  _scenario_benchmarks: ClassVar[list[type[WebPowerBenchmarkBase]]] = []

  def __init_subclass__(cls, **kwargs) -> None:
    super().__init_subclass__(**kwargs)
    if cls.IS_SCENARIO_CLASS:
      WebPowerBenchmarkBase._scenario_benchmarks.append(cls)

  @classmethod
  def device_config_path(cls) -> pth.LocalPath:
    return (
      config.config_dir() / "benchmark" / "web_power" / "device_config.hjson"
    )

  @override
  def required_device_config(self, platform: Platform) -> RequiredDeviceConfig:
    device_config = RequiredDeviceConfig.parse(self.device_config_path())
    if extra := self._screen_brightness_resolver.device_config(platform):
      return device_config.merge(extra)
    return device_config

  @classmethod
  def scenario_benchmarks(cls) -> tuple[type[WebPowerBenchmarkBase], ...]:
    return tuple(cls._scenario_benchmarks)

  @classmethod
  def benchmark_version_text(cls) -> str:
    """Lists all selectable versions, marking the default."""
    entries: list[str] = []
    for version in WebPowerVersion:
      entry = version.version_str
      if version is DEFAULT_VERSION:
        entry += " (default)"
      entries.append(entry)
    return ", ".join(entries)

  @classmethod
  def add_scenario_cli_arguments(
    cls, parser: CBArgumentParser
  ) -> CBArgumentParser:
    raise NotImplementedError

  @classmethod
  def validate_scenario_cli_args(cls, args: argparse.Namespace) -> None:
    del args

  @classmethod
  def apply_scenario_fast_defaults(cls, args: argparse.Namespace) -> None:
    del args

  @classmethod
  @override
  def fast_mode_default_overrides(cls) -> dict[str, object]:
    overrides = super().fast_mode_default_overrides()
    overrides["duration"] = dt.timedelta(seconds=3)
    overrides["repetitions"] = 1
    overrides["stabilization_time"] = dt.timedelta(seconds=3)
    return overrides

  NAME: ClassVar = "web-power"
  DEFAULT_REPETITIONS: ClassVar[int] = 5
  DEFAULT_COOL_DOWN: ClassVar[dt.timedelta] = dt.timedelta(minutes=2)
  SITE_REQUIRED: ClassVar[bool] = True
  STORY_FILTER_CLS: ClassVar[type[WebPowerStoryFilter]] = WebPowerStoryFilter
  DEFAULT_STORY_CLS: ClassVar[type[WebPowerStory]]
  PROBES: ClassVar = (WebPowerProbe,)

  DEFAULT_ALLOWED_BUILD_TYPES: ClassVar[frozenset[AndroidBuildType]] = (
    frozenset({AndroidBuildType.USER})
  )

  def __init__(
    self,
    stories: Sequence[WebPowerStory],
    action_runner_config: ActionRunnerConfig | None = None,
    bits_probe: BitsProbe | None = None,
    has_custom_network: bool = False,
    allowed_build_types: frozenset[AndroidBuildType] | None = (
      DEFAULT_ALLOWED_BUILD_TYPES
    ),
    screen_brightness: int | None = None,
    web_power_version: WebPowerVersion = DEFAULT_VERSION,
  ) -> None:
    self._bits_probe: Final[BitsProbe | None] = bits_probe
    self._has_custom_network: Final[bool] = has_custom_network
    # None means any build type is allowed, including unknown ones.
    self._allowed_build_types: Final[frozenset[AndroidBuildType] | None] = (
      allowed_build_types
    )
    self._screen_brightness_resolver: Final[ScreenBrightnessResolver] = (
      ScreenBrightnessResolver(screen_brightness)
    )
    self._web_power_version: Final[WebPowerVersion] = web_power_version
    super().__init__(stories, action_runner_config)

  @property
  def web_power_version(self) -> WebPowerVersion:
    """The Web Power version selected for this run."""
    return self._web_power_version

  @override
  def version(self) -> VersionParts:
    """Returns the version selected for this run with --web-power-version."""
    return self._web_power_version.version_parts

  @override
  def default_out_dir_label(self) -> str:
    return f"{self.NAME}-{self._web_power_version.version_str}"

  @property
  def bits_probe(self) -> BitsProbe | None:
    return self._bits_probe

  @property
  def allowed_build_types(self) -> frozenset[AndroidBuildType] | None:
    return self._allowed_build_types

  @override
  def _validate_stories(self, stories: Sequence[Story]) -> list[Story]:
    assert stories, "No stories provided"
    assert all(isinstance(story, WebPowerStory) for story in stories)
    return list(stories)

  @override
  def setup(self, runner: Runner) -> None:
    super().setup(runner)
    logging.info("Web Power version: %s", self._web_power_version.version_str)
    self._validate_build_types(runner)
    for story in self.stories:
      if isinstance(story, WebPowerStory):
        story.validate_runner(runner)
    if any(b.platform.is_ios for b in runner.browsers):
      self._validate_ios_stories(
        [s for s in self.stories if isinstance(s, WebPowerStory)]
      )
    # TODO: Move JtProbe attachment to WebPowerProbe.get_extra_probes().
    if not runner.has_probe(JtProbe.NAME):
      runner.attach_probe(JtProbe(), matching_browser_only=True)

  def _validate_build_types(self, runner: Runner) -> None:
    """Checks that Android devices run an allowed build type.

    Failures go through the runner env, so --env-validation decides whether
    to prompt (the default), warn or throw.
    """
    if self._allowed_build_types is None:
      return
    allowed = sorted(t.value for t in self._allowed_build_types)
    violations: list[str] = []
    for platform in runner.platforms:
      if not isinstance(platform, AndroidAdbPlatform):
        continue
      build_type = platform.adb.build_type
      if build_type not in allowed:
        violations.append(f"{platform.adb}: {build_type!r}")
    if not violations:
      return
    details = "\n".join(f"  - {violation}" for violation in violations)
    allowed_str = ", ".join(repr(build_type) for build_type in allowed)
    runner.env.handle_validation_warning(
      f"Web Power only allows build types {allowed_str}, but got:\n"
      f"{details}\n"
      "Other build types are usually unintended. Use --allow-build-type to "
      "set the allowed types, e.g. --allow-build-type=user,userdebug or "
      "--allow-build-type=*."
    )

  @override
  def teardown(self, runner: Runner) -> None:
    super().teardown(runner)
    # TODO: Consider adding Probe.teardown() to probe.py and runner.py
    # following wider discussion.
    if self._bits_probe:
      self._bits_probe.teardown()

  @override
  def setup_session_network(self, session: BrowserSessionRunGroup) -> None:
    super().setup_session_network(session)
    assert session.is_single_run
    story = session.first_run.story
    assert isinstance(story, WebPowerStory)

    network = session.network
    if not isinstance(network, WprReplayNetwork):
      return

    if not self._has_custom_network and story.site_config.archive:
      local_archive_path = network.ensure_archive(
        story.site_config.archive, story.site_config.archive_md5_hash
      )
      network.set_archive_path(local_archive_path)

    if network.archive_path:
      self._setup_wpr_transformations(
        session.host_platform,
        network,
        self._resolve_response_transformations_file(story.site_config),
      )

  def _resolve_response_transformations_file(
    self, site_config: WebPowerSiteConfig
  ) -> pth.LocalPath | None:
    if self._has_custom_network:
      return None
    if rules_rel_path := site_config.response_transformations_rel_path:
      return config.config_dir() / rules_rel_path
    return None

  def _setup_wpr_transformations(
    self,
    host_platform: Platform,
    network: WprReplayNetwork,
    site_rules_file: pth.LocalPath | None = None,
  ) -> None:
    network.set_response_transformations_file(site_rules_file)
    metadata = WprBannerDismisser.read_metadata(
      host_platform, network.archive_path
    )
    if res := WprBannerDismisser.create_rules(metadata):
      js_payload, target_url = res
      rules_file: pth.LocalPath = WprBannerDismisser.serialize_rules(
        js_payload, target_url, base_rules_file=site_rules_file
      )
      network.set_response_transformations_file(rules_file)

  @classmethod
  @override
  def extra_flags(
    cls, browser_attributes: BrowserAttributes, story: Story
  ) -> Flags:
    flags: Flags = super().extra_flags(browser_attributes, story)
    if browser_attributes.is_chromium_based:
      assert isinstance(story, WebPowerStory)
      if story.REQUIRES_AUTOPLAY:
        flags.set("--autoplay-policy", "no-user-gesture-required")
      flags.set("--remote-allow-origins", "*")
      for flag in (
        "--disable-background-timer-throttling",
        "--disable-component-update",
        "--disable-external-intent-requests",
        "--disable-optimization-guide-model-downloads-for-benchmarking",
        "--disable-renderer-backgrounding",
        "--disable-stack-profiler",
        "--disable-gesture-requirement-for-presentation",
        "--disable-notifications",
      ):
        flags.set(flag)
    return flags

  @classmethod
  @override
  def add_cli_arguments(cls, parser: CBArgumentParser) -> CBArgumentParser:
    parser = super().add_cli_arguments(parser)
    filter_parser = cls.STORY_FILTER_CLS.add_cli_arguments(parser)
    assert isinstance(filter_parser, CBArgumentParser)
    parser = filter_parser
    parser.add_argument(
      "--benchmark-version",
      action="version",
      version=cls.benchmark_version_text(),
      help="Print the selectable Web Power versions and exit.",
    )
    parser.add_argument(
      "--web-power-version",
      dest="web_power_version",
      type=WebPowerVersion.parse,
      choices=tuple(WebPowerVersion),
      default=DEFAULT_VERSION,
      help=(
        "Web Power workload version to run, as A.B (e.g. "
        f"{DEFAULT_VERSION.value!r}), or as A for the latest A.x. "
        f"Defaults to {DEFAULT_VERSION.value!r}. Choices:\n"
        + WebPowerVersion.help_text(indent=2)
      ),
    )
    parser.add_argument(
      "--bits-path",
      type=PathParser.existing_file_path,
      help="Path to the BITS external tool binary on the host.",
    )
    parser.add_argument(
      "--bits-out",
      help="Output identifier for the BITS tool.",
    )
    parser.add_argument(
      "--bits-device",
      default="",
      help="Device identifier for the BITS tool.",
    )
    parser.add_argument(
      "--bits-duration",
      type=DurationParser.positive_duration,
      default=BitsProbe.DEFAULT_DURATION,
      help="Duration for the BITS tool to run.",
    )
    parser.add_argument(
      "--bits-port",
      type=NumberParser.port_number,
      default=None,
      help="Port for the BITS tool to use.",
    )
    parser.add_argument(
      "--stabilization",
      "--stabilization-time",
      dest="stabilization_time",
      type=DurationParser.positive_or_zero_duration,
      help=(
        "How long to wait to stabilize after loading the page, "
        "but before the story run starts."
      ),
    )
    parser.add_argument(
      "--allow-build-type",
      dest="allowed_build_types",
      type=AndroidBuildType.parse_set,
      default=cls.DEFAULT_ALLOWED_BUILD_TYPES,
      help=(
        "Comma-separated Android build types (ro.build.type) to allow, "
        "or '*' for any, including unknown ones. Defaults to 'user'. "
        "Choices:\n" + AndroidBuildType.help_text(indent=2)
      ),
    )
    parser.add_argument(
      "--screen-brightness",
      type=NumberParser.positive_zero_int,
      default=None,
      help=(
        "Raw Android settings.system.screen_brightness non-negative "
        "integer to apply for the run (0-255 on standard Android, or "
        "higher on OEM builds with extended brightness scales). "
        "Overrides brightness_mapping.hjson and the default fallback."
      ),
    )
    if cls.IS_SCENARIO_CLASS:
      return cls.add_scenario_cli_arguments(parser)
    return parser

  @classmethod
  @override
  def kwargs_from_cli(cls, args: argparse.Namespace) -> dict[str, object]:
    cls.validate_scenario_cli_args(args)
    if args.fast is not None:
      cls.apply_scenario_fast_defaults(args)
    kwargs = super().kwargs_from_cli(args)
    stories = cast(Sequence[WebPowerStory], kwargs["stories"])
    cls._configure_ios_browsers(args, stories)
    kwargs["has_custom_network"] = bool(
      args.network_config and not args.network_config.is_default()
    )
    kwargs["allowed_build_types"] = args.allowed_build_types
    kwargs["screen_brightness"] = args.screen_brightness
    kwargs["web_power_version"] = args.web_power_version
    cls._select_network(args)
    if bits_probe := cls._parse_bits_probe(args):
      kwargs["bits_probe"] = bits_probe
    return kwargs

  @classmethod
  def _validate_ios_stories(cls, stories: Sequence[WebPowerStory]) -> None:
    wda_flags = [story.REQUIRES_IOS_WDA for story in stories]
    if any(wda_flags) and not all(wda_flags):
      raise ValueError("Cannot mix WDA and non-WDA stories on iOS.")
    for story in stories:
      story.validate_ios_support()

  @classmethod
  def _configure_ios_browsers(
    cls, args: argparse.Namespace, stories: Sequence[WebPowerStory]
  ) -> None:
    if not (browsers := args.browser):
      return
    if not any(b.driver.driver_type.is_ios for b in browsers):
      return
    cls._validate_ios_stories(stories)
    if not any(story.REQUIRES_IOS_WDA for story in stories):
      return
    updated_browsers: list[BrowserConfig] = []
    for b in browsers:
      if b.driver.driver_type == BrowserDriverType.IOS:
        wda_driver = dataclasses.replace(
          b.driver, driver_type=BrowserDriverType.IOS_WDA
        )
        b = dataclasses.replace(b, driver=wda_driver)
      updated_browsers.append(b)
    args.browser = updated_browsers

  @classmethod
  def _parse_bits_probe(cls, args: argparse.Namespace) -> BitsProbe | None:
    if not args.bits_path and not args.bits_out:
      return None
    return BitsProbe.parse_dict(
      {
        "path": args.bits_path,
        "out": args.bits_out,
        "device": args.bits_device,
        "duration": args.bits_duration,
        "port": args.bits_port,
      }
    )

  @classmethod
  def _select_network(cls, args: argparse.Namespace) -> None:
    network: NetworkConfig = args.network_config
    if network and not network.is_default():
      cls._setup_explicit_network(args, network)
    elif not args.url:
      cls._setup_pre_recorded_site_network(args)

  @classmethod
  def _setup_explicit_network(
    cls, args: argparse.Namespace, network: NetworkConfig
  ) -> None:
    if args.site:
      raise ValueError(
        "Specifying '--site' is mutually exclusive with explicit "
        "'--network' or '--wpr' flags, as it implies the selection "
        "of a specific WPR recording. Explicit networks are only "
        "supported when testing with '--url'."
      )
    if network.type == NetworkType.WPR:
      args.network_config = dataclasses.replace(
        network, no_archive_certificates=True
      )

  @classmethod
  def _setup_pre_recorded_site_network(cls, args: argparse.Namespace) -> None:
    # This code executes once, before the first story, so choosing the
    # first story is fine.
    site = _value_or(args.site, cls.DEFAULT_STORY_CLS.default_story_names()[0])
    site_key = site
    # TODO(eladalon): Get subclasses to register themselves and derive this
    # list of scenarios from that.
    for scenario in ("idle", "scroll", "page-load", "media-playback"):
      prefix = f"{scenario}-"
      if site.startswith(prefix):
        site_key = site[len(prefix) :]
        break
    story_cls = cls.DEFAULT_STORY_CLS
    site_config = story_cls.SITES.get(site_key)
    if not site_config or not site_config.archive:
      raise ValueError(
        "Web Power benchmarks require an explicit, known '--site' "
        f"or '--story' to use a mapped WPR recording. Got: {site}"
      )
    wpr_ethernet_mode: bool = False
    host: str | None = None

    if any(b.driver.driver_type.is_ios for b in args.browser):
      wpr_ethernet_mode = True
      host = HOST_IP

    args.network_config = NetworkConfig(
      type=NetworkType.WPR,
      url=site_config.archive,
      expected_md5_hash=site_config.archive_md5_hash,
      no_archive_certificates=True,
      wpr_ethernet_mode=wpr_ethernet_mode,
      host=host,
    )
