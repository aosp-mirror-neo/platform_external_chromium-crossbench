# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import threading
import unittest
from unittest import mock

from crossbench.cli.config.thermal_sensor_lookup import (
  ThermalSensorLookup,
  ThermalSensorResolver,
)
from crossbench.cli.subcommand.describe import get_all_config_classes
from crossbench.config import ConfigError
from crossbench.plt.thermal import DEFAULT_HAL_SENSOR_RE
from tests import test_helper
from tests.crossbench.base import CrossbenchFakeFsTestCase
from tests.crossbench.mock_helper import (
  AndroidAdbMockPlatform,
  LinuxMockPlatform,
)


class ThermalSensorLookupTestCase(unittest.TestCase):
  def test_registered_in_describe_configs(self) -> None:
    self.assertIn(ThermalSensorLookup, get_all_config_classes())

  def test_parse_dict_and_inline_hjson(self) -> None:
    lookup = ThermalSensorLookup.parse('{ "SM-S948.*": "AP", "V2413": "SOC" }')
    self.assertEqual(len(lookup), 2)
    ap_re = lookup.resolve("SM-S948B")
    assert ap_re is not None
    self.assertEqual(ap_re.pattern, "AP")

  def test_invalid_configs_raise(self) -> None:
    invalid_cases: tuple[object, ...] = (
      "not_a_dict",
      {"Pixel 10.*": ""},
      {"Pixel 10.*": 123},
      {"Pixel 10.*": "[invalid"},
    )
    for raw_config in invalid_cases:
      with self.subTest(raw_config=raw_config):
        with self.assertRaises(argparse.ArgumentTypeError):
          ThermalSensorLookup.parse(raw_config)

  def test_shipped_mapping_resolves_models(self) -> None:
    lookup = ThermalSensorLookup.load_default()
    self.assertGreater(len(lookup), 0)
    pixel_re = lookup.resolve("Pixel 9 Pro XL")
    assert pixel_re is not None
    self.assertEqual(pixel_re.pattern, "soc_therm")
    oneplus_re = lookup.resolve("CPH2581")
    assert oneplus_re is not None
    self.assertEqual(oneplus_re.pattern, "CPU[0-7]")
    self.assertIsNone(lookup.resolve("Unmapped Device Model"))


class ThermalSensorResolverTestCase(CrossbenchFakeFsTestCase):
  def setUp(self) -> None:
    super().setUp()
    self.host_platform = LinuxMockPlatform()
    self.android_platform = AndroidAdbMockPlatform(
      self.host_platform,
      "emulator-5554",
      adb=mock.MagicMock(build_type="user"),
    )

  def test_load_default_merges_internal_entries(self) -> None:
    public_path = ThermalSensorLookup.public_path()
    internal_path = ThermalSensorLookup.internal_path()
    self.fs.create_file(
      public_path,
      contents='{"Pixel 10.*": "soc_therm"}',
    )
    self.fs.create_file(
      internal_path,
      contents='{"Custom.*": "CUSTOM"}',
    )

    lookup = ThermalSensorLookup.load_default()
    pixel = lookup.resolve("Pixel 10 Pro")
    custom = lookup.resolve("Custom Device")
    assert pixel is not None
    assert custom is not None
    self.assertEqual(pixel.pattern, "soc_therm")
    self.assertEqual(custom.pattern, "CUSTOM")

    internal_path.unlink()
    self.fs.create_file(internal_path, contents='{"Pixel 10.*": "AP_INT"}')
    with self.assertRaisesRegex(ConfigError, "Conflicting mapping"):
      ThermalSensorLookup.load_default()

  def test_resolver_caches_and_falls_back_to_default(self) -> None:
    self.fs.create_file(
      ThermalSensorLookup.public_path(),
      contents='{"SM-S948.*": "AP"}',
    )
    resolver = ThermalSensorResolver()
    with mock.patch.object(
      type(self.android_platform),
      "model",
      new_callable=mock.PropertyMock,
      return_value="Unknown Model",
    ):
      self.assertEqual(
        resolver.resolve(self.android_platform), DEFAULT_HAL_SENSOR_RE
      )
      # Second call uses cached lookup result rather than re-reading
      # platform.model.
      self.assertEqual(
        resolver.resolve(self.android_platform), DEFAULT_HAL_SENSOR_RE
      )

  def test_load_default_does_not_change_cwd(self) -> None:
    self.fs.create_file(
      ThermalSensorLookup.public_path(),
      contents='{"SM-S948.*": "AP"}',
    )

    with mock.patch(
      "crossbench.cli.config.device_model_lookup.change_cwd"
    ) as chdir_mock:
      lookup = ThermalSensorLookup.load_default()

    chdir_mock.assert_not_called()
    resolved = lookup.resolve("SM-S948B")
    assert resolved is not None
    self.assertEqual(resolved.pattern, "AP")

  def test_resolver_loads_lookup_once_across_threads(self) -> None:
    self.fs.create_file(
      ThermalSensorLookup.public_path(),
      contents='{"SM-S948.*": "AP"}',
    )
    resolver = ThermalSensorResolver()
    results: list[object] = []
    results_lock = threading.Lock()
    barrier = threading.Barrier(8)

    def worker() -> None:
      barrier.wait()
      resolved = resolver.resolve(self.android_platform)
      with results_lock:
        results.append(resolved)

    with (
      mock.patch.object(
        type(self.android_platform),
        "model",
        new_callable=mock.PropertyMock,
        return_value="SM-S948B",
      ),
      mock.patch.object(
        ThermalSensorLookup,
        "load_default",
        wraps=ThermalSensorLookup.load_default,
      ) as load_mock,
    ):
      threads = [threading.Thread(target=worker) for _ in range(8)]
      for thread in threads:
        thread.start()
      for thread in threads:
        thread.join()

    self.assertEqual(load_mock.call_count, 1)
    self.assertEqual(len(results), 8)
    self.assertTrue(all(item == results[0] for item in results))

  def test_ambiguous_match_raises_config_error(self) -> None:
    lookup = ThermalSensorLookup.parse(
      '{"Pixel .*": "soc_therm", ".*Pro": "AP"}'
    )
    with mock.patch.object(
      type(self.android_platform),
      "model",
      new_callable=mock.PropertyMock,
      return_value="Pixel Pro",
    ):
      with self.assertRaisesRegex(ConfigError, "Multiple conflicting mappings"):
        lookup.resolve_platform(self.android_platform)


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
