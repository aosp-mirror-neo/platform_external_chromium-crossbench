# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import override
from unittest import mock

from crossbench.benchmarks.motionmark.motionmark_1_3 import (
  MotionMark13Benchmark,
  MotionMark13Story,
)
from crossbench.device_config import RequiredDeviceConfig
from tests import test_helper
from tests.crossbench.base import CrossbenchFakeFsTestCase
from tests.crossbench.mock_helper import LinuxMockPlatform


class MotionMarkRequiredDeviceConfigTestCase(CrossbenchFakeFsTestCase):
  """Tests for the device config that MotionMark requires."""

  @override
  def setUp(self) -> None:
    super().setUp()
    self.benchmark: MotionMark13Benchmark = MotionMark13Benchmark(
      MotionMark13Story.from_names(["Multiply"])
    )
    self.platform: LinuxMockPlatform = LinuxMockPlatform()

  def test_requires_landscape_device_config_of_platform(self) -> None:
    config: RequiredDeviceConfig = RequiredDeviceConfig.parse(
      {self.platform.name: {"settings": {"system": {"user_rotation": [1, 3]}}}}
    )
    with mock.patch.object(
      self.platform, "landscape_device_config", return_value=config
    ):
      required: RequiredDeviceConfig | None = (
        self.benchmark.required_device_config(self.platform)
      )
    self.assertEqual(required, config)

  def test_requires_nothing_without_landscape_device_config(self) -> None:
    self.assertIsNone(self.benchmark.required_device_config(self.platform))


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
