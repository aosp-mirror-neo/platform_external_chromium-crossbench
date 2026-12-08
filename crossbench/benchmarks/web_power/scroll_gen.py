# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import datetime as dt
import enum
import math
from typing import TYPE_CHECKING, ClassVar, Final

if TYPE_CHECKING:
  from crossbench.plt.display_info import DisplayResolution

__all__ = ["GeneratorConfig", "ScrollSequence"]


class Easing(enum.StrEnum):
  LINEAR_POWER_SINE_IN = "linear_power_sine_in"
  SINE_IN_OUT = "sine_in_out"

  def apply(self, progress: float) -> float:
    match self:
      case Easing.LINEAR_POWER_SINE_IN:
        # Linear-blended power sine ease-in: 20% linear floor + 80% power-sine
        # ramp peaking at finger lift.
        base = 1.0 - math.cos(0.5 * math.pi * progress)
        return 0.20 * progress + 0.80 * (base**2.5)
      case Easing.SINE_IN_OUT:
        # Sine ease-in-out: starts slow, peaks in middle, ends slow.
        return (1.0 - math.cos(math.pi * progress)) / 2.0


@dataclasses.dataclass(frozen=True)
class GeneratorConfig:
  """Configuration for a single physical touch scroll pass.

  A pass performs `scroll_count` iterations of scrolling down then up.
  Each iteration consists of `swipes_per_direction` swipes down, followed
  by the inverse swipes back up.
  """

  input_rate: int
  scroll_count: int
  swipes_per_direction: int = 5
  swipe_duration: dt.timedelta = dt.timedelta(milliseconds=750)
  settle_duration: dt.timedelta = dt.timedelta(milliseconds=150)
  lift_duration: dt.timedelta = dt.timedelta(milliseconds=100)
  swipe_span: float = 0.6
  easing: Easing = Easing.SINE_IN_OUT

  def __post_init__(self) -> None:
    assert self.input_rate > 0
    assert self.scroll_count > 0
    assert self.swipes_per_direction > 0
    assert 0.0 < self.swipe_span < 1.0

  def y_bounds(self, height: int) -> tuple[int, int]:
    margin = (1.0 - self.swipe_span) / 2.0
    return round(margin * height), round((1.0 - margin) * height)

  @classmethod
  def fling(cls, input_rate: int, scroll_count: int) -> GeneratorConfig:
    """Returns the config for a combined (drag + fling) scroll pass.

    Calibrated against Chrome on Android field data (~80% combined vs. ~20%
    drag-only scrolls; within combined scrolls: ~40/60 drag/fling active time
    split and ~1.7 screen-heights/s mean peak fling velocity):
    - swipes_per_direction=4: 12.6s combined (8 * 1.575s) vs. 3.0s drag-only
      active scroll (4 * 0.75s) per scroll for the ~80/20 split.
    - swipe_duration=625ms, swipe_span=0.32: tuned with LINEAR_POWER_SINE_IN
      for the ~40% drag portion and ~1.7 H/s mean peak lift velocity.
    - settle_duration=0ms: lift at peak velocity to trigger inertial coasting.
    - lift_duration=950ms: ~60% fling portion with headroom for the fling to
      decelerate before the next swipe.
    """
    return cls(
      input_rate=input_rate,
      scroll_count=scroll_count,
      swipes_per_direction=4,
      swipe_duration=dt.timedelta(milliseconds=625),
      settle_duration=dt.timedelta(milliseconds=0),
      lift_duration=dt.timedelta(milliseconds=950),
      swipe_span=0.32,
      easing=Easing.LINEAR_POWER_SINE_IN,
    )

  @property
  def single_cycle(self) -> dt.timedelta:
    return self.swipe_duration + self.settle_duration + self.lift_duration

  @property
  def single_sequence(self) -> dt.timedelta:
    return 2 * self.swipes_per_direction * self.single_cycle

  def sequence_duration(self) -> dt.timedelta:
    return self.scroll_count * self.single_sequence


class EvemuEvent:
  """Helper to construct and emit EVEMU synthetic touch events."""

  PRESSURE: ClassVar[int] = 50
  TOUCH_MAJOR: ClassVar[int] = 30

  EV_SYN: ClassVar[int] = 0x0000
  EV_KEY: ClassVar[int] = 0x0001
  EV_ABS: ClassVar[int] = 0x0003

  SYN_REPORT: ClassVar[int] = 0x0000
  BTN_TOUCH: ClassVar[int] = 0x014A

  ABS_MT_SLOT: ClassVar[int] = 0x002F
  ABS_MT_TOUCH_MAJOR: ClassVar[int] = 0x0030
  ABS_MT_POSITION_X: ClassVar[int] = 0x0035
  ABS_MT_POSITION_Y: ClassVar[int] = 0x0036
  ABS_MT_TRACKING_ID: ClassVar[int] = 0x0039
  ABS_MT_PRESSURE: ClassVar[int] = 0x003A

  def __init__(self, timestamp: float) -> None:
    self.time: Final[float] = timestamp
    self.events: Final[list[tuple[int, int, int]]] = []

  def _add(self, etype: int, code: int, value: int) -> None:
    self.events.append((etype, code, value))

  def set_btn_touch(self, value: int) -> None:
    self._add(self.EV_KEY, self.BTN_TOUCH, value)

  def set_tracking_id(self, value: int) -> None:
    self._add(self.EV_ABS, self.ABS_MT_TRACKING_ID, value)

  def set_x(self, value: int) -> None:
    self._add(self.EV_ABS, self.ABS_MT_POSITION_X, value)

  def set_y(self, value: int) -> None:
    self._add(self.EV_ABS, self.ABS_MT_POSITION_Y, value)

  def set_pressure(self, value: int) -> None:
    self._add(self.EV_ABS, self.ABS_MT_PRESSURE, value)

  def set_touch_major(self, value: int) -> None:
    self._add(self.EV_ABS, self.ABS_MT_TOUCH_MAJOR, value)

  def emit(self, out: list[str]) -> None:
    for etype, code, value in self.events:
      out.append(f"E: {self.time:.6f} {etype:04x} {code:04x} {value:04d}")
    out.append(
      f"E: {self.time:.6f} {self.EV_SYN:04x} {self.SYN_REPORT:04x} 0000"
    )


def emit_header(max_x: int, max_y: int, out: list[str]) -> None:
  header = f"""# EVEMU 1.2
N: synaptics_tcm_touch
I: 0000 0000 0001 0001
P: 02 00 00 00 00 00 00 00
B: 00 0b 00 00 00 00 00 00 00
B: 01 00 00 00 00 00 00 00 00
B: 01 00 00 00 00 00 00 00 00
B: 01 00 80 00 00 00 00 00 00
B: 01 00 00 00 00 00 00 00 00
B: 01 00 00 00 00 00 00 00 00
B: 01 20 04 00 00 00 00 00 00
B: 01 00 00 00 00 00 00 00 00
B: 01 00 00 00 00 00 00 00 00
B: 01 00 00 00 00 00 00 00 00
B: 01 00 00 00 00 00 00 00 00
B: 01 00 00 00 00 00 00 00 00
B: 01 00 00 00 00 00 00 00 00
B: 02 00 00 00 00 00 00 00 00
B: 03 03 00 00 01 00 80 f3 06
B: 04 00 00 00 00 00 00 00 00
B: 05 00 00 00 00 00 00 00 00
B: 11 00 00 00 00 00 00 00 00
B: 12 00 00 00 00 00 00 00 00
A: 00 0 {max_x} 0 0 0
A: 01 0 {max_y} 0 0 0
A: 18 0 255 0 0 0
A: 2f 0 9 0 0 0
A: 30 0 {max_y} 0 0 0
A: 31 0 {max_x} 0 0 0
A: 34 -4096 4096 0 0 0
A: 35 0 {max_x} 0 0 0
A: 36 0 {max_y} 0 0 0
A: 37 0 2 0 0 0
A: 39 0 65535 0 0 0
A: 3a 0 255 0 0 0"""
  out.append(header)


def generate_event(
  time: float, x: int, y: int, finger_down: bool, out: list[str]
) -> None:
  event = EvemuEvent(time)
  event.set_btn_touch(1 if finger_down else 0)
  event.set_tracking_id(0 if finger_down else -1)
  event.set_x(x)
  event.set_y(y)
  if finger_down:
    event.set_pressure(EvemuEvent.PRESSURE)
    event.set_touch_major(EvemuEvent.TOUCH_MAJOR)
  event.emit(out)


def generate_swipes(
  time: float,
  start_y: int,
  end_y: int,
  fixed_x: int,
  config: GeneratorConfig,
  out: list[str],
) -> float:
  period = 1.0 / config.input_rate
  input_frames = int(config.swipe_duration.total_seconds() * config.input_rate)
  settle_frames = int(
    config.settle_duration.total_seconds() * config.input_rate
  )

  for _ in range(config.swipes_per_direction):
    cycle_start_time = time

    # 1. Touch down (1 frame)
    generate_event(time, fixed_x, start_y, finger_down=True, out=out)
    time += period

    # 2. Move along y-axis according to config.easing (input_frames - 1)
    for i in range(1, input_frames):
      progress = i / input_frames
      multiplier = config.easing.apply(progress)
      current_y_pos = start_y + (end_y - start_y) * multiplier
      generate_event(
        time, fixed_x, round(current_y_pos), finger_down=True, out=out
      )
      time += period

    # Frames generated: 1 Touch Down Frame + (input_frames - 1) = input_frames
    # 3. Settle Time (Idle with finger on screen when settle_frames > 0)
    for _ in range(settle_frames):
      generate_event(time, fixed_x, end_y, finger_down=True, out=out)
      time += period

    # 4. Lift finger (Idle with finger off screen; coasts when settle == 0)
    generate_event(time, fixed_x, end_y, finger_down=False, out=out)

    # 5. User's finger moves while NOT touching the screen,
    # reaching its new location, from which it will swipe again.
    time = cycle_start_time + config.single_cycle.total_seconds()

  return time


@dataclasses.dataclass(frozen=True)
class ScrollSequence:
  """Container resolving gesture configs for a full scroll session."""

  # Chromium's VelocityTracker resets when dt >= 40ms (<= 25Hz); 30Hz adds
  # headroom for timing jitter.
  MIN_FLING_INPUT_RATE: ClassVar[int] = 30
  # Shortened settled pass (vs. default 5) for an ~80/20 combined/drag-only
  # scroll time ratio.
  FLING_SETTLED_SWIPES_PER_DIRECTION: ClassVar[int] = 2

  input_rate: int
  scroll_count: int
  fling: bool

  def __post_init__(self) -> None:
    assert self.input_rate > 0
    assert self.scroll_count > 0
    if self.fling and self.input_rate < self.MIN_FLING_INPUT_RATE:
      raise ValueError(
        f"--fling requires --input-rate >= {self.MIN_FLING_INPUT_RATE}Hz "
        f"(got {self.input_rate}Hz); lower rates fail to trigger flings in "
        "Chromium's VelocityTracker."
      )

  @property
  def configs(self) -> tuple[GeneratorConfig, ...]:
    scroll_cfg = GeneratorConfig(self.input_rate, self.scroll_count)
    if not self.fling:
      return (scroll_cfg,)
    return (
      dataclasses.replace(
        scroll_cfg,
        swipes_per_direction=self.FLING_SETTLED_SWIPES_PER_DIRECTION,
      ),
      GeneratorConfig.fling(self.input_rate, self.scroll_count),
    )

  def sequence_duration(self) -> dt.timedelta:
    return sum(
      (cfg.sequence_duration() for cfg in self.configs),
      start=dt.timedelta(),
    )

  def generate_commands(self, display_resolution: DisplayResolution) -> str:
    max_x = display_resolution.width
    max_y = display_resolution.height
    assert max_x > 0
    assert max_y > 0

    fixed_x = round(0.5 * max_x)

    out: list[str] = []
    emit_header(max_x, max_y, out)
    time = 0.0
    for config in self.configs:
      y_top, y_bottom = config.y_bounds(max_y)
      for _ in range(config.scroll_count):
        # Scroll Down (swipe starts at y_bottom and moves to y_top)
        time = generate_swipes(time, y_bottom, y_top, fixed_x, config, out)
        # Scroll Up (swipe starts at y_top and moves to y_bottom)
        time = generate_swipes(time, y_top, y_bottom, fixed_x, config, out)

    if self.fling:
      # Keep virtual uinput device open until the final fling settles.
      EvemuEvent(time).emit(out)

    return "\n".join(out) + "\n"
