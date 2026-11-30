# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import datetime as dt

import hjson
from immutabledict import immutabledict

from crossbench import hjson as cb_hjson
from crossbench import path as pth
from crossbench.cli.config.env import ENV_CONFIG_PRESETS, EnvConfig
from crossbench.parse import ObjectParser
from tests import test_helper
from tests.crossbench.cli.config.base import BaseConfigTestCase


class EnvironmentConfigTestCase(BaseConfigTestCase):
  def test_parse_args_empty(self):
    args = self.mock_args(env_config=None)
    config = EnvConfig.parse_args(args)
    self.assertEqual(config, EnvConfig.default())

  def test_parse_args_instance(self):
    custom_config = EnvConfig(cpu_max_usage_percent=42)
    args = self.mock_args(env_config=custom_config)
    config = EnvConfig.parse_args(args)
    self.assertEqual(config, custom_config)

  def test_parse_args_preset(self):
    args = self.mock_args(env_config="default")
    config = EnvConfig.parse_args(args)
    self.assertEqual(config, EnvConfig.default())

  def test_parse_args_dict(self):
    args = self.mock_args(env_config={"cpu_max_usage_percent": 55})
    config = EnvConfig.parse_args(args)
    self.assertEqual(config.cpu_max_usage_percent, 55)

  def test_parse_args_file(self):
    config_file = pth.LocalPath("/env.hjson")
    self.fs.create_file(
      config_file, contents=hjson.dumps({"cpu_max_usage_percent": 88})
    )
    args = self.mock_args(env_config=config_file)
    config = EnvConfig.parse_args(args)
    self.assertEqual(config.cpu_max_usage_percent, 88)

  def test_parse_global_config_dict(self):
    env_config_data = {
      "screen_brightness_percent": 66,
      "cpu_max_usage_percent": 77,
    }
    config_data = {
      "probes": {},
      "env": env_config_data,
      "browsers": {},
      "network": {},
    }
    direct = EnvConfig.parse(env_config_data)
    nested = EnvConfig.parse(config_data)
    self.assertEqual(direct, nested)
    self.assertEqual(direct.disk_min_free_space_gib, EnvConfig.IGNORE)
    self.assertEqual(direct.screen_brightness_percent, 66)
    self.assertEqual(direct.cpu_max_usage_percent, 77)

  def test_parse_empty_dict(self):
    self.assertEqual(EnvConfig.parse({}), ENV_CONFIG_PRESETS["default"])

  def test_parse_dict(self):
    config_data = {"cpu_min_relative_speed": None, "cpu_max_usage_percent": 12}
    config = EnvConfig.parse(config_data)
    self.assertEqual(config, EnvConfig.parse({"env": config_data}))
    self.assertIsNone(config.cpu_min_relative_speed)
    self.assertEqual(config.cpu_max_usage_percent, 12)

  def test_combine_bool_value(self):
    default = EnvConfig()
    self.assertIsNone(default.power_use_battery)

    battery = EnvConfig(power_use_battery=True)
    self.assertTrue(battery.power_use_battery)
    self.assertTrue(battery.merge(battery).power_use_battery)
    self.assertTrue(default.merge(battery).power_use_battery)
    self.assertTrue(battery.merge(default).power_use_battery)

    power = EnvConfig(power_use_battery=False)
    self.assertFalse(power.power_use_battery)
    self.assertFalse(power.merge(power).power_use_battery)
    self.assertFalse(default.merge(power).power_use_battery)
    self.assertFalse(power.merge(default).power_use_battery)

    with self.assertRaises(ValueError):
      power.merge(battery)

  def test_combine_min_float_value(self):
    default = EnvConfig()
    self.assertIsNone(default.cpu_min_relative_speed)

    high = EnvConfig(cpu_min_relative_speed=1)
    self.assertEqual(high.cpu_min_relative_speed, 1)
    self.assertEqual(high.merge(high).cpu_min_relative_speed, 1)
    self.assertEqual(default.merge(high).cpu_min_relative_speed, 1)
    self.assertEqual(high.merge(default).cpu_min_relative_speed, 1)

    low = EnvConfig(cpu_min_relative_speed=0.5)
    self.assertEqual(low.cpu_min_relative_speed, 0.5)
    self.assertEqual(low.merge(low).cpu_min_relative_speed, 0.5)
    self.assertEqual(default.merge(low).cpu_min_relative_speed, 0.5)
    self.assertEqual(low.merge(default).cpu_min_relative_speed, 0.5)

    self.assertEqual(high.merge(low).cpu_min_relative_speed, 1)
    self.assertEqual(low.merge(high).cpu_min_relative_speed, 1)

  def test_combine_max_float_value(self):
    default = EnvConfig()
    self.assertIsNone(default.cpu_max_usage_percent)

    high = EnvConfig(cpu_max_usage_percent=100)
    self.assertEqual(high.cpu_max_usage_percent, 100)
    self.assertEqual(high.merge(high).cpu_max_usage_percent, 100)
    self.assertEqual(default.merge(high).cpu_max_usage_percent, 100)
    self.assertEqual(high.merge(default).cpu_max_usage_percent, 100)

    low = EnvConfig(cpu_max_usage_percent=0)
    self.assertEqual(low.cpu_max_usage_percent, 0)
    self.assertEqual(low.merge(low).cpu_max_usage_percent, 0)
    self.assertEqual(default.merge(low).cpu_max_usage_percent, 0)
    self.assertEqual(low.merge(default).cpu_max_usage_percent, 0)

    self.assertEqual(high.merge(low).cpu_max_usage_percent, 0)
    self.assertEqual(low.merge(high).cpu_max_usage_percent, 0)

  def test_combine_max_duration(self):
    default = EnvConfig()
    self.assertIsNone(default.system_min_uptime)

    high = EnvConfig(system_min_uptime=dt.timedelta(minutes=10))
    self.assertEqual(high.system_min_uptime, dt.timedelta(minutes=10))
    self.assertEqual(
      high.merge(high).system_min_uptime, dt.timedelta(minutes=10)
    )
    self.assertEqual(
      default.merge(high).system_min_uptime, dt.timedelta(minutes=10)
    )
    self.assertEqual(
      high.merge(default).system_min_uptime, dt.timedelta(minutes=10)
    )

    low = EnvConfig(system_min_uptime=dt.timedelta(minutes=1))
    self.assertEqual(low.system_min_uptime, dt.timedelta(minutes=1))
    self.assertEqual(low.merge(low).system_min_uptime, dt.timedelta(minutes=1))
    self.assertEqual(
      default.merge(low).system_min_uptime, dt.timedelta(minutes=1)
    )
    self.assertEqual(
      low.merge(default).system_min_uptime, dt.timedelta(minutes=1)
    )

    self.assertEqual(
      low.merge(high).system_min_uptime, dt.timedelta(minutes=10)
    )
    self.assertEqual(
      high.merge(low).system_min_uptime, dt.timedelta(minutes=10)
    )

  def test_parse_env_vars(self):
    config = EnvConfig.parse({"env_vars": {"JSC_useBaselineJIT": "false"}})
    self.assertEqual(
      config.env_vars, immutabledict({"JSC_useBaselineJIT": "false"})
    )

  def test_parse_env_vars_invalid(self):
    for invalid in (
      "FOO=1",
      {
        "": "1",
      },
      {
        "1FOO": "1",
      },
      {
        "FOO-BAR": "1",
      },
      {
        "FOO": 1,
      },
      {
        "FOO": None,
      },
    ):
      with self.subTest(invalid=invalid):
        with self.assertRaises(argparse.ArgumentTypeError):
          EnvConfig.parse({"env_vars": invalid})

  def test_combine_env_vars(self):
    default = EnvConfig()
    self.assertIsNone(default.env_vars)

    env_a = EnvConfig(env_vars=immutabledict({"A": "1"}))
    env_b = EnvConfig(env_vars=immutabledict({"B": "2"}))
    self.assertEqual(default.merge(env_a).env_vars, immutabledict({"A": "1"}))
    self.assertEqual(env_a.merge(default).env_vars, immutabledict({"A": "1"}))
    self.assertEqual(env_a.merge(env_a).env_vars, immutabledict({"A": "1"}))
    self.assertEqual(
      env_a.merge(env_b).env_vars,
      immutabledict(
        {
          "A": "1",
          "B": "2",
        }
      ),
    )

    env_conflict = EnvConfig(env_vars=immutabledict({"A": "2"}))
    with self.assertRaises(ValueError):
      env_a.merge(env_conflict)

  def test_parse_audio_muted(self):
    self.assertIsNone(EnvConfig().audio_muted)
    self.assertTrue(EnvConfig.parse({"audio_muted": True}).audio_muted)
    self.assertFalse(EnvConfig.parse({"audio_muted": False}).audio_muted)

    muted = EnvConfig(audio_muted=True)
    unmuted = EnvConfig(audio_muted=False)
    default = EnvConfig()
    self.assertTrue(default.merge(muted).audio_muted)
    self.assertTrue(muted.merge(default).audio_muted)
    self.assertTrue(muted.merge(muted).audio_muted)
    with self.assertRaises(ValueError):
      muted.merge(unmuted)

  def test_parse_example_config_file(self):
    example_config_file = test_helper.config_dir() / "doc/env.config.hjson"
    self.fs.add_real_file(example_config_file)
    with example_config_file.open(encoding="utf-8") as f:
      data = ObjectParser.dict(cb_hjson.load_unique_keys(f))
    EnvConfig(**ObjectParser.dict(data["env"]))


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
