# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Describes the Crossbench CLI for the page: benchmarks, stories and flags.

The page builds its controls from this catalog. It is produced from the real
`CrossBenchCLI`, so every registered benchmark and each of its flags is found
without the page knowing about it.

The same code runs in two places: inside Pyodide, and on the host at build
time (`vpython3 -m cb_web_runner.cli_catalog`), which lets the page show its
controls before Pyodide has started. The TypeScript types of the catalog are
in web/web_runner/src/engine/cli_introspector.ts.
"""

import annotationlib
import argparse
import contextlib
import datetime as dt
import enum
import inspect
import json
import sys
from typing import TYPE_CHECKING, Final

import hjson

import crossbench
from crossbench.benchmarks.web_power.base import WebPowerStory
from crossbench.cli.cli import CrossBenchCLI
from crossbench.stories.press_benchmark import PressBenchmarkStory

if TYPE_CHECKING:
  from collections.abc import Iterable

  from crossbench.benchmarks.base import Benchmark
  from crossbench.cli.subcommand.benchmark import BenchmarkSubcommand

  type _DefaultValue = str | float | bool | None
  type _Flag = dict[str, object]
  type _Archive = dict[str, object]

# Flags that the page's own browser, help and version controls stand for.
_SKIPPED_FLAGS: Final[frozenset[str]] = frozenset(
  {"-h", "--help", "--version", "--benchmark-version", "--browser", "-b"}
)
_BOOLEAN_TRUE_ACTIONS: Final[tuple[str, ...]] = (
  "_StoreTrueAction",
  "_CountAction",
  "_StoreConstAction",
  "BooleanOptionalAction",
  "EnableDebuggingAction",
)
_MULTI_VALUE_ACTIONS: Final[tuple[str, ...]] = (
  "_AppendAction",
  "_ExtendAction",
)
_NUMBER_TYPE_HINTS: Final[tuple[str, ...]] = ("int", "float")

_STORY_FLAG_HINTS: Final[tuple[str, ...]] = (
  "--story",
  "--stories",
  "--site",
  "--separate",
  "--url",
)
_DEBUG_FLAGS: Final[tuple[str, ...]] = (
  "-v",
  "--verbose",
  "-q",
  "--quiet",
  "--debug",
  "--throw",
  "--pdb",
)
_RUNNER_FLAG_HINTS: Final[tuple[str, ...]] = (
  "--repeat",
  "--warmup",
  "--cool-down",
  "--cache-temperatures",
  "--time-unit",
  "--out-dir",
  "--symlinks",
  "--fast",
  "--upload-results",
)

_FAMILIES: Final[tuple[str, ...]] = (
  "loadline",
  "web-power",
  "speedometer",
  "jetstream",
  "motionmark",
)
_WEB_POWER_UPLOAD_BUCKET: Final[str] = "gs://web-power-crossbench-export/"
# Flags selecting a hosted copy of a press benchmark, with the story class
# attribute holding its URL.
_HOSTED_URL_FLAGS: Final[tuple[str, ...]] = ("--live", "--official")


def _format_default(value: object) -> _DefaultValue:
  """Reduces a flag's default to something the page can display."""
  if value is None or value is argparse.SUPPRESS:
    return None
  if isinstance(value, (bool, int, float)):
    return value
  if isinstance(value, dt.timedelta):
    seconds = value.total_seconds()
    if seconds == int(seconds):
      return f"{int(seconds)}s"
    return f"{seconds}s"
  if isinstance(value, enum.Enum):
    return str(value.value)
  if isinstance(value, (set, frozenset, list, tuple)):
    return _format_collection_default(value)
  if isinstance(value, str):
    return value
  return None


def _format_collection_default(values: Iterable[object]) -> str | None:
  items = []
  for item in values:
    if isinstance(item, enum.Enum):
      items.append(str(item.value))
    elif isinstance(item, (str, int, float)):
      items.append(str(item))
  if not items:
    return None
  return ",".join(sorted(items))


def _is_story_flag(title: str, flag: str) -> bool:
  return (
    any(hint in flag for hint in _STORY_FLAG_HINTS)
    or "story" in title
    or "stories" in title
  )


def _is_browser_flag(title: str, flag: str) -> bool:
  return (
    "browser" in title
    or flag.startswith(("--browser", "--driver"))
    or "js-flags" in flag
  )


def _is_runner_flag(title: str, flag: str) -> bool:
  return any(hint in flag for hint in _RUNNER_FLAG_HINTS) or "runner" in title


def _classify_group(raw_title: str | None, primary_flag: str) -> str:
  """Picks the section of the page that a flag is shown in."""
  title = (raw_title or "").lower()
  flag = primary_flag.lower()
  if _is_story_flag(title, flag):
    return "Stories"
  if _is_browser_flag(title, flag):
    return "Browser"
  if "network" in title or "wpr" in flag or flag.startswith("--network"):
    return "Network"
  if "probe" in title or flag.startswith(("--probe", "--no-probe")):
    return "Probes"
  if "env" in title or flag.startswith("--env"):
    return "Environment"
  if "debug" in title or flag in _DEBUG_FLAGS:
    return "Debug"
  if _is_runner_flag(title, flag):
    return "Runner"
  return "Benchmark"


def _type_name(type_fn: object) -> str:
  """Names an argparse `type=` callable, which may be any callable."""
  name = ""
  # Callable objects such as `functools.partial` have neither attribute.
  with contextlib.suppress(AttributeError):
    name = type_fn.__name__  # pyrefly: ignore[missing-attribute]
  if not name:
    with contextlib.suppress(AttributeError):
      name = type_fn.__qualname__  # pyrefly: ignore[missing-attribute]
  return (name or str(type_fn or "")).lower()


def _primary_flag(action: argparse.Action, option_strings: list[str]) -> str:
  long_options = [o for o in option_strings if o.startswith("--")]
  if not long_options:
    return option_strings[0]
  if type(action).__name__ == "_StoreConstAction":
    # Several const flags can share one dest (e.g. --live and --official),
    # so key them by their canonical first name.
    return long_options[0]
  # Prefer the longest '--...' flag as primary.
  return max(long_options, key=len)


def _returns_number(type_fn: object) -> bool:
  """Returns whether `type_fn` is annotated to return `int` or `float`.

  Assumes int/float-returning parsers accept plain decimal CLI syntax.
  """
  if not callable(type_fn):
    return False
  try:
    sig = inspect.signature(
      type_fn, annotation_format=annotationlib.Format.FORWARDREF
    )
  except TypeError, ValueError:
    return False
  return sig.return_annotation in (int, float)


def _classify_kind(
  action: argparse.Action,
) -> tuple[str, bool | None, list[str] | None]:
  """Returns the control kind, the boolean target and the choices."""
  action_name = type(action).__name__
  if action_name in _BOOLEAN_TRUE_ACTIONS:
    return "boolean", True, None
  if action_name == "_StoreFalseAction":
    return "boolean", False, None
  if action.choices is not None:
    choices = [
      str(c.value) if isinstance(c, enum.Enum) else str(c)
      for c in action.choices
    ]
    return "choice", None, choices
  if action.nargs in ("+", "*") or action_name in _MULTI_VALUE_ACTIONS:
    return "multi", None, None
  type_name = _type_name(action.type)
  if "duration" in type_name or isinstance(action.default, dt.timedelta):
    return "duration", None, None
  if (
    action.type in (int, float)
    or _returns_number(action.type)
    or any(hint in type_name for hint in _NUMBER_TYPE_HINTS)
  ):
    return "number", None, None
  return "string", None, None


def _describe_flag(
  action: argparse.Action,
  option_strings: list[str],
  primary_flag: str,
  group_title: str | None,
) -> _Flag:
  kind, boolean_target, choices = _classify_kind(action)
  flag: _Flag = {
    "primaryFlag": primary_flag,
    "flags": option_strings,
    "dest": str(action.dest),
    "group": _classify_group(group_title, primary_flag),
    "kind": kind,
    "help": " ".join(str(action.help or "").split()),
    "defaultValue": _format_default(action.default),
  }
  if choices:
    flag["choices"] = choices
  if isinstance(action.metavar, str) and action.metavar:
    flag["metavar"] = action.metavar
  if boolean_target is not None:
    flag["booleanTarget"] = boolean_target
  if action.nargs == "?" and kind != "boolean":
    flag["optionalValue"] = True
    flag["constValue"] = _format_default(action.const)
  return flag


def _is_listed(action: argparse.Action) -> bool:
  if not action.option_strings:
    return False
  if any(o in _SKIPPED_FLAGS for o in action.option_strings):
    return False
  return (action.help or "") != argparse.SUPPRESS


def _extract_flags(parser: argparse.ArgumentParser) -> list[_Flag]:
  seen: set[tuple[str, str]] = set()
  flags = []
  # argparse has no public way to list a parser's groups and their actions.
  for group in parser._action_groups:  # noqa: SLF001
    for action in group._group_actions:  # noqa: SLF001
      if not _is_listed(action):
        continue
      option_strings = list(action.option_strings)
      primary_flag = _primary_flag(action, option_strings)
      key = (action.dest, primary_flag)
      if key in seen:
        continue
      seen.add(key)
      flags.append(
        _describe_flag(action, option_strings, primary_flag, group.title)
      )
  return flags


def _classify_family(name: str) -> str:
  lowered = name.lower()
  for prefix in _FAMILIES:
    if lowered.startswith(prefix):
      return prefix
  return "other"


def _discover_default_network_archive(
  benchmark_cls: type[Benchmark], name: str
) -> list[_Archive]:
  """Finds the recording that a benchmark replays by default."""
  config_file = benchmark_cls.default_network_config_path()
  if not config_file or not config_file.exists():
    return []
  try:
    with config_file.open("r", encoding="utf-8") as config:
      url = hjson.load(config).get("url", "")
  except Exception:  # noqa: BLE001
    # A config that cannot be read only costs the page its download hint.
    return []
  if isinstance(url, str) and url.startswith("gs://"):
    return [{"url": url, "label": name}]
  return []


def _discover_web_power_archives(
  benchmark_cls: type[Benchmark], stories: list[str]
) -> list[_Archive]:
  """Lists the recordings of a Web Power benchmark with their stories."""
  story_cls = benchmark_cls.DEFAULT_STORY_CLS
  if not issubclass(story_cls, WebPowerStory):
    return []
  sites_by_archive: dict[str, list[str]] = {}
  stories_by_archive: dict[str, list[str]] = {}
  for story in stories:
    # Story names are either "<site>" or "<scenario>-<site>".
    site = story.rsplit("-", 1)[-1]
    site_config = story_cls.SITES.get(site)
    archive = site_config.archive if site_config else None
    if not (isinstance(archive, str) and archive.startswith("gs://")):
      continue
    sites = sites_by_archive.setdefault(archive, [])
    if site not in sites:
      sites.append(site)
    stories_by_archive.setdefault(archive, []).append(story)
  return [
    {
      "url": url,
      "label": ", ".join(sites),
      "stories": stories_by_archive[url],
    }
    for url, sites in sites_by_archive.items()
  ]


def _discover_hosted_url_flag(
  benchmark_cls: type[Benchmark], flags: list[_Flag]
) -> str:
  """Returns the flag selecting a hosted copy of the benchmark, or ''.

  Press benchmarks otherwise default to a local file server on the host,
  which does not exist in the page.
  """
  story_cls = benchmark_cls.DEFAULT_STORY_CLS
  if not issubclass(story_cls, PressBenchmarkStory):
    return ""
  known_flags = {flag["primaryFlag"] for flag in flags}
  urls = (story_cls.URL, story_cls.URL_OFFICIAL)
  for flag, url in zip(_HOSTED_URL_FLAGS, urls, strict=True):
    if (
      flag in known_flags
      and isinstance(url, str)
      and url.startswith("https://")
    ):
      return flag
  return ""


def _story_class_names(
  benchmark_cls: type[Benchmark],
) -> tuple[list[str], list[str]]:
  all_names: list[str] = []
  default_names: list[str] = []
  # Story classes compute their names in arbitrary ways, and the abstract
  # base has none. One that fails must not take the catalog down with it.
  with contextlib.suppress(Exception):
    story_cls = benchmark_cls.DEFAULT_STORY_CLS
    all_names = [str(name) for name in story_cls.all_story_names()]
    default_names = [str(name) for name in story_cls.default_story_names()]
  return all_names, default_names


def _discover_stories(
  benchmark_cls: type[Benchmark],
) -> tuple[list[str], list[str]]:
  """Returns all story names and the ones that run by default."""
  all_names, default_names = _story_class_names(benchmark_cls)
  # Some benchmarks (LoadLine) take their stories from a page config instead
  # of the story class, and run all of them by default.
  benchmark_names: list[str] = []
  with contextlib.suppress(Exception):
    # Only some benchmark classes have this method.
    # pyrefly: ignore[missing-attribute]
    story_names = benchmark_cls.all_story_names()
    benchmark_names = [str(name) for name in story_names]
  if benchmark_names and set(benchmark_names) != set(all_names):
    return benchmark_names, list(benchmark_names)
  return all_names, default_names


def _discover_flags(subcommand: BenchmarkSubcommand) -> list[_Flag]:
  try:
    subcommand.init_cli_parser()
    return _extract_flags(subcommand.parser)
  except Exception:  # noqa: BLE001
    # A benchmark whose parser cannot be built is still listed, flagless.
    return []


def _describe_benchmark(
  benchmark_cls: type[Benchmark], subcommand: BenchmarkSubcommand
) -> dict[str, object]:
  name = str(benchmark_cls.NAME)
  family = _classify_family(name)
  stories, default_stories = _discover_stories(benchmark_cls)
  if family == "web-power":
    archives = _discover_web_power_archives(benchmark_cls, stories)
  else:
    archives = _discover_default_network_archive(benchmark_cls, name)

  default_repetitions = benchmark_cls.DEFAULT_REPETITIONS
  flags = _discover_flags(subcommand)
  return {
    "name": name,
    # TODO: Fill these in from `Benchmark.aliases()` and
    # `Benchmark.cli_help()`. The page has always been given no aliases and
    # the name as the summary, and its catalog must not change unnoticed.
    "aliases": [],
    "summary": name,
    "family": family,
    "stories": stories,
    "defaultStories": default_stories,
    "archives": archives,
    "defaultUploadBucket": (
      _WEB_POWER_UPLOAD_BUCKET if family == "web-power" else ""
    ),
    "defaultRepetitions": (
      default_repetitions if isinstance(default_repetitions, int) else None
    ),
    "flags": flags,
    "hostedUrlFlag": _discover_hosted_url_flag(benchmark_cls, flags),
  }


def build_catalog() -> dict[str, object]:
  """Returns the catalog; see `CliCatalog` in cli_introspector.ts."""
  cli = CrossBenchCLI(enable_logging=False)
  return {
    "version": str(crossbench.__version__),
    "benchmarks": [
      _describe_benchmark(benchmark_cls, subcommand)
      for benchmark_cls, subcommand in cli.benchmark_subcommands.items()
    ],
  }


def catalog_json() -> str:
  return json.dumps(build_catalog())


def main() -> None:
  """Prints the catalog as one line of JSON."""
  sys.stdout.write(catalog_json() + "\n")


if __name__ == "__main__":
  main()
