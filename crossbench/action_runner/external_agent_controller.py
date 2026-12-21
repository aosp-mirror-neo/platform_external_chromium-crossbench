# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import logging
from typing import TYPE_CHECKING, Final

import requests

from crossbench.action_runner.llm_client import (
  AgentTurnResponse,
  TurnResponseError,
)

if TYPE_CHECKING:
  from crossbench import path as pth
  from crossbench.action_runner.agent_controller import AgentTurnRequest
  from crossbench.types import JsonDict


class ExternalAgentController:
  """Synchronous HTTP callback controller for driving an AgentAction externally.

  On each turn, POSTs the current `AgentTurnRequest` JSON to `url` and parses
  the HTTP JSON response as an `AgentTurnResponse`.
  """

  def __init__(self, url: str) -> None:
    self._url: Final[str] = url
    self._session: Final[requests.Session] = requests.Session()

  def start(
    self,
    episode_id: str,
    episode_dir: pth.LocalPath,
    display_resolution: tuple[int, int],
  ) -> None:
    del episode_dir, display_resolution
    logging.info(
      "External agent controller ready | episode=%s | url=%s",
      episode_id,
      self._url,
    )

  def request_turn(self, request: AgentTurnRequest) -> AgentTurnResponse:
    payload: JsonDict = request.to_json()
    payload["last_action_results"] = list(request.last_action_results)
    if label := request.last_anomaly_snapshot_label:
      payload["last_anomaly_snapshot_label"] = label
    try:
      response = self._session.post(
        self._url,
        json=payload,
        timeout=None,
      )
    except KeyboardInterrupt:
      logging.info("External agent session interrupted; finishing cleanly.")
      return AgentTurnResponse(thought="Interrupted by user.", done=True)
    response.raise_for_status()
    try:
      return AgentTurnResponse.parse(response.json())
    except (ValueError, argparse.ArgumentTypeError) as e:
      raise TurnResponseError(str(e)) from e

  def close(self) -> None:
    self._session.close()
