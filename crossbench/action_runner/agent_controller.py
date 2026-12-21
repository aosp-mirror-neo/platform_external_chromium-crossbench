# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
  from crossbench import path as pth
  from crossbench.action_runner.llm_client import AgentTurnResponse
  from crossbench.types import JsonDict


@dataclasses.dataclass(frozen=True)
class AgentTurnRequest:
  """Snapshot of device state passed to an AgentController on each turn."""

  episode_id: str
  episode_dir: pth.LocalPath
  step_idx: int
  feedback: str
  screenshot_path: pth.LocalPath
  screenshot_bytes: bytes
  display_resolution: tuple[int, int]
  active_tasks: tuple[str, ...]
  elapsed_s: int
  last_action_results: tuple[str, ...] = ()
  last_anomaly_snapshot_label: str | None = None

  def to_json(self) -> JsonDict:
    return {
      "episode_id": self.episode_id,
      "episode_dir": str(self.episode_dir),
      "step_idx": self.step_idx,
      "feedback": self.feedback,
      "screenshot_path": str(self.screenshot_path),
      "display_resolution": list(self.display_resolution),
      "active_tasks": list(self.active_tasks),
      "elapsed_s": self.elapsed_s,
    }


class AgentController(Protocol):
  """Interface for driving an AgentDriver episode turn by turn."""

  def start(
    self,
    episode_id: str,
    episode_dir: pth.LocalPath,
    display_resolution: tuple[int, int],
  ) -> None: ...

  def request_turn(self, request: AgentTurnRequest) -> AgentTurnResponse: ...

  def close(self) -> None: ...
