# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import logging
from typing import TYPE_CHECKING, override

from crossbench.benchmarks.base import PressBenchmark

if TYPE_CHECKING:
  from crossbench.device_config import RequiredDeviceConfig
  from crossbench.plt.base import Platform
  from crossbench.runner.runner import Runner


class MotionMarkBenchmark(PressBenchmark):
  @classmethod
  @override
  def short_base_name(cls) -> str:
    return "mm"

  @classmethod
  @override
  def base_name(cls) -> str:
    return "motionmark"

  @override
  def required_device_config(
    self, platform: Platform
  ) -> RequiredDeviceConfig | None:
    # According to the official MotionMark documentation
    # (https://browserbench.org/MotionMark1.3/about.html):
    # "To achieve consistent results on mobile devices, put the device in
    # landscape orientation."
    return platform.landscape_device_config()

  @override
  def setup(self, runner: Runner) -> None:
    # According to the official MotionMark documentation
    # (https://browserbench.org/MotionMark1.3/about.html):
    # "To compare browser scores across browsers,
    # be sure to set the screen refresh rate to 60Hz."
    super().setup(runner)
    for platform in runner.platforms:
      try:
        platform.set_display_refresh_rate(60)
      except NotImplementedError:
        logging.warning(
          "Failed to automatically apply 60Hz refresh rate on %s. "
          "Setting the screen refresh rate manually to 60Hz is strongly "
          "recommended for fair cross-platform and cross-browser comparison.",
          platform,
        )

  @override
  def teardown(self, runner: Runner) -> None:
    for platform in runner.platforms:
      platform.reset_display_refresh_rate()
    super().teardown(runner)
