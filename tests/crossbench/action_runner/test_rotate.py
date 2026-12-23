# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import unittest
from unittest import mock

from crossbench.action_runner.action.action import Action
from crossbench.action_runner.action.all import RotateAction
from crossbench.action_runner.action.rotate import ScreenRotation
from tests import test_helper


class RotateActionTestCase(unittest.TestCase):
  def test_parse_dict(self) -> None:
    action = Action.parse_dict({"action": "rotate", "rotation": 90})
    self.assertIsInstance(action, RotateAction)
    assert isinstance(action, RotateAction)
    self.assertEqual(action.rotation, ScreenRotation.DEG_90)
    self.assertEqual(action.rotation.degrees, 90)
    self.assertEqual(action.to_json()["rotation"], 90)
    str_action = Action.parse_dict({"action": "rotate", "rotation": "180"})
    self.assertIsInstance(str_action, RotateAction)
    assert isinstance(str_action, RotateAction)
    self.assertEqual(str_action.rotation, ScreenRotation.DEG_180)
    with self.assertRaises(ValueError):
      Action.parse_dict({"action": "rotate", "rotation": False})

  def test_screen_rotation_parse(self) -> None:
    for angle in ScreenRotation:
      self.assertEqual(ScreenRotation.parse(angle.degrees), angle)
      self.assertEqual(ScreenRotation.parse(angle.value), angle)
    with self.assertRaises(argparse.ArgumentTypeError):
      ScreenRotation.parse(45)
    with self.assertRaises(argparse.ArgumentTypeError):
      ScreenRotation.parse(False)

  def test_run_with(self) -> None:
    action = RotateAction(rotation=ScreenRotation.DEG_90)
    runner = mock.MagicMock()
    action.run_with(runner)
    runner.rotate.assert_called_once_with(action)


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
