# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import dataclasses
import datetime as dt
import enum
import functools
from typing import TYPE_CHECKING, ClassVar, Final, Self, override

from crossbench import exception
from crossbench.action_runner.action.action import Action
from crossbench.action_runner.action.action_type import ActionType
from crossbench.config import (
  ConfigEnum,
  ConfigObject,
  ConfigParser,
  UnusedPropertiesMode,
)
from crossbench.parse import DurationParser, NumberParser, ObjectParser

if TYPE_CHECKING:
  from crossbench.action_runner.action_runner import ActionRunner
  from crossbench.types import JsonDict


DEFAULT_AGENT_MODEL: Final[str] = "gemini-3.8-flash"
DEFAULT_AGENT_TEMPERATURE: Final[float] = 1.0
DEFAULT_AGENT_MAX_STEPS: Final[int] = 25
DEFAULT_AGENT_DURATION: Final[dt.timedelta] = dt.timedelta(minutes=5)
DEFAULT_SETTLE_DELAY: Final[dt.timedelta] = dt.timedelta(seconds=1)
DEFAULT_MAX_HISTORY_SCREENSHOTS: Final[int] = 3
DEFAULT_AGENT_THINKING_BUDGET: Final[int] = 256


@enum.unique
class AgentControllerType(ConfigEnum):
  GEMINI = (
    "gemini",
    "Autonomous Gemini API conversation loop via google-genai.",
  )
  EXTERNAL = (
    "external",
    "External controller driven via synchronous HTTP turn callbacks.",
  )


class _ControllerTypeConfigParser(ConfigParser[AgentControllerType]):
  def __init__(self) -> None:
    super().__init__(
      AgentControllerType, unused_properties_mode=UnusedPropertiesMode.IGNORE
    )
    self.add_argument(
      "type",
      type=AgentControllerType,
      choices=AgentControllerType,
      required=True,
    )

  def new_instance_from_kwargs(
    self, kwargs: dict[str, object]
  ) -> AgentControllerType:
    controller_type = kwargs["type"]
    assert isinstance(controller_type, AgentControllerType)
    return controller_type


_CONTROLLER_TYPE_PARSER: Final = _ControllerTypeConfigParser()

# Controller type -> ConfigObject subclass lookup.
AGENT_CONTROLLERS: Final[
  dict[AgentControllerType, type[AgentControllerConfig]]
] = {}


@dataclasses.dataclass(frozen=True)
class AgentControllerConfig(ConfigObject, metaclass=abc.ABCMeta):
  """Polymorphic base configuration for AgentAction controllers."""

  TYPE: ClassVar[AgentControllerType]

  @property
  def controller_type(self) -> AgentControllerType:
    return self.TYPE

  @property
  def max_steps(self) -> int | None:
    return None

  @property
  def duration(self) -> dt.timedelta | None:
    return None

  @property
  def stop_on_done(self) -> bool:
    return True

  @property
  def nudge_idle_turns(self) -> bool:
    return False

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    """Default string shorthand delegates to Gemini with `value` as prompt."""
    if cls is not AgentControllerConfig:
      raise ValueError(f"{cls.__name__} must be parsed from a dictionary")
    controller_config = AGENT_CONTROLLERS[AgentControllerType.GEMINI].parse_str(
      value
    )
    assert isinstance(controller_config, cls), (
      f"Expected {cls} but got {type(controller_config)}"
    )
    return controller_config

  @classmethod
  @override
  def parse_dict(cls, config: dict[str, object], **kwargs: object) -> Self:
    controller_type: AgentControllerType = _CONTROLLER_TYPE_PARSER.parse(config)
    target_cls = AGENT_CONTROLLERS[controller_type]

    remaining = dict(config)
    remaining.pop("type", None)

    with exception.annotate_argparsing(
      f'Parsing AgentControllerConfig ...{{ type: "{controller_type}", ...}}:'
    ):
      controller_config = target_cls.config_parser().parse(remaining, **kwargs)
    assert isinstance(controller_config, cls), (
      f"Expected {cls} but got {type(controller_config)}"
    )
    return controller_config

  def to_json(self) -> JsonDict:
    return {"type": str(self.TYPE)}


@dataclasses.dataclass(frozen=True)
class GeminiAgentControllerConfig(AgentControllerConfig):
  """Configuration for the built-in Gemini API agent controller."""

  TYPE: ClassVar[AgentControllerType] = AgentControllerType.GEMINI

  prompt: str
  system_prompt: str | None = None
  model: str = DEFAULT_AGENT_MODEL
  temperature: float = DEFAULT_AGENT_TEMPERATURE
  max_steps: int = DEFAULT_AGENT_MAX_STEPS
  duration: dt.timedelta = DEFAULT_AGENT_DURATION
  stop_on_done: bool = True
  max_history_screenshots: int = DEFAULT_MAX_HISTORY_SCREENSHOTS
  thinking_budget: int = DEFAULT_AGENT_THINKING_BUDGET

  @property
  @override
  def nudge_idle_turns(self) -> bool:
    return True

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    return cls.config_parser().parse_str(value)

  @classmethod
  @override
  @functools.cache
  def config_parser(cls: type[Self]) -> ConfigParser[Self]:
    parser = ConfigParser(
      cls, unused_properties_mode=UnusedPropertiesMode.ERROR
    )
    parser.add_default_argument(
      "prompt",
      aliases=("instructions", "goal"),
      type=ObjectParser.str_or_file_contents,
      required=True,
      help=(
        "Natural-language task instructions for the Gemini agent, or a path "
        "to a text/markdown file containing them."
      ),
    )
    parser.add_argument(
      "system_prompt",
      type=ObjectParser.str_or_file_contents,
      help=(
        "Additional background/platform context prepended to task "
        "instructions, or a path to a text/markdown file containing it."
      ),
    )
    parser.add_argument(
      "model",
      type=ObjectParser.non_empty_str,
      default=DEFAULT_AGENT_MODEL,
      help="Gemini model identifier used to drive agent turns.",
    )
    parser.add_argument(
      "temperature",
      aliases=("temp",),
      type=NumberParser.float_range(0.0, 2.0, name="temperature"),
      default=DEFAULT_AGENT_TEMPERATURE,
      help="Sampling temperature in [0.0, 2.0] for model responses.",
    )
    parser.add_argument(
      "max_steps",
      aliases=("steps",),
      type=NumberParser.positive_int,
      default=DEFAULT_AGENT_MAX_STEPS,
      help="Maximum number of agent turns to execute.",
    )
    parser.add_argument(
      "duration",
      type=DurationParser.positive_duration,
      default=DEFAULT_AGENT_DURATION,
      help="Maximum wall-clock duration for the agent session.",
    )
    parser.add_argument(
      "stop_on_done",
      type=ObjectParser.bool,
      default=True,
      help="Whether to exit the loop early when the agent sets done=true.",
    )
    parser.add_argument(
      "max_history_screenshots",
      aliases=("max_screenshots",),
      type=NumberParser.positive_zero_int,
      default=DEFAULT_MAX_HISTORY_SCREENSHOTS,
      help="Number of recent turn screenshots retained in chat history.",
    )
    parser.add_argument(
      "thinking_budget",
      type=NumberParser.int_range(-1, name="thinking_budget"),
      default=DEFAULT_AGENT_THINKING_BUDGET,
      help=(
        "Maximum Gemini thinking token budget per turn "
        "(0 disables thinking; -1 uses automatic model budget)."
      ),
    )
    return parser

  @override
  def validate(self) -> None:
    super().validate()
    if not self.prompt.strip():
      raise ValueError(f"{self}.prompt is missing")
    if (
      system_prompt := self.system_prompt
    ) is not None and not system_prompt.strip():
      raise ValueError(f"{self}.system_prompt must be non-empty")
    if not self.model:
      raise ValueError(f"{self}.model is missing")
    NumberParser.float_range(0.0, 2.0, name="temperature")(self.temperature)
    NumberParser.positive_int(self.max_steps, f"{self}.max_steps")
    DurationParser.positive_duration(self.duration, f"{self}.duration")
    NumberParser.positive_zero_int(
      self.max_history_screenshots, f"{self}.max_history_screenshots"
    )
    NumberParser.int_range(-1, name=f"{self}.thinking_budget")(
      self.thinking_budget
    )

  @override
  def to_json(self) -> JsonDict:
    details = super().to_json()
    details["prompt"] = self.prompt
    if system_prompt := self.system_prompt:
      details["system_prompt"] = system_prompt
    details["model"] = self.model
    details["temperature"] = self.temperature
    details["max_steps"] = self.max_steps
    details["duration"] = self.duration.total_seconds()
    details["stop_on_done"] = self.stop_on_done
    details["max_history_screenshots"] = self.max_history_screenshots
    details["thinking_budget"] = self.thinking_budget
    return details


@dataclasses.dataclass(frozen=True)
class ExternalAgentControllerConfig(AgentControllerConfig):
  """Configuration for an external HTTP-callback agent controller."""

  TYPE: ClassVar[AgentControllerType] = AgentControllerType.EXTERNAL

  url: str

  @classmethod
  @override
  @functools.cache
  def config_parser(cls: type[Self]) -> ConfigParser[Self]:
    parser = ConfigParser(
      cls, unused_properties_mode=UnusedPropertiesMode.ERROR
    )
    parser.add_argument(
      "url",
      type=ObjectParser.httpx_url_str,
      required=True,
      help=(
        "HTTP(S) endpoint that receives POSTed turn state and returns the "
        "next AgentTurnResponse JSON."
      ),
    )
    return parser

  @override
  def to_json(self) -> JsonDict:
    details = super().to_json()
    details["url"] = self.url
    return details


AGENT_CONTROLLERS[AgentControllerType.GEMINI] = GeminiAgentControllerConfig
AGENT_CONTROLLERS[AgentControllerType.EXTERNAL] = ExternalAgentControllerConfig


@dataclasses.dataclass(frozen=True, eq=False)
class AgentAction(Action):
  """Executes a multi-turn agent-guided interaction loop within a story.

  Captures screenshots on each step, sends them with execution feedback to the
  configured `controller`, and runs the returned Crossbench sub-actions until
  the controller completes or its configured limits are reached.
  """

  TYPE: ClassVar[ActionType] = ActionType.AGENT

  controller: AgentControllerConfig
  settle_delay: dt.timedelta = DEFAULT_SETTLE_DELAY

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    return cls.config_parser().parse_str(value)

  @classmethod
  @override
  @functools.cache
  def config_parser(cls: type[Self]) -> ConfigParser[Self]:
    parser = super().config_parser()
    parser.add_default_argument(
      "controller",
      type=AgentControllerConfig,
      required=True,
      help=(
        "Agent controller configuration (e.g. {type: 'gemini', prompt: ...} "
        "or {type: 'external', url: ...})."
      ),
    )
    parser.add_argument(
      "settle_delay",
      type=DurationParser.positive_or_zero_duration,
      default=DEFAULT_SETTLE_DELAY,
      help="Wait duration inserted after each non-empty turn.",
    )
    return parser

  @override
  def run_with(self, action_runner: ActionRunner) -> None:
    action_runner.agent(self)

  @override
  def validate(self) -> None:
    super().validate()
    self.controller.validate()
    DurationParser.positive_or_zero_duration(
      self.settle_delay, f"{self}.settle_delay"
    )

  @override
  def to_json(self) -> JsonDict:
    details = super().to_json()
    details["controller"] = self.controller.to_json()
    details["settle_delay"] = self.settle_delay.total_seconds()
    return details
