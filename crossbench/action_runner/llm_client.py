# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import dataclasses
import datetime as dt
import functools
import logging
from typing import TYPE_CHECKING, Final, Self, override

import httpx
from google import genai
from google.genai import types

from crossbench.action_runner.action.action import Action
from crossbench.action_runner.action.agent import DEFAULT_AGENT_THINKING_BUDGET
from crossbench.action_runner.action.all import ACTIONS_TUPLE
from crossbench.config import ConfigError, ConfigObject, ConfigParser
from crossbench.exception import MultiException
from crossbench.helper.wait import WaitRange
from crossbench.parse import NumberParser, ObjectParser

if TYPE_CHECKING:
  from google.genai import chats

  from crossbench import path as pth
  from crossbench.action_runner.agent_controller import AgentTurnRequest

# Force registration of all Action subclasses before parsing Action items.
assert ACTIONS_TUPLE, "import failed"

# google-genai's built-in HttpRetryOptions only retries APIError HTTP status
# codes, leaving httpx transport/protocol disconnects unretried.
_RETRYABLE_TRANSPORT_ERRORS: Final[tuple[type[httpx.TransportError], ...]] = (
  httpx.NetworkError,
  httpx.ProxyError,
  httpx.RemoteProtocolError,
  httpx.TimeoutException,
)


class TurnResponseError(RuntimeError):
  """Raised when the model returns an empty or unparsable turn response."""

  MAX_MESSAGE_LENGTH: Final[int] = 500

  def __init__(self, message: str) -> None:
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    normalized = " | ".join(lines) or type(self).__name__
    if len(normalized) > self.MAX_MESSAGE_LENGTH:
      normalized = f"{normalized[: self.MAX_MESSAGE_LENGTH]}..."
    super().__init__(normalized)

  @classmethod
  def from_parse_error(cls, error: argparse.ArgumentTypeError) -> Self:
    if isinstance(error, MultiException):
      return cls("\n".join(error.exceptions.error_messages()))
    return cls(str(error))


@dataclasses.dataclass(frozen=True)
class AgentTurnResponse(ConfigObject):
  """Structured single-turn JSON response emitted by an LLM agent.

  Contains the agent's current screen observation, reasoning, completion status,
  optional anomaly description, and the sequence of Crossbench actions to
  execute next.
  """

  observation: str = ""
  thought: str = ""
  done: bool = False
  anomaly: str = ""
  actions: tuple[Action, ...] = ()

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    raise ConfigError(
      f"Expected JSON object for {cls.__name__}, got: {value!r}"
    )

  @classmethod
  @override
  @functools.cache
  def config_parser(cls) -> ConfigParser[Self]:
    parser = ConfigParser(cls)
    parser.add_argument(
      "observation",
      type=ObjectParser.any_str,
      default="",
      help="Summary of what is visible on screen and prior action outcome.",
    )
    parser.add_argument(
      "thought",
      type=ObjectParser.any_str,
      default="",
      help="Reasoning for the next step based on the task instructions.",
    )
    parser.add_argument(
      "done",
      type=ObjectParser.bool,
      default=False,
      help="Whether the requested task instructions are complete.",
    )
    parser.add_argument(
      "anomaly",
      type=ObjectParser.any_str,
      default="",
      help=(
        "Non-empty description when an anomaly is observed on this turn "
        "(records an entry in cb.anomalies.json and clones a Perfetto "
        "snapshot)."
      ),
    )
    parser.add_argument(
      "actions",
      type=Action,
      default=(),
      is_list=True,
      help="Ordered Crossbench actions to execute in this turn.",
    )
    return parser


class LlmConversationClient:
  """Stateful multi-turn LLM chat client."""

  DEFAULT_REQUEST_TIMEOUT: Final[dt.timedelta] = dt.timedelta(minutes=2)
  TRANSPORT_RETRY_WAIT_RANGE: Final[WaitRange] = WaitRange(
    min=dt.timedelta(seconds=1),
    max=dt.timedelta(seconds=16),
    timeout=dt.timedelta(minutes=5),
    factor=2.0,
    max_iterations=5,
  )

  def __init__(
    self,
    model: str,
    system_instruction: str,
    temperature: float,
    api_key: str | None = None,
    genai_client: genai.Client | None = None,
    max_history_screenshots: int = 3,
    thinking_budget: int = DEFAULT_AGENT_THINKING_BUDGET,
  ) -> None:
    self._model: Final[str] = ObjectParser.non_empty_str(model, "model")
    self._system_instruction: Final[str] = ObjectParser.non_empty_str(
      system_instruction, "system_instruction"
    )
    temperature = NumberParser.float_range(0.0, 2.0, name="temperature")(
      temperature
    )
    self._max_history_screenshots: Final[int] = NumberParser.positive_zero_int(
      max_history_screenshots, "max_history_screenshots"
    )
    thinking_budget = NumberParser.int_range(-1, name="thinking_budget")(
      thinking_budget
    )
    if api_key is not None:
      api_key = ObjectParser.non_empty_str(api_key, "api_key")
    self._api_key: Final[str | None] = api_key
    self._genai_client: genai.Client | None = genai_client
    self._http_options: Final[types.HttpOptions] = types.HttpOptions(
      timeout=int(self.DEFAULT_REQUEST_TIMEOUT.total_seconds() * 1000),
      retry_options=types.HttpRetryOptions(),
    )
    self._config: Final[types.GenerateContentConfig] = (
      types.GenerateContentConfig(
        system_instruction=self._system_instruction,
        temperature=temperature,
        response_mime_type="application/json",
        media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH,
        thinking_config=types.ThinkingConfig(thinking_budget=thinking_budget),
        http_options=self._http_options,
      )
    )
    self._chat: chats.Chat | None = None

  @property
  def system_instruction(self) -> str:
    return self._system_instruction

  @property
  def genai_client(self) -> genai.Client:
    if self._genai_client is None:
      self._genai_client = genai.Client(
        api_key=self._api_key,
        http_options=self._http_options,
      )
    return self._genai_client

  @property
  def chat(self) -> chats.Chat:
    if self._chat is None:
      self._chat = self.genai_client.chats.create(
        model=self._model,
        config=self._config,
      )
    return self._chat

  def _prune_prompt_history_data(self) -> None:
    history: list[types.Content] = self.chat.get_history(curated=True)
    kept_screenshots = 0
    for content in reversed(history):
      if not (parts := content.parts):
        continue
      if not any(part.inline_data is not None for part in parts):
        continue
      if kept_screenshots < self._max_history_screenshots:
        kept_screenshots += 1
      else:
        content.parts = [part for part in parts if part.inline_data is None]

  def _send_message_with_retry(
    self,
    user_parts: list[types.PartUnionDict],
  ) -> types.GenerateContentResponse:
    last_err: Exception | None = None
    for _ in self.TRANSPORT_RETRY_WAIT_RANGE.wait_with_backoff():
      try:
        return self.chat.send_message(user_parts)
      except _RETRYABLE_TRANSPORT_ERRORS as e:
        last_err = e
        logging.warning("LLM request failed, retrying: %s", e)
    raise TimeoutError(
      "LLM request failed after exhausting retries"
    ) from last_err

  def send_turn(
    self,
    feedback_text: str,
    screenshot_bytes: bytes | None = None,
  ) -> AgentTurnResponse:
    self._prune_prompt_history_data()
    user_parts: list[types.PartUnionDict] = [
      types.Part.from_text(text=feedback_text),
    ]
    if screenshot_bytes:
      user_parts.append(
        types.Part.from_bytes(
          data=screenshot_bytes,
          mime_type="image/png",
        )
      )
    response = self._send_message_with_retry(user_parts)
    if not (model_text := response.text):
      logging.debug("Empty model turn response: %s", response)
      raise TurnResponseError("Model returned empty response text")
    try:
      return AgentTurnResponse.parse(model_text)
    except argparse.ArgumentTypeError as e:
      raise TurnResponseError.from_parse_error(e) from e

  def start(
    self,
    episode_id: str,
    episode_dir: pth.LocalPath,
    display_resolution: tuple[int, int],
  ) -> None:
    del episode_id, episode_dir, display_resolution

  def request_turn(self, request: AgentTurnRequest) -> AgentTurnResponse:
    return self.send_turn(request.feedback, request.screenshot_bytes)

  def close(self) -> None:
    pass
