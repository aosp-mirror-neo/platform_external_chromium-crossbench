# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import contextlib
import datetime as dt
import unittest
from unittest import mock

from crossbench import path as pth
from crossbench.browsers.settings import Settings
from crossbench.plt.base import CpuTicks
from crossbench.plt.thermal import ThermalStatus
from crossbench.runner.cooldown import (
  CooldownConfig,
  CooldownGate,
  CooldownRunner,
  CooldownTiming,
  CpuIdleCheck,
  CpuIdleGate,
  HalTemperatureGate,
  IoIdleCheck,
  IoIdleGate,
  OsThrottledGate,
  ThermalStatusGate,
  ThermalSteadyGate,
)
from crossbench.runner.run import Run
from crossbench.runner.runner import Runner
from tests import test_helper
from tests.crossbench.mock_browser import (
  MockChromeAndroidStable,
  MockChromeDev,
)
from tests.crossbench.mock_helper import (
  AndroidAdbMockPlatform,
  ChromeOsSshMockPlatform,
  LinuxMockPlatform,
  MacOsMockPlatform,
  MockAdb,
  MockBenchmark,
)
from tests.crossbench.runner.helper import BaseRunnerTestCase


class CooldownConfigTestCase(unittest.TestCase):
  def test_default(self) -> None:
    config = CooldownConfig.default()
    self.assertIs(config.when, CooldownTiming.BEFORE_BROWSER)
    self.assertEqual(config.min_delay, dt.timedelta())
    self.assertEqual(config.timeout, dt.timedelta(minutes=5))
    self.assertEqual(config.poll_interval, dt.timedelta(seconds=1))
    self.assertFalse(config.fan_boost)
    self.assertEqual(config.gates, (OsThrottledGate(),))

  def test_parse_timing(self) -> None:
    config = CooldownConfig.parse({"when": "after_browser"})
    self.assertIs(config.when, CooldownTiming.AFTER_BROWSER)
    with self.assertRaises(argparse.ArgumentTypeError):
      CooldownConfig.parse({"when": "invalid_phase"})

  def test_parse_str_duration_and_input(self) -> None:
    config = CooldownConfig.parse("5s")
    self.assertEqual(config.min_delay, dt.timedelta(seconds=5))
    self.assertEqual(config.gates, (OsThrottledGate(),))

    numeric_config = CooldownConfig.parse("3")
    self.assertEqual(numeric_config.min_delay, dt.timedelta(seconds=3))
    self.assertEqual(numeric_config.gates, (OsThrottledGate(),))

    input_config = CooldownConfig.parse("input")
    self.assertEqual(input_config.min_delay, dt.timedelta.max)

  def test_parse_str_thermal_status(self) -> None:
    config = CooldownConfig.parse("moderate")
    self.assertEqual(config.min_delay, dt.timedelta())
    self.assertEqual(
      config.gates, (ThermalStatusGate(threshold=ThermalStatus.MODERATE),)
    )

    long_config = CooldownConfig.parse("THERMAL_STATUS_LIGHT")
    self.assertEqual(
      long_config.gates, (ThermalStatusGate(threshold=ThermalStatus.LIGHT),)
    )

  def test_parse_gates_polymorphic(self) -> None:
    self.assertEqual(CooldownGate.parse("os_throttled"), OsThrottledGate())
    self.assertEqual(CooldownGate.parse("cpu_idle"), CpuIdleGate())
    self.assertEqual(CooldownGate.parse("io_idle"), IoIdleGate())
    self.assertEqual(CooldownGate.parse("thermal_steady"), ThermalSteadyGate())
    self.assertEqual(
      CooldownGate.parse({"type": "os_throttled"}), OsThrottledGate()
    )
    self.assertEqual(
      CooldownGate.parse({"gate": "thermal_status", "threshold": "light"}),
      ThermalStatusGate(threshold=ThermalStatus.LIGHT),
    )
    self.assertEqual(
      ThermalStatusGate.parse("moderate"),
      ThermalStatusGate(threshold=ThermalStatus.MODERATE),
    )
    self.assertEqual(
      ThermalStatusGate.parse({"threshold": "severe"}),
      ThermalStatusGate(threshold=ThermalStatus.SEVERE),
    )
    self.assertEqual(
      ThermalSteadyGate.parse("2.5"),
      ThermalSteadyGate(max_stddev_c=2.5),
    )
    self.assertEqual(
      IoIdleGate.parse("20"),
      IoIdleGate(window_size=20),
    )

  def test_parse_dict_and_wrapper(self) -> None:
    config = CooldownConfig.parse(
      {
        "cooldown": {
          "when": "after_browser",
          "min_delay": "2s",
          "timeout": "8m",
          "poll_interval": "1s",
          "fan_boost": True,
          "gates": [
            {"type": "thermal_status", "threshold": "severe"},
            {
              "type": "thermal_steady",
              "max_stddev_c": 3.0,
              "max_timeout_temp_c": 40.0,
              "window_size": 30,
            },
            "cpu_idle",
            {"gate": "io_idle", "window_size": 45},
          ],
        }
      }
    )
    self.assertIs(config.when, CooldownTiming.AFTER_BROWSER)
    self.assertEqual(config.min_delay, dt.timedelta(seconds=2))
    self.assertEqual(config.timeout, dt.timedelta(minutes=8))
    self.assertEqual(config.poll_interval, dt.timedelta(seconds=1))
    self.assertTrue(config.fan_boost)
    self.assertEqual(
      config.gates,
      (
        ThermalStatusGate(threshold=ThermalStatus.SEVERE),
        ThermalSteadyGate(
          max_stddev_c=3.0, max_timeout_temp_c=40.0, window_size=30
        ),
        CpuIdleGate(),
        IoIdleGate(window_size=45),
      ),
    )

  def test_parse_inline_hjson(self) -> None:
    empty_config = CooldownConfig.parse('{min_delay: "4s", gates: []}')
    self.assertEqual(empty_config.min_delay, dt.timedelta(seconds=4))
    self.assertEqual(empty_config.gates, ())

    config = CooldownConfig.parse(
      '{min_delay: "4s", '
      'gates: ["cpu_idle", {type: "io_idle", window_size: 5}]}'
    )
    self.assertEqual(config.min_delay, dt.timedelta(seconds=4))
    self.assertEqual(config.gates, (CpuIdleGate(), IoIdleGate(window_size=5)))

  def test_parse_doc_config(self) -> None:
    doc_path = pth.ROOT_DIR / "config/doc/cooldown.config.hjson"
    config = CooldownConfig.parse(doc_path)
    self.assertEqual(config, CooldownConfig.default())

  def test_parse_steady_state_doc_config(self) -> None:
    doc_path = pth.ROOT_DIR / "config/doc/cooldown_steady_state.config.hjson"
    config = CooldownConfig.parse(doc_path)
    self.assertEqual(
      config,
      CooldownConfig(
        fan_boost=True,
        gates=(
          ThermalSteadyGate(
            max_stddev_c=3.0,
            max_timeout_temp_c=37.5,
            window_size=60,
          ),
          CpuIdleGate(),
          IoIdleGate(window_size=60),
        ),
      ),
    )

  def test_parse_io_idle_gate(self) -> None:
    self.assertEqual(IoIdleGate.parse("20"), IoIdleGate(window_size=20))
    self.assertEqual(
      IoIdleGate.parse({"window_size": 30}),
      IoIdleGate(window_size=30),
    )
    self.assertEqual(
      CooldownGate.parse({"gate": "io_idle", "window_size": 45}),
      IoIdleGate(window_size=45),
    )
    self.assertEqual(
      IoIdleGate.parse("{window_size: 15}"),
      IoIdleGate(window_size=15),
    )
    for invalid in (
      {"window_size": 0},
      {"window_size": -5},
      {"type": "os_throttled"},
    ):
      with self.subTest(invalid=invalid):
        with self.assertRaises(argparse.ArgumentTypeError):
          IoIdleGate.parse(invalid)

  def test_parse_thermal_steady_gate(self) -> None:
    self.assertEqual(
      ThermalSteadyGate.parse("2.5"),
      ThermalSteadyGate(max_stddev_c=2.5),
    )
    self.assertEqual(
      ThermalSteadyGate.parse(
        {
          "max_stddev_c": 1.5,
          "max_timeout_temp_c": 40.0,
          "window_size": 30,
        }
      ),
      ThermalSteadyGate(
        max_stddev_c=1.5,
        max_timeout_temp_c=40.0,
        window_size=30,
      ),
    )
    self.assertEqual(
      CooldownGate.parse(
        {
          "type": "thermal_steady",
          "max_stddev_c": 2.0,
          "max_timeout_temp_c": 38.0,
          "window_size": 45,
        }
      ),
      ThermalSteadyGate(
        max_stddev_c=2.0,
        max_timeout_temp_c=38.0,
        window_size=45,
      ),
    )
    self.assertEqual(
      ThermalSteadyGate.parse(
        "{max_stddev_c: 1.5, max_timeout_temp_c: 40.0, window_size: 30}"
      ),
      ThermalSteadyGate(
        max_stddev_c=1.5,
        max_timeout_temp_c=40.0,
        window_size=30,
      ),
    )
    for invalid in (
      {"max_stddev_c": 0},
      {"max_timeout_temp_c": -1.0},
      {"window_size": 0},
      {"type": "os_throttled"},
    ):
      with self.subTest(invalid=invalid):
        with self.assertRaises(argparse.ArgumentTypeError):
          ThermalSteadyGate.parse(invalid)

  def test_parse_hal_temperature_gate(self) -> None:
    self.assertEqual(
      HalTemperatureGate.parse("33.0"), HalTemperatureGate(max_temp_c=33.0)
    )
    self.assertEqual(
      HalTemperatureGate.parse({"max_temp_c": 34.5}),
      HalTemperatureGate(max_temp_c=34.5),
    )
    self.assertEqual(
      CooldownGate.parse({"type": "hal_temperature", "max_temp_c": 34.5}),
      HalTemperatureGate(max_temp_c=34.5),
    )
    self.assertEqual(
      HalTemperatureGate.parse("{max_temp_c: 34.5}"),
      HalTemperatureGate(max_temp_c=34.5),
    )
    for invalid in (True, 0, -5, "invalid"):
      with self.subTest(invalid=invalid):
        with self.assertRaises(argparse.ArgumentTypeError):
          HalTemperatureGate.parse({"max_temp_c": invalid})

  def test_invalid_configs(self) -> None:
    with self.assertRaises(argparse.ArgumentTypeError):
      CooldownConfig.parse("")
    with self.assertRaises(argparse.ArgumentTypeError):
      CooldownConfig.parse("none")
    with self.assertRaises(argparse.ArgumentTypeError):
      CooldownConfig.parse({"poll_interval": "10s", "timeout": "5s"})
    with self.assertRaises(argparse.ArgumentTypeError):
      CooldownGate.parse("")
    with self.assertRaises(argparse.ArgumentTypeError):
      CooldownGate.parse("unknown_gate")
    with self.assertRaises(argparse.ArgumentTypeError):
      CooldownGate.parse("thermal_status")
    with self.assertRaises(argparse.ArgumentTypeError):
      CooldownGate.parse({"type": "thermal_status"})
    with self.assertRaises(argparse.ArgumentTypeError):
      ThermalStatusGate.parse({"type": "os_throttled", "threshold": "light"})
    with self.assertRaises(argparse.ArgumentTypeError):
      OsThrottledGate.parse("os_throttled")
    with self.assertRaisesRegex(argparse.ArgumentTypeError, "window duration"):
      CooldownConfig.parse(
        {
          "timeout": "30s",
          "poll_interval": "1s",
          "gates": [{"type": "io_idle", "window_size": 60}],
        }
      )
    with self.assertRaisesRegex(argparse.ArgumentTypeError, "window duration"):
      CooldownConfig.parse(
        {
          "timeout": "30s",
          "poll_interval": "1s",
          "gates": [{"type": "thermal_steady", "window_size": 60}],
        }
      )


class CooldownChecksTestCase(unittest.TestCase):
  def test_platform_validation_rejects_non_linux_android(self) -> None:
    macos = MacOsMockPlatform()
    for config in (
      CooldownConfig(gates=(ThermalSteadyGate(max_stddev_c=3.0),)),
      CooldownConfig(gates=(CpuIdleGate(),)),
      CooldownConfig(gates=(IoIdleGate(),)),
      CooldownConfig(fan_boost=True),
    ):
      with self.assertRaises(ValueError):
        CooldownRunner(config).validate_platform(macos)
    linux = LinuxMockPlatform()
    with self.assertRaises(ValueError):
      CooldownRunner(CooldownConfig(fan_boost=True)).validate_platform(linux)

  def test_thermal_steady_check_window_and_timeout_fallback(self) -> None:
    platform = LinuxMockPlatform()
    gate = ThermalSteadyGate(
      max_stddev_c=1.0,
      max_timeout_temp_c=37.5,
      window_size=3,
    )
    check = gate.create_check()
    with mock.patch.object(
      platform,
      "cpu_temperature",
      side_effect=[50.0, 42.0, 35.0, 35.4, 35.2],
    ):
      for step in range(4):
        check.evaluate(dt.timedelta(seconds=step), platform)
        self.assertFalse(check.is_done)
      # Window is now [42.0, 35.0, 35.4] -> mean ~ 37.47 <= 37.5, so timeout
      # fallback would accept even before stdev settles:
      self.assertTrue(check.on_timeout())
      # Next sample shifts window to [35.0, 35.4, 35.2] -> stdev = 0.2 <= 1.0:
      check.evaluate(dt.timedelta(seconds=4), platform)
      self.assertTrue(check.is_done)

  def test_thermal_steady_check_hot_timeout_fails(self) -> None:
    platform = LinuxMockPlatform()
    gate = ThermalSteadyGate(
      max_stddev_c=0.5,
      max_timeout_temp_c=37.5,
      window_size=2,
    )
    check = gate.create_check()
    with mock.patch.object(
      platform, "cpu_temperature", side_effect=[60.0, 55.0]
    ):
      check.evaluate(dt.timedelta(seconds=0), platform)
      check.evaluate(dt.timedelta(seconds=1), platform)
    self.assertFalse(check.is_done)
    self.assertFalse(check.on_timeout())

  def test_thermal_steady_skips_when_zone_missing(self) -> None:
    platform = LinuxMockPlatform()
    gate = ThermalSteadyGate(max_stddev_c=1.0, window_size=3)
    check = gate.create_check()
    with (
      mock.patch.object(platform, "cpu_temperature", return_value=None),
      self.assertLogs(level="WARNING") as logs,
    ):
      check.evaluate(dt.timedelta(seconds=0), platform)
    self.assertTrue(check.is_done)
    self.assertTrue(any("no CPU thermal zone" in msg for msg in logs.output))

  def test_cpu_idle_relaxing_schedule(self) -> None:
    platform = LinuxMockPlatform()
    check = CpuIdleCheck()
    # 7% busy: above 5% threshold at t=10s, below 8.75% threshold at t=30s.
    samples = [
      CpuTicks(busy=100, total=1000),
      CpuTicks(busy=107, total=1100),
      CpuTicks(busy=114, total=1200),
    ]
    with mock.patch.object(platform, "cpu_ticks", side_effect=samples):
      check.evaluate(dt.timedelta(seconds=0), platform)
      self.assertFalse(check.is_done)
      check.evaluate(dt.timedelta(seconds=10), platform)
      self.assertFalse(check.is_done)
      check.evaluate(dt.timedelta(seconds=30), platform)
      self.assertTrue(check.is_done)
    self.assertAlmostEqual(
      CpuIdleCheck.threshold_for_elapsed(dt.timedelta(seconds=120)), 0.20
    )

  def test_cpu_idle_skips_when_proc_stat_unreadable(self) -> None:
    platform = LinuxMockPlatform()
    check = CpuIdleCheck()
    with (
      mock.patch.object(platform, "cpu_ticks", return_value=None),
      self.assertLogs(level="WARNING") as logs,
    ):
      check.evaluate(dt.timedelta(seconds=0), platform)
    self.assertTrue(check.is_done)
    self.assertTrue(any("/proc/stat" in msg for msg in logs.output))

  def test_io_idle_sliding_window(self) -> None:
    platform = LinuxMockPlatform()
    check = IoIdleCheck(window_size=4)
    # Deltas: +5, 0, +2, 0 (2/4 zeros -> not > 2), then 0 (window [0, +2, 0, 0]
    # -> 3/4 zeros > 2 -> done).
    ops = [100, 105, 105, 107, 107, 107]
    with mock.patch.object(platform, "disk_io_operations", side_effect=ops):
      for step in range(5):
        check.evaluate(dt.timedelta(seconds=step), platform)
        self.assertFalse(check.is_done)
      check.evaluate(dt.timedelta(seconds=5), platform)
      self.assertTrue(check.is_done)

  def test_io_idle_skips_when_proc_diskstats_unreadable(self) -> None:
    platform = LinuxMockPlatform()
    check = IoIdleCheck(window_size=4)
    with (
      mock.patch.object(platform, "disk_io_operations", return_value=None),
      self.assertLogs(level="WARNING") as logs,
    ):
      check.evaluate(dt.timedelta(seconds=0), platform)
    self.assertTrue(check.is_done)
    self.assertTrue(any("/proc/diskstats" in msg for msg in logs.output))


class CooldownRunnerTestCase(BaseRunnerTestCase):
  def _make_adb_platform(self) -> AndroidAdbMockPlatform:
    if not self.fs.exists("/usr/bin/adb"):
      self.fs.create_file("/usr/bin/adb", contents="adb")
    self.platform.expect_sh(
      "/usr/bin/adb",
      "devices",
      "-l",
      result="List of devices attached\n123 device usb:0 product:a model:b",
    )
    return AndroidAdbMockPlatform(self.platform, adb=MockAdb(self.platform))

  def test_rejects_android_threshold_on_desktop(self) -> None:
    config = CooldownConfig.from_threshold(ThermalStatus.LIGHT)
    with self.assertRaisesRegex(ValueError, "Android"):
      Runner(
        self.out_dir / "invalid",
        browsers=[self.mock_chrome_dev],
        benchmark=self.benchmark,
        platform=self.platform,
        cooldown_config=config,
        in_memory_result_db=True,
      )

  def test_fan_boost_platform_validation_chromeos_and_android_desktop(
    self,
  ) -> None:
    runner = CooldownRunner(CooldownConfig(fan_boost=True))

    desktop_adb = self._make_adb_platform()
    self.platform.expect_sh(
      "/usr/bin/adb",
      "-s",
      "123",
      "shell",
      "getprop ro.build.characteristics",
      result="desktop\n",
    )
    self.assertTrue(desktop_adb.supports_fan_control)
    runner.validate_platform(desktop_adb)

    phone_adb = self._make_adb_platform()
    self.platform.expect_sh(
      "/usr/bin/adb",
      "-s",
      "123",
      "shell",
      "getprop ro.build.characteristics",
      result="default\n",
    )
    self.assertFalse(phone_adb.supports_fan_control)
    with self.assertRaises(ValueError):
      runner.validate_platform(phone_adb)

    cros_platform = ChromeOsSshMockPlatform(
      self.platform, host="cros-dut", port=22, ssh_port=22, ssh_user="root"
    )
    self.assertTrue(cros_platform.supports_fan_control)
    runner.validate_platform(cros_platform)

  def test_min_delay_and_os_throttled_recovery(self) -> None:
    runner = self.single_story_runner()
    config = CooldownConfig(
      min_delay=dt.timedelta(seconds=2),
      poll_interval=dt.timedelta(seconds=1),
      timeout=dt.timedelta(seconds=10),
      gates=(OsThrottledGate(),),
    )
    cooldown_runner = CooldownRunner(config)
    with (
      mock.patch.object(
        self.platform,
        "is_thermal_throttled",
        side_effect=[True, True, False],
      ) as throttled_mock,
      mock.patch.object(self.platform, "sleep") as sleep_mock,
    ):
      cooldown_runner.wait(runner, self.platform)
    self.assertEqual(throttled_mock.call_count, 3)
    self.assertEqual(
      [call.args[0] for call in sleep_mock.call_args_list],
      [
        dt.timedelta(seconds=2),
        dt.timedelta(seconds=1),
        dt.timedelta(seconds=1),
      ],
    )

  def test_independent_latching_and_fan_boost_pulsing(self) -> None:
    runner = self.single_story_runner()
    linux_platform = LinuxMockPlatform()
    config = CooldownConfig(
      poll_interval=dt.timedelta(seconds=1),
      timeout=dt.timedelta(seconds=30),
      fan_boost=True,
      gates=(
        ThermalSteadyGate(max_stddev_c=0.5, window_size=6),
        CpuIdleGate(),
      ),
    )
    cooldown_runner = CooldownRunner(config)
    pulse_mock = mock.MagicMock()

    @contextlib.contextmanager
    def fake_max_fan():
      yield pulse_mock

    # CPU idle latches on tick 1 (2% usage < 5%): cpu_ticks should only be
    # queried twice (tick 0 and tick 1), while cpu_temperature runs 6 ticks
    # (ticks 0..5), pulsing fans at tick 0 and tick 5.
    with (
      mock.patch.object(
        linux_platform, "max_fan_speed", side_effect=fake_max_fan
      ),
      mock.patch.object(
        linux_platform,
        "cpu_ticks",
        side_effect=[CpuTicks(0, 100), CpuTicks(2, 200)],
      ) as cpu_ticks_mock,
      mock.patch.object(
        linux_platform,
        "cpu_temperature",
        side_effect=[36.0, 36.1, 36.0, 36.2, 36.1, 36.0],
      ) as temp_mock,
      mock.patch.object(linux_platform, "sleep"),
    ):
      cooldown_runner.wait(runner, linux_platform)
    self.assertEqual(cpu_ticks_mock.call_count, 2)
    self.assertEqual(temp_mock.call_count, 6)
    self.assertEqual(pulse_mock.call_count, 2)

  def test_android_thermal_status_threshold_wait(self) -> None:
    adb_platform = self._make_adb_platform()
    browser = MockChromeAndroidStable(
      "adb:chrome", settings=Settings(platform=adb_platform)
    )
    config = CooldownConfig.from_threshold(ThermalStatus.MODERATE)
    runner = Runner(
      self.out_dir / "android",
      browsers=[browser],
      benchmark=self.benchmark,
      platform=self.platform,
      cooldown_config=config,
      throw=True,
      in_memory_result_db=True,
    )
    for status in (3, 1, 1, 0, 0, 0, 2):
      adb_platform.expect_sh(
        "dumpsys",
        "thermalservice",
        result=f"HAL Ready: true\nThermal Status: {status}",
      )
    with mock.patch.object(adb_platform, "sleep") as sleep_mock:
      runner.run(is_dry_run=False)
    sleep_mock.assert_called_once_with(dt.timedelta(seconds=1))
    self.assertTrue(runner.is_success)

  def test_android_thermal_status_unavailable_skips_with_warning(self) -> None:
    adb_platform = self._make_adb_platform()
    runner = self.single_story_runner()
    config = CooldownConfig.from_threshold(ThermalStatus.MODERATE)
    adb_platform.expect_sh("dumpsys", "thermalservice", result="unavailable")
    with (
      mock.patch.object(adb_platform, "sleep") as sleep_mock,
      self.assertLogs(level="WARNING") as logs,
    ):
      CooldownRunner(config).wait(runner, adb_platform)
    sleep_mock.assert_not_called()
    self.assertTrue(any("unavailable" in msg for msg in logs.output))

  def test_clamps_sleep_to_remaining_time_and_checks_at_deadline(self) -> None:
    runner = self.single_story_runner()
    config = CooldownConfig(
      poll_interval=dt.timedelta(seconds=3),
      timeout=dt.timedelta(seconds=5),
      gates=(OsThrottledGate(),),
    )
    now = 0.0
    sleeps: list[dt.timedelta] = []

    def fake_sleep(delta: dt.timedelta) -> None:
      nonlocal now
      sleeps.append(delta)
      now += delta.total_seconds()

    with (
      mock.patch(
        "crossbench.runner.cooldown.cooldown.time.monotonic",
        side_effect=lambda: now,
      ),
      mock.patch.object(
        self.platform,
        "is_thermal_throttled",
        side_effect=[True, True, False],
      ) as throttled_mock,
      mock.patch.object(self.platform, "sleep", side_effect=fake_sleep),
    ):
      CooldownRunner(config).wait(runner, self.platform)
    self.assertEqual(throttled_mock.call_count, 3)
    self.assertEqual(sleeps, [dt.timedelta(seconds=3), dt.timedelta(seconds=2)])

  def _record_lifecycle_events(self, when: CooldownTiming) -> list[str]:
    events: list[str] = []
    browser = MockChromeDev(
      "chrome-dev", settings=Settings(platform=self.platform)
    )
    story = self.stories[0]
    runner = Runner(
      self.out_dir / f"timing_{when.value}",
      browsers=[browser],
      benchmark=MockBenchmark([story]),
      platform=self.platform,
      cooldown_config=CooldownConfig(when=when),
      throw=True,
      in_memory_result_db=True,
    )
    orig_start = browser.start
    orig_splash = Run._run_splashscreen
    orig_cooldown = runner.cooldown_runner.wait
    orig_story_setup = story.setup

    def tracked_start(*args, **kwargs):
      events.append("browser_start")
      return orig_start(*args, **kwargs)

    def tracked_splash(*args, **kwargs):
      events.append("splashscreen")
      return orig_splash(*args, **kwargs)

    def tracked_cooldown(*args, **kwargs):
      events.append("cooldown")
      return orig_cooldown(*args, **kwargs)

    def tracked_story_setup(*args, **kwargs):
      events.append("story_setup")
      return orig_story_setup(*args, **kwargs)

    with (
      mock.patch.object(browser, "start", side_effect=tracked_start),
      mock.patch.object(Run, "_run_splashscreen", autospec=True) as splash_mock,
      mock.patch.object(
        runner.cooldown_runner, "wait", side_effect=tracked_cooldown
      ),
      mock.patch.object(story, "setup", side_effect=tracked_story_setup),
    ):
      splash_mock.side_effect = tracked_splash
      runner.run(is_dry_run=False)
    return events

  def test_cooldown_timing_before_vs_after_browser(self) -> None:
    self.assertEqual(
      self._record_lifecycle_events(CooldownTiming.BEFORE_BROWSER),
      ["cooldown", "browser_start", "splashscreen", "story_setup"],
    )
    self.assertEqual(
      self._record_lifecycle_events(CooldownTiming.AFTER_BROWSER),
      ["browser_start", "splashscreen", "cooldown", "story_setup"],
    )

  def test_after_browser_resets_run_start_datetime(self) -> None:
    browser = MockChromeDev(
      "chrome-dev", settings=Settings(platform=self.platform)
    )
    story = self.stories[0]
    runner = Runner(
      self.out_dir / "timing_start_reset",
      browsers=[browser],
      benchmark=MockBenchmark([story]),
      platform=self.platform,
      cooldown_config=CooldownConfig(when=CooldownTiming.AFTER_BROWSER),
      throw=True,
      in_memory_result_db=True,
    )
    recorded_during_cooldown: list[dt.datetime] = []

    def fake_cooldown(*args, **kwargs) -> None:
      del args, kwargs
      recorded_during_cooldown.append(runner.runs[0].start_datetime)

    t0 = dt.datetime(2026, 1, 1, 12, 0, 0)
    t1 = dt.datetime(2026, 1, 1, 12, 4, 0)
    with (
      mock.patch.object(
        runner.cooldown_runner, "wait", side_effect=fake_cooldown
      ),
      mock.patch("crossbench.runner.run.dt") as mock_dt,
    ):
      mock_dt.datetime.now.side_effect = [t0, t0, t1, t1]
      mock_dt.datetime.fromtimestamp = dt.datetime.fromtimestamp
      mock_dt.datetime.max = dt.datetime.max
      mock_dt.UTC = dt.UTC
      runner.run(is_dry_run=False)
    self.assertEqual(recorded_during_cooldown, [t0])
    self.assertEqual(runner.runs[0].start_datetime, t1)

  def test_hal_temperature_gate_rejects_desktop(self) -> None:
    with self.assertRaisesRegex(ValueError, "Android"):
      CooldownRunner(
        CooldownConfig(gates=(HalTemperatureGate(max_temp_c=34.0),))
      ).validate_platform(self.platform)

  def test_hal_temperature_gate_waits_until_cool(self) -> None:
    adb_platform = self._make_adb_platform()
    runner = self.single_story_runner()
    config = CooldownConfig(
      min_delay=dt.timedelta(seconds=2),
      poll_interval=dt.timedelta(seconds=1),
      timeout=dt.timedelta(seconds=10),
      gates=(HalTemperatureGate(max_temp_c=34.0),),
    )
    for temp in (37.5, 33.8):
      adb_platform.expect_sh(
        "dumpsys",
        "thermalservice",
        result=(
          "HAL Ready: true\n"
          "Thermal Status: 0\n"
          "Current temperatures from HAL:\n"
          f"  Temperature{{mValue={temp}, mType=0, mName=soc_therm, mStatus=0}}\n"
        ),
      )

    with (
      mock.patch.object(self.platform, "sleep") as host_sleep,
      mock.patch.object(adb_platform, "sleep") as adb_sleep,
    ):
      CooldownRunner(config).wait(runner, adb_platform)

    host_sleep.assert_called_once_with(dt.timedelta(seconds=2))
    adb_sleep.assert_called_once_with(dt.timedelta(seconds=1))

  def test_hal_temperature_gate_unavailable_warns_and_skips(self) -> None:
    adb_platform = self._make_adb_platform()
    runner = self.single_story_runner()
    config = CooldownConfig(gates=(HalTemperatureGate(max_temp_c=34.0),))
    for _ in range(3):
      adb_platform.expect_sh(
        "dumpsys", "thermalservice", result="HAL Ready: false\n"
      )

    with (
      mock.patch.object(adb_platform, "sleep") as sleep_mock,
      self.assertLogs(level="WARNING") as logs,
    ):
      CooldownRunner(config).wait(runner, adb_platform)

    self.assertEqual(sleep_mock.call_count, 2)
    self.assertTrue(any("unavailable" in msg for msg in logs.output))

  def test_hal_temperature_gate_retries_transient_unavailable(self) -> None:
    adb_platform = self._make_adb_platform()
    runner = self.single_story_runner()
    config = CooldownConfig(gates=(HalTemperatureGate(max_temp_c=34.0),))
    for result in (
      "HAL Ready: false\n",
      "HAL Ready: false\n",
      (
        "HAL Ready: true\n"
        "Thermal Status: 0\n"
        "Current temperatures from HAL:\n"
        "  Temperature{mValue=37.5, mType=0, mName=soc_therm, mStatus=0}\n"
      ),
      "HAL Ready: false\n",
      "HAL Ready: false\n",
      (
        "HAL Ready: true\n"
        "Thermal Status: 0\n"
        "Current temperatures from HAL:\n"
        "  Temperature{mValue=33.8, mType=0, mName=soc_therm, mStatus=0}\n"
      ),
    ):
      adb_platform.expect_sh("dumpsys", "thermalservice", result=result)

    with mock.patch.object(adb_platform, "sleep") as sleep_mock:
      CooldownRunner(config).wait(runner, adb_platform)

    self.assertEqual(sleep_mock.call_count, 5)

  def test_hal_temperature_gate_uses_mapped_oem_sensor(self) -> None:
    adb_platform = self._make_adb_platform()
    runner = self.single_story_runner()
    config = CooldownConfig(gates=(HalTemperatureGate(max_temp_c=34.0),))
    adb_platform.expect_sh(
      "dumpsys",
      "thermalservice",
      result=(
        "HAL Ready: true\n"
        "Thermal Status: 0\n"
        "Current temperatures from HAL:\n"
        "  Temperature{mValue=32.5, mType=0, mName=AP, mStatus=0}\n"
      ),
    )

    with (
      mock.patch.object(
        type(adb_platform),
        "model",
        new_callable=mock.PropertyMock,
        return_value="SM-S948B",
      ),
      mock.patch.object(adb_platform, "sleep") as sleep_mock,
    ):
      CooldownRunner(config).wait(runner, adb_platform)

    sleep_mock.assert_not_called()


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
