# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import contextlib
import http.server
import json
import tempfile
import threading
import unittest
from typing import cast, override
from unittest.mock import MagicMock

from crossbench import path as pth
from crossbench.action_runner.action.agent import (
  AgentAction,
  AgentControllerType,
  ExternalAgentControllerConfig,
)
from crossbench.action_runner.action.all import ACTIONS_TUPLE
from crossbench.action_runner.agent_driver import AgentDriver
from crossbench.plt.base import Platform
from crossbench.runner.anomalies import Anomalies
from tests import test_helper

assert ACTIONS_TUPLE, "action registration failed"


class ExternalAgentControllerTestCase(unittest.TestCase):
  def test_agent_action_external_controller_config(self) -> None:
    action = AgentAction.parse_dict(
      {
        "action": "agent",
        "settle_delay": "0s",
        "controller": {
          "type": "external",
          "url": "http://127.0.0.1:8080/turn",
        },
      }
    )
    self.assertIsInstance(action.controller, ExternalAgentControllerConfig)
    controller = cast(ExternalAgentControllerConfig, action.controller)
    self.assertEqual(controller.controller_type, AgentControllerType.EXTERNAL)
    self.assertEqual(controller.url, "http://127.0.0.1:8080/turn")
    self.assertIsNone(controller.max_steps)
    self.assertIsNone(controller.duration)
    self.assertFalse(controller.nudge_idle_turns)
    action.validate()
    self.assertEqual(AgentAction.parse_dict(dict(action.to_json())), action)

    # External controller does not support string shorthand.
    with self.assertRaises(argparse.ArgumentTypeError):
      ExternalAgentControllerConfig.parse("http://127.0.0.1:8080/turn")
    with self.assertRaises(argparse.ArgumentTypeError):
      ExternalAgentControllerConfig.parse("external")

    # Missing url is rejected.
    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {"action": "agent", "controller": {"type": "external"}}
      )

    # Non-HTTP(S) url is rejected.
    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {
          "action": "agent",
          "controller": {"type": "external", "url": "ftp://127.0.0.1/turn"},
        }
      )

    # Gemini-only parameters are rejected on external controller configs.
    with self.assertRaises(ValueError):
      AgentAction.parse_dict(
        {
          "action": "agent",
          "controller": {
            "type": "external",
            "url": "http://127.0.0.1:8080/turn",
            "model": "gemini-2.5-pro",
          },
        }
      )

  def _make_mock_driver(
    self,
    tmp_dir: pth.LocalPath,
    callback_url: str,
  ) -> tuple[AgentDriver, MagicMock]:
    action_runner = MagicMock()
    action_runner.next_agent_episode_index.return_value = 0
    action_runner.current_info_stack.return_value = ("alice-attached",)
    action_runner.actions.return_value = contextlib.nullcontext()
    action_runner.info_stack_annotate.return_value = contextlib.nullcontext()

    run = MagicMock()
    run.out_dir = tmp_dir / "run_out"
    run.anomalies = Anomalies()
    run.secrets = None
    run.browser.is_running = True

    host_platform = MagicMock(spec=Platform)
    host_platform.mkdir.side_effect = lambda p: pth.LocalPath(p).mkdir(
      parents=True, exist_ok=True
    )
    host_platform.write_text.side_effect = lambda p, text: pth.LocalPath(
      p
    ).write_text(text, encoding="utf-8")
    host_platform.write_bytes.side_effect = lambda p, data: pth.LocalPath(
      p
    ).write_bytes(data)
    host_platform.is_file.side_effect = lambda p: pth.LocalPath(p).is_file()
    host_platform.search_binary.return_value = None
    run.host_platform = host_platform

    browser_platform = MagicMock(spec=Platform)
    browser_platform.display_resolution.return_value = (1280, 720)
    shot_count = 0

    def next_screenshot() -> bytes:
      nonlocal shot_count
      shot_count += 1
      return f"PNG-FRAME-{shot_count}".encode()

    browser_platform.screenshot_bytes.side_effect = next_screenshot
    browser_platform.get_active_tasks.return_value = [
      "com.android.chrome",
      "com.google.android.apps.docs",
    ]
    run.browser_platform = browser_platform

    action = AgentAction.parse_dict(
      {
        "action": "agent",
        "settle_delay": "0s",
        "controller": {"type": "external", "url": callback_url},
      }
    )
    driver = AgentDriver(action_runner, run, action)
    return driver, run

  def test_external_controller_synchronous_callback_lifecycle(self) -> None:
    received_requests: list[dict[str, object]] = []
    scripted_responses: list[dict[str, object]] = [
      {
        "observation": "Chrome visible",
        "thought": "Wait briefly and flag glitch",
        "anomaly": "Janky frame on desktop",
        "done": False,
        "actions": [{"action": "wait", "duration": "1ms"}],
      },
      {
        "observation": "Step 2 screen",
        "thought": "Session done",
        "done": True,
        "actions": [],
      },
    ]

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
      @override
      def log_message(self, format: str, *args: object) -> None:
        del format, args

      def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        received_requests.append(body)
        reply = scripted_responses[len(received_requests) - 1]
        data = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
      with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = pth.LocalPath(tmp)
        driver, run = self._make_mock_driver(
          tmp_dir, f"http://127.0.0.1:{port}/turn"
        )
        driver.execute()

        self.assertEqual(len(received_requests), 2)
        self.assertEqual(received_requests[0]["step_idx"], 1)
        self.assertEqual(
          pth.LocalPath(
            str(received_requests[0]["screenshot_path"])
          ).read_bytes(),
          b"PNG-FRAME-1",
        )
        self.assertEqual(received_requests[0]["last_action_results"], [])

        self.assertEqual(received_requests[1]["step_idx"], 2)
        self.assertEqual(
          pth.LocalPath(
            str(received_requests[1]["screenshot_path"])
          ).read_bytes(),
          b"PNG-FRAME-2",
        )
        self.assertEqual(
          len(cast(list[str], received_requests[1]["last_action_results"])), 1
        )
        self.assertEqual(len(run.anomalies), 1)
        self.assertEqual(
          run.anomalies.to_json()[0]["description"], "Janky frame on desktop"
        )

        # Episode artifacts written with full parity.
        replay = json.loads(
          (driver.episode_dir / "replay_actions.hjson").read_text(
            encoding="utf-8"
          )
        )
        self.assertEqual(len(replay["actions"]), 1)
        self.assertEqual(replay["actions"][0]["type"], "wait")
        lines = (
          (driver.episode_dir / "transcript.jsonl")
          .read_text(encoding="utf-8")
          .strip()
          .splitlines()
        )
        self.assertEqual(len(lines), 2)
    finally:
      server.shutdown()
      server.server_close()
      thread.join(timeout=2.0)


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
