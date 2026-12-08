# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import itertools

from crossbench.benchmarks.web_power.scroll_gen import (
  Easing,
  EvemuEvent,
  ScrollSequence,
)
from crossbench.plt.display_info import DisplayResolution
from tests import test_helper
from tests.crossbench.base import BaseCrossbenchTestCase


@dataclasses.dataclass(frozen=True)
class _EvemuFrame:
  timestamp: float
  btn_touch: int | None
  y: int | None


class EasingTestCase(BaseCrossbenchTestCase):
  def test_linear_power_sine_in(self) -> None:
    self.assertEqual(Easing.LINEAR_POWER_SINE_IN.apply(0.0), 0.0)
    self.assertAlmostEqual(Easing.LINEAR_POWER_SINE_IN.apply(1.0), 1.0)
    values = [Easing.LINEAR_POWER_SINE_IN.apply(i / 100.0) for i in range(101)]
    for prev, curr in itertools.pairwise(values):
      self.assertLess(prev, curr)

    delta = 0.05
    fling_start_slope = Easing.LINEAR_POWER_SINE_IN.apply(delta)
    fling_end_slope = 1.0 - Easing.LINEAR_POWER_SINE_IN.apply(1.0 - delta)
    sine_end_slope = 1.0 - Easing.SINE_IN_OUT.apply(1.0 - delta)
    self.assertGreater(fling_end_slope, fling_start_slope)
    self.assertGreater(fling_end_slope, sine_end_slope)


class ScrollSequenceTestCase(BaseCrossbenchTestCase):
  def _parse_evemu_frames(self, evemu_data: str) -> list[_EvemuFrame]:
    """Parses EVEMU event lines into per-SYN_REPORT frames."""
    frames: list[_EvemuFrame] = []
    btn_touch: int | None = None
    y: int | None = None
    for line in evemu_data.splitlines():
      if not line.startswith("E: "):
        continue
      _, ts_str, etype_str, code_str, val_str = line.split()
      etype = int(etype_str, 16)
      code = int(code_str, 16)
      val = int(val_str)
      match (etype, code):
        case (EvemuEvent.EV_KEY, EvemuEvent.BTN_TOUCH):
          btn_touch = val
        case (EvemuEvent.EV_ABS, EvemuEvent.ABS_MT_POSITION_Y):
          y = val
        case (EvemuEvent.EV_SYN, EvemuEvent.SYN_REPORT):
          frames.append(_EvemuFrame(float(ts_str), btn_touch, y))
          btn_touch = None
          y = None
    return frames

  def _group_swipes(self, frames: list[_EvemuFrame]) -> list[list[_EvemuFrame]]:
    """Groups touch frames into individual swipes (touch-down through lift)."""
    swipes: list[list[_EvemuFrame]] = []
    current: list[_EvemuFrame] = []
    for frame in frames:
      if frame.btn_touch is None:
        continue
      current.append(frame)
      if frame.btn_touch == 0:
        swipes.append(current)
        current = []
    return swipes

  def test_generate_commands_fling_two_passes(self) -> None:
    seq = ScrollSequence(input_rate=60, scroll_count=1, fling=True)
    frames = self._parse_evemu_frames(
      seq.generate_commands(DisplayResolution(1000, 1000))
    )
    swipes = self._group_swipes(frames)
    # 2 settled down + 2 settled up + 4 fling down + 4 fling up = 12 swipes.
    self.assertEqual(len(swipes), 12)

    settled_down = swipes[0]
    self.assertEqual(settled_down[0].y, 800)
    self.assertEqual(settled_down[-1].y, 200)
    # Settled pass has 0.15s * 60Hz = 9 settle frames at end_y before lift.
    settled_down_ys = [f.y for f in settled_down if f.btn_touch == 1]
    self.assertGreaterEqual(settled_down_ys.count(200), 9)

    fling_down = swipes[4]
    self.assertEqual(fling_down[0].y, 660)
    self.assertEqual(fling_down[-1].y, 340)
    # Fling pass has 0 settle frames before lift: no finger-down frame at end_y.
    fling_down_ys = [f.y for f in fling_down if f.btn_touch == 1]
    self.assertNotIn(340, fling_down_ys)

  def test_generate_commands_fling_curve_shape(self) -> None:
    seq = ScrollSequence(input_rate=240, scroll_count=1, fling=True)
    frames = self._parse_evemu_frames(
      seq.generate_commands(DisplayResolution(1000, 2000))
    )
    swipes = self._group_swipes(frames)
    # First fling-down swipe (index 4: after 2 settled down + 2 settled up).
    fling_swipe = swipes[4]
    ys = [f.y for f in fling_swipe if f.y is not None]
    # Swiping down moves touch position from y_bottom (1320) to y_top (680).
    self.assertEqual(ys[0], 1320)
    self.assertEqual(ys[-1], 680)
    for prev, curr in itertools.pairwise(ys):
      self.assertGreaterEqual(prev, curr)

    # Accelerating ease-in: second half covers more distance than first half,
    # and the final steps before lift are steeper than the initial steps.
    mid = len(ys) // 2
    first_half_delta = ys[0] - ys[mid]
    second_half_delta = ys[mid] - ys[-1]
    self.assertGreater(second_half_delta, first_half_delta)
    start_step = ys[0] - ys[10]
    end_step = ys[-11] - ys[-1]
    self.assertGreater(end_step, start_step)

  def test_generate_commands_trailing_syn_report_with_fling(self) -> None:
    seq = ScrollSequence(input_rate=240, scroll_count=5, fling=True)
    frames = self._parse_evemu_frames(
      seq.generate_commands(DisplayResolution(1000, 2000))
    )
    last_frame = frames[-1]
    self.assertIsNone(last_frame.btn_touch)
    self.assertIsNone(last_frame.y)
    self.assertAlmostEqual(
      last_frame.timestamp, seq.sequence_duration().total_seconds()
    )
    self.assertAlmostEqual(last_frame.timestamp, 83.0)

  def test_generate_commands_no_trailing_syn_report_without_fling(
    self,
  ) -> None:
    seq = ScrollSequence(input_rate=240, scroll_count=5, fling=False)
    frames = self._parse_evemu_frames(
      seq.generate_commands(DisplayResolution(1000, 2000))
    )
    last_frame = frames[-1]
    self.assertEqual(last_frame.btn_touch, 0)
    self.assertLess(
      last_frame.timestamp, seq.sequence_duration().total_seconds()
    )


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
