# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

from typing import TYPE_CHECKING, Final, Sequence, override

from crossbench import path as pth
from crossbench.action_runner.action.enums import WindowTarget
from crossbench.browsers.attributes import BrowserAttributes
from crossbench.browsers.chrome.chrome import Chrome
from crossbench.browsers.chrome.version import ChromeVersion

if TYPE_CHECKING:
  import datetime as dt

  from crossbench import plt
  from crossbench.runner.groups.session import BrowserSessionRunGroup

DEFAULT_DRY_RUN_VERSION: Final[str] = "130.0.0.0"


class DryRunChrome(Chrome):
  """Synthetic Chrome browser for --dry-run validation without a host binary."""

  @classmethod
  @override
  def default_path(cls, platform: plt.Platform | None = None) -> pth.LocalPath:
    del platform
    return pth.LocalPath("/dry-run").resolve()

  @classmethod
  @override
  def attributes(cls) -> BrowserAttributes:
    return super().attributes() | BrowserAttributes.WEBDRIVER

  @override
  def _resolve_binary(
    self, path: pth.AnyPath
  ) -> tuple[pth.AnyPath, pth.AnyPath]:
    if not path.is_absolute():
      path = pth.LocalPath("/dry-run") / path
    return path, path

  @override
  def _extract_version(self) -> ChromeVersion:
    version_str = self._settings.browser_version or DEFAULT_DRY_RUN_VERSION
    return ChromeVersion.parse(version_str)

  @override
  def _setup_cache_dir(self) -> pth.AnyPath | None:
    return None

  @override
  def _clear_cache(self, cache_dir: pth.AnyPath | None) -> None:
    del cache_dir
    self._cache_dir = None

  @override
  def validate(self) -> None:
    pass

  @override
  def start(
    self, session: BrowserSessionRunGroup, startup_urls: Sequence[str] = ()
  ) -> None:
    del session, startup_urls
    raise RuntimeError("DryRunChrome cannot be started outside --dry-run.")

  @override
  def js(
    self,
    script: str,
    timeout: dt.timedelta | None = None,
    arguments: Sequence[object] = (),
  ) -> object:
    del script, timeout, arguments
    raise RuntimeError("DryRunChrome cannot execute JS outside --dry-run.")

  @override
  def show_url(
    self, url: str, target: WindowTarget = WindowTarget.SELF
  ) -> None:
    del url, target
    raise RuntimeError("DryRunChrome cannot navigate outside --dry-run.")
