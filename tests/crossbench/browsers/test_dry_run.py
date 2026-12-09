# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import override
from unittest import mock

from crossbench.browsers.chrome.chrome import Chrome
from crossbench.browsers.dry_run import DEFAULT_DRY_RUN_VERSION, DryRunChrome
from crossbench.cli.config.browser import BrowserConfig
from crossbench.cli.config.browser_variants import (
  BrowserVariantsConfig,
  BrowserVariantsConfigDict,
)
from tests import test_helper
from tests.crossbench.cli.config.base import BaseConfigTestCase


class DryRunChromeTestCase(BaseConfigTestCase):
  @override
  def setUp(self):
    super().setUp()
    self.enterContext(
      mock.patch.object(
        Chrome, "stable_path", side_effect=ValueError("Chrome not found")
      )
    )

  def test_parse_dry_run_short_name(self):
    config = BrowserConfig.parse("dry-run")
    self.assertEqual(config.path, DryRunChrome.default_path())

  def test_browser_variants_dict_explicit_dry_run_browser(self):
    config = BrowserVariantsConfigDict(
      {
        "browsers": {
          "dry-run": {
            "browser": "dry-run",
            "flags": ["--no-sandbox"],
          },
        },
      },
      args=self.mock_args(),
    )
    browsers = config.browsers
    self.assertEqual(len(browsers), 1)
    browser = browsers[0]
    self.assertIsInstance(browser, DryRunChrome)
    self.assertTrue(browser.attributes().is_chrome)
    self.assertTrue(browser.attributes().is_chromium_based)
    self.assertTrue(browser.attributes().is_webdriver)
    self.assertEqual(browser.version.parts_str, DEFAULT_DRY_RUN_VERSION)
    self.assertIn("--no-sandbox", browser.flags)
    browser.validate()
    with self.assertRaises(RuntimeError):
      browser.show_url("https://example.com")
    with self.assertRaises(RuntimeError):
      browser.js("return 1;")

  def test_browser_variants_dict_short_form_dry_run(self):
    config = BrowserVariantsConfigDict(
      {
        "browsers": {
          "dry-run": "dry-run",
        },
      },
      args=self.mock_args(),
    )
    self.assertEqual(len(config.browsers), 1)
    self.assertIsInstance(config.browsers[0], DryRunChrome)

  def test_browser_variants_default_still_requires_local_chrome(self):
    with self.assertRaises(ValueError):
      BrowserVariantsConfig.default(self.mock_args())


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
