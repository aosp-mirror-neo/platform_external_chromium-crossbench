# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import datetime as dt
import logging
from typing import (
  TYPE_CHECKING,
  ClassVar,
  Final,
  Iterable,
  Self,
  Sequence,
  override,
)

from ordered_set import OrderedSet

from crossbench.action_runner.action.click import ClickAction
from crossbench.action_runner.action.position import PositionConfig
from crossbench.benchmarks.base import (
  PressBenchmark,
  PressBenchmarkStoryFilter,
  RegexFilter,
)
from crossbench.benchmarks.loading.input_source import InputSource
from crossbench.flags.chrome import ChromeFlags
from crossbench.helper import url_helper
from crossbench.parse import ObjectParser
from crossbench.stories.press_benchmark import PressBenchmarkStory

from .config import registry as chiaperf_registry
from .config.language_model import LANGUAGE_MODEL_API
from .config.registry import get_api_config
from .probe import ChiaPerfProbe

if TYPE_CHECKING:
  import argparse

  from crossbench.benchmarks.base import VersionParts
  from crossbench.browsers.attributes import BrowserAttributes
  from crossbench.flags.base import Flags
  from crossbench.runner.run import Run
  from crossbench.stories.story import Story

  from .config.base import ChiaPerfApiConfig


type _CompatibilityKey = tuple[
  str,
  frozenset[str],
  frozenset[str],
  frozenset[str],
  frozenset[tuple[str, str]],
]


class ChiaPerfStory(PressBenchmarkStory):
  NAME: ClassVar[str] = "chiaperf"
  URL: ClassVar[str] = "https://chromium-workloads.web.app/chiaperf/main/"
  URL_OFFICIAL: ClassVar[str] = (
    "https://chromium-workloads.web.app/chiaperf/main/"
  )
  URL_LOCAL: ClassVar[str] = "http://localhost:8000/"
  SUBSTORIES: ClassVar[tuple[str, ...]] = LANGUAGE_MODEL_API.all_substory_names

  @classmethod
  @override
  def default_story_names(cls) -> tuple[str, ...]:
    return LANGUAGE_MODEL_API.default_substories

  @classmethod
  @override
  def all(
    cls,
    separate: bool = False,
    url: str | None = None,
    api_name: str = LANGUAGE_MODEL_API.name,
    **kwargs: object,
  ) -> tuple[Self, ...]:
    api_config = get_api_config(api_name)
    return cls.from_names(
      api_config.all_substory_names,
      separate=separate,
      url=url,
      api_name=api_name,
      **kwargs,
    )

  @classmethod
  @override
  def default(
    cls,
    separate: bool = False,
    url: str | None = None,
    api_name: str = LANGUAGE_MODEL_API.name,
    **kwargs: object,
  ) -> tuple[Self, ...]:
    api_config = get_api_config(api_name)
    return cls.from_names(
      api_config.default_substories,
      separate=separate,
      url=url,
      api_name=api_name,
      **kwargs,
    )

  def __init__(
    self,
    substories: Sequence[str] = (),
    url: str | None = None,
    api_name: str | None = None,
    model: str | None = None,
    api_substories: Sequence[tuple[str, Sequence[str]]] | None = None,
  ) -> None:
    self._model: Final[str | None] = model
    if api_substories is not None:
      if substories:
        raise ValueError(
          "Cannot specify both 'substories' and 'api_substories'."
        )
      if api_name is not None:
        raise ValueError("Cannot specify both 'api_name' and 'api_substories'.")
      if not api_substories:
        raise ValueError("Expected at least one (api_name, substories) entry.")
      parsed: list[tuple[ChiaPerfApiConfig, tuple[str, ...]]] = []
      seen_apis: set[str] = set()
      for entry_api_name, entry_substories in api_substories:
        api_cfg = get_api_config(entry_api_name)
        if api_cfg.name in seen_apis:
          raise ValueError(f"Duplicate API in ChiaPerfStory: {api_cfg.name!r}")
        seen_apis.add(api_cfg.name)
        if model is not None:
          api_cfg.get_model_config(model)
        resolved_subs = api_cfg.default_substories
        if entry_substories:
          resolved_subs = tuple(entry_substories)
        parsed.append((api_cfg, resolved_subs))
      self._api_substories: Final[
        tuple[tuple[ChiaPerfApiConfig, tuple[str, ...]], ...]
      ] = tuple(parsed)
      self._api_config: Final[ChiaPerfApiConfig] = self._api_substories[0][0]
      flat_substories = tuple(
        sub for _, subs in self._api_substories for sub in subs
      )
    else:
      resolved_api_name = api_name or LANGUAGE_MODEL_API.name
      api_cfg = get_api_config(resolved_api_name)
      if model is not None:
        api_cfg.get_model_config(model)
      resolved_subs = api_cfg.default_substories
      if substories:
        resolved_subs = tuple(substories)
      self._api_config = api_cfg
      self._api_substories = ((api_cfg, resolved_subs),)
      flat_substories = resolved_subs
    super().__init__(substories=flat_substories, url=url or self.URL)

  @property
  def api_config(self) -> ChiaPerfApiConfig:
    return self._api_config

  @property
  def api_configs(self) -> tuple[ChiaPerfApiConfig, ...]:
    return tuple(cfg for cfg, _ in self._api_substories)

  @property
  def api_substories(
    self,
  ) -> tuple[tuple[ChiaPerfApiConfig, tuple[str, ...]], ...]:
    return self._api_substories

  @property
  def is_multi_api(self) -> bool:
    return len(self._api_substories) > 1

  @property
  def api_name(self) -> str:
    return self._api_config.name

  @property
  def model(self) -> str | None:
    return self._model

  @property
  def resolved_models(self) -> tuple[str, ...]:
    models: OrderedSet[str] = OrderedSet()
    for api_cfg, subs in self._api_substories:
      for sub in subs:
        models.add(api_cfg.resolve_model_name(sub, self._model))
    return tuple(models)

  @property
  def required_features(self) -> tuple[str, ...]:
    features: OrderedSet[str] = OrderedSet()
    for api_cfg, subs in self._api_substories:
      features.update(api_cfg.resolve_features(subs, model=self._model))
    return tuple(features)

  @property
  @override
  def has_default_substories(self) -> bool:
    return all(
      tuple(subs) == api_cfg.default_substories
      for api_cfg, subs in self._api_substories
    )

  def _api_segment_name(
    self, api_cfg: ChiaPerfApiConfig, subs: tuple[str, ...]
  ) -> str:
    substories_set = set(subs)
    if substories_set == set(api_cfg.default_substories):
      return api_cfg.name
    if substories_set == set(api_cfg.all_substory_names):
      return f"{api_cfg.name}_all"
    return "_".join((api_cfg.name, *subs))

  @override
  def _get_unique_name(self) -> str:
    segments = [
      self._api_segment_name(api_cfg, subs)
      for api_cfg, subs in self._api_substories
    ]
    return self._crop_name("_".join(segments))

  def _compatibility_key(
    self, api_cfg: ChiaPerfApiConfig, substory: str
  ) -> _CompatibilityKey:
    resolved_model = api_cfg.resolve_model_name(substory, self._model)
    substory_cfg = api_cfg.get_substory_config(substory)
    model_cfg = api_cfg.get_model_config(resolved_model)
    full_features = api_cfg.resolve_features((substory,), model=self._model)
    param_features = frozenset(f for f in full_features if ":" in f)
    return (
      resolved_model,
      frozenset(model_cfg.features),
      frozenset(substory_cfg.features),
      param_features,
      frozenset(model_cfg.url_params.items()),
    )

  @override
  def _verify_substories(self) -> None:
    ObjectParser.unique_sequence(self.substories, "substories", ValueError)
    first_label: str | None = None
    first_key: _CompatibilityKey | None = None
    for api_cfg, subs in self._api_substories:
      for substory in subs:
        if substory == "all":
          raise ValueError("Substory name cannot be 'all'")
        self.verify_story_name(substory)
        key = self._compatibility_key(api_cfg, substory)
        if first_key is None:
          first_key = key
          first_label = f"{api_cfg.name}:{substory}"
        elif key != first_key:
          raise ValueError(
            f"Cannot combine substories {first_label!r} and "
            f"{f'{api_cfg.name}:{substory}'!r} with conflicting model, "
            "feature, or URL parameter configurations. Pass --separate to "
            "run them in separate browser sessions."
          )
      api_cfg.validate_combined_substories(subs, model=self._model)
    self._validate_feature_compatibility(self.required_features)

  def _validate_feature_compatibility(self, features: Iterable[str]) -> None:
    """Ensures combined features do not specify conflicting params."""
    seen_by_base: dict[str, str] = {}
    for feature in features:
      base_name = feature.split(":", maxsplit=1)[0]
      existing = seen_by_base.get(base_name)
      if existing is not None and existing != feature:
        raise ValueError(
          f"Conflicting feature configurations in combined story: "
          f"{existing!r} vs {feature!r}."
        )
      seen_by_base[base_name] = feature

  @property
  @override
  def substory_duration(self) -> dt.timedelta:
    return max(api_cfg.substory_duration for api_cfg, _ in self._api_substories)

  @property
  @override
  def slow_duration(self) -> dt.timedelta:
    return max(dt.timedelta(minutes=15), super().slow_duration)

  @property
  def url_params(self) -> dict[str, str]:
    model_params: dict[str, str] = {}
    for api_cfg, subs in self._api_substories:
      model_params.update(api_cfg.resolve_url_params(subs, model=self._model))
    if not self.is_multi_api:
      return {
        "api": self.api_name,
        "stories": ",".join(self.substories),
        **model_params,
      }
    return {
      "api": ",".join(api_cfg.name for api_cfg, _ in self._api_substories),
      "stories": ",".join(
        f"{api_cfg.name}:{sub}"
        for api_cfg, subs in self._api_substories
        for sub in subs
      ),
      **model_params,
    }

  @property
  @override
  def test_url(self) -> str:
    return url_helper.update_url_query(self.url, self.url_params)

  @override
  def get_run_url(self, run: Run) -> str:
    url = super().get_run_url(run)
    return url_helper.update_url_query(url, self.url_params)

  @override
  def setup(self, run: Run) -> None:
    url = self.get_run_url(run)
    js_globals = tuple(
      OrderedSet(api_cfg.js_global for api_cfg, _ in self._api_substories)
    )
    js_checks = " && ".join(f"!!window.{g}" for g in js_globals)
    globals_desc = ", ".join(f"window.{g}" for g in js_globals)
    with run.actions("Setup") as actions:
      actions.show_url(url)
      logging.info("Waiting for %s to become available...", globals_desc)
      try:
        actions.wait_js_condition(
          f"return {js_checks} && window.testStatus === 'waiting'",
          0.5,
          timeout=dt.timedelta(seconds=45),
        )
      except Exception as e:
        raise RuntimeError(
          f"Built-in AI API ({globals_desc}) failed to"
          " initialize within 45 seconds."
        ) from e

  @override
  def run(self, run: Run) -> None:
    with run.actions("Running benchmark") as actions:
      logging.info("Clicking #start-button to initiate AI E2E test...")
      # Chrome's Built-in AI API strictly requires a trusted user gesture
      # to download and compile on-device models.
      if run.browser.attributes().is_chromium_based:
        input_source = InputSource.DRIVER
      else:
        input_source = InputSource.JS
      action = ClickAction.create(
        input_source, PositionConfig.parse_str("#start-button")
      )
      run.action_runner.click(action)
      actions.wait_js_condition(
        "return window.testStatus !== 'running' && "
        "window.testStatus !== 'waiting';",
        0.5,
        timeout=self.slow_duration,
      )

      status = actions.js("return window.testStatus;")
      if status != "success":
        raise ValueError(
          "ChiaPerf Benchmark did not finish successfully. "
          f"Final testStatus: '{status}'. "
        )

      metrics = actions.js("return window.metrics;")
      if not metrics or not isinstance(metrics, dict):
        raise RuntimeError(
          "Benchmark finished without metrics. Check for a "
          "browser tab or Mojo IPC crash."
        )


class ChiaPerfStoryFilter(PressBenchmarkStoryFilter[ChiaPerfStory]):
  """Filter ChiaPerf stories by API, model, and substory name or regexp.

  Grouping defaults match single-API vs multi-API expectations:
    - Single API: defaults to --combined (one session; fails if incompatible).
    - Multiple APIs: defaults to --separate (one fresh session per substory).
      Pass --combined to run compatible multi-API stories in one session.

  Examples:
    Single API (default --api=language_model):
      --stories=mtp_summary,multimodal_audio
      --api=summarizer --model=speed

    Multiple APIs (--api=language_model,summarizer or --api=all):
      --api=language_model,summarizer --combined
      --api=language_model,summarizer --model=v4 --combined
      --api=all --stories=all
      --api=language_model,summarizer \
          --stories=language_model:mtp_summary,summarizer:mtp_tldr \
          --model=v4 --combined
      --api=language_model,summarizer --stories=summarizer:default,-summarizer:headline_short
  """

  __doc__ = f"{PressBenchmarkStoryFilter.__doc__}\n{__doc__}"

  @classmethod
  def api_configs_help(cls) -> str:
    parts = [
      f"{api_name}: {', '.join(cfg.all_substory_names)}"
      for api_name, cfg in chiaperf_registry.API_CONFIGS.items()
    ]
    return "Available stories per API: " + "; ".join(parts)

  @classmethod
  def model_choices(cls) -> tuple[str, ...]:
    return tuple(
      OrderedSet(
        model
        for cfg in chiaperf_registry.API_CONFIGS.values()
        for model in cfg.models
      )
    )

  @classmethod
  def parse_api_names(cls, value: str | Sequence[str]) -> tuple[str, ...]:
    raw_names = OrderedSet(
      ObjectParser.unique_sequence(
        tuple(
          ObjectParser.non_empty_str(item, "api")
          for item in ObjectParser.str_tuple(value, "api")
        ),
        "api",
        ValueError,
      )
    )
    if not raw_names:
      raise ValueError("Expected at least one API name.")
    if "all" in raw_names:
      if len(raw_names) > 1:
        raise ValueError(
          "Cannot combine 'all' with specific API names in --api."
        )
      return tuple(chiaperf_registry.API_CONFIGS)
    return tuple(get_api_config(name).name for name in raw_names)

  @classmethod
  @override
  def _add_story_grouping_arguments(
    cls, group: argparse._MutuallyExclusiveGroup
  ) -> None:
    group.add_argument(
      "--combined",
      dest="separate",
      action="store_false",
      help=(
        "Run all selected substories in a single browser session "
        "(default for a single API; fails if substories are incompatible)."
      ),
    )
    group.add_argument(
      "--separate",
      action="store_true",
      help=(
        "Run each substory in a fresh browser session "
        "(default when multiple APIs are selected)."
      ),
    )
    group.set_defaults(separate=None)

  @classmethod
  @override
  def add_cli_arguments(
    cls, parser: argparse.ArgumentParser
  ) -> argparse.ArgumentParser:
    super().add_cli_arguments(parser)
    parser.add_argument(
      "--api",
      default=(LANGUAGE_MODEL_API.name,),
      type=cls.parse_api_names,
      help=(
        "Comma-separated Built-in AI APIs to benchmark, or 'all'. "
        f"{cls.api_configs_help()}"
      ),
    )
    parser.add_argument(
      "--model",
      default=None,
      choices=cls.model_choices(),
      type=ObjectParser.non_empty_str,
      help=(
        "Model selector name for the selected API(s) (e.g. 'default', 'v4')."
      ),
    )
    return parser

  @classmethod
  @override
  def kwargs_from_cli(cls, args: argparse.Namespace) -> dict[str, object]:
    kwargs = super().kwargs_from_cli(args)
    api_names: tuple[str, ...] = cls.parse_api_names(args.api)
    separate: bool | None = args.separate
    if separate is None:
      separate = len(api_names) > 1
    kwargs["separate"] = separate
    kwargs["api_names"] = api_names
    kwargs["model"] = args.model
    return kwargs

  def __init__(
    self,
    story_cls: type[ChiaPerfStory],
    patterns: Sequence[str],
    args: argparse.Namespace,
    separate: bool | None = None,
    url: str | None = None,
    tags: Iterable[str] = (),
    api_names: Sequence[str] = (LANGUAGE_MODEL_API.name,),
    model: str | None = None,
  ) -> None:
    self._api_configs: Final[tuple[ChiaPerfApiConfig, ...]] = tuple(
      get_api_config(name) for name in self.parse_api_names(api_names)
    )
    if model:
      for api_config in self._api_configs:
        api_config.get_model_config(model)
    self._model: Final[str | None] = model or None
    resolved_separate = (
      self._has_multiple_apis if separate is None else separate
    )
    super().__init__(
      story_cls,
      patterns,
      args,
      separate=resolved_separate,
      url=url,
      tags=tags,
    )

  @property
  def _has_multiple_apis(self) -> bool:
    return len(self._api_configs) > 1

  def _split_api_pattern(self, pattern: str) -> tuple[str | None, str]:
    if ":" not in pattern:
      if self._has_multiple_apis and pattern not in ("default", "all"):
        raise ValueError(
          f"Unqualified story pattern {pattern!r} is ambiguous when "
          "multiple APIs are selected. Use '<api>:<pattern>' "
          "(e.g. 'language_model:mtp_summary,summarizer:tldr_short') or "
          "'default' / 'all'."
        )
      return None, pattern
    is_negative = pattern.startswith("-")
    raw = pattern[1:] if is_negative else pattern
    api_prefix, inner_pattern = raw.split(":", maxsplit=1)
    if not api_prefix or not inner_pattern:
      raise ValueError(
        f"Invalid API-qualified story pattern {pattern!r}. "
        "Expected '<api>:<pattern>'."
      )
    api_config = get_api_config(api_prefix)
    if api_config not in self._api_configs:
      selected = ", ".join(cfg.name for cfg in self._api_configs)
      raise ValueError(
        f"Story pattern {pattern!r} targets API {api_config.name!r}, "
        f"which is not in selected --api={selected!r}."
      )
    if is_negative and not inner_pattern.startswith("-"):
      inner_pattern = f"-{inner_pattern}"
    return api_config.name, inner_pattern

  def _group_by_api(self, items: Sequence[str]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {cfg.name: [] for cfg in self._api_configs}
    for item in items:
      api_name, inner = self._split_api_pattern(item)
      if api_name:
        grouped[api_name].append(inner)
        continue
      for cfg in self._api_configs:
        grouped[cfg.name].append(inner)
    return grouped

  def _build_stories(
    self,
    per_api_selected: Sequence[tuple[ChiaPerfApiConfig, tuple[str, ...]]],
  ) -> tuple[ChiaPerfStory, ...]:
    if self.separate:
      stories: list[ChiaPerfStory] = []
      for api_config, names in per_api_selected:
        stories.extend(
          self.story_cls.from_names(
            names,
            separate=True,
            url=self.url,
            api_name=api_config.name,
            model=self._model,
          )
        )
      return tuple(stories)
    if len(per_api_selected) == 1:
      api_config, names = per_api_selected[0]
      return (
        self.story_cls(
          substories=names,
          url=self.url,
          api_name=api_config.name,
          model=self._model,
        ),
      )
    return (
      self.story_cls(
        url=self.url,
        model=self._model,
        api_substories=tuple(
          (api_config.name, names) for api_config, names in per_api_selected
        ),
      ),
    )

  @override
  def filter_by_name(
    self, patterns: Sequence[str]
  ) -> tuple[ChiaPerfStory, ...]:
    if not isinstance(patterns, (list, tuple)):
      raise ValueError(
        "Expected Sequence of story name or patterns "
        f"but got {type(patterns)!r}."
      )
    per_api_patterns = self._group_by_api(patterns)
    per_api_selected: list[tuple[ChiaPerfApiConfig, tuple[str, ...]]] = []
    for api_config in self._api_configs:
      if not (api_patterns := per_api_patterns[api_config.name]):
        continue
      regex_filter = RegexFilter(
        api_config.all_substory_names, api_config.default_substories
      )
      if not (selected_names := regex_filter.process_all(api_patterns)):
        continue
      per_api_selected.append((api_config, tuple(selected_names)))
    if not per_api_selected:
      raise ValueError("No stories matched the provided filter patterns.")
    return self._build_stories(per_api_selected)

  @override
  def stories_from_names(
    self, names: Sequence[str]
  ) -> tuple[ChiaPerfStory, ...]:
    if not names:
      raise ValueError("No substories provided")
    per_api_names = self._group_by_api(names)
    per_api_selected: list[tuple[ChiaPerfApiConfig, tuple[str, ...]]] = []
    for api_config in self._api_configs:
      if not (api_substory_names := per_api_names[api_config.name]):
        continue
      per_api_selected.append((api_config, tuple(api_substory_names)))
    if not per_api_selected:
      raise ValueError("No stories created from provided names.")
    return self._build_stories(per_api_selected)


class ChiaPerfBenchmark(PressBenchmark):
  """
  Benchmark runner for Chrome Built-in on-device AI APIs.
  """

  NAME: ClassVar[str] = "chiaperf"
  _VERSION: ClassVar[VersionParts] = ("main",)
  DEFAULT_STORY_CLS = ChiaPerfStory
  PROBES: ClassVar[tuple[type[ChiaPerfProbe], ...]] = (ChiaPerfProbe,)
  STORY_FILTER_CLS: ClassVar[type[PressBenchmarkStoryFilter]] = (
    ChiaPerfStoryFilter
  )

  @classmethod
  @override
  def short_base_name(cls) -> str:
    return "chiaperf"

  @classmethod
  @override
  def base_name(cls) -> str:
    return "chiaperf"

  @classmethod
  @override
  def aliases(cls) -> tuple[str, ...]:
    # Deprecated alias kept during migration (b/593180955).
    return ("blink-ai", *super().aliases())

  @classmethod
  @override
  def extra_flags(
    cls, browser_attributes: BrowserAttributes, story: Story
  ) -> Flags:
    flags: Flags = super().extra_flags(browser_attributes, story)
    if not browser_attributes.is_chromium_based:
      return flags

    chrome_flags = ChromeFlags(flags)
    assert isinstance(story, ChiaPerfStory)
    logging.info("Injecting experimental built-in AI flags for Chrome...")
    for feature in story.required_features:
      chrome_flags.features.enable(feature)
    return chrome_flags
