# Copyright 2023 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import TYPE_CHECKING, Final, override

import selenium.common.exceptions
from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService

from crossbench.browsers.attributes import BrowserAttributes
from crossbench.browsers.chrome.base import ChromeBaseMixin
from crossbench.browsers.chromium.webdriver import (
  ChromiumBasedWebDriver,
  ChromiumWebDriverAndroid,
  ChromiumWebDriverChromeOsSsh,
  ChromiumWebDriverSsh,
  LocalChromiumWebDriverAndroid,
)

if TYPE_CHECKING:
  from selenium.webdriver.chromium.options import ChromiumOptions
  from selenium.webdriver.chromium.service import ChromiumService
  from selenium.webdriver.chromium.webdriver import ChromiumDriver


# Google Chrome ignores --load-extension since M142, even with
# --disable-features=DisableLoadExtensionCommandLineSwitch.
_MIN_LOAD_EXTENSION_BLOCKED_MILESTONE: Final[int] = 142


class ChromeWebDriver(ChromeBaseMixin, ChromiumBasedWebDriver):
  WEB_DRIVER_OPTIONS = ChromeOptions
  WEB_DRIVER_SERVICE = ChromeService

  @classmethod
  @override
  def attributes(cls) -> BrowserAttributes:
    return (
      super().attributes() & ~BrowserAttributes.CHROMIUM
    ) | BrowserAttributes.CHROME

  @override
  def _use_cdp_to_load_extensions(self) -> bool:
    # Webview subclasses ChromeWebDriverAndroid but clears the CHROME attribute.
    if (
      not self.attributes().is_chrome
      or self.is_local_build
      or self.platform.is_chromeos
      or self.version.major < _MIN_LOAD_EXTENSION_BLOCKED_MILESTONE
    ):
      return False
    # Chrome for Testing still supports --load-extension.
    return not self.is_chrome_for_testing

  @override
  def _create_driver(
    self, options: ChromiumOptions, service: ChromiumService
  ) -> ChromiumDriver:
    assert isinstance(options, ChromeOptions)
    assert isinstance(service, ChromeService)
    try:
      return webdriver.Chrome(options=options, service=service)
    except selenium.common.exceptions.WebDriverException as e:
      self._handle_startup_error(e)


class ChromeWebDriverAndroid(ChromiumWebDriverAndroid, ChromeWebDriver):
  pass


class LocalChromeWebDriverAndroid(
  LocalChromiumWebDriverAndroid, ChromeWebDriver
):
  pass


class ChromeWebDriverSsh(ChromiumWebDriverSsh, ChromeWebDriver):
  pass


class ChromeWebDriverChromeOsSsh(ChromiumWebDriverChromeOsSsh, ChromeWebDriver):
  pass
