# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import datetime as dt
import functools
import itertools
import json
import logging
import string
import time
from typing import TYPE_CHECKING, Final

from crossbench import path as pth
from crossbench.action_runner.action.action import Action
from crossbench.action_runner.action.action_type import ActionType
from crossbench.action_runner.action.agent import (
  ExternalAgentControllerConfig,
  GeminiAgentControllerConfig,
)
from crossbench.action_runner.action.click import ClickAction
from crossbench.action_runner.action.mouse_move import MouseMoveAction
from crossbench.action_runner.action.position import PositionConfig
from crossbench.action_runner.action.swipe import SwipeAction
from crossbench.action_runner.action.text_input import TextInputAction
from crossbench.action_runner.agent_controller import (
  AgentController,
  AgentTurnRequest,
)
from crossbench.action_runner.external_agent_controller import (
  ExternalAgentController,
)
from crossbench.action_runner.llm_client import (
  AgentTurnResponse,
  LlmConversationClient,
  TurnResponseError,
)
from crossbench.benchmarks.loading.point import Point
from crossbench.cli.ui import ui
from crossbench.plt.base import SubprocessError
from crossbench.plt.bin import Binaries
from crossbench.runner.anomalies import Anomaly, AnomalySource
from crossbench.runner.probe_context_lookup_error import ProbeContextLookupError

if TYPE_CHECKING:
  from collections.abc import Iterable

  from crossbench.action_runner.action.agent import AgentAction
  from crossbench.action_runner.action_runner import ActionRunner
  from crossbench.plt.base import Platform
  from crossbench.runner.run import Run
  from crossbench.types import JsonDict

PROMPTS_DIR: Final[pth.LocalPath] = (
  pth.ROOT_DIR / "crossbench" / "action_runner" / "prompts"
)
SYSTEM_INSTRUCTION_TEMPLATE_PATH: Final[pth.LocalPath] = (
  PROMPTS_DIR / "agent_system_instruction.txt"
)
ACTIONS_REFERENCE_PATH: Final[pth.LocalPath] = (
  PROMPTS_DIR / "agent_actions_reference.txt"
)


class AgentDriver:
  """Executes an AgentAction loop within a Crossbench Run."""

  MIN_TYPING_MS_PER_CHAR: Final[int] = 100
  MAX_CONSECUTIVE_TURN_ERRORS: Final[int] = 3
  IDLE_TURN_NUDGE_THRESHOLD: Final[int] = 2
  EPISODES_DIR_NAME: Final[str] = "agent_episodes"

  def __init__(
    self,
    action_runner: ActionRunner,
    run: Run,
    action: AgentAction,
    client: AgentController | None = None,
  ) -> None:
    self._action_runner: Final[ActionRunner] = action_runner
    self._run: Final[Run] = run
    self._action: Final[AgentAction] = action
    self._episode_index: Final[int] = action_runner.next_agent_episode_index()
    self._info_stack: Final[tuple[str, ...]] = (
      action_runner.current_info_stack()
    )
    self._episode_id: Final[str] = self._format_episode_id()
    self._episode_dir: Final[pth.LocalPath] = (
      run.out_dir / self.EPISODES_DIR_NAME / self._episode_id
    )
    self._episode_meta_path: Final[pth.LocalPath] = (
      self._episode_dir / "episode.json"
    )
    self._screenshots_dir: Final[pth.LocalPath] = (
      self._episode_dir / "screenshots"
    )
    self._transcript_path: Final[pth.LocalPath] = (
      self._episode_dir / "transcript.jsonl"
    )
    self._replay_path: Final[pth.LocalPath] = (
      self._episode_dir / "replay_actions.hjson"
    )
    self._timelapse_path: Final[pth.LocalPath] = (
      self._episode_dir / "timelapse.webp"
    )
    self._executed_actions: list[JsonDict] = []
    self._display_resolution: Final[tuple[int, int]] = (
      self.browser_platform.display_resolution()
    )
    self._client: AgentController = client or self._create_default_client()

  @property
  def episode_id(self) -> str:
    return self._episode_id

  @property
  def episode_dir(self) -> pth.LocalPath:
    return self._episode_dir

  @property
  def client(self) -> AgentController:
    return self._client

  def _format_episode_id(self) -> str:
    prefix = f"episode_{self._episode_index:03d}"
    if self._info_stack:
      suffix = pth.safe_filename("_".join(self._info_stack))
      return f"{prefix}_{suffix}"
    return prefix

  @property
  def host_platform(self) -> Platform:
    return self._run.host_platform

  @property
  def browser_platform(self) -> Platform:
    return self._run.browser_platform

  def _resolve_api_key(self) -> str | None:
    if (run_secrets := self._run.secrets) and run_secrets.ai:
      return run_secrets.ai.api_key
    return None

  @functools.cached_property
  def _system_instruction_template(self) -> string.Template:
    return string.Template(
      SYSTEM_INSTRUCTION_TEMPLATE_PATH.read_text(encoding="utf-8")
    )

  @functools.cached_property
  def _actions_reference(self) -> str:
    return ACTIONS_REFERENCE_PATH.read_text(encoding="utf-8").strip()

  def _create_default_client(self) -> AgentController:
    match self._action.controller:
      case GeminiAgentControllerConfig() as cfg:
        extra_system_prompt = ""
        if system_prompt := cfg.system_prompt:
          extra_system_prompt = f"\n{system_prompt.strip()}\n"
        system_instruction = self._system_instruction_template.substitute(
          system_prompt=extra_system_prompt,
          prompt=cfg.prompt.strip(),
          actions_reference=self._actions_reference,
        )
        return LlmConversationClient(
          model=cfg.model,
          system_instruction=system_instruction,
          temperature=cfg.temperature,
          api_key=self._resolve_api_key(),
          max_history_screenshots=cfg.max_history_screenshots,
          thinking_budget=cfg.thinking_budget,
        )
      case ExternalAgentControllerConfig() as cfg:
        return ExternalAgentController(url=cfg.url)
      case _:
        raise ValueError(
          f"Unsupported agent controller config: {self._action.controller}"
        )

  def _scale_coordinates(self, x: int, y: int) -> tuple[int, int]:
    width, height = self._display_resolution
    return (
      round(x * width / 1000.0),
      round(y * height / 1000.0),
    )

  def _ensure_realistic_typing_duration(
    self, action: TextInputAction
  ) -> TextInputAction:
    if not action.text:
      return action
    min_duration = dt.timedelta(
      milliseconds=len(action.text) * self.MIN_TYPING_MS_PER_CHAR
    )
    if action.duration >= min_duration:
      return action
    return dataclasses.replace(action, duration=min_duration)

  def _scale_action_coordinates(self, action: Action) -> Action:
    # Multimodal LLMs natively emit screenshot coordinates in a normalized
    # 0..1000 space (independent of device/session display resolution).
    match action:
      case ClickAction():
        if coords := action.position.coordinates:
          scaled_x, scaled_y = self._scale_coordinates(coords.x, coords.y)
          return dataclasses.replace(
            action,
            position=PositionConfig.from_coordinates(scaled_x, scaled_y),
          )
        return action
      case SwipeAction():
        start_x, start_y = self._scale_coordinates(
          action.start_x, action.start_y
        )
        end_x, end_y = self._scale_coordinates(action.end_x, action.end_y)
        return dataclasses.replace(
          action,
          start_x=start_x,
          start_y=start_y,
          end_x=end_x,
          end_y=end_y,
        )
      case MouseMoveAction():
        scaled_waypoints = tuple(
          Point(*self._scale_coordinates(wp.x, wp.y)) for wp in action.waypoints
        )
        return dataclasses.replace(action, waypoints=scaled_waypoints)
      case _:
        return action

  def prepare_sub_action(self, action: Action) -> Action:
    scaled = self._scale_action_coordinates(action)
    if isinstance(scaled, TextInputAction):
      return self._ensure_realistic_typing_duration(scaled)
    return scaled

  def _collect_active_tasks(self) -> tuple[str, ...]:
    if tasks := self.browser_platform.get_active_tasks():
      return tuple(tasks)
    return ()

  def _format_turn_feedback(
    self,
    feedback: str,
    active_tasks: tuple[str, ...],
  ) -> str:
    if not active_tasks:
      return feedback
    task_lines = "\n".join(f"  - {task}" for task in active_tasks)
    return (
      f"{feedback}\n\nActive tasks ({len(active_tasks)} total):\n{task_lines}"
    )

  def _request_turn(
    self,
    step_idx: int,
    feedback: str,
    elapsed_s: int,
    last_action_results: tuple[str, ...],
    last_anomaly_snapshot_label: str | None,
  ) -> AgentTurnResponse:
    active_tasks = self._collect_active_tasks()
    turn_feedback = self._format_turn_feedback(feedback, active_tasks)
    screenshot_path, screenshot_bytes = self._capture_step_screenshot(step_idx)
    request = AgentTurnRequest(
      episode_id=self._episode_id,
      episode_dir=self._episode_dir,
      step_idx=step_idx,
      feedback=turn_feedback,
      screenshot_path=screenshot_path,
      screenshot_bytes=screenshot_bytes,
      display_resolution=self._display_resolution,
      active_tasks=active_tasks,
      elapsed_s=elapsed_s,
      last_action_results=last_action_results,
      last_anomaly_snapshot_label=last_anomaly_snapshot_label,
    )
    with (
      self._action_runner.actions(
        f"Agent [{self._episode_id}] step {step_idx}", measure=False
      ),
      ui.timer("Waiting for agent"),
    ):
      logging.info(
        "Agent [%s] step %d | waiting for agent response...",
        self._episode_id,
        step_idx,
      )
      try:
        turn = self._client.request_turn(request)
      except TurnResponseError as e:
        self._append_transcript(step_idx, turn_feedback, error=str(e))
        raise
    self._append_transcript(step_idx, turn_feedback, turn)
    logging.info(
      "Agent [%s] step %d | thought: %s",
      self._episode_id,
      step_idx,
      turn.thought,
    )
    return turn

  def _format_elapsed_header(self, elapsed_total_s: int) -> str:
    if (duration := self._action.controller.duration) is not None:
      return (
        f"Episode elapsed: {elapsed_total_s}s / "
        f"{int(duration.total_seconds())}s"
      )
    return f"Episode elapsed: {elapsed_total_s}s"

  def _handle_turn_error(
    self,
    step_idx: int,
    error: TurnResponseError,
    attempt: int,
    elapsed_total_s: int,
  ) -> str:
    err_detail = str(error)
    logging.warning(
      "Agent [%s] step %d | invalid turn response (%d/%d): %s",
      self._episode_id,
      step_idx,
      attempt,
      self.MAX_CONSECUTIVE_TURN_ERRORS,
      err_detail,
    )
    logging.debug(
      "Agent [%s] step %d turn parse failure: %s",
      self._episode_id,
      step_idx,
      error,
      exc_info=error,
    )
    if attempt >= self.MAX_CONSECUTIVE_TURN_ERRORS:
      raise error
    elapsed_header = self._format_elapsed_header(elapsed_total_s)
    return (
      f"[{elapsed_header} | Step {step_idx} failed to parse]\n"
      f"No actions from step {step_idx} were executed because your "
      f"response could not be parsed: {err_detail}\n"
      "Respond with a valid JSON object using only supported "
      "Crossbench actions and valid parameter values."
    )

  def _is_idle_turn(self, actions: tuple[Action, ...]) -> bool:
    return all(action.TYPE == ActionType.WAIT for action in actions)

  def _build_idle_nudge(self, consecutive_idle_turns: int) -> str:
    if not self._action.controller.stop_on_done:
      return (
        f"\nYou have emitted {consecutive_idle_turns} consecutive idle/wait "
        "turns. Do NOT use 'wait' or empty actions to pass remaining episode "
        "time — actively interact with the device by starting a fresh round "
        "of tasks, switching between apps/windows/tabs, or exploring "
        "additional features until the episode timeout."
      )
    return (
      f"\nYou have emitted {consecutive_idle_turns} consecutive idle/wait "
      "turns without interacting with the device. Unless an operation on "
      "screen is visibly still in progress, stop waiting and either take the "
      "next concrete action toward the task or set 'done': true if the task "
      "instructions are already complete."
    )

  def _step_indices(self) -> Iterable[int]:
    if (max_steps := self._action.controller.max_steps) is not None:
      return range(1, max_steps + 1)
    return itertools.count(1)

  def _maybe_nudge_idle_turn(
    self,
    step_idx: int,
    turn: AgentTurnResponse,
    consecutive_idle_turns: int,
  ) -> tuple[int, str]:
    if not self._action.controller.nudge_idle_turns or not self._is_idle_turn(
      turn.actions
    ):
      return 0, ""
    consecutive_idle_turns += 1
    if consecutive_idle_turns < self.IDLE_TURN_NUDGE_THRESHOLD or turn.done:
      return consecutive_idle_turns, ""
    logging.info(
      "Agent [%s] step %d | nudging agent after %d consecutive idle turns",
      self._episode_id,
      step_idx,
      consecutive_idle_turns,
    )
    return consecutive_idle_turns, self._build_idle_nudge(
      consecutive_idle_turns
    )

  def execute(self) -> None:
    self.host_platform.mkdir(self._screenshots_dir)
    self._write_episode_metadata()
    self._client.start(
      self._episode_id,
      self._episode_dir,
      self._display_resolution,
    )
    start_time = time.monotonic()
    duration = self._action.controller.duration
    deadline: float | None = None
    if duration is not None:
      deadline = start_time + duration.total_seconds()
    consecutive_turn_errors = 0
    consecutive_idle_turns = 0
    last_action_results: tuple[str, ...] = ()
    last_anomaly_snapshot_label: str | None = None
    feedback = (
      "Agent episode started. Observe the initial screen and emit your "
      "first action(s)."
    )

    try:
      for step_idx in self._step_indices():
        if deadline is not None and time.monotonic() >= deadline:
          logging.info(
            "AgentAction reached duration limit (%s) at step %d",
            duration,
            step_idx,
          )
          break

        try:
          turn = self._request_turn(
            step_idx,
            feedback,
            int(time.monotonic() - start_time),
            last_action_results,
            last_anomaly_snapshot_label,
          )
        except TurnResponseError as e:
          consecutive_turn_errors += 1
          feedback = self._handle_turn_error(
            step_idx,
            e,
            consecutive_turn_errors,
            int(time.monotonic() - start_time),
          )
          continue

        consecutive_turn_errors = 0
        last_anomaly_snapshot_label = None
        if anomaly := turn.anomaly.strip():
          last_anomaly_snapshot_label = self._record_anomaly(step_idx, anomaly)

        last_action_results = self._execute_turn_actions(step_idx, turn.actions)
        elapsed_header = self._format_elapsed_header(
          int(time.monotonic() - start_time)
        )
        feedback = (
          f"[{elapsed_header} | Completed step {step_idx}]\n"
          + "\n".join(last_action_results)
        )

        if turn.done:
          if self._action.controller.stop_on_done:
            logging.info("AgentAction completed at step %d", step_idx)
            break
          feedback += (
            "\nEarly completion ('done': true) is disabled for this run. "
            "Do NOT idle, loop on 'wait' actions, or repeat simple scrolls in "
            "place — take your time exploring new pages, switching between "
            "open windows/tabs/apps, or starting a fresh round of tasks until "
            "the episode timeout."
          )

        consecutive_idle_turns, idle_nudge = self._maybe_nudge_idle_turn(
          step_idx, turn, consecutive_idle_turns
        )
        feedback += idle_nudge

        if turn.actions and self._action.settle_delay > dt.timedelta():
          self._run.runner.wait(self._action.settle_delay)
    finally:
      self._write_replay_file()
      self._generate_timelapse()
      self._client.close()

  def _write_episode_metadata(self) -> None:
    metadata: JsonDict = {
      "episode_id": self._episode_id,
      "episode_index": self._episode_index,
      "info_stack": self._info_stack,
      "action": self._action.to_json(),
    }
    self.host_platform.write_text(
      self._episode_meta_path,
      json.dumps(metadata, indent=2),
    )

  def _capture_step_screenshot(
    self, step_idx: int
  ) -> tuple[pth.LocalPath, bytes]:
    local_path = self._screenshots_dir / f"step_{step_idx:03d}.png"
    screenshot_bytes = self.browser_platform.screenshot_bytes()
    self.host_platform.write_bytes(local_path, screenshot_bytes)
    return local_path, screenshot_bytes

  def _format_action_error(self, error: Exception) -> str:
    base_msg = type(error).__name__
    for line in str(error).splitlines():
      if stripped := line.strip():
        base_msg = f"{type(error).__name__}: {stripped}"
        break
    if not self._run.browser.is_running:
      return (
        f"{base_msg} (Browser is not running; use 'swipe' or "
        "coordinate/UI-selector actions on native OS screens, or "
        "'start_browser' first)."
      )
    return base_msg

  def _execute_turn_actions(
    self,
    step_idx: int,
    actions: tuple[Action, ...],
  ) -> tuple[str, ...]:
    if not actions:
      return (f"Step {step_idx}: Agent emitted no actions.",)
    return tuple(
      self._execute_sub_action(step_idx, sub_idx, sub_action)
      for sub_idx, sub_action in enumerate(actions, start=1)
    )

  def _execute_sub_action(
    self,
    step_idx: int,
    sub_idx: int,
    raw_sub_action: Action,
  ) -> str:
    if raw_sub_action.TYPE == ActionType.AGENT:
      return f"Step {step_idx}.{sub_idx}: Nested agent action is not allowed."

    sub_action = self.prepare_sub_action(raw_sub_action)
    sub_action_json = sub_action.to_json()
    label = f"agent_{self._episode_index:03d}_step_{step_idx:03d}_{sub_idx}"
    self._run.performance_mark(f"{label}_start")
    t0 = time.monotonic()
    try:
      with self._action_runner.info_stack_annotate(label):
        sub_action.run_with(self._action_runner)
      elapsed_s = time.monotonic() - t0
      self._executed_actions.append(sub_action_json)
      return (
        f"Step {step_idx}.{sub_idx} ({sub_action.TYPE}) "
        f"succeeded in {elapsed_s * 1000:.0f}ms."
      )
    except Exception as e:  # noqa: BLE001
      elapsed_s = time.monotonic() - t0
      err_detail = self._format_action_error(e)
      err_msg = (
        f"Step {step_idx}.{sub_idx} ({sub_action.TYPE}) "
        f"failed after {elapsed_s * 1000:.0f}ms: {err_detail}"
      )
      logging.warning(err_msg)
      logging.debug("Sub-action %s failed: %s", label, e, exc_info=True)
      return err_msg
    finally:
      self._run.performance_mark(f"{label}_end")

  def _record_anomaly(self, step_idx: int, anomaly: str) -> str | None:
    step_suffix = f"step_{step_idx:03d}_anomaly"
    info_label = f"agent_{self._episode_index:03d}_{step_suffix}"
    snapshot_name = f"{self._episode_id}_{step_suffix}"
    snapshot_label: str | None = None
    if self._clone_perfetto_snapshot(snapshot_name, info_label):
      snapshot_label = snapshot_name

    self._run.anomalies.append(
      Anomaly(
        timestamp=dt.datetime.now(dt.UTC),
        source=AnomalySource.AGENT,
        description=anomaly,
        perfetto_snapshot_label=snapshot_label,
        info_stack=(*self._info_stack, info_label),
        details={
          "episode_id": self._episode_id,
          "step": step_idx,
          "recent_actions": list(self._executed_actions[-10:]),
        },
      )
    )
    return snapshot_label

  def _clone_perfetto_snapshot(self, label: str, info_label: str) -> bool:
    try:
      probe_action = Action.parse_dict(
        {
          "action": "probe",
          "probe": "perfetto",
          "kwargs": {
            "label": label,
          },
        }
      )
      with self._action_runner.info_stack_annotate(info_label):
        probe_action.run_with(self._action_runner)
      return True
    except ProbeContextLookupError:
      logging.debug(
        "Skipping Perfetto snapshot %r: perfetto probe is not active", label
      )
      return False
    except (SubprocessError, RuntimeError, ValueError, OSError) as e:
      logging.warning("Failed to clone Perfetto snapshot %r: %s", label, e)
      return False

  def _append_transcript(
    self,
    step_idx: int,
    feedback: str,
    turn: AgentTurnResponse | None = None,
    error: str = "",
  ) -> None:
    if turn is None:
      turn = AgentTurnResponse(thought=f"[Turn parse error: {error}]")
    entry: JsonDict = {
      "episode_id": self._episode_id,
      "step": step_idx,
      "timestamp": dt.datetime.now(dt.UTC).isoformat(),
      "feedback": feedback,
      "observation": turn.observation,
      "thought": turn.thought,
      "done": turn.done,
      "anomaly": turn.anomaly,
      "actions": [action.to_json() for action in turn.actions],
    }
    if error:
      entry["error"] = error
    with self._transcript_path.open("a", encoding="utf-8") as f:
      f.write(json.dumps(entry) + "\n")

  def _write_replay_file(self) -> None:
    replay_payload: dict[str, list[JsonDict]] = {
      "actions": self._executed_actions,
    }
    self.host_platform.write_text(
      self._replay_path,
      json.dumps(replay_payload, indent=2),
    )

  def _generate_timelapse(self) -> None:
    first_frame = self._screenshots_dir / "step_001.png"
    if not self.host_platform.is_file(first_frame):
      return
    if not (ffmpeg_bin := Binaries.FFMPEG.search(self.host_platform)):
      logging.debug("Skipping timelapse.webp generation: ffmpeg not found")
      return
    input_pattern = self._screenshots_dir / "step_%03d.png"
    try:
      self.host_platform.sh(
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-framerate",
        "4",
        "-i",
        input_pattern,
        "-vf",
        "scale=720:-1:flags=lanczos",
        "-c:v",
        "libwebp_anim",
        "-loop",
        "0",
        self._timelapse_path,
      )
      logging.info("Generated agent timelapse WebP: %s", self._timelapse_path)
    except (SubprocessError, OSError) as e:
      logging.warning("Failed to generate timelapse.webp: %s", e)
