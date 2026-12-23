# Copyright 2023 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import dataclasses
import enum
import logging
import os
import re
from typing import Final, NamedTuple, Self, override

import crossbench.browsers.all as all_browsers
from crossbench import path as pth
from crossbench import plt
from crossbench.browsers.apk_config import ApkConfig
from crossbench.browsers.chrome.downloader import ChromeDownloader
from crossbench.browsers.firefox.downloader import FirefoxDownloader
from crossbench.browsers.webkit.downloader import WebKitDownloader
from crossbench.browsers.webview.embedder import EMBEDDER_SHORT_NAME_TO_PACKAGE
from crossbench.cli.config.apk_helper import CHROME_APK_HELPER_NAMES
from crossbench.cli.config.driver import DriverConfig
from crossbench.cli.config.driver_type import BrowserDriverType
from crossbench.cli.config.env import ENV_CONFIG_PRESETS, EnvConfig
from crossbench.cli.config.extension import ExtensionConfig, ExtensionListConfig
from crossbench.cli.config.network import NetworkConfig
from crossbench.cli.config.network_speed import NetworkSpeedPreset
from crossbench.config import ConfigObject, ConfigParser
from crossbench.parse import NumberParser, ObjectParser, PathParser
from crossbench.plt.android_adb import adb_devices
from crossbench.plt.ios import ios_devices
from crossbench.str_enum_with_help import StrEnumWithHelp

SUPPORTED_EMBEDDER: Final = tuple(EMBEDDER_SHORT_NAME_TO_PACKAGE)

SUPPORTED_BROWSER: Final = (
  "chrome",
  "chromium",
  "d8",
  "dry-run",
  "edge",
  "firefox",
  "safari",
  "webkit",
  *CHROME_APK_HELPER_NAMES,
  *SUPPORTED_EMBEDDER,
)

# Split inputs like:
# - "/out/x64.release/chrome"
# - "/out/x64.release/chrome:4G"
# - "C:\out\x64.release\chrome"
# - "C:\out\x64.release\chrome:4G"
# - "applescript:/out/x64.release/chrome"
# - "applescript:/out/x64.release/chrome:4G"
# - "selenium:C:\out\x64.release\chrome"
# - "selenium:C:\out\x64.release\chrome:4G"
# - "localhost:5555:chrome"
# - "192.168.0.1:5555:chrome"
# - "192.168.0.1:5555:chrome:4G"
NETWORK_PRESETS: Final[str] = "|".join(
  re.escape(preset.value) for preset in NetworkSpeedPreset
)
ENV_PRESETS: Final[str] = "|".join(
  re.escape(preset) for preset in ENV_CONFIG_PRESETS
)
HOST_PATTERN: Final = r"(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}|localhost)"

SHORT_FORM_RE: Final[re.Pattern[str]] = re.compile(
  rf"((?P<driver>({HOST_PATTERN}:\d+|[\w.-]+)):)??"
  r"(?P<path>([A-Z]:[/\\])?[^:]+)"
  f"(:(?P<network>{NETWORK_PRESETS}))?"
  f"(:(?P<env>{ENV_PRESETS}))?"
)
ANDROID_PACKAGE_RE: Final[re.Pattern[str]] = re.compile(r"[a-z]+(\.[a-z]+){2,}")
VERSION_FOR_RANGE_RE: Final[re.Pattern[str]] = re.compile(
  r"(?P<prefix>[^\d]*)(?P<milestone>\d+)"
)


class InlineShortFormConfig(NamedTuple):
  driver: DriverConfig
  path: pth.AnyPathLike
  network: NetworkConfig | None
  env: EnvConfig | None


@enum.unique
class BrowserType(StrEnumWithHelp):
  CHROME = ("chrome", "Use the Chrome browser implementation.")
  CHROMIUM = ("chromium", "Use the Chromium browser implementation.")
  EDGE = ("edge", "Use the Edge browser implementation.")
  FIREFOX = ("firefox", "Use the Firefox browser implementation.")
  SAFARI = ("safari", "Use the Safari browser implementation.")
  WEBKIT = ("webkit", "Use the WebKit browser implementation.")
  WEBVIEW = ("webview", "Use the Android WebView browser implementation.")
  WEBVIEW_EMBEDDER = (
    "webview-embedder",
    "Use the Android WebView embedder implementation.",
  )
  D8 = ("d8", "Use the d8 shell implementation.")
  DRY_RUN = (
    "dry-run",
    "Use a synthetic Chrome browser for --dry-run validation.",
  )


@dataclasses.dataclass(frozen=True)
class BrowserConfig(ConfigObject):
  browser: pth.AnyPathLike
  driver: DriverConfig = DriverConfig.default()
  # Make network optional since --network provides a global default and we do
  # want to have the option to explicitly specify the default network in a
  # browser config.
  network: NetworkConfig | None = None
  env: EnvConfig | None = None

  cache_dir: pth.AnyPath | None = None
  profile_seed: pth.LocalPath | None = None
  clear_cache: bool | None = None
  extensions: tuple[ExtensionConfig, ...] = ()
  apk: ApkConfig | None = None
  reinstall: bool | None = None
  browser_type: BrowserType | None = None
  version: str | None = None

  def __post_init__(self) -> None:
    if not self.browser:
      raise ValueError(f"{type(self).__name__}.browser cannot be None.")
    if not self.driver:
      raise ValueError(f"{type(self).__name__}.driver cannot be None.")
    if self.reinstall is not None and self.apk is not None:
      raise ValueError(
        f"{type(self).__name__}: reinstall and apk are mutually exclusive."
      )

  @classmethod
  def default(cls) -> Self:
    return cls(
      all_browsers.Chrome.stable_path(plt.PLATFORM), DriverConfig.default()
    )

  @classmethod
  @override
  def parse_any_path(cls, path: pth.LocalPath, **kwargs) -> Self:
    if cls.is_supported_browser_path(path):
      return cls(path)
    return super().parse_any_path(path, **kwargs)

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    if not value:
      raise argparse.ArgumentTypeError("Cannot parse empty string")
    path: pth.AnyPathLike | None = None
    driver = DriverConfig.default()
    network: NetworkConfig | None = None
    env: EnvConfig | None = None
    if ":" in value and not cls.is_path_like(value):
      # Variant: ${DRIVER_TYPE}:${PATH_OR_IDENTIFIER}:${NETWORK}
      # Variant (with IP port): ${IP}:${PORT}:${PATH_OR_IDENTIFIER}:${NETWORK}
      driver, path, network, env = cls._parse_inline_short_form(value)
    else:
      # Variant: $PATH_OR_IDENTIFIER
      if cls._is_known_android_browser(value):
        driver = DriverConfig(BrowserDriverType.ANDROID)
      path = cls._parse_path_or_identifier(value, driver=driver)
    assert path, "Invalid path"
    return cls(path, driver, network, env)

  @classmethod
  def parse_with_range(cls, value: object) -> tuple[Self, ...]:
    if isinstance(value, str):
      return cls._parse_with_range(value)
    return (cls.parse(value),)

  @classmethod
  def _parse_with_range(cls, value: str) -> tuple[Self, ...]:
    if not value:
      raise argparse.ArgumentTypeError("Cannot parse empty string")

    if ":" not in value:
      return tuple(
        cls.parse(f"{browser}") for browser in cls._expand_versions(value)
      )

    [driver_str, browser_str] = value.split(":", maxsplit=1)
    return tuple(
      cls.parse(f"{driver}:{browser}")
      for driver in cls._expand_devices(driver_str)
      for browser in cls._expand_versions(browser_str)
    )

  @classmethod
  def _expand_versions(cls, value: str) -> tuple[str, ...]:
    """
    A valid `value` can look like either of these:
    - "chrome" (no range, a single version). The method returns ("chrome",).
    - "chrome-m130...132", "chrome-m130...m132" or "chrome-m130...chrome-m132"
      (a range). The method returns ("chrome-m130", "chrome-m131",
      "chrome-m132").
    """
    parts = value.split("...", maxsplit=1)
    start_version: str = parts.pop(0)
    if not parts:
      return (start_version,)
    limit_version = parts[0]

    start_match = VERSION_FOR_RANGE_RE.fullmatch(start_version)
    if not start_match:
      raise argparse.ArgumentTypeError(
        f"Start of a browser range {value!r} must end in digits, "
        f"but got {start_version!r}"
      )
    limit_match = VERSION_FOR_RANGE_RE.fullmatch(limit_version)
    if not limit_match:
      raise argparse.ArgumentTypeError(
        f"Upper limit of a browser range {value!r} must end in digits, "
        f"but got {limit_version!r}"
      )

    start_prefix = start_match["prefix"]
    limit_prefix = limit_match["prefix"]
    if limit_prefix and not start_prefix.endswith(limit_prefix):
      raise argparse.ArgumentTypeError(
        f"Browser version range start prefix {start_prefix!r} must match "
        f"limit prefix {limit_prefix!r}: {value!r}"
      )

    start_milestone: int = NumberParser.positive_int(
      start_match["milestone"], "browser version range start milestone"
    )
    limit_milestone: int = NumberParser.positive_int(
      limit_match["milestone"], "browser version range limit milestone"
    )
    if start_milestone > limit_milestone:
      raise argparse.ArgumentTypeError(
        f"Browser version limit must be larger than start: {value!r}"
      )

    count = limit_milestone - start_milestone
    logging.info(
      "Creating %d intermediate browser versions from %s", count, value
    )
    versions = []
    for milestone in range(start_milestone, limit_milestone + 1):
      version_str = f"{start_prefix}{milestone}"
      versions.append(version_str)
    return tuple(versions)

  @classmethod
  def _expand_devices(cls, value: str) -> tuple[str, ...]:
    """
    A valid `value` can look like either of these:
    - "android", "ios", "win" or any other valid driver identifier. The method
      returns (value,).
    - "ios-all", "adb-all" or "android-all". The method returns ("<serial_id1>",
      ..., "<serial_idN>")
    """
    if value in ("android-all", "adb-all"):
      if devices := tuple(adb_devices(plt.PLATFORM).keys()):
        return devices
      raise argparse.ArgumentTypeError("No adb devices found.")
    if value == "ios-all":
      if devices := tuple(ios_devices(plt.PLATFORM).keys()):
        return devices
      raise argparse.ArgumentTypeError("No iOS devices attached.")
    return (value,)

  @classmethod
  def _parse_path_or_identifier(
    cls,
    maybe_path_or_identifier: str,
    driver_type: BrowserDriverType | None = None,
    driver: DriverConfig | None = None,
    browser_type: BrowserType | None = None,
  ) -> pth.AnyPathLike:
    if not maybe_path_or_identifier:
      raise argparse.ArgumentTypeError("Got empty browser identifier.")
    if not driver_type:
      driver_type = cls._resolve_default_driver_type(
        maybe_path_or_identifier, driver
      )
    if cls.is_path_like(maybe_path_or_identifier):
      if cls._is_downloadable_identifier(maybe_path_or_identifier):
        return maybe_path_or_identifier
      path: pth.AnyPath | None = cls._resolve_path_like(
        maybe_path_or_identifier, driver_type
      )
    else:
      if non_path_result := cls._parse_non_path_identifier(
        maybe_path_or_identifier, driver_type
      ):
        return non_path_result
      path = pth.try_resolve_existing_path(maybe_path_or_identifier)
      if not path:
        raise argparse.ArgumentTypeError(
          f"Unknown browser path or short name: '{maybe_path_or_identifier}'"
        )
    assert path is not None
    return cls._validate_resolved_browser_path(path, driver_type, browser_type)

  @classmethod
  def _resolve_default_driver_type(
    cls, maybe_path_or_identifier: str, driver: DriverConfig | None = None
  ) -> BrowserDriverType:
    if cls._is_known_android_browser(maybe_path_or_identifier):
      return BrowserDriverType.ANDROID
    if driver:
      return driver.driver_type
    return BrowserDriverType.default()

  @classmethod
  def _resolve_path_like(
    cls, maybe_path_or_identifier: str, driver_type: BrowserDriverType
  ) -> pth.AnyPath:
    # Assume a path since short-names never contain back-/slashes.
    if driver_type.is_remote_browser:
      return PathParser.path(maybe_path_or_identifier)
    return cls.resolve_path(PathParser.existing_path(maybe_path_or_identifier))

  @classmethod
  def _parse_non_path_identifier(
    cls, maybe_path_or_identifier: str, driver_type: BrowserDriverType
  ) -> pth.AnyPathLike | None:
    if ":" in maybe_path_or_identifier:
      raise argparse.ArgumentTypeError(
        "Got unexpected short-form string "
        f"{maybe_path_or_identifier!r}. \n"
        "  - Use a complex browser config with separate "
        "'browser' and 'driver' attributes, or\n"
        "  - Use the short-form directly on the parent config attribute: \n"
        f"   {{my-browser: '{maybe_path_or_identifier}'}}"
      )
    identifier = maybe_path_or_identifier.lower()
    if maybe_path := cls._try_parse_short_name(identifier, driver_type):
      return maybe_path
    if cls._is_downloadable_identifier(maybe_path_or_identifier):
      return maybe_path_or_identifier
    if driver_type.is_android:
      if ANDROID_PACKAGE_RE.fullmatch(maybe_path_or_identifier):
        return pth.AnyPosixPath(maybe_path_or_identifier)
    return None

  @classmethod
  def _try_parse_short_name(
    cls, identifier: str, driver_type: BrowserDriverType
  ) -> pth.AnyPath | None:
    # We're not using a dict-based lookup here, since not all browsers are
    # available on all platforms
    # TODO: handle remote platforms.
    platform = plt.PLATFORM
    if path := cls._try_parse_chrome_short_name(
      identifier, driver_type, platform
    ):
      return path
    if path := cls._try_parse_edge_short_name(identifier, platform):
      return path
    if path := cls._try_parse_safari_short_name(identifier, platform):
      return path
    if path := cls._try_parse_firefox_short_name(identifier, platform):
      return path
    return cls._try_parse_misc_short_name(identifier)

  @classmethod
  def _try_parse_chrome_short_name(
    cls, identifier: str, driver_type: BrowserDriverType, platform: plt.Platform
  ) -> pth.AnyPath | None:
    if identifier in ("chrome", "chrome-stable", "chr-stable", "chr"):
      if driver_type.is_android:
        return pth.AnyPosixPath("com.android.chrome")
      return all_browsers.Chrome.stable_path(platform)
    if identifier == "chrome-app":
      if driver_type.is_android:
        return pth.AnyPosixPath("com.google.android.apps.chrome")
      return None
    if identifier in ("chrome-beta", "chr-beta"):
      if driver_type.is_android:
        return pth.AnyPosixPath("com.chrome.beta")
      return all_browsers.Chrome.beta_path(platform)
    if identifier in ("chrome-dev", "chr-dev"):
      if driver_type.is_android:
        return pth.AnyPosixPath("com.chrome.dev")
      return all_browsers.Chrome.dev_path(platform)
    if identifier in ("chrome-canary", "chr-canary"):
      if driver_type.is_android:
        return pth.AnyPosixPath("com.chrome.canary")
      return all_browsers.Chrome.canary_path(platform)
    if identifier == "chromium":
      if driver_type.is_android:
        return pth.AnyPosixPath("org.chromium.chrome")
      return all_browsers.Chromium.default_path(platform)
    return None

  @classmethod
  def _try_parse_edge_short_name(
    cls, identifier: str, platform: plt.Platform
  ) -> pth.AnyPath | None:
    if identifier in ("edge", "edge-stable"):
      return all_browsers.Edge.stable_path(platform)
    if identifier == "edge-beta":
      return all_browsers.Edge.beta_path(platform)
    if identifier == "edge-dev":
      return all_browsers.Edge.dev_path(platform)
    if identifier == "edge-canary":
      return all_browsers.Edge.canary_path(platform)
    return None

  @classmethod
  def _try_parse_safari_short_name(
    cls, identifier: str, platform: plt.Platform
  ) -> pth.AnyPath | None:
    if identifier in ("safari", "sf", "safari-stable", "sf-stable"):
      return all_browsers.Safari.default_path(platform)
    if identifier in (
      "safari-technology-preview",
      "safari-tech-preview",
      "safari-tp",
      "sf-tp",
      "stp",
      "tp",
    ):
      return all_browsers.Safari.technology_preview_path(platform)
    return None

  @classmethod
  def _try_parse_firefox_short_name(
    cls, identifier: str, platform: plt.Platform
  ) -> pth.AnyPath | None:
    if identifier in ("firefox", "firefox-stable", "ff", "ff-stable"):
      return all_browsers.Firefox.default_path(platform)
    if identifier in ("firefox-dev", "firefox-developer-edition", "ff-dev"):
      return all_browsers.Firefox.developer_edition_path(platform)
    if identifier in ("firefox-nightly", "ff-nightly", "ff-trunk"):
      return all_browsers.Firefox.nightly_path(platform)
    return None

  @classmethod
  def _try_parse_misc_short_name(cls, identifier: str) -> pth.AnyPath | None:
    if identifier == BrowserType.DRY_RUN.value:
      return all_browsers.DryRunChrome.default_path()
    if identifier in ("webview", "org.chromium.webview_shell"):
      return pth.AnyPosixPath("org.chromium.webview_shell")
    if identifier == "webview_embedder":
      return pth.AnyPosixPath("webview_embedder")
    return None

  @classmethod
  def _validate_resolved_browser_path(
    cls,
    path: pth.AnyPath,
    driver_type: BrowserDriverType,
    browser_type: BrowserType | None,
  ) -> pth.AnyPath:
    if browser_type:
      return path
    if cls.is_supported_browser_path(path):
      return path
    if driver_type.is_android:
      if cls._is_known_android_browser(path.name):
        return path
      # Additionally support unknown chrome apk helper binaries.
      if path.name.endswith(("_apk", "_bundle")):
        return path
    raise argparse.ArgumentTypeError(f"Unsupported browser path='{path}'")

  @classmethod
  def _is_known_android_browser(cls, value: str) -> bool:
    if value.endswith(ApkConfig.VALID_EXTENSIONS):
      return True
    if pth.LocalPath(value).name in CHROME_APK_HELPER_NAMES:
      return True
    return False

  @classmethod
  def _is_downloadable_identifier(cls, maybe_path_or_identifier: str) -> bool:
    # TODO: handle remote platforms.
    platform = plt.PLATFORM
    return any(
      downloader_cls.is_valid(maybe_path_or_identifier, platform)
      for downloader_cls in (
        ChromeDownloader,
        FirefoxDownloader,
        WebKitDownloader,
      )
    )

  @classmethod
  def is_supported_browser_path(cls, path: pth.AnyPath) -> bool:
    path_str = os.fspath(path).lower()
    return any(short_name in path_str for short_name in SUPPORTED_BROWSER)

  @classmethod
  def _parse_inline_short_form(
    cls,
    value: str,
  ) -> InlineShortFormConfig:
    assert ":" in value, f"Invalid short config {value!r} for {cls}"
    match = SHORT_FORM_RE.fullmatch(value)
    if not match:
      raise argparse.ArgumentTypeError(
        f"Invalid browser short form: '{value}' \n"
        "A browser path/identifier and "
        "at least a driver or network preset have to be present"
      )
    path_or_identifier = match.group("path")
    if not path_or_identifier:
      raise argparse.ArgumentTypeError(
        "Browser short form: missing path or browser identifier."
      )
    driver = DriverConfig.default()
    if driver_identifier := match.group("driver"):
      driver = DriverConfig.parse(driver_identifier)
    path: pth.AnyPathLike = cls._parse_path_or_identifier(
      path_or_identifier, driver.driver_type
    )
    network = None
    if network_identifier := match.group("network"):
      network = NetworkConfig.parse_str(network_identifier)
    env = None
    if env_identifier := match.group("env"):
      env = EnvConfig.parse_str(env_identifier)
    return InlineShortFormConfig(driver, path, network, env)

  @classmethod
  @override
  def config_parser(cls) -> ConfigParser[Self]:
    parser = ConfigParser(cls)
    parser.add_argument(
      "browser_type",
      aliases=("type",),
      type=BrowserType,
      help="Explicit browser implementation type. If set, the browser path "
      "does not have to contain a known browser product name.",
    )
    parser.add_argument(
      "version",
      type=ObjectParser.non_empty_str,
      help="Explicit browser version string. If set, compatible browser "
      "implementations can use it instead of auto-detecting the version.",
    )
    parser.add_argument(
      "browser",
      aliases=("path",),
      type=cls._parse_path_or_identifier,
      required=True,
      depends_on=("driver", "browser_type"),
    )
    parser.add_argument(
      "driver", type=DriverConfig, default=DriverConfig.default()
    )
    parser.add_argument("network", type=NetworkConfig)
    parser.add_argument("env", type=EnvConfig)
    parser.add_argument(
      "cache_dir",
      aliases=("browser_cache", "browser_cache_dir"),
      type=PathParser.optional_any_path,
      default=None,
    )
    parser.add_argument(
      "profile_seed",
      type=PathParser.dir_path,
      default=None,
    )
    parser.set_mutually_exclusive("cache_dir", "profile_seed")
    parser.add_argument(
      "clear_cache",
      aliases=(
        "clear_cache_dir",
        "clear_browser_cache",
        "clear_browser_cache_dir",
      ),
      type=ObjectParser.optional_bool,
      default=None,
    )
    parser.add_argument(
      "extensions", type=ExtensionListConfig, default=ExtensionListConfig()
    )
    parser.add_argument("apk", type=ApkConfig)
    parser.add_argument(
      "reinstall",
      type=ObjectParser.optional_bool,
      default=None,
      help="Reinstall the browser if it is already installed",
    )
    parser.set_mutually_exclusive("apk", "reinstall")
    return parser

  @property
  def is_remote(self) -> bool:
    return self.driver.driver_type.is_remote_browser

  @property
  def is_local(self) -> bool:
    return self.driver.driver_type.is_local_browser

  @property
  def path(self) -> pth.AnyPath:
    assert isinstance(self.browser, pth.AnyPath), (
      f"Expected path got {self.browser}"
    )
    return self.browser

  def get_platform(self) -> plt.Platform:
    return self.driver.get_platform()
