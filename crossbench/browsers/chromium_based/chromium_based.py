# Copyright 2024 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import logging
from typing import TYPE_CHECKING, Final, override

from crossbench import path as pth
from crossbench.browsers.attributes import BrowserAttributes
from crossbench.browsers.browser import Browser
from crossbench.browsers.browser_helper import convert_flags_to_label
from crossbench.browsers.chromium.version import ChromiumVersionRange
from crossbench.browsers.chromium_based import helper
from crossbench.browsers.version import BrowserVersionChannel
from crossbench.browsers.viewport import Viewport
from crossbench.flags.chrome import ChromeFlags

if TYPE_CHECKING:
  from crossbench.browsers.chromium.version import ChromiumVersion
  from crossbench.browsers.settings import Settings
  from crossbench.browsers.version import BrowserVersion
  from crossbench.flags.base import Flags, FlagsData
  from crossbench.flags.chrome import ChromeFeatures
  from crossbench.flags.js_flags import JSFlags
  from crossbench.helper.version import VersionPartsData
  from crossbench.runner.groups.session import BrowserSessionRunGroup
  from crossbench.types import JsonDict


class VersionedFlag:
  """Chrome flags restricted to an inclusive ChromiumVersionRange."""

  def __init__(
    self,
    *,
    min: VersionPartsData,
    max: VersionPartsData,
    flags: FlagsData | str,
    comment: str,
  ) -> None:
    if not comment.strip():
      raise ValueError("VersionedFlag requires a non-empty comment.")
    self._comment: Final[str] = comment
    self._version_range: Final[ChromiumVersionRange] = ChromiumVersionRange.any(
      min, max
    )
    self._flags: Final[ChromeFlags] = ChromeFlags.parse(flags).freeze()
    if not self._flags:
      raise ValueError("VersionedFlag requires at least one flag.")

  @property
  def version_range(self) -> ChromiumVersionRange:
    return self._version_range

  @property
  def min(self) -> ChromiumVersion:
    return self._version_range.min

  @property
  def max(self) -> ChromiumVersion:
    return self._version_range.max

  @property
  def flags(self) -> ChromeFlags:
    return self._flags

  @property
  def comment(self) -> str:
    return self._comment

  def __str__(self) -> str:
    return f"{self._version_range}: {self._flags}"

  def __contains__(self, version: BrowserVersion) -> bool:
    return self.contains(version)

  def contains(self, version: BrowserVersion) -> bool:
    return self._version_range.contains(version)


# Short-term workarounds only: limit temporary flags to specific Chrome
# version ranges. Prefer feature flags (--disable-features / --enable-features)
# as they do not require explicit command-line flags for enabling or disabling.
# Features that interfere with benchmarking should instead use
# --enable-benchmarking and/or --no-first-run in Chromium as signals to be
# disabled by default.
VERSIONED_DEFAULT_FLAGS: Final[tuple[VersionedFlag, ...]] = (
  VersionedFlag(
    min=98,
    max=100,
    flags="--disable-features=ChromeWhatsNewUI",
    comment="Versions [M98, M100] don't respect the --no-first-run flag "
    "and always display a 'What's New' tab on startup.",
  ),
  VersionedFlag(
    min=120,
    max=126,
    flags="--disable-search-engine-choice-screen",
    comment="This could be enabled via feature-flags as well.",
  ),
  VersionedFlag(
    min=141,
    max=147,
    flags="--disable-optimization-guide-model-downloads-for-benchmarking",
    comment="Disable background optimization guide model downloads.",
  ),
  VersionedFlag(
    min=145,
    max=147,
    flags="--disable-crashpad-metrics",
    comment="We do not need crashpad metrics.",
  ),
  VersionedFlag(
    min=155,
    max=157,
    flags="--disable-ntp-theme-promo-bottom-sheet",
    comment="Disable the Android NTP customization pop up. The switch "
    "is implied by --no-first-run from M158 onwards.",
  ),
  VersionedFlag(
    min=156,
    max=157,
    flags="--disable-translate-trigger",
    comment="Disable translate trigger during benchmarking.",
  ),
)


class ChromiumBased(Browser):
  MIN_HEADLESS_NEW_VERSION: int = 112
  MIN_BENCHMARKING_EXTENSION_FLAG_MILESTONE: Final[int] = 139
  # Do not add temporary workarounds here; use VERSIONED_DEFAULT_FLAGS instead.
  DEFAULT_FLAGS: tuple[str, ...] = (
    "--no-default-browser-check",
    "--disable-component-update",
    "--disable-sync",
    "--no-first-run",
  )
  # Do not add temporary workarounds here; use VERSIONED_DEFAULT_FLAGS instead.
  FLAGS_FOR_DISABLING_BACKGROUND_INTERVENTIONS: tuple[str, ...] = (
    "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding",
  )

  @classmethod
  @abc.abstractmethod
  def version_cls(cls) -> type[ChromiumVersion]:
    pass

  @classmethod
  @override
  def attributes(cls) -> BrowserAttributes:
    return super().attributes() | BrowserAttributes.CHROMIUM_BASED

  @classmethod
  @override
  def default_flags(
    cls, initial_data: FlagsData = None, milestone: int = 0
  ) -> ChromeFlags:
    return ChromeFlags.for_milestone(initial_data, milestone)

  def __init__(
    self, label: str, path: pth.AnyPath, settings: Settings | None = None
  ) -> None:
    super().__init__(label, path, settings=settings)
    self._local_extension_tmp_dir: pth.LocalPath | None = None
    self._remote_extension_tmp_dir: pth.AnyPath | None = None
    # Paths of the unpacked extensions on the browser's platform.
    self._extension_paths: tuple[pth.AnyPath, ...] = ()
    self._remote_variations_seed_tmp_dir: pth.AnyPath | None = None
    assert isinstance(self._flags, ChromeFlags)

  @override
  def _extract_version(self) -> BrowserVersion:
    if path := self.path:
      self._is_local_build = helper.is_in_build_dir(path, self.platform)
    version_str = self.settings.browser_version
    if not version_str:
      version_str = self.platform.app_version(self.path)
    version = self.version_cls().parse(version_str)
    # Locally-built chrome versions should not have a channel
    if self.is_local_build:
      version = version.with_channel(BrowserVersionChannel.ANY)
    return version

  @override
  def _init_flags(self, settings: Settings) -> ChromeFlags:
    flags: Flags = settings.flags
    js_flags: Flags = settings.js_flags
    self._flags = self.default_flags(self.DEFAULT_FLAGS, self.version.major)
    self._init_version_flags()
    self._flags.update(flags)

    if not settings.extensions:
      self._flags.set("--disable-extensions")

    # Explicitly disable field-trials by default on all chrome flavours:
    # By default field-trials are disabled on non-Chrome branded builds, but
    # are auto-enabled on everything else. This gives very confusing results
    # when comparing local builds to official binaries.
    field_trial_flags: ChromeFlags = self._flags.field_trial_enable_flags
    if not field_trial_flags:
      logging.info("Disabling experiments/finch/field-trials for %s", self)
      for flag in ChromeFlags.FIELD_TRIAL_DISABLE_FLAGS:
        self._flags.set(flag)
    else:
      logging.warning("Running with field-trials or finch experiments.")

    self.js_flags.update(js_flags)
    self._maybe_disable_gpu_compositing()
    # Run early validation for conflicting command-line flags.
    self.validate_flags()
    return self._flags

  def _init_version_flags(self) -> None:
    for version_flag in VERSIONED_DEFAULT_FLAGS:
      if self.version in version_flag:
        self._flags.update(version_flag.flags)

  def _maybe_disable_gpu_compositing(self) -> None:
    # Chrome Remote Desktop provides no GPU and older chrome versions
    # don't handle this well.
    if self.version.major <= 92 and self.platform.is_remote_desktop:
      self.flags.set("--disable-gpu-compositing")
      self.flags.set("--no-sandbox")

  @override
  def validate_flags(self) -> None:
    super().validate_flags()
    self.flags.validate()

  @override
  def _setup_cache_dir(self) -> pth.AnyPath | None:
    # See documentation for more details:
    # https://chromium.googlesource.com/chromium/src/+/main/docs/user_data_dir.md
    # We only deal with the user-data-dir here and ignore the user-cache-dir.
    user_data_dir = self.settings.cache_dir
    if flag_user_data_dir := self._flags.get("--user-data-dir", None):
      if self.settings.profile_seed:
        raise ValueError("Conflicting profile_seed with --user-data-dir.")
      if user_data_dir and str(user_data_dir) != str(flag_user_data_dir):
        raise ValueError(
          "Conflicting cache_dir from "
          f"settings.cache_dir={str(user_data_dir)!r} and "
          f"--user-data-dir={str(flag_user_data_dir)!r}"
        )
      return pth.AnyPath(flag_user_data_dir)

    if user_data_dir:
      return user_data_dir

    if self.platform.is_android:
      # On Android, not all apps have permission to write to /data/local/tmp,
      # so we can't just use a temp dir for user data as on other platforms.
      # We can create a subdir in Chromium's default data dir, but that will
      # be erased by chromedriver on session start.
      # Another option is a folder on external storage, but access to external
      # storage can be slow and this affects Chromium performance.
      # So the only reliable thing for now is to keep Chromium using default
      # user data dir. Note that unless --keep-browser-cache is specified,
      # all user data is cleared by chromedriver before each browser session.
      return None

    # Using a temp-dir on macos also forces the user-cache-dir to be there.
    user_data_dir = self.platform.mkdtemp(prefix=f"{self.type_name()}_")
    if profile_seed := self.settings.profile_seed:
      try:
        self.platform.copy_dir(
          profile_seed,
          user_data_dir,
          symlinks=True,
          ignore_patterns=(
            "SingletonLock",
            "SingletonCookie",
            "SingletonSocket",
          ),
          ignore_dangling_symlinks=True,
          dirs_exist_ok=True,
        )
      except BaseException:
        self.platform.rm(user_data_dir, missing_ok=True, dir=True)
        raise
    return user_data_dir

  @property
  @override
  def profile_data_dir(self) -> pth.AnyPath | None:
    # On chromium-based browsers we can have two separate caching dirs:
    # - user-data-dir containing all profile data
    # - cache-dir containing profile independent caches
    # TODO: distinguish the two variants for chrome
    return self._cache_dir

  @property
  def is_headless(self) -> bool:
    return "--headless" in self._flags

  @property
  def chrome_log_file(self) -> pth.AnyPath:
    assert self.log_file, "Missing log file"
    return self.log_file.with_suffix(f".{self.type_name()}.log")

  @property
  @override
  def flags(self) -> ChromeFlags:
    assert isinstance(self._flags, ChromeFlags)
    return self._flags

  @property
  @override
  def js_flags(self) -> JSFlags:
    return self.flags.js_flags

  @property
  @override
  def features(self) -> ChromeFeatures:
    return self.flags.features

  @override
  def details_json(self) -> JsonDict:
    details: JsonDict = super().details_json()
    if self.log_file:
      log = details["log"]
      assert isinstance(log, dict)
      log[self.type_name()] = str(self.chrome_log_file)
      log["stdout"] = str(self.stdout_log_file)
    details["js_flags"] = tuple(self.js_flags)
    return details

  def _use_cdp_to_load_extensions(self) -> bool:
    """Whether the browser loads `_extension_paths` over CDP after startup,
    instead of using --load-extension."""
    return False

  def _process_extensions(self) -> dict[str, str]:
    assert not self._local_extension_tmp_dir, (
      "Local extension temp dir should be uninitialized, "
      f"but got {self._local_extension_tmp_dir}."
    )
    self._local_extension_tmp_dir = pth.LocalPath(self.host_platform.mkdtemp())

    load_extension: list[pth.AnyPath] = []
    extension_paths: list[pth.LocalPath] = []
    for extension in self.settings.extensions:
      unpacked = extension.get_unpacked(
        self.version.version_str,
        self._local_extension_tmp_dir,
        self.host_platform,
      )
      extension_paths.append(unpacked)
      load_extension.append(unpacked)

    if self.platform.is_remote:
      # Create a folder to load the extensions from on the remote device.
      assert not self._remote_extension_tmp_dir, (
        "Remote extension temp dir should bet uninitialized, "
        f"but got {self._local_extension_tmp_dir}."
      )
      self._remote_extension_tmp_dir = self.platform.mkdtemp()
      # Android needs executable permission on the temp folder.
      self.platform.chmod(self._remote_extension_tmp_dir, 0o755)

      # Push all the extensions to the device and update the paths we will pass
      # to Chrome.
      load_extension.clear()
      for extension_path in extension_paths:
        remote_path = self._remote_extension_tmp_dir / extension_path.name
        logging.info("Pushing extension to device: %s", extension_path)
        self.platform.push(extension_path, remote_path)
        load_extension.append(remote_path)
    self._extension_paths = tuple(load_extension)
    if self._use_cdp_to_load_extensions():
      return {}
    assert not any("," in str(e) for e in load_extension), (
      "comma in extension path"
    )
    load_extension_str = ",".join(str(e) for e in load_extension)

    return {
      "--load-extension": load_extension_str,
      "--disable-features": "DisableLoadExtensionCommandLineSwitch",
    }

  def _push_variations_test_seed(self, flags: ChromeFlags) -> None:
    """Push a local --variations-test-seed-path file to remote devices and
    rewrite the flag to point to the pushed copy."""
    if not self.platform.is_remote:
      return
    if not (seed_path_str := flags.get("--variations-test-seed-path")):
      return
    local_seed_path = pth.LocalPath(seed_path_str).expanduser()
    if not self.host_platform.is_file(local_seed_path):
      # Assume the path already refers to a file on the remote device.
      return
    if not self._remote_variations_seed_tmp_dir:
      self._remote_variations_seed_tmp_dir = self.platform.mkdtemp()
      # The browser runs as a different user and needs to read the seed.
      self.platform.chmod(self._remote_variations_seed_tmp_dir, 0o755)
    remote_seed_path = (
      self._remote_variations_seed_tmp_dir / local_seed_path.name
    )
    logging.info(
      "Pushing variations test seed: %s -> %s",
      local_seed_path,
      remote_seed_path,
    )
    self.platform.push(local_seed_path, remote_seed_path)
    # The host file might have restrictive permissions.
    self.platform.chmod(remote_seed_path, 0o644)
    flags.set(
      "--variations-test-seed-path",
      str(remote_seed_path),
      should_override=True,
    )

  @override
  def _get_browser_flags_for_session(
    self, session: BrowserSessionRunGroup
  ) -> tuple[str, ...]:
    js_flags_copy = self.js_flags.copy()
    js_flags_copy.update(session.extra_js_flags)

    flags_copy = self.flags.copy()
    flags_copy.update(session.extra_flags)
    flags_copy.update(self.network.extra_flags(self.attributes()))
    self._handle_viewport_flags(flags_copy)

    if "--allow-background-interventions" in flags_copy:
      value = flags_copy.get("--allow-background-interventions")
      assert value is None, (
        "The --allow-background-interventions flag should have no value, "
        f"but got {value}"
      )
      for flag in self.FLAGS_FOR_DISABLING_BACKGROUND_INTERVENTIONS:
        if flag in flags_copy:
          del flags_copy[flag]
    else:
      if not getattr(self, "_warned_about_background_interventions", False):
        logging.warning(
          "Disabling background interventions for chromium based browser. "
          "Tests that rely on correct tab discarding or prioritization "
          "behavior may not work as expected. Add "
          "--allow-background-interventions to bypass this."
        )
        self._warned_about_background_interventions = True
      flags_copy.update(self.FLAGS_FOR_DISABLING_BACKGROUND_INTERVENTIONS)

    if len(js_flags_copy):
      flags_copy["--js-flags"] = str(js_flags_copy)
    if user_data_dir := self.flags.get("--user-data-dir"):
      assert user_data_dir == str(self.cache_dir), (
        f"--user-data-dir path: {user_data_dir} was passed "
        f"but does not match cache-dir: {self.cache_dir}"
      )
    if self.cache_dir:
      flags_copy["--user-data-dir"] = str(self.cache_dir)
    if self.log_file:
      flags_copy.set("--enable-logging")
      flags_copy["--log-file"] = str(self.chrome_log_file)

    if self.settings.extensions:
      flags_copy.update(self._process_extensions())

    self._push_variations_test_seed(flags_copy)

    flags_copy = self._filter_flags_for_run(flags_copy)

    return tuple(flags_copy)

  def _handle_viewport_flags(self, flags: Flags) -> None:
    self._sync_viewport_flag(
      flags,
      "--start-fullscreen",
      self.viewport.is_fullscreen,
      Viewport.FULLSCREEN,
    )
    self._sync_viewport_flag(
      flags, "--start-maximized", self.viewport.is_maximized, Viewport.MAXIMIZED
    )
    self._sync_viewport_flag(
      flags, "--headless", self.viewport.is_headless, Viewport.HEADLESS
    )
    # M112 added --headless=new as replacement for --headless
    if (
      "--headless" in flags
      and (self.version.major >= self.MIN_HEADLESS_NEW_VERSION)
      and flags["--headless"] is None
    ):
      logging.info("Replacing --headless with --headless=new")
      flags.set("--headless", "new", should_override=True)

    if self.viewport.is_default:
      update_viewport = False
      width, height = self.viewport.size
      x, y = self.viewport.position
      if "--window-size" in flags:
        update_viewport = True
        width, height = map(int, flags["--window-size"].split(","))
      if "--window-position" in flags:
        update_viewport = True
        x, y = map(int, flags["--window-position"].split(","))
      if update_viewport:
        self.viewport = Viewport(width, height, x, y)
    if self.viewport.has_size:
      flags["--window-size"] = f"{self.viewport.width},{self.viewport.height}"
      flags["--window-position"] = f"{self.viewport.x},{self.viewport.y}"
    else:
      for flag in ("--window-position", "--window-size"):
        if flag in flags:
          flag_value = flags[flag]
          raise ValueError(
            f"Viewport {self.viewport} conflicts with flag {flag}={flag_value}"
          )

  def get_label_from_flags(self) -> str:
    return convert_flags_to_label(*self.flags, *self.js_flags)

  @override
  def get_renderer_pid(self) -> int | None:
    pid = self.js("return chrome?.benchmarking?.getRendererPid?.();")
    if pid is None:
      return None
    assert isinstance(pid, int)
    return pid

  @override
  def get_renderer_main_tid(self) -> int | None:
    tid = self.js("return chrome?.benchmarking?.getRendererMainTid?.();")
    if tid is None:
      return None
    assert isinstance(tid, int)
    return tid

  @override
  def quit(self) -> None:
    try:
      super().quit()
    finally:
      self._extension_paths = ()
      if self._local_extension_tmp_dir:
        self.host_platform.rm(self._local_extension_tmp_dir, dir=True)
        self._local_extension_tmp_dir = None
      if self._remote_extension_tmp_dir:
        self.platform.rm(self._remote_extension_tmp_dir, dir=True)
        self._remote_extension_tmp_dir = None
      if self._remote_variations_seed_tmp_dir:
        self.platform.rm(self._remote_variations_seed_tmp_dir, dir=True)
        self._remote_variations_seed_tmp_dir = None
