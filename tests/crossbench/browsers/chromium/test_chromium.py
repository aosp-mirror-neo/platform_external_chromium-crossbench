# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
import argparse
import contextlib
import datetime as dt
import json
import pathlib
import re
import unittest
from typing import TYPE_CHECKING, override
from unittest import mock

import selenium.common.exceptions
import urllib3

from crossbench import path as pth
from crossbench.action_runner.action.enums import WindowTarget
from crossbench.browsers.browser import Browser
from crossbench.browsers.chrome.webdriver import (
  ChromeWebDriver,
  ChromeWebDriverAndroid,
)
from crossbench.browsers.chromium.base import ChromiumBaseMixin
from crossbench.browsers.chromium.driver_finder import (
  CftVersionData,
  CftVersionDataResult,
  ChromeDriverFinder,
  DriverNotFoundError,
)
from crossbench.browsers.chromium.webdriver import (
  ChromeApkHelperPackageInfo,
  ChromiumWebDriver,
  ChromiumWebDriverAndroid,
  LocalChromiumWebDriverAndroid,
)
from crossbench.browsers.chromium_based import helper
from crossbench.browsers.chromium_based.webdriver import ChromiumBasedWebDriver
from crossbench.browsers.settings import Settings
from crossbench.browsers.viewport import Viewport
from crossbench.browsers.webdriver import DriverException, WebDriverBrowser
from crossbench.browsers.webview.webview import Webview
from crossbench.cli.config.extension import ExtensionConfig
from crossbench.helper.cwd import change_cwd
from crossbench.plt.base import Platform
from tests import test_helper
from tests.crossbench import mock_browser
from tests.crossbench.base import BaseCrossbenchTestCase

if TYPE_CHECKING:
  from collections.abc import Iterator

  from selenium.webdriver.chromium.options import ChromiumOptions
from tests.crossbench.mock_helper import (
  AndroidAdbMockPlatform,
  LinuxMockPlatform,
  MacOsMockPlatform,
  MockPlatform,
  WinMockPlatform,
)


class LocalChromeWebDriverAndroidTestCase(BaseCrossbenchTestCase):
  def test_is_apk_helper(self):
    self.assertTrue(
      LocalChromiumWebDriverAndroid.is_apk_helper(
        pth.AnyPath(
          "/home/user/Documents/chrome/src/out/arm64.apk/bin/chrome_public_apk"
        )
      )
    )
    self.assertTrue(
      LocalChromiumWebDriverAndroid.is_apk_helper(
        pth.AnyPath(
          "/home/user/Documents/chrome/src/"
          "out/arm64.apk/bin/trichrome_chrome_64_32_bundle"
        )
      )
    )
    self.assertFalse(LocalChromiumWebDriverAndroid.is_apk_helper(None))
    self.assertFalse(
      LocalChromiumWebDriverAndroid.is_apk_helper(
        pth.AnyPath("org.chromium.chrome")
      )
    )
    self.assertFalse(
      LocalChromiumWebDriverAndroid.is_apk_helper(
        pth.AnyPath("/home/user/Documents/chrome/src/out/arm64/chrome")
      )
    )

  def test_package_info_parse(self):
    raw_output = (
      'Package name: "org.chromium.chrome"\n'
      "versionCode: 808900004\n"
      'versionName: "157.0.8089.0"\n'
      "minSdkVersion: 29\n"
      "targetSdkVersion: 37\n"
      "Supported ABIs: ['arm64-v8a']\n"
      "Decoded versionCode: "
      "build_number=8089 patch_number=0 sku=CHROME abi=arm_64_high\n"
    )
    info = ChromeApkHelperPackageInfo.parse(raw_output)
    self.assertEqual(info.package_name, "org.chromium.chrome")
    self.assertEqual(info.version_name, "157.0.8089.0")
    self.assertEqual(info.properties["versionCode"], 808900004)
    self.assertEqual(info.properties["minSdkVersion"], 29)
    self.assertEqual(info.properties["targetSdkVersion"], 37)
    self.assertEqual(info.properties["Supported ABIs"], ["arm64-v8a"])
    self.assertEqual(
      info.properties["Decoded versionCode"],
      "build_number=8089 patch_number=0 sku=CHROME abi=arm_64_high",
    )

  def test_package_info_parse_invalid(self):
    with self.assertRaises(argparse.ArgumentTypeError):
      ChromeApkHelperPackageInfo.parse('versionName: "157.0.8089.0"\n')
    with self.assertRaises(argparse.ArgumentTypeError):
      ChromeApkHelperPackageInfo.parse('Package name: "org.chromium.chrome"\n')

  def test_is_local_build_mock_browser(self):
    self.assertTrue(self.browsers)
    for browser in self.browsers:
      self.assertFalse(browser.is_local_build)

  def test_is_local_build(self):
    build_dir = pathlib.Path("/home/testuser/chrome/src/out/release")
    path = build_dir / mock_browser.MockChromium.mock_app_binary()
    self.fs.create_file(path, st_size=1000)
    self.assertFalse(helper.is_in_build_dir(path, self.platform))

    version_str = mock_browser.MockChromium.VERSION
    with mock.patch.object(
      self.platform, "app_version", return_value=version_str
    ):
      # Missing args.gn => cannot detect local build:
      browser = ChromiumWebDriver(
        "local", path=path, settings=Settings(platform=self.platform)
      )
      self.assertFalse(browser.is_local_build)
      self.assertEqual(browser.version.version_str, version_str)

      self.fs.create_file(build_dir / "args.gn")
      self.assertTrue(helper.is_in_build_dir(path, self.platform))
      browser = ChromiumWebDriver(
        "local", path=path, settings=Settings(platform=self.platform)
      )
      self.assertTrue(browser.is_local_build)
      self.assertFalse(browser.version.has_channel)
      self.assertEqual(browser.version.version_str, version_str)

  def test_find_build_dir(self):
    gn_dir = pth.LocalPath("/home/testuser/chrome/src/out/gn_build")
    self.fs.create_file(gn_dir / "args.gn")
    self.assertEqual(helper.find_build_dir(gn_dir, self.platform), gn_dir)
    self.assertEqual(
      helper.find_build_dir(gn_dir / "chrome", self.platform), gn_dir
    )

    ninja_dir = pth.LocalPath("/home/testuser/chrome/src/out/ninja_build")
    self.fs.create_file(ninja_dir / "build.ninja")
    self.assertEqual(helper.find_build_dir(ninja_dir, self.platform), ninja_dir)

    unstripped_dir = pth.LocalPath("/home/testuser/chrome/src/out/isolated")
    self.fs.create_dir(unstripped_dir / "lib.unstripped")
    self.assertEqual(
      helper.find_build_dir(
        unstripped_dir / "clang_x64/chromedriver", self.platform
      ),
      unstripped_dir,
    )

  def test_profile_data_dir(self):
    build_dir = pathlib.Path("/home/testuser/chrome/src/out/release")
    path = build_dir / mock_browser.MockChromium.mock_app_binary()
    self.fs.create_file(path, st_size=1000)
    self.fs.create_file(build_dir / "args.gn")

    version_str = mock_browser.MockChromium.VERSION
    with mock.patch.object(
      self.platform, "app_version", return_value=version_str
    ):
      cache_dir = pth.AnyPath("/tmp/my-cache-dir")
      browser = ChromiumWebDriver(
        "local",
        path=path,
        settings=Settings(platform=self.platform, cache_dir=cache_dir),
      )
      browser.setup()

      self.assertEqual(browser.profile_data_dir, cache_dir)

  def test_user_data_dir_flags(self):
    build_dir = pathlib.Path("/home/testuser/chrome/src/out/release")
    path = build_dir / mock_browser.MockChromium.mock_app_binary()
    self.fs.create_file(path, st_size=1000)
    self.fs.create_file(build_dir / "args.gn")

    version_str = mock_browser.MockChromium.VERSION
    with mock.patch.object(
      self.platform, "app_version", return_value=version_str
    ):
      browser = ChromiumWebDriver(
        "local", path=path, settings=Settings(platform=self.platform)
      )

      custom_dir = pth.AnyPath("/tmp/custom-user-data-dir")
      browser.flags["--user-data-dir"] = str(custom_dir)
      browser.setup()

      self.assertEqual(browser.profile_data_dir, custom_dir)

  def _create_seed_test_browser(
    self, profile_seed: pth.LocalPath, flags: dict[str, str] | None = None
  ) -> ChromiumWebDriver:
    build_dir = pathlib.Path("/home/testuser/chrome/src/out/release")
    path = build_dir / mock_browser.MockChromium.mock_app_binary()
    if not self.fs.exists(path):
      self.fs.create_file(path, st_size=1000)
      self.fs.create_file(build_dir / "args.gn")
    return ChromiumWebDriver(
      "local",
      path=path,
      settings=Settings(
        platform=self.platform,
        profile_seed=profile_seed,
        flags=flags,
        browser_version=mock_browser.MockChromium.VERSION,
      ),
    )

  def test_profile_seed_setup_and_teardown(self) -> None:
    seed_dir = pth.LocalPath("/tmp/golden-profile-seed")
    seed_prefs = seed_dir / "Default" / "Preferences"
    self.fs.create_file(seed_prefs, contents='{"seed": true}')
    self.fs.create_symlink(seed_dir / "Default" / "link", "target")
    locks = ("SingletonLock", "SingletonCookie", "SingletonSocket")
    for lock in locks:
      self.fs.create_symlink(seed_dir / lock, "host-1234")
    browser = self._create_seed_test_browser(seed_dir)
    browser.setup()
    copied_dir = browser.cache_dir
    assert copied_dir is not None and copied_dir != seed_dir
    for lock in locks:
      copied_lock = self.platform.local_path(copied_dir / lock)
      self.assertFalse(copied_lock.exists() or copied_lock.is_symlink())
      self.assertTrue((seed_dir / lock).is_symlink())
    self.assertTrue(
      self.platform.local_path(copied_dir / "Default" / "link").is_symlink()
    )
    copied_prefs = pth.LocalPath(copied_dir / "Default" / "Preferences")
    self.assertEqual(copied_prefs.read_text(), '{"seed": true}')
    copied_prefs.write_text('{"mutated": true}')
    self.assertEqual(seed_prefs.read_text(), '{"seed": true}')
    browser.teardown()
    self.assertFalse(self.platform.exists(copied_dir))
    self.assertIsNone(browser.cache_dir)
    # Second session gets a fresh, unmutated copy of the golden seed.
    browser.setup()
    assert browser.cache_dir is not None and browser.cache_dir != copied_dir
    self.assertEqual(
      self.platform.cat(browser.cache_dir / "Default" / "Preferences"),
      '{"seed": true}',
    )
    browser.teardown()

  def test_profile_seed_errors_and_cleanup(self) -> None:
    seed_dir = pth.LocalPath("/tmp/golden-profile-seed")
    self.fs.create_dir(seed_dir)
    browser = self._create_seed_test_browser(seed_dir)
    for err in (OSError("copy failed"), KeyboardInterrupt()):
      temp_dir = pth.AnyPath(f"/tmp/chromium_seed_{type(err).__name__}")
      self.fs.create_dir(temp_dir)
      with (
        mock.patch.object(self.platform, "mkdtemp", return_value=temp_dir),
        mock.patch.object(self.platform, "copy_dir", side_effect=err),
        self.assertRaises(type(err)),
      ):
        browser.setup()
      self.assertFalse(self.platform.exists(temp_dir))
      self.assertIsNone(browser.cache_dir)
    browser.flags["--user-data-dir"] = "/tmp/other"
    with self.assertRaisesRegex(ValueError, "Conflicting profile_seed"):
      browser.setup()
    with self.assertRaises(FileNotFoundError):
      self._create_seed_test_browser(pth.LocalPath("/tmp/missing-seed")).setup()


class MockChromiumBasedWebDriver(ChromiumBaseMixin, ChromiumBasedWebDriver):
  platform: mock.MagicMock

  def __init__(self, label, driver) -> None:
    mock_platform = mock.MagicMock(name="Mock Platform")
    mock_platform.app_version.side_effect = [mock_browser.MockChromium.VERSION]
    mock_platform.is_process_running.side_effect = lambda p: (
      Platform.is_process_running(mock_platform, p)
    )
    mock_platform.host_platform.is_process_running.side_effect = lambda p: (
      Platform.is_process_running(mock_platform.host_platform, p)
    )
    self._private_driver = driver
    super().__init__(
      label=label, path=None, settings=Settings(platform=mock_platform)
    )

  def _create_driver(self, options, service):
    raise RuntimeError("start() should not be called")


class ChromiumBasedWebDriverTestCase(unittest.TestCase):
  def test_show_url_new_target_disables_stack_capture(self) -> None:
    for target, window_type in (
      (WindowTarget.NEW_TAB, "tab"),
      (WindowTarget.NEW_WINDOW, "window"),
    ):
      with self.subTest(target=str(target)):
        mock_driver = mock.MagicMock(name="Mock Driver")
        mock_driver.execute.return_value = {"value": {}}
        browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
        with (
          mock.patch.object(browser, "_setup_window"),
          mock.patch("crossbench.browsers.webdriver.time.sleep"),
        ):
          browser.show_url("https://example.com", target=target)

        self.assertEqual(
          mock_driver.mock_calls,
          [
            mock.call.switch_to.new_window(window_type),
            mock.call.execute(
              "executeCdpCommand",
              {
                "cmd": "Runtime.setMaxCallStackSizeToCapture",
                "params": {
                  "size": 0,
                },
              },
            ),
            mock.call.get("https://example.com"),
          ],
        )

  def _make_tab_switch_mocks(self, handles, current):
    mock_driver = mock.MagicMock(name="Mock Driver")
    mock_driver.execute.return_value = {"value": {}}
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)

    def switch_to_window(handle):
      mock_driver.current_window_handle = handle
      mock_driver.title = handle
      mock_driver.current_url = f"https://{handle}.com"

    switch_to_window(current)

    mock_driver.switch_to.window.side_effect = switch_to_window
    mock_driver.window_handles = handles
    return (browser, mock_driver)

  def test_setup_window_retries_set_window_rect(self):
    mock_driver = mock.MagicMock(name="Mock Driver")
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    error = selenium.common.exceptions.WebDriverException(
      "failed to change window state to 'normal'"
    )
    mock_driver.set_window_rect.side_effect = [error, None]
    with mock.patch("crossbench.browsers.webdriver.time.sleep") as mock_sleep:
      browser._setup_window()
    self.assertEqual(mock_driver.set_window_rect.call_count, 2)
    mock_sleep.assert_called_once_with(1)

  def test_setup_window_set_window_rect_fails(self):
    mock_driver = mock.MagicMock(name="Mock Driver")
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    mock_driver.set_window_rect.side_effect = (
      selenium.common.exceptions.WebDriverException(
        "failed to change window state to 'normal'"
      )
    )
    with mock.patch("crossbench.browsers.webdriver.time.sleep") as mock_sleep:
      with self.assertRaises(selenium.common.exceptions.WebDriverException):
        browser._setup_window()
    self.assertEqual(mock_driver.set_window_rect.call_count, 3)
    self.assertEqual(mock_sleep.call_count, 2)

  def test_js_without_user_gesture(self) -> None:
    mock_driver = mock.MagicMock(name="Mock Driver")
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    browser._is_running = True
    mock_driver.execute_script.return_value = 42

    self.assertEqual(browser.js("return 42;"), 42)
    mock_driver.execute_script.assert_called_once_with("return 42;")
    # Only the DevTools command can carry a user gesture.
    mock_driver.execute.assert_not_called()

  def test_js_with_user_gesture(self) -> None:
    mock_driver = mock.MagicMock(name="Mock Driver")
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    mock_driver.execute.return_value = {"value": {"result": {"value": 42}}}

    self.assertEqual(browser.js_with_user_gesture("return 42;"), 42)
    mock_driver.execute.assert_called_once_with(
      "executeCdpCommand",
      {
        "cmd": "Runtime.evaluate",
        "params": {
          "expression": "(function(){return 42;})()",
          "returnByValue": True,
          "userGesture": True,
        },
      },
    )

  def test_js_with_user_gesture_exception(self) -> None:
    mock_driver = mock.MagicMock(name="Mock Driver")
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    mock_driver.execute.return_value = {
      "value": {"result": {}, "exceptionDetails": {"text": "Uncaught"}}
    }
    with self.assertRaisesRegex(ValueError, "Uncaught"):
      browser.js_with_user_gesture("throw new Error('no');")

  def test_switch_window_disables_stack_capture(self):
    browser, mock_driver = self._make_tab_switch_mocks(["a", "b"], "a")

    browser.switch_window("b")

    self.assertEqual(
      mock_driver.mock_calls,
      [
        mock.call.switch_to.window("b"),
        mock.call.execute(
          "executeCdpCommand",
          {
            "cmd": "Runtime.setMaxCallStackSizeToCapture",
            "params": {
              "size": 0,
            },
          },
        ),
      ],
    )

  def test_switch_tab_disables_stack_capture(self):
    browser, mock_driver = self._make_tab_switch_mocks(["a", "b"], "a")

    self.assertEqual(
      browser.switch_tab(
        title=re.compile("^b$"), timeout=dt.timedelta(seconds=5)
      ),
      "b",
    )

    self.assertEqual(
      mock_driver.mock_calls,
      [
        mock.call.switch_to.window("b"),
        mock.call.execute(
          "executeCdpCommand",
          {
            "cmd": "Runtime.setMaxCallStackSizeToCapture",
            "params": {
              "size": 0,
            },
          },
        ),
      ],
    )

  def test_switch_tab_title(self):
    browser, mock_driver = self._make_tab_switch_mocks(["a", "b", "c"], "b")

    browser.switch_tab(title=re.compile("^c$"), timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "c")
    self.assertEqual(mock_driver.current_url, "https://c.com")

    browser.switch_tab(title=re.compile("^a$"), timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "a")
    self.assertEqual(mock_driver.current_url, "https://a.com")

    browser.switch_tab(title=re.compile("^b$"), timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "b")
    self.assertEqual(mock_driver.current_url, "https://b.com")

  def test_switch_tab_url(self):
    browser, mock_driver = self._make_tab_switch_mocks(["1", "2", "3"], "2")

    browser.switch_tab(url=re.compile(".*3.*"), timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "3")
    self.assertEqual(mock_driver.current_url, "https://3.com")

    browser.switch_tab(url=re.compile(".*1.*"), timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "1")
    self.assertEqual(mock_driver.current_url, "https://1.com")

    browser.switch_tab(url=re.compile(".*2.*"), timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "2")
    self.assertEqual(mock_driver.current_url, "https://2.com")

  def test_switch_tab_index(self):
    browser, mock_driver = self._make_tab_switch_mocks(["1", "2", "3"], "2")

    # Switch to current tab.
    browser.switch_tab(tab_index=1, timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "2")
    self.assertEqual(mock_driver.current_url, "https://2.com")

    # Switch to first tab.
    browser.switch_tab(tab_index=0, timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "1")
    self.assertEqual(mock_driver.current_url, "https://1.com")

    # Overflow tab_index.
    with self.assertRaises(IndexError):
      browser.switch_tab(tab_index=3, timeout=dt.timedelta(seconds=5))

    # Switch to last tab using negative tab_index.
    browser.switch_tab(tab_index=-1, timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "3")
    self.assertEqual(mock_driver.current_url, "https://3.com")

    # Underflow tab_index.
    with self.assertRaises(IndexError):
      browser.switch_tab(tab_index=-4, timeout=dt.timedelta(seconds=5))

  def test_switch_relative_tab_index(self):
    browser, mock_driver = self._make_tab_switch_mocks(["1", "2", "3"], "2")

    # Switch to current tab
    browser.switch_tab(relative_tab_index=0, timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "2")
    self.assertEqual(mock_driver.current_url, "https://2.com")

    # Next tab.
    browser.switch_tab(relative_tab_index=1, timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "3")
    self.assertEqual(mock_driver.current_url, "https://3.com")

    # Wrap positive.
    browser.switch_tab(relative_tab_index=1, timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "1")
    self.assertEqual(mock_driver.current_url, "https://1.com")

    # Wrap negative
    browser.switch_tab(relative_tab_index=-1, timeout=dt.timedelta(seconds=5))
    self.assertEqual(mock_driver.title, "3")
    self.assertEqual(mock_driver.current_url, "https://3.com")

  def test_switch_tab_closed_current_window(self):
    browser, mock_driver = self._make_tab_switch_mocks(["1", "2"], "2")
    mock_driver.window_handles = ["1"]
    type(mock_driver).current_window_handle = mock.PropertyMock(
      side_effect=selenium.common.exceptions.NoSuchWindowException(
        "no such window: target window already closed"
      )
    )

    def switch_to_window(handle):
      type(mock_driver).current_window_handle = mock.PropertyMock(
        return_value=handle
      )
      mock_driver.title = handle
      mock_driver.current_url = f"https://{handle}.com"

    mock_driver.switch_to.window.side_effect = switch_to_window
    with self.assertRaises(RuntimeError):
      browser.switch_tab(relative_tab_index=-1, timeout=dt.timedelta(seconds=5))

    matched = browser.switch_tab(tab_index=0, timeout=dt.timedelta(seconds=5))
    self.assertEqual(matched, "1")
    self.assertEqual(mock_driver.current_window_handle, "1")

  def test_get_renderer_pid(self):
    mock_driver = mock.MagicMock(name="Mock Driver")
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    with mock.patch.object(browser, "js", return_value=12345):
      self.assertEqual(browser.get_renderer_pid(), 12345)
    with mock.patch.object(browser, "js", return_value=None):
      self.assertIsNone(browser.get_renderer_pid())
    base_mock = mock.Mock(spec=Browser)
    self.assertIsNone(Browser.get_renderer_pid(base_mock))

  def test_get_renderer_main_tid(self):
    mock_driver = mock.MagicMock(name="Mock Driver")
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    with mock.patch.object(browser, "js", return_value=6789):
      self.assertEqual(browser.get_renderer_main_tid(), 6789)
    with mock.patch.object(browser, "js", return_value=None):
      self.assertIsNone(browser.get_renderer_main_tid())
    base_mock = mock.Mock(spec=Browser)
    self.assertIsNone(Browser.get_renderer_main_tid(base_mock))

  def test_find_driver_pid_capabilities_fallback(self):
    mock_driver = mock.MagicMock(name="Mock Driver")
    mock_driver.service.process.pid = 1111
    mock_driver.capabilities = {"goog:processID": 2222}
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    browser.platform.is_local = True
    browser.platform.process_children.return_value = []
    browser._find_driver_pid()
    self.assertEqual(browser._driver_pid, 1111)
    self.assertEqual(browser.pid, 2222)

  def test_quit_waits_for_browser_quit(self):
    mock_driver = mock.MagicMock(name="Mock Driver")
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    browser._is_running = True
    browser._pid = 2222
    browser._driver_pid = 1111
    browser.platform.is_local = True
    browser.platform.is_android = False
    browser.platform.is_macos = False
    browser.platform.host_platform.is_local = True
    browser.platform.process_info.side_effect = [{"pid": 2222}, None]
    browser.platform.host_platform.process_info.return_value = None

    with mock.patch.object(browser, "close_all_tabs") as mock_close_all_tabs:
      browser.quit()
      mock_close_all_tabs.assert_called_once_with()

    mock_driver.execute.assert_called_once_with(
      "executeCdpCommand",
      {
        "cmd": "Browser.close",
        "params": {},
      },
    )
    mock_driver.close.assert_not_called()
    self.assertEqual(browser.platform.process_info.call_count, 2)
    browser.platform.terminate.assert_not_called()
    self.assertIsNone(browser._pid)
    mock_driver.quit.assert_called_once_with()

  def test_quit_macos_and_zombie_process(self) -> None:
    mock_driver = mock.MagicMock(name="Mock Driver")
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    browser._is_running = True
    browser._pid = 2222
    browser._driver_pid = 1111
    browser.platform.is_local = True
    browser.platform.is_android = False
    browser.platform.is_macos = True
    browser.platform.host_platform.is_local = True
    browser.platform.process_info.side_effect = [
      {"pid": 2222, "status": "running"},
      {"pid": 2222, "status": "zombie"},
    ]
    browser.platform.host_platform.process_info.return_value = {
      "pid": 1111,
      "status": "zombie",
    }

    with (
      mock.patch.object(browser, "close_all_tabs") as mock_close_all_tabs,
      mock.patch.object(
        browser, "force_quit_apple_script"
      ) as mock_apple_script,
    ):
      browser.quit()
      mock_close_all_tabs.assert_called_once_with()
      self.assertGreaterEqual(mock_apple_script.call_count, 1)

    self.assertEqual(browser.platform.process_info.call_count, 2)
    browser.platform.terminate.assert_not_called()
    self.assertIsNone(browser._pid)
    mock_driver.quit.assert_called_once_with()

  def test_quit_handles_http_error(self):
    mock_driver = mock.MagicMock(name="Mock Driver")
    mock_driver.execute.side_effect = urllib3.exceptions.MaxRetryError(
      mock.Mock(), "/session/test/chromium/send_command_and_get_result"
    )
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    browser._is_running = True
    browser._pid = 2222
    browser._driver_pid = 1111
    browser.platform.is_local = True
    browser.platform.is_android = False
    browser.platform.is_macos = False
    browser.platform.host_platform.is_local = True
    browser.platform.process_info.side_effect = [{"pid": 2222}, None]
    browser.platform.host_platform.process_info.return_value = None

    with mock.patch.object(browser, "close_all_tabs") as mock_close_all_tabs:
      browser.quit()
      mock_close_all_tabs.assert_called_once_with()

    self.assertEqual(browser.platform.process_info.call_count, 2)
    browser.platform.terminate.assert_not_called()
    self.assertIsNone(browser._pid)
    mock_driver.quit.assert_called_once_with()

  def test_clear_cache_resets_cache_dir_on_rm_error(self):
    mock_driver = mock.MagicMock(name="Mock Driver")
    browser = MockChromiumBasedWebDriver("test-driver", mock_driver)
    # Settings default to clear_cache_dir=True, so the rm path is exercised.
    self.assertTrue(browser.clear_cache_dir)
    cache_dir = pth.AnyPath("/tmp/chrome_cache_dir")
    browser._cache_dir = cache_dir
    browser.platform.rm.side_effect = PermissionError("Locked file")

    with self.assertRaises(PermissionError):
      browser._teardown_cache_dir()

    browser.platform.rm.assert_called_once_with(
      cache_dir, missing_ok=True, dir=True
    )
    self.assertIsNone(browser._cache_dir)


class ChromeCdpExtensionsTestCase(BaseCrossbenchTestCase):
  EXTENSION = "/extensions/foo"

  def _create_browser(
    self,
    version: str = "161.0.8219.15",
    app_version: str | None = None,
    browser_cls: type[ChromiumBasedWebDriver] = ChromeWebDriver,
  ) -> ChromiumBasedWebDriver:
    path = pth.LocalPath("/usr/bin/browser")
    if not path.exists():
      self.fs.create_file(path, st_size=100)
      self.fs.create_file(f"{self.EXTENSION}/manifest.json", contents="{}")
    platform = LinuxMockPlatform()
    platform.app_version = mock.MagicMock(return_value=app_version or version)
    return browser_cls(
      "test-label",
      path=path,
      settings=Settings(
        platform=platform,
        browser_version=version,
        extensions=(ExtensionConfig(unpacked=pth.LocalPath(self.EXTENSION)),),
      ),
    )

  def _start(
    self, browser: ChromiumBasedWebDriver, responses: list[dict]
  ) -> tuple[mock.MagicMock, mock.MagicMock]:
    browser._process_extensions()
    ws = mock.MagicMock()
    ws.recv.side_effect = [json.dumps(response) for response in responses]
    with (
      mock.patch.object(WebDriverBrowser, "start"),
      mock.patch.object(
        ChromiumBasedWebDriver, "ws_endpoint", "ws://localhost/browser"
      ),
      mock.patch(
        "websocket.create_connection", return_value=ws
      ) as create_connection,
    ):
      browser.start(mock.MagicMock())
    return ws, create_connection

  def test_is_chrome_for_testing(self) -> None:
    chrome = self._create_browser(app_version="Google Chrome 161.0.8219.15")
    assert isinstance(chrome, ChromeWebDriver)
    self.assertFalse(chrome.is_chrome_for_testing)

    cft = self._create_browser(
      app_version="Google Chrome for Testing 161.0.8219.15"
    )
    assert isinstance(cft, ChromeWebDriver)
    self.assertTrue(cft.is_chrome_for_testing)
    self.assertTrue(cft.is_chrome_for_testing)
    assert isinstance(cft.platform.app_version, mock.MagicMock)
    cft.platform.app_version.assert_called_once_with(cft.path)

  def test_load_extension_flag(self) -> None:
    flags = {
      "--load-extension": self.EXTENSION,
      "--disable-features": "DisableLoadExtensionCommandLineSwitch",
    }
    for name, browser, expected in (
      ("old chrome", self._create_browser("141.0.7390.54"), flags),
      ("chrome", self._create_browser("142.0.7444.59"), {}),
      (
        "chrome for testing",
        self._create_browser(
          app_version="Google Chrome for Testing 161.0.8219.15"
        ),
        flags,
      ),
      ("chromium", self._create_browser(browser_cls=ChromiumWebDriver), flags),
    ):
      with self.subTest(name):
        self.assertDictEqual(browser._process_extensions(), expected)

  def test_load_extension_flag_chromeos(self) -> None:
    browser = self._create_browser()
    with mock.patch.object(
      type(browser.platform), "is_chromeos", new=True, create=True
    ):
      self.assertIn("--load-extension", browser._process_extensions())

  def test_load_extension_flag_android(self) -> None:
    self.fs.create_file(f"{self.EXTENSION}/manifest.json", contents="{}")
    mock_adb = mock.MagicMock()
    mock_adb.serial_id = "mock-android"
    mock_adb.packages.return_value = ["com.android.chrome"]
    platform = AndroidAdbMockPlatform(
      host_platform=LinuxMockPlatform(), adb=mock_adb
    )
    platform.app_version = mock.MagicMock(return_value="161.0.8219.15")
    browser = ChromeWebDriverAndroid(
      "chrome-stable",
      path=pth.AnyPath("com.android.chrome"),
      settings=Settings(
        platform=platform,
        browser_version="161.0.8219.15",
        extensions=(ExtensionConfig(unpacked=pth.LocalPath(self.EXTENSION)),),
      ),
    )
    remote_tmp = pth.AnyPosixPath("/data/local/tmp/ext")
    with (
      mock.patch.object(platform, "mkdtemp", return_value=remote_tmp),
      mock.patch.object(platform, "chmod"),
      mock.patch.object(platform, "push"),
    ):
      self.assertDictEqual(browser._process_extensions(), {})
    self.assertEqual(browser._extension_paths, (remote_tmp / "foo",))
    with mock.patch.object(
      ChromeWebDriverAndroid, "attributes", return_value=Webview.attributes()
    ):
      self.assertFalse(browser._use_cdp_to_load_extensions())

  def test_load_with_cdp(self) -> None:
    browser = self._create_browser()
    ws, create_connection = self._start(
      browser,
      [
        {"method": "Target.targetCreated", "params": {}},
        {"id": 1, "result": {"id": "abc"}},
      ],
    )
    self.assertEqual(browser._extension_paths, (pth.LocalPath(self.EXTENSION),))
    create_connection.assert_called_once_with(
      "ws://localhost/browser", timeout=30.0, suppress_origin=True
    )
    self.assertDictEqual(
      json.loads(ws.send.call_args.args[0]),
      {
        "id": 1,
        "method": "Extensions.loadUnpacked",
        "params": {"path": self.EXTENSION},
      },
    )
    ws.close.assert_called_once_with()

  def test_load_with_flag_skips_cdp(self) -> None:
    ws, create_connection = self._start(
      self._create_browser(browser_cls=ChromiumWebDriver), []
    )
    create_connection.assert_not_called()
    ws.send.assert_not_called()

  def test_load_with_cdp_unsupported(self) -> None:
    error = {
      "code": -32601,
      "message": "'Extensions.loadUnpacked' wasn't found",
    }
    with self.assertRaisesRegex(
      DriverException, "wasn't found.*ignores --load-extension"
    ):
      self._start(self._create_browser(), [{"id": 1, "error": error}])


class ChromeDriverFinderTestCase(BaseCrossbenchTestCase):
  def setUp(self) -> None:
    super().setUp()
    self.mock_browser = mock.MagicMock()
    self.mock_browser.platform.is_linux = False
    self.mock_browser.platform.is_macos = False
    self.mock_browser.platform.is_android = False
    self.mock_browser.platform.is_win = False
    self.mock_browser.platform.host_platform = self.platform
    self.mock_browser.version.major = 120
    self.mock_browser.local_build_dir.return_value = None

  def test_find_local_build_macos(self):
    self.mock_browser.platform.is_macos = True
    out_dir = pth.AnyPath("/Users/user/chromium/src/out/Official")
    app_path = out_dir / "Chromium.app"
    bin_path = app_path / "Contents" / "MacOS" / "Chromium"
    driver_path = out_dir / "chromedriver"

    self.fs.create_file(bin_path, st_size=1000)
    self.fs.create_file(driver_path, st_size=1000)

    self.mock_browser.app_path = app_path
    self.mock_browser.path = bin_path

    finder = ChromeDriverFinder(self.mock_browser)

    found_driver = finder.find_local_build()
    self.assertEqual(str(found_driver), str(driver_path))

  def test_find_local_build_linux(self):
    self.mock_browser.platform.is_linux = True
    out_dir = pth.AnyPath("/home/user/chromium/src/out/Default")
    app_path = out_dir / "chrome"
    driver_path = out_dir / "chromedriver"

    self.fs.create_file(app_path, st_size=1000)
    self.fs.create_file(driver_path, st_size=1000)

    self.mock_browser.app_path = app_path
    self.mock_browser.path = app_path

    finder = ChromeDriverFinder(self.mock_browser)

    found_driver = finder.find_local_build()
    self.assertEqual(str(found_driver), str(driver_path))

  def test_find_local_build_android(self):
    self.mock_browser.platform.is_android = True

    out_dir = pth.AnyPath("/home/user/chromium/src/out/Android")
    app_path = out_dir / "bin/chrome_apk"
    driver_path = out_dir / "clang_x64/chromedriver"

    self.fs.create_file(app_path, st_size=1000)
    self.fs.create_file(driver_path, st_size=1000)

    self.mock_browser.app_path = app_path
    self.mock_browser.path = app_path

    finder = ChromeDriverFinder(self.mock_browser)

    found_driver = finder.find_local_build()
    self.assertEqual(str(found_driver), str(driver_path))

  def test_find_local_build_android_package_name(self) -> None:
    self.mock_browser.platform.is_android = True
    self.mock_browser.app_path = pth.AnyPath("com.android.chrome")
    self.mock_browser.path = self.mock_browser.app_path

    finder = ChromeDriverFinder(self.mock_browser)

    with self.assertRaisesRegex(
      DriverNotFoundError,
      "No local build directory for Android package com.android.chrome",
    ):
      finder.find_local_build()


class ChromeDriverFinderLinuxArm64TestCase(BaseCrossbenchTestCase):
  CFT_VERSION_DATA: CftVersionData = {
    "version": "158.0.8127.36",
    "downloads": {
      "chromedriver": [
        {"platform": "linux64", "url": "https://cft/linux64.zip"},
        {"platform": "linux-arm64", "url": "https://cft/linux-arm64.zip"},
      ]
    },
  }

  def test_get_cft_url(self):
    mock_browser = mock.MagicMock()
    mock_browser.platform.is_local = True
    mock_browser.platform.host_platform = self.platform
    mock_browser.version.major = 158
    finder = ChromeDriverFinder(mock_browser)
    with (
      mock.patch.object(
        type(self.platform),
        "type_key",
        new_callable=mock.PropertyMock,
        return_value=("linux", "arm64"),
      ),
      mock.patch.object(
        finder,
        "_get_cft_version_data",
        return_value=CftVersionDataResult("listing", self.CFT_VERSION_DATA),
      ),
    ):
      result = finder._get_cft_url(158)
    self.assertEqual(result.download_url, "https://cft/linux-arm64.zip")


class ChromiumPathTestCase(BaseCrossbenchTestCase):
  def _start_with_mock_driver(
    self,
    browser: ChromiumWebDriver,
    startup_urls: tuple[str, ...],
    current_url: str = "chrome://newtab/",
    window_handles: list[str] | None = None,
  ) -> mock.MagicMock:
    mock_session = mock.MagicMock()
    mock_session.timing.timeout_unit = None
    mock_driver = mock.MagicMock()
    mock_driver.service = None
    mock_driver.capabilities = {"setWindowRect": False}
    mock_driver.current_url = current_url
    handles = list(window_handles or ["tab-0"])
    mock_driver.window_handles = handles
    mock_driver.current_window_handle = handles[0]

    def switch_window(handle: str) -> None:
      mock_driver.current_window_handle = handle

    mock_driver.switch_to.window.side_effect = switch_window
    with (
      mock.patch.object(browser, "_start_driver", return_value=mock_driver),
      mock.patch.object(browser, "_execute_cdp_cmd"),
      mock.patch.object(browser.platform, "exec_apple_script"),
    ):
      browser.start(mock_session, startup_urls=startup_urls)
      browser.force_quit()
    return mock_driver


class ChromiumPathMacOSTest(ChromiumPathTestCase):
  def setup_platform(self) -> MockPlatform:
    return MacOsMockPlatform()

  def test_macos_app_path_resolution(self):
    app_path = pth.AnyPath("/Applications/Chromium.app")
    bin_path = app_path / "Contents" / "MacOS" / "Chromium"

    self.fs.create_file(bin_path, st_size=1000)
    self.platform.app_version = mock.MagicMock(return_value="120.0.0.0")

    # Test passing the bundle path
    browser = ChromiumWebDriver(
      "test-label", path=app_path, settings=Settings(platform=self.platform)
    )
    self.assertEqual(str(browser.app_path), str(app_path))
    self.assertEqual(str(browser.path), str(bin_path))

    # Test passing the binary path
    browser2 = ChromiumWebDriver(
      "test-label-2", path=bin_path, settings=Settings(platform=self.platform)
    )
    self.assertEqual(str(browser2.app_path), str(app_path))
    self.assertEqual(str(browser2.path), str(bin_path))

  def test_startup_urls_macos_fallback(self) -> None:
    app_path = pth.AnyPath("/Applications/Chromium.app")
    bin_path = app_path / "Contents" / "MacOS" / "Chromium"
    driver_path = pth.AnyPath("/path/to/chromedriver")
    self.fs.create_file(bin_path, st_size=1000)
    browser = ChromiumWebDriver(
      "test-label",
      path=app_path,
      settings=Settings(
        platform=self.platform,
        driver_path=driver_path,
        browser_version="120.0.0.0",
      ),
    )
    options = browser._create_options(
      mock.MagicMock(),
      args=(),
      startup_urls=("https://www.google.com/", "about:blank"),
    )
    self.assertNotIn("prefs", options.experimental_options)

    # NTP URL aliases do not trigger a redundant navigation.
    mock_driver_ntp = self._start_with_mock_driver(
      browser, ("chrome://newtab",)
    )
    mock_driver_ntp.get.assert_not_called()
    mock_driver_ntp.switch_to.new_window.assert_not_called()

    # Single non-NTP URL switches off chrome://newtab-footer/ before navigating.
    mock_driver_single = self._start_with_mock_driver(
      browser,
      ("https://www.google.com/",),
      current_url="chrome://newtab-footer/",
      window_handles=["footer", "tab-0"],
    )
    self.assertEqual(mock_driver_single.current_window_handle, "tab-0")
    mock_driver_single.get.assert_called_once_with("https://www.google.com/")
    mock_driver_single.switch_to.new_window.assert_not_called()

    # Multi-tab with NTP first skips tab 0 navigation and opens extra tabs.
    mock_driver_ntp_multi = self._start_with_mock_driver(
      browser, ("chrome://newtab/", "about:blank")
    )
    self.assertEqual(
      mock_driver_ntp_multi.get.call_args_list, [mock.call("about:blank")]
    )
    mock_driver_ntp_multi.switch_to.new_window.assert_called_once_with("tab")
    self.assertEqual(
      mock_driver_ntp_multi.switch_to.window.call_args_list[-1],
      mock.call("tab-0"),
    )

    # Non-NTP and multi-tab startup_urls navigate tab 0 and open extra tabs.
    mock_driver = self._start_with_mock_driver(
      browser, ("https://www.google.com/", "about:blank")
    )
    self.assertEqual(
      mock_driver.get.call_args_list,
      [mock.call("https://www.google.com/"), mock.call("about:blank")],
    )
    mock_driver.switch_to.new_window.assert_called_once_with("tab")
    self.assertEqual(
      mock_driver.switch_to.window.call_args_list[-1], mock.call("tab-0")
    )


class ChromiumPathLinuxTest(ChromiumPathTestCase):
  def setup_platform(self) -> MockPlatform:
    return LinuxMockPlatform()

  def test_linux_path_resolution(self):
    bin_path = pth.AnyPath("/usr/bin/chromium")
    self.fs.create_file(bin_path, st_size=1000)
    self.platform.app_version = mock.MagicMock(return_value="120.0.0.0")

    browser = ChromiumWebDriver(
      "test-label", path=bin_path, settings=Settings(platform=self.platform)
    )
    self.assertEqual(str(browser.app_path), str(bin_path))
    self.assertEqual(str(browser.path), str(bin_path))

  def test_explicit_browser_version(self):
    bin_path = pth.AnyPath("/usr/bin/chromium")
    self.fs.create_file(bin_path, st_size=1000)
    self.platform.app_version = mock.MagicMock(
      side_effect=AssertionError("app_version should not be called")
    )

    browser = ChromiumWebDriver(
      "test-label",
      path=bin_path,
      settings=Settings(
        platform=self.platform, browser_version="120.0.6099.224"
      ),
    )
    self.assertEqual(browser.version.parts_str, "120.0.6099.224")
    self.platform.app_version.assert_not_called()

  def test_linux_driver_lookup(self):
    out_dir = pth.AnyPath("/home/user/chromium/src/out/Default")
    bin_path = out_dir / "chrome"
    driver_path = out_dir / "chromedriver"

    self.fs.create_file(bin_path, st_size=1000)
    self.fs.create_file(driver_path, st_size=1000)
    self.fs.create_file(out_dir / "args.gn")

    self.platform.app_version = mock.MagicMock(return_value="120.0.0.0")

    browser = ChromiumWebDriver(
      "test-label", path=bin_path, settings=Settings(platform=self.platform)
    )
    browser.validate_binary()

    self.assertEqual(str(browser.driver_path), str(driver_path))

  def test_startup_urls_linux_uses_prefs_without_fallback(self) -> None:
    bin_path = pth.AnyPath("/usr/bin/chromium")
    driver_path = pth.AnyPath("/usr/bin/chromedriver")
    self.fs.create_file(bin_path, st_size=1000)
    browser = ChromiumWebDriver(
      "local",
      path=bin_path,
      settings=Settings(
        platform=self.platform,
        driver_path=driver_path,
        browser_version="120.0.0.0",
      ),
    )
    options = browser._create_options(
      mock.MagicMock(),
      args=(),
      startup_urls=("https://www.google.com/",),
    )
    self.assertEqual(
      options.experimental_options["prefs"],
      {
        "session.restore_on_startup": 4,
        "session.startup_urls": ["https://www.google.com/"],
      },
    )
    mock_driver = self._start_with_mock_driver(
      browser, ("https://www.google.com/",)
    )
    mock_driver.get.assert_not_called()


class ChromiumPathWinTest(ChromiumPathTestCase):
  def test_startup_urls_windows_fallback(self) -> None:
    win_platform = WinMockPlatform()
    path = pth.AnyPath("/chrome/out/release/chrome.exe")
    driver_path = pth.AnyPath("/chrome/out/release/chromedriver.exe")
    self.fs.create_file(path, st_size=1000)
    browser = ChromiumWebDriver(
      "local",
      path=path,
      settings=Settings(
        platform=win_platform,
        driver_path=driver_path,
        browser_version="120.0.0.0",
      ),
    )
    options = browser._create_options(
      mock.MagicMock(),
      args=(),
      startup_urls=("https://www.google.com/",),
    )
    self.assertNotIn("prefs", options.experimental_options)
    mock_driver = self._start_with_mock_driver(
      browser, ("https://www.google.com/",)
    )
    mock_driver.get.assert_called_once_with("https://www.google.com/")


class MockLocalChromiumWebDriverAndroid(
  ChromiumBaseMixin, LocalChromiumWebDriverAndroid
):
  _private_driver: mock.MagicMock

  def _create_driver(self, options, service):
    raise RuntimeError("start() should not be called")


class ChromiumPathAndroidTest(BaseCrossbenchTestCase):
  @override
  def setup_platform(self) -> MockPlatform:
    mock_adb = mock.MagicMock()
    mock_adb.serial_id = "mock-serial-id"
    mock_adb.build_version = 30
    mock_adb.build_description = "mock-build-description"
    mock_adb.packages.return_value = [
      "org.chromium.chrome",
      "com.android.chrome",
    ]
    self._mock_adb: mock.MagicMock = mock_adb

    host_platform = LinuxMockPlatform()
    platform = AndroidAdbMockPlatform(host_platform=host_platform, adb=mock_adb)
    platform.exists = mock.MagicMock(return_value=True)
    platform.is_file = mock.MagicMock(return_value=True)
    # AndroidAdbMockPlatform substitutes for host MockPlatform in Android tests.
    # pyrefly: ignore[bad-return]
    return platform

  def _create_android_browser(
    self,
    version: str,
    viewport: Viewport = Viewport.DEFAULT,
  ) -> MockLocalChromiumWebDriverAndroid:
    out_dir = pth.AnyPath("/home/user/chromium/src/out/Android")
    chrome_public_apk_path = out_dir / "bin/chrome_public_apk"
    driver_path = out_dir / "clang_x64/chromedriver"

    self.fs.create_file(chrome_public_apk_path, st_size=1000)
    self.fs.create_file(driver_path, st_size=1000)
    self.fs.create_file(out_dir / "args.gn")

    output = f"Package name: org.chromium.chrome\nversionName: {version}"
    self.platform.host_platform.sh_stdout = mock.MagicMock(return_value=output)

    browser = MockLocalChromiumWebDriverAndroid(
      "test-label",
      path=chrome_public_apk_path,
      settings=Settings(
        platform=self.platform, browser_version=version, viewport=viewport
      ),
    )
    browser._private_driver = mock.MagicMock()
    return browser

  def test_android_driver_lookup(self):
    browser = self._create_android_browser("120.0.0.0")
    self.assertEqual(
      browser.local_build_dir(),
      pth.LocalPath("/home/user/chromium/src/out/Android"),
    )
    self.assertTrue(browser.use_local_chromedriver())
    browser.validate_binary()
    driver_path = pth.AnyPath(
      "/home/user/chromium/src/out/Android/clang_x64/chromedriver"
    )
    self.assertEqual(str(browser.driver_path), str(driver_path))

  def test_android_package_ignores_cwd_build_dir(self) -> None:
    cwd_build_dir = pth.LocalPath("/b/swarming/w/ir/out/Release")
    self.fs.create_file(cwd_build_dir / "args.gn")
    self.fs.create_file(cwd_build_dir / "clang_x64/chromedriver", st_size=1000)

    with change_cwd(cwd_build_dir):
      browser = ChromeWebDriverAndroid(
        "chrome-stable",
        path=pth.AnyPath("com.android.chrome"),
        settings=Settings(
          platform=self.platform, browser_version="159.0.8154.33"
        ),
      )

      self.assertIsNone(browser.local_build_dir())
      self.assertFalse(browser.use_local_chromedriver())

      downloaded_driver = pth.LocalPath("/tmp/cache/chromedriver-159")
      with (
        mock.patch.object(
          ChromeDriverFinder, "download", return_value=downloaded_driver
        ) as mock_download,
        mock.patch.object(ChromeDriverFinder, "find_local_build") as mock_local,
      ):
        self.assertEqual(browser._find_driver(), downloaded_driver)
        mock_download.assert_called_once_with()
        mock_local.assert_not_called()

  def test_android_package_download_failure_does_not_use_cwd_build_dir(
    self,
  ) -> None:
    cwd_build_dir = pth.LocalPath("/b/swarming/w/ir/out/Release")
    self.fs.create_file(cwd_build_dir / "args.gn")
    self.fs.create_file(cwd_build_dir / "clang_x64/chromedriver", st_size=1000)

    with change_cwd(cwd_build_dir):
      browser = ChromeWebDriverAndroid(
        "chrome-stable",
        path=pth.AnyPath("com.android.chrome"),
        settings=Settings(
          platform=self.platform, browser_version="159.0.8154.33"
        ),
      )

      with mock.patch.object(
        ChromeDriverFinder,
        "download",
        side_effect=DriverNotFoundError("download failed"),
      ):
        with self.assertRaisesRegex(DriverNotFoundError, "download failed"):
          browser._find_driver()

  def test_setup_window_maximized_legacy_uiautomator(self):
    browser = self._create_android_browser(
      "153.0.7993.0", viewport=Viewport.MAXIMIZED
    )
    with mock.patch.object(
      self.platform, "uiautomator_device"
    ) as mock_uiautomator:
      browser._setup_window()
      mock_uiautomator.assert_called_once_with(root_device=False)
    browser._private_driver.maximize_window.assert_not_called()

  def test_setup_window_maximized_webdriver(self):
    browser = self._create_android_browser(
      "153.0.7994.0", viewport=Viewport.MAXIMIZED
    )
    with mock.patch.object(
      self.platform, "uiautomator_device"
    ) as mock_uiautomator:
      browser._setup_window()
      mock_uiautomator.assert_not_called()
    browser._private_driver.maximize_window.assert_called_once_with()

  @contextlib.contextmanager
  def _patch_android_driver_start(
    self, browser: MockLocalChromiumWebDriverAndroid
  ) -> Iterator[None]:
    with (
      mock.patch.object(self.platform, "rm"),
      mock.patch.object(browser, "adb_force_stop"),
      mock.patch.object(browser, "adb_force_clear"),
      mock.patch.object(browser, "_read_device_flags", return_value=None),
      mock.patch.object(
        browser, "_start_chromedriver", return_value=mock.MagicMock()
      ),
      mock.patch.object(browser, "_dismiss_any_os_permission_prompts"),
    ):
      yield

  def test_android_browser_role_backup_and_restore(self) -> None:
    browser = self._create_android_browser("140.0.7000.0")
    self._mock_adb.get_role_holders.return_value = ["com.android.chrome"]
    mock_session = mock.MagicMock()
    mock_session.browser = browser
    driver_path = pth.AnyPath("/path/to/chromedriver")

    with self._patch_android_driver_start(browser):
      browser._start_driver(mock_session, driver_path)
      browser._is_running = True
      self._mock_adb.add_role_holder.assert_called_once_with(
        "android.app.role.BROWSER", "org.chromium.chrome"
      )

      browser.quit()
      self._mock_adb.add_role_holder.assert_called_once_with(
        "android.app.role.BROWSER", "org.chromium.chrome"
      )

      browser.teardown()
      self.assertEqual(
        self._mock_adb.add_role_holder.call_args_list,
        [
          mock.call("android.app.role.BROWSER", "org.chromium.chrome"),
          mock.call("android.app.role.BROWSER", "com.android.chrome"),
        ],
      )

  def test_android_browser_role_when_unassigned(self) -> None:
    browser = self._create_android_browser("140.0.7000.0")
    self._mock_adb.get_role_holders.return_value = []
    mock_session = mock.MagicMock()
    mock_session.browser = browser
    driver_path = pth.AnyPath("/path/to/chromedriver")

    with self._patch_android_driver_start(browser):
      browser._start_driver(mock_session, driver_path)
      browser._is_running = True
      self._mock_adb.add_role_holder.assert_called_once_with(
        "android.app.role.BROWSER", "org.chromium.chrome"
      )
      self._mock_adb.remove_role_holder.assert_not_called()

      browser.quit()
      browser.teardown()
      self._mock_adb.remove_role_holder.assert_called_once_with(
        "android.app.role.BROWSER", "org.chromium.chrome"
      )

  def test_android_session_stack_restores_role_before_apk_uninstall(
    self,
  ) -> None:
    browser = self._create_android_browser("140.0.7000.0")
    self._mock_adb.get_role_holders.return_value = ["com.android.chrome"]
    events: list[str] = []
    self._mock_adb.add_role_holder.side_effect = lambda _, pkg: events.append(
      f"role:{pkg}"
    )
    self._mock_adb.uninstall.side_effect = lambda pkg, **_: events.append(
      f"uninstall:{pkg}"
    )
    mock_session = mock.MagicMock()
    mock_session.browser = browser

    with (
      mock.patch(
        "crossbench.browsers.chromium.webdriver.install_apk", return_value=True
      ),
      self._patch_android_driver_start(browser),
    ):
      ChromiumWebDriverAndroid._setup_android_apk(browser)
      browser._start_driver(mock_session, pth.AnyPath("/path/to/chromedriver"))
      browser._is_running = True
      browser.quit()
      browser.teardown()

    self.assertEqual(
      events,
      [
        "role:org.chromium.chrome",
        "role:com.android.chrome",
        "uninstall:org.chromium.chrome",
      ],
    )

  def test_setup_window_explicit_bounds_unsupported_version(self):
    browser = self._create_android_browser(
      "153.0.7993.0", viewport=Viewport(800, 600, 20, 30)
    )
    browser._setup_window()
    browser._private_driver.set_window_rect.assert_not_called()

  def test_setup_window_explicit_bounds_supported_version(self):
    browser = self._create_android_browser(
      "153.0.7994.0", viewport=Viewport(800, 600, 20, 30)
    )
    browser._setup_window()
    browser._private_driver.set_window_rect.assert_called_once_with(
      20, 30, 800, 600
    )

  def test_setup_window_default_viewport_skipped(self):
    browser = self._create_android_browser(
      "153.0.7994.0", viewport=Viewport.DEFAULT
    )
    browser._setup_window()
    browser._private_driver.maximize_window.assert_not_called()
    browser._private_driver.set_window_rect.assert_not_called()

  def test_android_restart_preserves_session_data_and_flags(self) -> None:
    browser = self._create_android_browser("153.0.7994.0")
    mock_session = mock.MagicMock()
    mock_session.browser = browser
    driver_path = pth.AnyPath("/path/to/chromedriver")
    mock_driver = mock.MagicMock()

    with (
      mock.patch.object(self.platform, "rm"),
      mock.patch.object(browser, "adb_force_stop") as mock_force_stop,
      mock.patch.object(browser, "adb_force_clear") as mock_force_clear,
      mock.patch.object(browser, "_read_device_flags", return_value=None),
      mock.patch.object(
        browser, "_backup_chrome_flags", wraps=browser._backup_chrome_flags
      ) as mock_backup_flags,
      mock.patch.object(
        browser, "_start_chromedriver", return_value=mock_driver
      ) as mock_start_chromedriver,
      mock.patch.object(browser, "_dismiss_any_os_permission_prompts"),
      mock.patch.object(
        browser, "_restore_chrome_flags", wraps=browser._restore_chrome_flags
      ) as mock_restore_flags,
    ):
      # First start in session: clears data and backs up flags.
      browser._start_driver(mock_session, driver_path)
      browser._is_running = True
      self.assertEqual(mock_force_stop.call_count, 1)
      mock_force_clear.assert_called_once_with()
      mock_backup_flags.assert_called_once_with()
      self.assertEqual(mock_start_chromedriver.call_count, 1)

      # Mid-session quit restores flags but preserves session state.
      browser.quit()
      mock_restore_flags.assert_called_once_with()
      self.assertTrue(browser._has_started_in_session)

      # Second start in session: does NOT clear data, backs up flags again.
      browser._start_driver(mock_session, driver_path)
      self.assertEqual(mock_force_stop.call_count, 3)
      mock_force_clear.assert_called_once_with()
      self.assertEqual(mock_backup_flags.call_count, 2)
      self.assertEqual(mock_start_chromedriver.call_count, 2)

      # Teardown restores flags and resets session state.
      browser.teardown()
      self.assertEqual(mock_restore_flags.call_count, 2)
      self.assertFalse(browser._has_started_in_session)

  def test_android_start_driver_clears_debug_app(self) -> None:
    browser = self._create_android_browser("153.0.7994.0")
    mock_session = mock.MagicMock()
    mock_session.browser = browser
    driver_path = pth.AnyPath("/path/to/chromedriver")

    with self._patch_android_driver_start(browser):
      browser._start_driver(mock_session, driver_path)
      self._mock_adb.clear_debug_app.assert_called_once_with()
      browser.teardown()

  def test_android_start_driver_clears_debug_app_on_error(self) -> None:
    browser = self._create_android_browser("153.0.7994.0")
    mock_session = mock.MagicMock()
    mock_session.browser = browser
    driver_path = pth.AnyPath("/path/to/chromedriver")

    with (
      self._patch_android_driver_start(browser),
      mock.patch.object(
        browser,
        "_start_chromedriver",
        side_effect=RuntimeError("chromedriver failed"),
      ),
    ):
      with self.assertRaisesRegex(RuntimeError, "chromedriver failed"):
        browser._start_driver(mock_session, driver_path)
      self._mock_adb.clear_debug_app.assert_called_once_with()
      browser.teardown()

  def test_create_options_with_startup_urls_desktop(self) -> None:
    build_dir = pathlib.Path("/home/testuser/chrome/src/out/release")
    path = build_dir / mock_browser.MockChromium.mock_app_binary()
    self.fs.create_file(path, st_size=1000)
    self.fs.create_file(build_dir / "args.gn")
    version_str = mock_browser.MockChromium.VERSION
    with mock.patch.object(
      self.platform, "app_version", return_value=version_str
    ):
      browser = ChromiumWebDriver(
        "local", path=path, settings=Settings(platform=self.platform)
      )
      mock_session = mock.MagicMock()

      def add_existing_pref(options: ChromiumOptions) -> None:
        options.add_experimental_option("prefs", {"existing.pref": True})

      mock_session.setup_selenium_options.side_effect = add_existing_pref
      options = browser._create_options(
        mock_session,
        args=(),
        startup_urls=("https://www.google.com/", "about:blank"),
      )
      prefs = options.experimental_options["prefs"]
      self.assertTrue(prefs["existing.pref"])
      self.assertEqual(prefs["session.restore_on_startup"], 4)
      self.assertEqual(
        prefs["session.startup_urls"],
        ["https://www.google.com/", "about:blank"],
      )

  def test_create_options_with_startup_urls_android_unsupported(self) -> None:
    browser = self._create_android_browser("153.0.7994.0")
    mock_session = mock.MagicMock()
    with self.assertRaisesRegex(
      NotImplementedError, "only supported on desktop Chromium"
    ):
      browser._create_options(
        mock_session, args=(), startup_urls=("https://www.google.com/",)
      )


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
