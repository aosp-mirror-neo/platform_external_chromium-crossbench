# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import json
import unittest
from unittest import mock

from crossbench import path as pth
from crossbench.benchmarks.web_power.wpr_helpers import WprBannerDismisser
from tests import test_helper


class WprBannerDismisserTestCase(unittest.TestCase):
  def test_read_metadata(self) -> None:
    host_platform = mock.Mock()
    host_platform.sh_stdout.return_value = "Main URL: https://www.cnn.com\n"
    httparchive_path = pth.LocalPath("/tmp/httparchive")
    archive_path = pth.LocalPath("/tmp/archive.wprgo")

    with mock.patch(
      "crossbench.benchmarks.web_power.wpr_helpers.WprGoFinder"
    ) as finder:
      finder.return_value.httparchive.return_value = httparchive_path
      metadata = WprBannerDismisser.read_metadata(host_platform, archive_path)

    self.assertEqual(metadata, "Main URL: https://www.cnn.com\n")
    finder.assert_called_once_with(host_platform)
    host_platform.sh_stdout.assert_called_once_with(
      httparchive_path, "read-metadata", archive_path
    )

  def test_create_rules_with_role(self) -> None:
    metadata = 'Dismisser target: a,button,"Agree",https://www.cnn.com/'
    res = WprBannerDismisser.create_rules(metadata)
    self.assertIsNotNone(res)
    assert res is not None
    js_payload, target_url = res
    self.assertEqual(target_url, "https://www.cnn.com/")
    self.assertIn('const ELEMENT_TYPE = "a";', js_payload)
    self.assertIn('const ELEMENT_ROLE = "button";', js_payload)
    self.assertIn('const ELEMENT_TEXT = "Agree";', js_payload)

  def test_create_rules_without_role(self) -> None:
    metadata = (
      "Main URL: https://www.allrecipes.com\n"
      "Recording date: 2026-08-20\n"
      'Dismisser target: button,,"Accept All",https://www.allrecipes.com/\n'
    )
    res = WprBannerDismisser.create_rules(metadata)
    self.assertIsNotNone(res)
    assert res is not None
    js_payload, target_url = res
    self.assertEqual(target_url, "https://www.allrecipes.com/")
    self.assertIn('const ELEMENT_TYPE = "button";', js_payload)
    self.assertIn('const ELEMENT_ROLE = "";', js_payload)
    self.assertIn('const ELEMENT_TEXT = "Accept All";', js_payload)

  def test_create_rules_none(self) -> None:
    metadata = (
      "Main URL: https://www.allrecipes.com\nRecording date: 2026-08-20\n"
    )
    self.assertIsNone(WprBannerDismisser.create_rules(metadata))
    self.assertIsNone(WprBannerDismisser.create_rules(""))

  def test_serialize_rules(self) -> None:
    js_payload = 'console.log("dismiss");'
    target_url = "https://www.allrecipes.com/"
    rules_file = WprBannerDismisser.serialize_rules(js_payload, target_url)
    self.assertTrue(rules_file.exists())
    with rules_file.open("r", encoding="utf-8") as f:
      (rule,) = json.load(f)
    self.assertEqual(rule["URLPattern"], target_url)
    # The rule must hold a bare file name, and the script must sit next to
    # the rules file. That still works after both are copied to a device.
    script_name = rule["InjectedScript"]
    self.assertEqual(pth.LocalPath(script_name).name, script_name)
    injected_script = rules_file.parent / script_name
    self.assertTrue(injected_script.exists())
    self.assertEqual(injected_script.read_text(encoding="utf-8"), js_payload)


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
