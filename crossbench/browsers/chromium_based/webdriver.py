# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import base64
import datetime as dt
import logging
import os
from typing import (
  TYPE_CHECKING,
  ClassVar,
  Final,
  Iterable,
  Sequence,
  TextIO,
  override,
)

import requests
import selenium.common.exceptions
from selenium.webdriver.chromium.options import ChromiumOptions
from selenium.webdriver.chromium.service import ChromiumService
from selenium.webdriver.chromium.webdriver import ChromiumDriver

from crossbench.browsers.attributes import BrowserAttributes
from crossbench.browsers.chromium.devtools import DevToolsInBrowserClient
from crossbench.browsers.chromium.driver_finder import (
  ChromeDriverFinder,
  DriverNotFoundError,
)
from crossbench.browsers.chromium.version import (
  ChromeDriverVersion,
  ChromiumVersion,
)
from crossbench.browsers.chromium_based import helper
from crossbench.browsers.chromium_based.chromium_based import ChromiumBased
from crossbench.browsers.chromium_based.devtools_tracer import DevToolsTracer
from crossbench.browsers.webdriver import DriverException, WebDriverBrowser
from crossbench.flags.chrome import ChromeFlags
from crossbench.helper import wait
from crossbench.helper.url_helper import get
from third_party.protoc.gen.protos.perfetto.common.track_event_descriptor_pb2 import (
  TrackEventDescriptor,
)

if TYPE_CHECKING:
  import re

  from selenium import webdriver

  from crossbench import path as pth
  from crossbench.benchmarks.loading.point import Point
  from crossbench.browsers.version import BrowserVersion
  from crossbench.flags.base import Flags
  from crossbench.runner.groups.session import BrowserSessionRunGroup


_DEFAULT_TAB_TIMEOUT: Final[dt.timedelta] = dt.timedelta(seconds=0)
_DEFAULT_NTP_URLS: Final[frozenset[str]] = frozenset(
  {
    "chrome://newtab",
    "chrome://newtab/",
    "chrome://new-tab-page",
    "chrome://new-tab-page/",
    "edge://newtab",
    "edge://newtab/",
  }
)
_CDP_TIMEOUT: Final[dt.timedelta] = dt.timedelta(seconds=30)
type ScriptIdKwargs = dict[str, object]


class ChromiumBasedWebDriver(
  WebDriverBrowser, ChromiumBased, metaclass=abc.ABCMeta
):
  WEB_DRIVER_OPTIONS: type[ChromiumOptions] = ChromiumOptions
  WEB_DRIVER_SERVICE: type[ChromiumService] = ChromiumService
  UNSUPPORTED_FLAGS: tuple[str, ...] = ()

  def __init__(self, *args, **kwargs) -> None:
    super().__init__(*args, **kwargs)
    self._script_id_kwargs_by_window_id: Final[dict[str, ScriptIdKwargs]] = {}
    self._tracer: DevToolsTracer | None = None
    self._stdout_log_file: TextIO | None = None

  @classmethod
  @override
  def attributes(cls) -> BrowserAttributes:
    return (
      super().attributes()
      | BrowserAttributes.CHROMIUM
      | BrowserAttributes.DESKTOP
    )

  def use_local_chromedriver(self) -> bool:
    return self.version.major == 0 or self.is_locally_compiled()

  def is_locally_compiled(self) -> bool:
    return bool(self.local_build_dir())

  def local_build_dir(self) -> pth.LocalPath | None:
    if path := helper.find_build_dir(self.app_path, self.host_platform):
      return self.host_platform.local_path(path)
    return None

  def _execute_cdp_cmd(
    self, driver: webdriver.Remote, cmd: str, cmd_args: dict[str, object]
  ) -> dict[str, object]:
    return driver.execute(
      "executeCdpCommand",
      {
        "cmd": cmd,
        "params": cmd_args,
      },
    )["value"]

  @override
  def js_with_user_gesture(self, script: str) -> object:
    res = self._execute_cdp_cmd(
      self._private_driver,
      "Runtime.evaluate",
      {
        "expression": f"(function(){{{script}}})()",
        "returnByValue": True,
        "userGesture": True,
      },
    )
    if details := res.get("exceptionDetails"):
      raise ValueError(f"Could not execute JS: {details}")
    result = res.get("result")
    assert isinstance(result, dict), f"Invalid Runtime.evaluate result: {res}"
    return result.get("value")

  def perfetto_categories(self) -> TrackEventDescriptor:
    descriptor = TrackEventDescriptor()
    response = self._execute_cdp_cmd(
      self._private_driver, "Tracing.getTrackEventDescriptor", {}
    )
    if descriptor_b64 := response.get("descriptor", ""):
      assert isinstance(descriptor_b64, str)
      data = base64.b64decode(descriptor_b64)
      descriptor.ParseFromString(data)
      return descriptor

    # Fallback to get plain category names without descriptions or tags.
    res = self._execute_cdp_cmd(
      self._private_driver, "Tracing.getCategories", {}
    )
    categories = res.get("categories", [])
    assert isinstance(categories, list)
    for c in categories:
      cat = descriptor.available_categories.add()
      cat.name = str(c)
    return descriptor

  @override
  def _filter_flags_for_run[FlagsT: Flags](self, flags: FlagsT) -> FlagsT:
    assert isinstance(flags, ChromeFlags)
    for flag in self.UNSUPPORTED_FLAGS:
      if flag not in flags:
        continue
      flag_value = flags.pop(flag, None)
      logging.debug(
        "Chromium: Removed unsupported flag: %s=%s", flag, flag_value
      )
    return flags

  @override
  def _find_driver_pid(self) -> None:
    service = getattr(self._private_driver, "service", None)
    if not service:
      return
    self._driver_pid = service.process.pid
    candidates: list[int] = []
    for child in self.platform.process_children(self._driver_pid):
      if str(child["exe"]) == str(self.path):
        candidates.append(child["pid"])
    if len(candidates) == 1:
      self._pid = candidates[0]
      return
    if self.platform.is_local:
      capabilities = self._private_driver.capabilities
      if isinstance(capabilities, dict) and isinstance(
        pid := capabilities.get("goog:processID"), int
      ):
        self._pid = pid
        return
    logging.debug(
      "Could not find unique browser process for webdriver: %s, got %s",
      self,
      candidates,
    )

  @override
  def _find_driver(self) -> pth.AnyPath:
    if self._driver_path:
      return self.driver_path
    finder = ChromeDriverFinder(self)
    assert self.app_path, "Missing browser app_path"
    if self.use_local_chromedriver():
      return finder.find_local_build()
    try:
      return finder.download()
    except DriverNotFoundError as original_download_error:
      logging.debug(
        "Could not download chromedriver, "
        "falling back to finding local build: %s",
        original_download_error,
      )
      try:
        return finder.find_local_build()
      except DriverNotFoundError as e:
        logging.debug("Could not find fallback chromedriver: %s", e)
        raise original_download_error from e

  # Matches Chromium's SessionStartupPref::kPrefValueURLs (open
  # session.startup_urls on launch).
  SESSION_RESTORE_URLS_PREF: ClassVar[int] = 4

  @override
  def _validate_startup_urls(self, startup_urls: Sequence[str]) -> None:
    if not startup_urls:
      return
    if self.attributes().is_desktop and not self.platform.is_chromeos:
      return
    raise NotImplementedError(
      "startup_urls is only supported on desktop Chromium, not "
      f"{type(self).__name__} ({self.platform}): {startup_urls}"
    )

  def _supports_startup_url_prefs(self) -> bool:
    # On macOS and Windows, session.restore_on_startup and
    # session.startup_urls are ENFORCE_ON_LOAD HMAC-tracked preferences in
    # chrome_pref_service_factory.cc (GetSettingsEnforcementGroup() ==
    # GROUP_ENFORCE_DEFAULT), so PrefHashFilter resets unhashed values written
    # to Default/Preferences by ChromeDriver back to defaults.
    return not (self.platform.is_macos or self.platform.is_win)

  @override
  def start(
    self, session: BrowserSessionRunGroup, startup_urls: Sequence[str] = ()
  ) -> None:
    super().start(session, startup_urls=startup_urls)
    if self._extension_paths and self._use_cdp_to_load_extensions():
      self._load_extensions_with_cdp(self._extension_paths)
    if startup_urls and not self._supports_startup_url_prefs():
      logging.warning(
        "%s (%s) does not support startup_urls preferences; "
        "falling back to post-launch WebDriver navigation: %s",
        self,
        self.platform,
        startup_urls,
      )
      try:
        self._open_startup_urls_fallback(startup_urls)
      except selenium.common.exceptions.WebDriverException as e:
        self._handle_startup_error(e)

  def _load_extensions_with_cdp(self, paths: Sequence[pth.AnyPath]) -> None:
    # The Extensions domain is only available on the browser target, which
    # ChromeDriver's execute_cdp_cmd can't reach.
    with DevToolsInBrowserClient().open(self, timeout=_CDP_TIMEOUT) as client:
      for path in paths:
        self._load_extension_with_cdp(client, path)

  def _load_extension_with_cdp(
    self, client: DevToolsInBrowserClient, path: pth.AnyPath
  ) -> None:
    logging.info("Loading extension with CDP: %s", path)
    result = client.send_command("Extensions.loadUnpacked", {"path": str(path)})
    if not result.success:
      error = result.response.get("error")
      message = error.get("message") if isinstance(error, dict) else error
      raise DriverException(
        f"Could not load extension {path}: {message}. "
        f"Chrome {self.version} ignores --load-extension, and loading "
        "extensions with CDP needs a newer version (M161+ on Android).",
        self,
      )

  @override
  def _start_driver(
    self,
    session: BrowserSessionRunGroup,
    driver_path: pth.AnyPath,
    startup_urls: Sequence[str] = (),
  ) -> webdriver.Remote:
    return self._start_chromedriver(
      session, driver_path, startup_urls=startup_urls
    )

  def _start_chromedriver(
    self,
    session: BrowserSessionRunGroup,
    driver_path: pth.AnyPath,
    startup_urls: Sequence[str] = (),
  ) -> ChromiumDriver:
    assert not self._is_running
    assert self.log_file, "Missing log file"
    args = self._get_browser_flags_for_session(session)
    options = self._create_options(session, args, startup_urls=startup_urls)

    self._log_browser_start(args, driver_path)
    service_args: list[str] = []
    if self._settings.driver_logging:
      service_args += [
        "--verbose",
        f"--log-path={os.fspath(self._setup_driver_log_file())}",
      ]

    adb_port = os.environ.get("ANDROID_ADB_SERVER_PORT")
    if adb_port and adb_port.isdigit():
      service_args += ["--adb-port=" + adb_port]

    assert self._stdout_log_file is None, (
      " stdout_log_file should have been unset, but got "
      f"{self._stdout_log_file}"
    )
    # On desktop platforms service logs contain browser stdout, hence the name.
    stdout_log_path = self.log_file.with_stem("browser.stdout")
    if stdout_log_path.exists():
      self._stdout_log_file = stdout_log_path.open("a+")
    else:
      self._stdout_log_file = stdout_log_path.open("w+")
    service = self.WEB_DRIVER_SERVICE(
      executable_path=os.fspath(driver_path),
      service_args=service_args,
      log_output=self._stdout_log_file,
    )

    # TODO: support remote platforms
    driver = self._create_driver(options, service)
    self._disable_stack_capture(driver)
    return driver

  @override
  def _switch_to_new_window(self, window_type: str) -> None:
    super()._switch_to_new_window(window_type)
    self._disable_stack_capture(self._private_driver)

  def _disable_stack_capture(self, driver: webdriver.Remote) -> None:
    # The stack limit is target-specific and defaults to 200 in new targets.
    self._execute_cdp_cmd(
      driver, "Runtime.setMaxCallStackSizeToCapture", {"size": 0}
    )

  def _open_startup_urls_fallback(self, startup_urls: Sequence[str]) -> None:
    # TODO(crbug.com/586271456): Pass startup_urls as positional launch args
    # once ChromeDriver supports appending positional URLs via
    # command.AppendArg(url) instead of prepending "--" to all
    # goog:chromeOptions.args entries.
    # Chrome already opens the New Tab Page on initial launch when no startup
    # URLs are configured, so skip navigating tab 0 for NTP URLs to avoid a
    # redundant navigation. For non-NTP URLs, launching into chrome://newtab/
    # first before driver.get() means Startup.FirstWebContents.NonEmptyPaint3
    # either measures the initial NTP paint or aborts with
    # kAbandonNewNavigation, and initial NTP work/histograms can still appear
    # in the trace.
    driver = self._private_driver
    if startup_urls[0] not in _DEFAULT_NTP_URLS:
      driver.get(startup_urls[0])
    if len(startup_urls) == 1:
      return
    first_handle = driver.current_window_handle
    for url in startup_urls[1:]:
      driver.switch_to.new_window("tab")
      self._execute_cdp_cmd(
        driver, "Runtime.setMaxCallStackSizeToCapture", {"size": 0}
      )
      driver.get(url)
    driver.switch_to.window(first_handle)

  def _create_options(
    self,
    session: BrowserSessionRunGroup,
    args: Sequence[str],
    startup_urls: Sequence[str] = (),
  ) -> ChromiumOptions:
    assert not self._is_running
    self._validate_startup_urls(startup_urls)
    options: ChromiumOptions = self.WEB_DRIVER_OPTIONS()
    options.set_capability("browserVersion", str(self.version.major))
    # Don't wait for document-ready.
    options.set_capability("pageLoadStrategy", "none")
    if (
      "--allow-background-interventions" in args
      and not self.platform.is_chromeos
    ):
      # chromedriver will silently add additional args that interfere
      # with background optimizations. Disable those args when the test is
      # run with background interventions allowed.
      options.add_experimental_option(
        "excludeSwitches",
        [
          "disable-background-timer-throttling",
          "disable-backgrounding-occluded-windows",
        ],
      )
    for arg in args:
      options.add_argument(arg)
    options.binary_location = os.fspath(self.path)
    session.setup_selenium_options(options)
    if startup_urls and self._supports_startup_url_prefs():
      prefs: dict[str, object] = dict(
        options.experimental_options.get("prefs", {})
      )
      prefs["session.restore_on_startup"] = self.SESSION_RESTORE_URLS_PREF
      prefs["session.startup_urls"] = list(startup_urls)
      options.add_experimental_option("prefs", prefs)
    return options

  @abc.abstractmethod
  def _create_driver(
    self, options: ChromiumOptions, service: ChromiumService
  ) -> ChromiumDriver:
    pass

  @override
  def _startup_error_hints(self) -> list[str]:
    hints = super()._startup_error_hints()
    if self.is_locally_compiled():
      local_build_dir = self.local_build_dir()
      assert local_build_dir is not None, "expected local_build_dir to be set"
      hints.append(
        helper.get_chromedriver_build_instructions(
          local_build_dir, self.platform.is_android
        )
      )
    return hints

  @override
  def _validate_driver_version(self) -> None:
    error_message = None
    if self.is_local and helper.is_build_dir(
      self.platform.local_path(self.app_path.parent), self.platform
    ):
      error_message = self._validate_locally_built_driver(
        self.platform.local_path(self.driver_path)
      )
    else:
      error_message = self._validate_any_driver_version(self.driver_path)
    if error_message:
      raise RuntimeError("\n".join(error_message))

  def _validate_locally_built_driver(
    self, driver_path: pth.LocalPath
  ) -> Iterable[str] | None:
    # TODO: migrate to version object on the browser
    browser_version: BrowserVersion = self.version
    assert isinstance(browser_version, ChromiumVersion)
    driver_version = ChromeDriverVersion.parse(
      self.platform.app_version(driver_path)
    )
    if browser_version.parts == driver_version.parts:
      return None
    local_build_dir = self.local_build_dir()
    assert local_build_dir is not None, "expected local_build_dir to be set"
    return (
      f"Chromedriver version mismatch: driver={driver_version.parts_str} "
      f"browser={browser_version.parts_str} ({self}).",
      helper.get_chromedriver_build_instructions(
        local_build_dir, self.platform.is_android
      ),
    )

  def _validate_any_driver_version(
    self, driver_path: pth.AnyPath
  ) -> Iterable[str] | None:
    raw_version_str = self.host_platform.sh_stdout(driver_path, "--version")
    driver_version = ChromeDriverVersion.parse(raw_version_str)
    if driver_version.major == self.version.major:
      return None
    return (
      f"Chromedriver version mismatch: driver={driver_version} "
      f"browser={self.version} ({self})",
    )

  @override
  def clear_cache(self) -> None:
    self._execute_cdp_cmd(self._private_driver, "Network.clearBrowserCache", {})
    self._execute_cdp_cmd(
      self._private_driver, "Network.clearBrowserCookies", {}
    )

  @override
  def trusted_scroll(
    self, position: Point, distance: float, duration: dt.timedelta
  ) -> None:
    # CDP Input.dispatchMouseEvent wraps every mouseWheel in its own
    # kPhaseBegan + kPhaseEnded, so W3C wheel actions produce 1-frame
    # gestures instead of continuous GestureScrollUpdates. ChromeDriver also
    # does not split a wheel scroll over its duration (WPT
    # webdriver/tests/classic/perform_actions/duration.py fails, see
    # crbug.com/552713154). A synthetic mouse scroll gesture produces a
    # single, smoothly paced wheel scroll gesture instead.
    assert self._is_running
    params: dict[str, object] = {
      "x": position.x,
      "y": position.y,
      "xDistance": 0,
      # Negative yDistance scrolls down.
      "yDistance": -distance,
      "gestureSourceType": "mouse",
      "preventFling": True,
    }
    # Without an explicit speed, the CDP default speed (800px/s) is used.
    if duration_s := duration.total_seconds():
      params["speed"] = max(1, round(abs(distance) / duration_s))
    try:
      self._execute_cdp_cmd(
        self._private_driver, "Input.synthesizeScrollGesture", params
      )
    except selenium.common.exceptions.WebDriverException as e:
      raise DriverException(
        f"Failed to scroll by {distance} at {position}: {e.msg}", self
      ) from e

  @override
  def run_script_on_new_document(self, script: str) -> None:
    window_id = self.current_window_id()
    if window_id in self._script_id_kwargs_by_window_id:
      self._execute_cdp_cmd(
        self._private_driver,
        "Page.removeScriptToEvaluateOnNewDocument",
        self._script_id_kwargs_by_window_id[window_id],
      )
    self._script_id_kwargs_by_window_id[window_id] = self._execute_cdp_cmd(
      self._private_driver,
      "Page.addScriptToEvaluateOnNewDocument",
      {"source": script},
    )

  @override
  def quit(self) -> None:
    self._script_id_kwargs_by_window_id.clear()
    super().quit()

  @override
  def current_window_id(self) -> str:
    return str(self._private_driver.current_window_handle)

  @override
  def switch_window(self, window_id: str) -> None:
    self._private_driver.switch_to.window(window_id)
    self._disable_stack_capture(self._private_driver)

  @override
  def switch_tab(
    self,
    title: re.Pattern | None = None,
    url: re.Pattern | None = None,
    tab_index: int | None = None,
    relative_tab_index: int | None = None,
    timeout: dt.timedelta = _DEFAULT_TAB_TIMEOUT,
  ) -> str:
    assert not (tab_index is not None and relative_tab_index is not None)
    driver = self._private_driver
    try:
      original_handle: str | None = driver.current_window_handle
    except selenium.common.exceptions.NoSuchWindowException:
      original_handle = None
    for _ in wait.wait_with_backoff(timeout):
      if relative_tab_index is not None:
        if original_handle is None:
          raise RuntimeError("Original starting tab no longer exists")
        try:
          i = driver.window_handles.index(original_handle)
        except ValueError as e:
          raise RuntimeError("Original starting tab no longer exists") from e
        tab_index = (i + relative_tab_index) % len(driver.window_handles)
      if tab_index is not None:
        handles = [driver.window_handles[tab_index]]
      elif (
        original_handle is not None and original_handle in driver.window_handles
      ):
        # Start searching with the tab after the current tab.
        i = driver.window_handles.index(original_handle)
        handles = (
          driver.window_handles[i + 1 :] + driver.window_handles[: i + 1]
        )
      else:
        handles = driver.window_handles

      for handle in handles:
        self.switch_window(handle)
        if title is not None and title.search(driver.title) is None:
          continue
        if url is not None and url.search(driver.current_url) is None:
          continue
        return handle
    error = "No new tab found"
    if title is not None:
      error += f" with title matching {title.pattern!r}"
    if url is not None:
      error += f" with url matching {url.pattern!r}"
    if tab_index is not None:
      error += f" with tab_index matching {tab_index}"
    if relative_tab_index is not None:
      error += f" with relative_tab_index matching {tab_index}"
    raise RuntimeError(error)

  @override
  def close_tab(
    self,
    title: re.Pattern | None = None,
    url: re.Pattern | None = None,
    tab_index: int | None = None,
    relative_tab_index: int | None = None,
    timeout: dt.timedelta = _DEFAULT_TAB_TIMEOUT,
  ) -> None:
    driver = self._private_driver
    original_handle = driver.current_window_handle
    tab_to_close = original_handle

    if title or url or (tab_index is not None):
      tab_to_close = self.switch_tab(
        title, url, tab_index, relative_tab_index, timeout
      )

    driver.close()

    if tab_to_close != original_handle:
      self.switch_window(original_handle)
    elif handles := driver.window_handles:
      # When a tab closes itself, arbitrarily default
      # to switching to the first tab.
      self.switch_window(handles[0])

  @property
  def current_url(self) -> str:
    return self._private_driver.current_url

  # TODO(crbug.com/428953697): Consider unifying BrowserProfilingProbe with
  # other similar ones.
  def start_profiling(self) -> None:
    assert isinstance(self._private_driver, ChromiumDriver)
    self._tracer = DevToolsTracer(self._private_driver)
    self._tracer.start()

  def stop_profiling(self) -> bytearray:
    assert isinstance(self._private_driver, ChromiumDriver)
    assert self._tracer is not None
    output = self._tracer.end()
    self._tracer = None
    return output

  @override
  def _close_browser_window(self, driver: webdriver.Remote) -> None:
    if self.platform.is_android:
      super()._close_browser_window(driver)
      return
    # Calling driver.close() on the last tab invokes ChromeDriver's
    # ExecuteClose -> session->chrome->Quit(), which immediately terminates
    # the browser process on Windows (TerminateProcess) before background
    # startup tracing (Perfetto) can finish flushing large trace buffers.
    # Sending CDP Browser.close initiates a graceful browser shutdown on the
    # UI thread without triggering ChromeDriver's immediate process kill.
    self._execute_cdp_cmd(driver, "Browser.close", {})

  @override
  def force_quit(self) -> None:
    self._script_id_kwargs_by_window_id.clear()
    try:
      super().force_quit()
    finally:
      if self._stdout_log_file:
        self._stdout_log_file.close()
        self._stdout_log_file = None

  @property
  def debugger_address(self) -> str:
    capabilities = self._private_driver.capabilities
    if "goog:chromeOptions" not in capabilities:
      raise RuntimeError(
        "Browser does not support remote debugging. "
        f"Capabilities: {capabilities}"
      )
    if "debuggerAddress" not in capabilities["goog:chromeOptions"]:
      raise RuntimeError(
        "Browser was not started with remote debugging enabled. "
        f"Capabilities: {capabilities['goog:chromeOptions']}"
      )

    return self._private_driver.capabilities["goog:chromeOptions"][
      "debuggerAddress"
    ]

  @property
  def ws_endpoint(self) -> str:
    try:
      json_response = get(
        f"http://{self.debugger_address}/json/version", retry=3
      ).json()
      if "webSocketDebuggerUrl" not in json_response:
        raise RuntimeError(
          "Could not find webSocketDebuggerUrl in response. "
          f"Response: {json_response}"
        )

      return json_response["webSocketDebuggerUrl"]
    except requests.exceptions.RequestException as e:
      raise RuntimeError(
        "Could not get target list from "
        f"http://{self.debugger_address}/json/version"
      ) from e
