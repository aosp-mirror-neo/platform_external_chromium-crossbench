# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import datetime as dt
import json
import unittest
from unittest.mock import MagicMock, call, patch

import httpx
from google.genai import types

from crossbench.action_runner.action.wait import WaitAction
from crossbench.action_runner.llm_client import (
  AgentTurnResponse,
  LlmConversationClient,
  TurnResponseError,
)
from crossbench.config import ConfigError
from tests import test_helper


class AgentTurnResponseTestCase(unittest.TestCase):
  def test_parse_valid_actions(self) -> None:
    payload = {
      "observation": "Page loaded",
      "thought": "Wait 10ms",
      "done": False,
      "anomaly": "UI stall",
      "actions": [
        {
          "action": "wait",
          "duration": "10ms",
        }
      ],
    }
    turn = AgentTurnResponse.parse(payload)
    self.assertEqual(turn.observation, "Page loaded")
    self.assertEqual(turn.thought, "Wait 10ms")
    self.assertFalse(turn.done)
    self.assertEqual(turn.anomaly, "UI stall")
    self.assertEqual(len(turn.actions), 1)
    self.assertIsInstance(turn.actions[0], WaitAction)
    assert isinstance(turn.actions[0], WaitAction)
    self.assertEqual(turn.actions[0].duration, dt.timedelta(milliseconds=10))

    turn_from_json = AgentTurnResponse.parse(json.dumps(payload))
    self.assertEqual(turn_from_json.observation, turn.observation)
    self.assertEqual(len(turn_from_json.actions), 1)

  def test_parse_non_json_string_raises(self) -> None:
    with self.assertRaises(argparse.ArgumentTypeError):
      AgentTurnResponse.parse("not a json object")
    with self.assertRaises(ConfigError):
      AgentTurnResponse.parse_str("not a json object")

  def test_parse_invalid_action_raises(self) -> None:
    with self.assertRaises(argparse.ArgumentTypeError):
      AgentTurnResponse.parse(
        {
          "observation": "Page loaded",
          "thought": "Invalid action",
          "actions": [
            {
              "action": "non_existent_action",
            }
          ],
        }
      )


class LlmConversationClientTestCase(unittest.TestCase):
  def test_invalid_init_arguments_raise(self) -> None:
    with self.assertRaises(argparse.ArgumentTypeError):
      LlmConversationClient(
        model="",
        system_instruction="Test",
        temperature=1.0,
      )
    with self.assertRaises(argparse.ArgumentTypeError):
      LlmConversationClient(
        model="gemini-2.5-flash",
        system_instruction="",
        temperature=1.0,
      )
    with self.assertRaises(argparse.ArgumentTypeError):
      LlmConversationClient(
        model="gemini-2.5-flash",
        system_instruction="Test",
        temperature=3.0,
      )
    with self.assertRaises(argparse.ArgumentTypeError):
      LlmConversationClient(
        model="gemini-2.5-flash",
        system_instruction="Test",
        temperature=1.0,
        api_key="",
      )
    with self.assertRaises(argparse.ArgumentTypeError):
      LlmConversationClient(
        model="gemini-2.5-flash",
        system_instruction="Test",
        temperature=1.0,
        max_history_screenshots=-1,
      )
    with self.assertRaises(argparse.ArgumentTypeError):
      LlmConversationClient(
        model="gemini-2.5-flash",
        system_instruction="Test",
        temperature=1.0,
        thinking_budget=-2,
      )

  def test_generation_config_defaults_and_overrides(self) -> None:
    default_client = LlmConversationClient(
      model="gemini-3.8-flash",
      system_instruction="Test instruction",
      temperature=1.0,
    )
    self.assertEqual(
      default_client._config.media_resolution,
      types.MediaResolution.MEDIA_RESOLUTION_HIGH,
    )
    assert default_client._config.thinking_config is not None
    self.assertEqual(
      default_client._config.thinking_config.thinking_budget, 256
    )
    self.assertEqual(
      default_client._http_options.timeout,
      int(LlmConversationClient.DEFAULT_REQUEST_TIMEOUT.total_seconds() * 1000),
    )

    custom_client = LlmConversationClient(
      model="gemini-3.8-flash",
      system_instruction="Test instruction",
      temperature=1.0,
      thinking_budget=0,
    )
    assert custom_client._config.thinking_config is not None
    self.assertEqual(custom_client._config.thinking_config.thinking_budget, 0)

  def test_send_turn_uses_chat_session_and_parses_response(self) -> None:
    mock_genai_client = MagicMock()
    mock_chat = MagicMock()
    mock_genai_client.chats.create.return_value = mock_chat

    resp = MagicMock()
    resp.text = json.dumps(
      {
        "observation": "Obs 1",
        "thought": "Thought 1",
        "done": False,
        "request_trace_snapshot": False,
        "anomaly_reason": "",
        "actions": [
          {
            "action": "wait",
            "duration": "10ms",
          }
        ],
      }
    )
    mock_chat.send_message.return_value = resp

    client = LlmConversationClient(
      model="gemini-2.5-flash",
      system_instruction="Test instruction",
      temperature=1.2,
      api_key="test-key",
      genai_client=mock_genai_client,
    )

    turn_1 = client.send_turn("Step 1", b"png_bytes_1")
    turn_2 = client.send_turn("Step 2")

    mock_genai_client.chats.create.assert_called_once()
    self.assertEqual(mock_chat.send_message.call_count, 2)
    self.assertEqual(len(mock_chat.send_message.call_args_list[0].args[0]), 2)
    self.assertEqual(len(mock_chat.send_message.call_args_list[1].args[0]), 1)
    self.assertEqual(turn_1.observation, "Obs 1")
    self.assertEqual(turn_2.observation, "Obs 1")
    self.assertEqual(len(turn_1.actions), 1)
    self.assertIsInstance(turn_1.actions[0], WaitAction)

  def test_send_turn_empty_response_raises(self) -> None:
    mock_genai_client = MagicMock()
    mock_chat = MagicMock()
    mock_genai_client.chats.create.return_value = mock_chat
    resp = MagicMock()
    resp.text = ""
    mock_chat.send_message.return_value = resp

    client = LlmConversationClient(
      model="gemini-2.5-flash",
      system_instruction="Test",
      temperature=1.0,
      genai_client=mock_genai_client,
    )
    with self.assertRaisesRegex(TurnResponseError, "empty response text"):
      client.send_turn("Step 1")

  def test_send_turn_malformed_response_raises_turn_response_error(
    self,
  ) -> None:
    mock_genai_client = MagicMock()
    mock_chat = MagicMock()
    mock_genai_client.chats.create.return_value = mock_chat

    bad_action_resp = MagicMock(
      text=json.dumps(
        {"actions": [{"action": "get", "url": "javascript:void(0)"}]}
      )
    )
    long_prose_resp = MagicMock(text="x" * 1000)
    mock_chat.send_message.side_effect = [bad_action_resp, long_prose_resp]

    client = LlmConversationClient(
      model="gemini-2.5-flash",
      system_instruction="Test",
      temperature=1.0,
      genai_client=mock_genai_client,
    )

    with self.assertRaises(TurnResponseError) as ctx:
      client.send_turn("Step 1")
    self.assertEqual(str(ctx.exception), "Invalid url: 'javascript:void(0)'")

    with self.assertRaises(TurnResponseError) as long_ctx:
      client.send_turn("Step 2")
    long_msg = str(long_ctx.exception)
    self.assertTrue(
      long_msg.startswith("Expected JSON object for AgentTurnResponse")
    )
    self.assertTrue(long_msg.endswith("..."))
    self.assertEqual(len(long_msg), TurnResponseError.MAX_MESSAGE_LENGTH + 3)

  def test_prune_prompt_history_data_caps_old_screenshots(self) -> None:
    mock_genai_client = MagicMock()
    mock_chat = MagicMock()
    mock_genai_client.chats.create.return_value = mock_chat

    history = [
      types.Content(
        role="user",
        parts=[
          types.Part.from_text(text="Step 1"),
          types.Part.from_bytes(data=b"png_1", mime_type="image/png"),
        ],
      ),
      types.Content(
        role="model",
        parts=[types.Part.from_text(text="{}")],
      ),
      types.Content(
        role="user",
        parts=[
          types.Part.from_text(text="Step 2"),
          types.Part.from_bytes(data=b"png_2", mime_type="image/png"),
        ],
      ),
      types.Content(
        role="model",
        parts=[types.Part.from_text(text="{}")],
      ),
      types.Content(
        role="user",
        parts=[
          types.Part.from_text(text="Step 3"),
          types.Part.from_bytes(data=b"png_3", mime_type="image/png"),
        ],
      ),
    ]
    mock_chat.get_history.return_value = history

    resp = MagicMock()
    resp.text = json.dumps(
      {
        "observation": "Obs",
        "thought": "Thought",
        "done": True,
        "actions": [],
      }
    )
    mock_chat.send_message.return_value = resp

    client = LlmConversationClient(
      model="gemini-3.8-flash",
      system_instruction="Test",
      temperature=1.0,
      genai_client=mock_genai_client,
      max_history_screenshots=2,
    )
    client.send_turn("Step 4", b"png_4")

    parts_0 = history[0].parts
    parts_2 = history[2].parts
    parts_4 = history[4].parts
    assert parts_0 is not None
    assert parts_2 is not None
    assert parts_4 is not None
    self.assertEqual(len(parts_0), 1)
    self.assertEqual(parts_0[0].text, "Step 1")
    self.assertEqual(len(parts_2), 2)
    self.assertEqual(len(parts_4), 2)

  def test_send_turn_retries_transient_transport_errors(self) -> None:
    mock_genai_client = MagicMock()
    mock_chat = MagicMock()
    mock_genai_client.chats.create.return_value = mock_chat

    ok_resp = MagicMock(
      text=json.dumps(
        {
          "observation": "Recovered",
          "thought": "Continue",
          "done": False,
          "actions": [],
        }
      )
    )
    mock_chat.send_message.side_effect = [
      httpx.RemoteProtocolError(
        "Server disconnected without sending a response."
      ),
      httpx.ReadTimeout("Request timed out"),
      httpx.ConnectError("Connection reset"),
      ok_resp,
    ]

    client = LlmConversationClient(
      model="gemini-3.8-flash",
      system_instruction="Test",
      temperature=1.0,
      genai_client=mock_genai_client,
    )

    with patch("crossbench.helper.wait.sleep_f") as mock_sleep:
      turn = client.send_turn("Step 25", b"png_bytes")

    self.assertEqual(turn.observation, "Recovered")
    self.assertEqual(mock_chat.send_message.call_count, 4)
    self.assertEqual(
      mock_sleep.call_args_list,
      [call(1.0), call(2.0), call(4.0)],
    )

  def test_send_turn_raises_timeout_after_exhausting_transport_retries(
    self,
  ) -> None:
    mock_genai_client = MagicMock()
    mock_chat = MagicMock()
    mock_genai_client.chats.create.return_value = mock_chat
    error = httpx.RemoteProtocolError(
      "Server disconnected without sending a response."
    )
    mock_chat.send_message.side_effect = error

    client = LlmConversationClient(
      model="gemini-3.8-flash",
      system_instruction="Test",
      temperature=1.0,
      genai_client=mock_genai_client,
    )

    with (
      patch("crossbench.helper.wait.sleep_f") as mock_sleep,
      self.assertRaises(TimeoutError) as ctx,
    ):
      client.send_turn("Step 25")

    self.assertIs(ctx.exception.__cause__, error)
    self.assertEqual(mock_chat.send_message.call_count, 5)
    self.assertEqual(
      mock_sleep.call_args_list,
      [call(1.0), call(2.0), call(4.0), call(8.0), call(16.0)],
    )

  def test_send_turn_does_not_retry_non_transient_httpx_errors(self) -> None:
    mock_genai_client = MagicMock()
    mock_chat = MagicMock()
    mock_genai_client.chats.create.return_value = mock_chat
    mock_chat.send_message.side_effect = httpx.LocalProtocolError("Bad header")

    client = LlmConversationClient(
      model="gemini-3.8-flash",
      system_instruction="Test",
      temperature=1.0,
      genai_client=mock_genai_client,
    )

    with (
      patch("crossbench.helper.wait.sleep_f") as mock_sleep,
      self.assertRaises(httpx.LocalProtocolError),
    ):
      client.send_turn("Step 25")

    self.assertEqual(mock_chat.send_message.call_count, 1)
    mock_sleep.assert_not_called()


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
