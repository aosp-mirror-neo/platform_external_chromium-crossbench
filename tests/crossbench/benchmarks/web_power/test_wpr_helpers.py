# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import json
import tempfile
import unittest
from typing import Mapping, override
from unittest import mock

from crossbench import path as pth
from crossbench.benchmarks.web_power.wpr_helpers import WprBannerDismisser
from tests import test_helper


class WprBannerDismisserTestCase(unittest.TestCase):
  @override
  def setUp(self) -> None:
    super().setUp()
    tmp_root: pth.LocalPath = pth.LocalPath(
      self.enterContext(tempfile.TemporaryDirectory())
    )
    self._base_dir: pth.LocalPath = tmp_root / "rules"
    self._base_dir.mkdir()

  def _write_base_rules(
    self,
    rules: list[dict[str, object]],
    scripts: Mapping[str, str] | None = None,
  ) -> pth.LocalPath:
    for name, contents in (scripts or {}).items():
      (self._base_dir / name).write_text(contents, encoding="utf-8")
    base_rules_file: pth.LocalPath = self._base_dir / "site_rules.json"
    base_rules_file.write_text(json.dumps(rules), encoding="utf-8")
    return base_rules_file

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

  def test_dismisser_guards_duplicate_injection_before_load(self) -> None:
    metadata = 'Dismisser target: a,button,"Agree",https://www.cnn.com/'
    res = WprBannerDismisser.create_rules(metadata)
    self.assertIsNotNone(res)
    js_payload, _ = res
    entry_block = js_payload[
      js_payload.index("if (self.__DISMISS_BANNERS_INJECTED)") :
    ]
    else_pos = entry_block.index("} else {")
    guard_pos = entry_block.index("self.__DISMISS_BANNERS_INJECTED = true;")
    ready_pos = entry_block.index("document.readyState === 'complete'")
    load_pos = entry_block.index(
      "self.addEventListener('load', __dismissBanners, {once: true});"
    )
    self.assertLess(else_pos, guard_pos)
    self.assertLess(guard_pos, ready_pos)
    self.assertLess(guard_pos, load_pos)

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

  def test_serialize_rules_preserves_base_rules_file(self) -> None:
    base_rules_file: pth.LocalPath = self._write_base_rules(
      [{"URL": "https://example.com/", "InjectedScript": "site.js"}],
      scripts={"site.js": "console.log('site');"},
    )

    rules_file: pth.LocalPath = WprBannerDismisser.serialize_rules(
      'console.log("dismiss");',
      "https://example.com/",
      base_rules_file=base_rules_file,
    )
    rules: list[dict[str, str]] = json.loads(
      rules_file.read_text(encoding="utf-8")
    )
    self.assertEqual(
      rules,
      [
        {"URL": "https://example.com/", "InjectedScript": "site.js"},
        {"URLPattern": "https://example.com/", "InjectedScript": mock.ANY},
      ],
    )
    self.assertEqual(
      (rules_file.parent / "site.js").read_text(encoding="utf-8"),
      "console.log('site');",
    )
    dismisser_name: str = rules[1]["InjectedScript"]
    self.assertEqual(pth.LocalPath(dismisser_name).name, dismisser_name)
    self.assertEqual(
      (rules_file.parent / dismisser_name).read_text(encoding="utf-8"),
      'console.log("dismiss");',
    )

  def test_serialize_rules_preserves_non_script_base_rules(self) -> None:
    header_rule: dict[str, object] = {
      "URL": "https://example.com/",
      "ExtraHeaders": [{"Key": "X-Test", "Value": "1"}],
    }
    base_rules_file: pth.LocalPath = self._write_base_rules([header_rule])

    rules_file: pth.LocalPath = WprBannerDismisser.serialize_rules(
      'console.log("dismiss");',
      "https://example.com/",
      base_rules_file=base_rules_file,
    )
    rules: list[dict[str, object]] = json.loads(
      rules_file.read_text(encoding="utf-8")
    )
    self.assertEqual(
      rules,
      [
        header_rule,
        {"URLPattern": "https://example.com/", "InjectedScript": mock.ANY},
      ],
    )

  def test_serialize_rules_avoids_dismisser_name_collision(self) -> None:
    base_rules_file: pth.LocalPath = self._write_base_rules(
      [{"URL": "https://example.com/", "InjectedScript": "dismisser.js"}],
      scripts={"dismisser.js": "console.log('base');"},
    )

    rules_file: pth.LocalPath = WprBannerDismisser.serialize_rules(
      'console.log("dismiss");',
      "https://example.com/",
      base_rules_file=base_rules_file,
    )
    rules: list[dict[str, str]] = json.loads(
      rules_file.read_text(encoding="utf-8")
    )
    self.assertEqual(
      rules,
      [
        {"URL": "https://example.com/", "InjectedScript": "dismisser.js"},
        {"URLPattern": "https://example.com/", "InjectedScript": mock.ANY},
      ],
    )
    dismisser_name: str = rules[1]["InjectedScript"]
    self.assertNotEqual(dismisser_name, "dismisser.js")
    self.assertEqual(
      (rules_file.parent / "dismisser.js").read_text(encoding="utf-8"),
      "console.log('base');",
    )
    self.assertEqual(
      (rules_file.parent / dismisser_name).read_text(encoding="utf-8"),
      'console.log("dismiss");',
    )

  def test_serialize_rules_allows_reusing_same_base_script(self) -> None:
    base_rules_file: pth.LocalPath = self._write_base_rules(
      [
        {"URL": "https://a.example/", "InjectedScript": "shared.js"},
        {"URL": "https://b.example/", "InjectedScript": "shared.js"},
      ],
      scripts={"shared.js": "console.log('shared');"},
    )

    rules_file: pth.LocalPath = WprBannerDismisser.serialize_rules(
      'console.log("dismiss");',
      "https://a.example/",
      base_rules_file=base_rules_file,
    )
    rules: list[dict[str, str]] = json.loads(
      rules_file.read_text(encoding="utf-8")
    )
    self.assertEqual(
      rules,
      [
        {"URL": "https://a.example/", "InjectedScript": "shared.js"},
        {"URL": "https://b.example/", "InjectedScript": "shared.js"},
        {"URLPattern": "https://a.example/", "InjectedScript": mock.ANY},
      ],
    )

  def test_serialize_rules_rejects_invalid_script_path(self) -> None:
    site_js: pth.LocalPath = self._base_dir / "site.js"
    subdir: pth.LocalPath = self._base_dir / "subdir"
    subdir.mkdir()
    for path in (
      site_js,
      subdir / "site.js",
      self._base_dir.parent / "site.js",
    ):
      path.write_text("site();", encoding="utf-8")
    for script_path in (
      "subdir/site.js",
      "../site.js",
      "./site.js",
      str(site_js),
      ".",
      "..",
    ):
      with self.subTest(script_path=script_path):
        base_rules_file: pth.LocalPath = self._write_base_rules(
          [{"URL": "https://example.com/", "InjectedScript": script_path}]
        )
        with self.assertRaisesRegex(ValueError, "plain filename"):
          WprBannerDismisser.serialize_rules(
            'console.log("dismiss");',
            "https://example.com/",
            base_rules_file=base_rules_file,
          )


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
