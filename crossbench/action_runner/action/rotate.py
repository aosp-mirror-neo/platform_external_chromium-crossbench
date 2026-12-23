# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import enum
import functools
from typing import TYPE_CHECKING, ClassVar, Self, override

from crossbench.action_runner.action.action import Action
from crossbench.action_runner.action.action_type import ActionType
from crossbench.config import ConfigEnum

if TYPE_CHECKING:
  from crossbench.action_runner.action_runner import ActionRunner
  from crossbench.config import ConfigParser
  from crossbench.types import JsonDict


@enum.unique
class ScreenRotation(ConfigEnum):
  DEG_0 = ("0", "0 degrees (natural orientation)")
  DEG_90 = ("90", "90 degrees clockwise")
  DEG_180 = ("180", "180 degrees")
  DEG_270 = ("270", "270 degrees clockwise")

  @property
  def degrees(self) -> int:
    return int(self.value)


@dataclasses.dataclass(frozen=True, eq=False)
class RotateAction(Action):
  """Sets the device screen rotation to a quarter-turn angle in degrees."""

  TYPE: ClassVar[ActionType] = ActionType.ROTATE

  rotation: ScreenRotation = ScreenRotation.DEG_0

  @classmethod
  @override
  @functools.lru_cache(maxsize=1)
  def config_parser(cls: type[Self]) -> ConfigParser[Self]:
    parser = super().config_parser()
    parser.add_default_argument(
      "rotation",
      aliases=("angle", "degrees"),
      type=ScreenRotation,
      choices=ScreenRotation,
      required=True,
      help="Target screen rotation in degrees.",
    )
    return parser

  @override
  def run_with(self, action_runner: ActionRunner) -> None:
    action_runner.rotate(self)

  @override
  def to_json(self) -> JsonDict:
    details = super().to_json()
    details["rotation"] = self.rotation.degrees
    return details
