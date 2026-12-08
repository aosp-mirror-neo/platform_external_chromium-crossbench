# Copyright 2022 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import atexit
import logging
import os
import subprocess
import time
import traceback
from contextlib import contextmanager
from typing import TYPE_CHECKING, Final, Iterator, NoReturn, Sequence, override

import selenium.common.exceptions
import urllib3
from selenium import webdriver
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.remote_connection import RemoteConnection

from crossbench import exception
from crossbench.action_runner.action.enums import WindowTarget
from crossbench.browsers.attributes import BrowserAttributes
from crossbench.browsers.browser import Browser
from crossbench.browsers.version import BrowserVersion, UnknownBrowserVersion
from crossbench.helper import wait
from crossbench.probes.internal.browser.driver_log import BrowserDriverLogProbe

if TYPE_CHECKING:
  import datetime as dt

  from selenium.webdriver.common.timeouts import Timeouts

  from crossbench import path as pth
  from crossbench.browsers.settings import Settings
  from crossbench.env.runner_env import RunnerEnv
  from crossbench.runner.groups.session import BrowserSessionRunGroup
  from crossbench.types import JsonDict


class DriverException(RuntimeError):
  """Wrapper for more readable error messages than the default
  WebDriver exceptions."""

  def __init__(self, msg: str, browser: Browser | None = None) -> None:
    self._browser: Final[Browser | None] = browser
    self._msg: Final[str] = msg
    super().__init__(msg)

  def __str__(self) -> str:
    browser_prefix = ""
    if self._browser:
      browser_prefix = f"browser={self._browser}: "
    return f"{browser_prefix}{self._msg}"


class WebDriverBrowser(Browser, metaclass=abc.ABCMeta):
  # TODO: properly annotate this lazily initialized instance variable.
  _private_driver: webdriver.Remote
  _timeout_set = False
  _http_timeout_cache: float | None = None

  def _get_http_timeout(self) -> int:
    executor = self._private_driver.command_executor
    assert isinstance(executor, RemoteConnection)
    return executor.client_config.timeout

  def _set_http_timeout(self, timeout: float) -> None:
    logging.debug("Setting http request timeout to %s", timeout)
    executor = self._private_driver.command_executor
    assert isinstance(executor, RemoteConnection)
    executor.client_config.timeout = timeout

  @contextmanager
  def js_timeout(self, timeout: dt.timedelta | None) -> Iterator[None]:
    """
    A context manager method to temporarily adjust timeouts.
    """
    if timeout is None:
      yield
      return

    new_timeout_seconds = timeout.total_seconds()
    if new_timeout_seconds <= 0:
      raise ValueError("Timeout must be a positive duration.")

    original_script_timeout: float = self._private_driver.timeouts.script
    # The cache value should never change since we always set the driver timeout
    # back to cache value when exiting the context.
    if self._http_timeout_cache is None:
      self._http_timeout_cache = self._get_http_timeout()

    http_timeout_should_change = False

    if not self._timeout_set and self._http_timeout_cache:
      http_timeout_should_change = (
        new_timeout_seconds > self._http_timeout_cache
      )
    script_timeout_should_change = new_timeout_seconds > original_script_timeout

    try:
      if http_timeout_should_change and self._http_timeout_cache is not None:
        self._set_http_timeout(new_timeout_seconds)
      if script_timeout_should_change:
        self._private_driver.set_script_timeout(new_timeout_seconds)
      yield
    finally:
      if http_timeout_should_change and self._http_timeout_cache is not None:
        self._set_http_timeout(self._http_timeout_cache)
      if script_timeout_should_change:
        self._private_driver.set_script_timeout(original_script_timeout)

  def __init__(
    self,
    label: str,
    path: pth.AnyPath | None = None,
    settings: Settings | None = None,
  ) -> None:
    super().__init__(label, path, settings)
    self._driver_path: pth.AnyPath | None = self._settings.driver_path
    self._driver_log_file: pth.LocalPath | None = None
    self._driver_pid: int = 0
    self._pid: int | None = 0
    self.log_file: pth.LocalPath | None = None

  @property
  def driver_path(self) -> pth.AnyPath:
    assert self._driver_path, "{self} missing driver path"
    return self._driver_path

  @property
  def driver_path_raw(self) -> pth.AnyPath | None:
    return self._driver_path

  @classmethod
  @override
  def attributes(cls) -> BrowserAttributes:
    return super().attributes() | BrowserAttributes.WEBDRIVER

  @property
  def driver_log_file(self) -> pth.LocalPath | None:
    return self._driver_log_file

  @override
  def validate_binary(self) -> None:
    super().validate_binary()
    self._driver_path = self.host_platform.absolute(self._find_driver())
    # TODO: support remote chromedriver as well
    assert self.host_platform.exists(self._driver_path), (
      f"Webdriver path '{self._driver_path}' does not exist"
    )

  @abc.abstractmethod
  def _find_driver(self) -> pth.AnyPath:
    pass

  @abc.abstractmethod
  def _validate_driver_version(self) -> None:
    pass

  @override
  def validate_env(self, env: RunnerEnv) -> None:
    super().validate_env(env)
    with exception.annotate("Validate driver version"):
      self._validate_driver_version()

  @override
  def start(
    self, session: BrowserSessionRunGroup, startup_urls: Sequence[str] = ()
  ) -> None:
    super().start(session, startup_urls=startup_urls)
    try:
      self._private_driver = self._start_driver(
        session, self.driver_path, startup_urls=startup_urls
      )
    except selenium.common.exceptions.WebDriverException as e:
      self._handle_startup_error(e)
    self._is_running = True
    atexit.register(self.force_quit)
    self._find_driver_pid()
    self._set_driver_timeouts(session)
    self._setup_window()

  def _handle_startup_error(
    self, e: selenium.common.exceptions.WebDriverException
  ) -> NoReturn:
    msg: list[str] = [
      f"Could not start WebDriver: {e.msg}"
      if e.msg
      else "Could not create Webdriver session.",
    ]
    msg.extend(self._startup_error_hints())
    msg_str = "\n".join(msg)
    logging.error(msg_str)
    raise DriverException(msg_str, self) from e

  def _startup_error_hints(self) -> list[str]:
    if not self.platform.has_display and not self.viewport.is_headless:
      return [
        f"No display is available on {self.platform}. "
        "Try running with --headless.",
      ]
    return []

  def _find_driver_pid(self) -> None:
    pass

  def _set_driver_timeouts(self, session: BrowserSessionRunGroup) -> None:
    """Adjust the global webdriver timeouts if the runner has custom timeout
    unit values.
    If timing.has_no_timeout each value is set to SAFE_MAX_TIMEOUT_TIMEDELTA."""
    if http_timeout := self.http_request_timeout:
      self._timeout_set = True
      self._set_http_timeout(http_timeout.total_seconds())
    timing = session.timing
    if not timing.timeout_unit:
      return
    if timing.has_no_timeout:
      logging.info("Disabling webdriver timeouts")
    else:
      factor = timing.timeout_unit.total_seconds()
      if factor != 1.0:
        logging.info("Increasing webdriver timeouts by %fx", factor)
    timeouts: Timeouts = self._private_driver.timeouts
    if implicit_wait := getattr(timeouts, "implicit_wait", None):
      timeouts.implicit_wait = timing.timeout_timedelta(
        implicit_wait
      ).total_seconds()
    if script := getattr(timeouts, "script", None):
      timeouts.script = timing.timeout_timedelta(script).total_seconds()
    if page_load := getattr(timeouts, "page_load", None):
      timeouts.page_load = timing.timeout_timedelta(page_load).total_seconds()
    self._private_driver.timeouts = timeouts

  def _setup_driver_log_file(self) -> pth.LocalPath:
    log_file = self.log_file
    assert log_file, "Missing browser log file"
    self._driver_log_file = log_file.with_suffix(".driver.log")
    assert self._driver_log_file.name == BrowserDriverLogProbe.NAME, (
      f"Expected driver log file name {BrowserDriverLogProbe.NAME}, "
      f"but got: {self._driver_log_file}"
    )
    return self._driver_log_file

  def _setup_window(self) -> None:
    # Force main window to foreground.
    self._private_driver.switch_to.window(
      self._private_driver.current_window_handle
    )
    # In some cases, the current window is a special context with URL
    # chrome://newtab-footer/. Various errors can occur when the driver
    # is connected to this pseudo window, so we switch to the first normal
    # window instead.
    if self._private_driver.current_url == "chrome://newtab-footer/":
      window_handles = self._private_driver.window_handles
      window_handles.remove(self._private_driver.current_window_handle)
      if window_handles:
        self._private_driver.switch_to.window(window_handles[0])
    if (
      self.viewport.is_headless
      or not self._private_driver.capabilities["setWindowRect"]
    ):
      return
    if self.viewport.is_fullscreen:
      self._private_driver.fullscreen_window()
    elif self.viewport.is_maximized:
      self._private_driver.maximize_window()
    else:
      self._set_window_rect()

  def _set_window_rect(self, attempts: int = 3) -> None:
    for attempt in range(1, attempts + 1):
      try:
        self._private_driver.set_window_rect(
          self.viewport.x,
          self.viewport.y,
          self.viewport.width,
          self.viewport.height,
        )
        return
      except selenium.common.exceptions.WebDriverException as e:
        if attempt == attempts:
          raise
        logging.warning(
          "%s: Failed to set window rect (attempt %d/%d): %s",
          self,
          attempt,
          attempts,
          e.msg,
        )
        time.sleep(1)

  @abc.abstractmethod
  def _start_driver(
    self,
    session: BrowserSessionRunGroup,
    driver_path: pth.AnyPath,
    startup_urls: Sequence[str] = (),
  ) -> webdriver.Remote:
    pass

  @override
  def details_json(self) -> JsonDict:
    details: JsonDict = super().details_json()
    log = details["log"]
    assert isinstance(log, dict)
    if self.driver_log_file:
      log["driver"] = os.fspath(self.driver_log_file)
    return details

  @override
  def show_url(
    self, url: str, target: WindowTarget = WindowTarget.SELF
  ) -> None:
    logging.debug("WebDriverBrowser.show_url(%s, %s)", url, target)
    try:
      if target == WindowTarget.SELF:
        # Do the navigation in the active tab.
        pass
      elif target == WindowTarget.NEW_TAB:
        self._switch_to_new_window("tab")
      elif target == WindowTarget.NEW_WINDOW:
        self._switch_to_new_window("window")
        # Allow the new window to settle before modifying the viewport, etc.
        time.sleep(1)
        self._setup_window()
      else:
        raise RuntimeError(f"unexpected target {target}")
      self._private_driver.get(url)
    except selenium.common.exceptions.WebDriverException as e:
      if msg := e.msg:
        self._wrap_webdriver_exception(e, msg, url)
      raise

  @override
  def switch_to_new_tab(self) -> None:
    self._switch_to_new_window("tab")

  def _switch_to_new_window(self, window_type: str) -> None:
    self._private_driver.switch_to.new_window(window_type)

  def trusted_click(self, selector: str) -> None:
    # Triggers a native click, generating a trusted user gesture in the browser.
    logging.debug("WebDriverBrowser.trusted_click(%s)", selector)
    assert self._is_running
    try:
      element = self._private_driver.find_element(By.CSS_SELECTOR, selector)
      element.click()
    except selenium.common.exceptions.WebDriverException as e:
      raise DriverException(
        f"Failed to click element '{selector}': {e.msg}", self
      ) from e

  def trusted_text_input(self, text: str) -> None:
    # Uses WebDriver key actions which target the focused element, generating
    # trusted key events in the browser. Unlike Element Send Keys this does
    # not move the focus. WebDriver special keys (e.g. "\ue007" for Enter) are
    # supported.
    logging.debug("WebDriverBrowser.trusted_text_input(%r)", text)
    assert self._is_running
    try:
      ActionChains(self._private_driver).send_keys(text).perform()
    except selenium.common.exceptions.WebDriverException as e:
      raise DriverException(
        f"Failed to input text {text!r}: {e.msg}", self
      ) from e

  @override
  def switch_frame(self, selector: str | None) -> None:
    logging.debug("WebDriverBrowser.switch_frame(%s)", selector)
    assert self.is_running
    try:
      if not selector:
        self._private_driver.switch_to.default_content()
      else:
        prefix = "xpath/"
        if selector.startswith(prefix):
          selector = selector[len(prefix) :]
          element = self._private_driver.find_element(By.XPATH, selector)
        else:
          element = self._private_driver.find_element(By.CSS_SELECTOR, selector)
        self._private_driver.switch_to.frame(element)
    except selenium.common.exceptions.WebDriverException as e:
      raise DriverException(
        f"Failed to switch to frame '{selector}' : {e.msg}", self
      ) from e

  @override
  def screenshot(self, path: pth.LocalPath) -> None:
    if not self._private_driver.get_screenshot_as_file(path.as_posix()):
      raise DriverException(
        f"Browser failed to get_screenshot_as_file to file '{path}'", self
      )

  def _wrap_webdriver_exception(
    self, e: selenium.common.exceptions.WebDriverException, msg: str, url: str
  ) -> None:
    if "net::ERR_CONNECTION_REFUSED" in msg:
      raise DriverException(
        f"Browser failed to load URL={url}. The URL is likely unreachable.",
        self,
      ) from e
    if "net::ERR_INTERNET_DISCONNECTED" in msg:
      raise DriverException(
        f"Browser failed to load URL={url}. "
        f"The device is not connected to the internet.",
        self,
      ) from e

  @override
  def js(
    self,
    script: str,
    timeout: dt.timedelta | None = None,
    arguments: Sequence[object] = (),
  ) -> object:
    logging.debug(
      "WebDriverBrowser.js() timeout=%s, args: %s, script: %s",
      timeout,
      arguments,
      script,
    )
    assert self._is_running
    try:
      with self.js_timeout(timeout):
        return self._private_driver.execute_script(script, *arguments)
    except selenium.common.exceptions.WebDriverException as e:
      # Do not include the webdriver exception since it adds a lot of noise
      # with internal stack traces.
      logging.debug("WebDriverException: %s", e)
      raise ValueError(f"Could not execute JS: {e.msg}")  # noqa: B904

  @override
  def close_all_tabs(self) -> None:
    driver = self._private_driver
    try:
      handles = driver.window_handles
    except (
      selenium.common.exceptions.WebDriverException,
      urllib3.exceptions.HTTPError,
    ) as e:
      logging.warning("%s: Could not get window handles: %s", self, e)
      return
    if not handles:
      return

    try:
      current_handle: str | None = driver.current_window_handle
    except (
      selenium.common.exceptions.WebDriverException,
      urllib3.exceptions.HTTPError,
    ) as e:
      logging.warning("%s: Could not get current window handle: %s", self, e)
      current_handle = None

    handle_to_keep: str = handles[-1]
    if current_handle is not None and current_handle in handles:
      handle_to_keep = current_handle

    for handle in handles:
      if handle == handle_to_keep:
        continue
      try:
        driver.switch_to.window(handle)
        driver.close()
      except (
        selenium.common.exceptions.WebDriverException,
        urllib3.exceptions.HTTPError,
      ) as e:
        logging.warning(
          "%s: Got errors while closing tab %s: %s", self, handle, e
        )

    try:
      # Closing every tab ends the WebDriver session or exits the browser.
      # Keep one tab open and navigate it to about:blank instead.
      driver.switch_to.window(handle_to_keep)
      self.show_url("about:blank")
    except (
      selenium.common.exceptions.WebDriverException,
      urllib3.exceptions.HTTPError,
    ) as e:
      logging.warning(
        "%s: Got errors while navigating final tab to about:blank: %s", self, e
      )

  @override
  def maximize_window(self) -> None:
    if self._private_driver:
      self._private_driver.maximize_window()

  @override
  def quit(self) -> None:
    try:
      assert self._is_running
      self.close_all_tabs()
      try:
        self._close_browser_window(self._private_driver)
      except (
        selenium.common.exceptions.NoSuchWindowException,
        selenium.common.exceptions.WebDriverException,
        urllib3.exceptions.HTTPError,
      ) as e:
        logging.debug("Could not close browser window during quit: %s", e)
      if self.platform.is_macos:
        try:
          self.force_quit_apple_script()
        except subprocess.SubprocessError as e:
          logging.debug("Could not quit browser via AppleScript: %s", e)
      self._wait_for_browser_quit()
    finally:
      super().quit()

  @override
  def force_quit(self) -> None:
    if not self._is_running:
      return
    logging.info("WebDriverBrowser.force_quit()")
    try:
      atexit.unregister(self.force_quit)
      if driver := getattr(self, "_private_driver", None):
        self.force_quit_webdriver(driver)
    except Exception as e:  # noqa: BLE001
      logging.debug("Could not quit browser: %s\n%s", e, traceback.format_exc())
    finally:
      super().force_quit()

  def force_quit_webdriver(self, driver: webdriver.Remote) -> None:
    if self._pid != 0:
      try:
        # Close the current window.
        driver.close()
        time.sleep(0.1)
      except (
        selenium.common.exceptions.NoSuchWindowException,
        selenium.common.exceptions.WebDriverException,
        urllib3.exceptions.HTTPError,
      ):
        # No window or unreachable driver is good.
        pass
    try:
      driver.quit()
    except (
      selenium.common.exceptions.InvalidSessionIdException,
      urllib3.exceptions.HTTPError,
    ):
      return
    # Sometimes a second quit is needed, ignore any warnings there
    if (
      self._driver_pid
      and self.host_platform.is_local
      and not self.host_platform.is_process_running(self._driver_pid)
    ):
      return
    try:
      driver.quit()
    except Exception as e:  # noqa: BLE001
      logging.debug(
        "Driver raised exception on quit: %s\n%s", e, traceback.format_exc()
      )

  def _close_browser_window(self, driver: webdriver.Remote) -> None:
    driver.close()

  def _wait_for_browser_quit(self) -> None:
    if not self._pid or not self.platform.is_local:
      return
    try:
      for _ in wait.WaitRange(min=0.1, timeout=30).wait_with_backoff():
        if not self.platform.is_process_running(self._pid):
          self._pid = 0
          return
    except TimeoutError:
      logging.debug(
        "Timed out waiting for browser process %s to exit.", self._pid
      )


class RemoteWebDriver(WebDriverBrowser):
  """Represent a remote WebDriver that has already been started"""

  @classmethod
  @override
  def type_name(cls) -> str:
    return "remote"

  @classmethod
  @override
  def attributes(cls) -> BrowserAttributes:
    return super().attributes() | BrowserAttributes.REMOTE

  def __init__(self, label: str, driver: webdriver.Remote) -> None:
    self._private_driver = driver
    super().__init__(label=label, path=None)

  @override
  def _extract_version(self) -> BrowserVersion:
    raw_version: str = self._private_driver.capabilities["browserVersion"]
    parts: tuple[int, ...] = tuple(map(int, raw_version.split(".")))
    return UnknownBrowserVersion(parts, version_str=raw_version)

  @override
  def _validate_driver_version(self) -> None:
    pass

  @override
  def _find_driver(self) -> pth.LocalPath:
    raise NotImplementedError

  @override
  def _start_driver(
    self,
    session: BrowserSessionRunGroup,
    driver_path: pth.AnyPath,
    startup_urls: Sequence[str] = (),
  ) -> webdriver.Remote:
    raise NotImplementedError

  @override
  def _setup_binary(self) -> None:
    pass

  @override
  def _setup_cache_dir(self) -> None:
    pass

  def validate_binary(self) -> None:
    pass

  @override
  def start(
    self, session: BrowserSessionRunGroup, startup_urls: Sequence[str] = ()
  ) -> None:
    del session
    self._validate_startup_urls(startup_urls)
    assert not startup_urls
    # Driver has already been started. We just need to mark it as running.
    self._is_running = True
    self._setup_window()

  @override
  def quit(self) -> None:
    # External code that started the driver is responsible for shutting it down.
    self._is_running = False
