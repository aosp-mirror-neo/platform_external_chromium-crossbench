# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Patches to Crossbench classes that the Web Runner needs.

The page has no host machine next to the device: there is nothing that could
run a WPR server, WPR's `httparchive`, `java` or `bundletool`, and stdin is the
page's console.

TODO(upstream): These belong in `crossbench/plt` (`uninstall`, `install_apk`
and `install_apks` in `crossbench/plt/pyodide_adb.py`), in a dedicated
Crossbench platform CL.

`apply()` must run exactly once per interpreter, after the Crossbench sources
are mounted: this module imports Crossbench, and two of the patches wrap the
method they replace.
"""

import contextlib
import dataclasses
import gzip
import json
import logging
import re
import shlex
import tempfile
import zipfile
from typing import TYPE_CHECKING, Final, override

from crossbench import path as pth
from crossbench.benchmarks.web_power.wpr_helpers import WprBannerDismisser
from crossbench.browsers.chrome import downloader as chrome_downloader
from crossbench.cli.config import network as cb_network
from crossbench.helper import input_helper
from crossbench.plt import pyodide_adb

from . import runtime

if TYPE_CHECKING:
  import datetime as dt
  from collections.abc import Callable, Collection, Sequence

  from crossbench.network.base import Network
  from crossbench.plt.base import Platform

  type _CreateNetwork = Callable[[cb_network.NetworkConfig, Platform], Network]
  type _InstallArchive = Callable[
    [chrome_downloader.ChromeDownloaderAndroid, pth.LocalPath], None
  ]

_KNOWN_ABIS: Final[frozenset[str]] = frozenset(
  {
    "arm64_v8a",
    "armeabi_v7a",
    "armeabi",
    "x86_64",
    "x86",
    "riscv64",
  }
)
_DENSITY_DPI: Final[dict[str, int]] = {
  "ldpi": 120,
  "mdpi": 160,
  "tvdpi": 213,
  "hdpi": 240,
  "xhdpi": 320,
  "xxhdpi": 480,
  "xxxhdpi": 640,
}
_LANGUAGE_RE: Final[re.Pattern[str]] = re.compile(
  r"^[a-z]{2,3}(?:_r[a-z]{2})?$", re.IGNORECASE
)
_ALL_MODULES: Final[str] = "_ALL_"
# The modules installed if installing every module of a bundle fails.
_CORE_MODULES: Final[str] = "base,chrome"
_REMOTE_INSTALL_DIR: Final[str] = "/data/local/tmp/_cb_apk_install"
_COPY_CHUNK_BYTES: Final[int] = 1024 * 1024

_DEFAULT_ABI_LIST: Final[str] = "arm64-v8a"
_DEFAULT_ABI: Final[str] = "arm64_v8a"
_DEFAULT_DPI: Final[int] = 420
_DEFAULT_LOCALE: Final[str] = "en-US"
_DEFAULT_LANGUAGE: Final[str] = "en"


def wrap_create_network(original: _CreateNetwork) -> _CreateNetwork:
  """Makes replay networks run their WPR server on the device.

  On a desktop Crossbench runs WPR on the host by default and forwards the
  device's ports to it. The page has no host that could run a server, so the
  only option is the one LoadLine's network config already asks for with
  `run_on_device`. Benchmarks such as Web Power build their network config
  themselves and do not accept one, hence the override here.
  """

  def create_network(
    self: cb_network.NetworkConfig, browser_platform: Platform
  ) -> Network:
    config = self
    if (
      self.type is cb_network.NetworkType.WPR
      and not self.run_on_device
      and not self.wpr_ethernet_mode
      and browser_platform.is_remote
    ):
      config = dataclasses.replace(self, run_on_device=True)
    return original(config, browser_platform)

  return create_network


def _pick_closest_density(densities: Collection[str], device_dpi: int) -> str:
  """Prefers the lowest density at or above the device's, else the highest."""
  higher = sorted(
    (_DENSITY_DPI[d], d) for d in densities if _DENSITY_DPI[d] >= device_dpi
  )
  if higher:
    return higher[0][1]
  lower = sorted((_DENSITY_DPI[d], d) for d in densities)
  return lower[-1][1]


def _pick_abi(
  available: Collection[str], primary_abi: str, supported_abis: Sequence[str]
) -> str | None:
  if not available:
    return None
  if primary_abi in available:
    return primary_abi
  for candidate in supported_abis:
    if candidate in available:
      return candidate
  return None


def _wanted_modules(modules: str | None) -> set[str] | None:
  """Parses a comma-separated module list; None stands for every module."""
  if not modules or modules == _ALL_MODULES:
    return None
  return {"base"} | {m.strip() for m in modules.split(",") if m.strip()}


def _group_splits_by_module(
  splits: Sequence[str], wanted_modules: set[str] | None
) -> dict[str, list[tuple[str, str]]]:
  """Maps each module to its `(entry, dimension)` pairs.

  A split is named `<module>-<dimension>.apk`, where the dimension is
  `master`, an ABI, a screen density or a language, optionally followed by
  `_<number>`.
  """
  by_module: dict[str, list[tuple[str, str]]] = {}
  for entry in splits:
    stem = pth.AnyPosixPath(entry).name[: -len(".apk")]
    if "-" not in stem:
      continue
    module, raw_dimension = stem.rsplit("-", 1)
    if wanted_modules is not None and module not in wanted_modules:
      continue
    dimension = re.sub(r"_\d+$", "", raw_dimension)
    by_module.setdefault(module, []).append((entry, dimension))
  return by_module


def _select_module_splits(
  items: Sequence[tuple[str, str]],
  primary_abi: str,
  supported_abis: Sequence[str],
  device_dpi: int,
  wanted_langs: Collection[str],
) -> list[str]:
  abis = {dim for _, dim in items if dim in _KNOWN_ABIS}
  chosen_abi = _pick_abi(abis, primary_abi, supported_abis)
  densities = {dim for _, dim in items if dim in _DENSITY_DPI}
  chosen_density = None
  if densities:
    chosen_density = _pick_closest_density(densities, device_dpi)

  selected = []
  for entry, dimension in sorted(items):
    if dimension == "master":
      selected.append(entry)
    elif dimension in _KNOWN_ABIS:
      if dimension == chosen_abi:
        selected.append(entry)
    elif dimension in _DENSITY_DPI:
      if dimension == chosen_density:
        selected.append(entry)
    elif _LANGUAGE_RE.fullmatch(dimension):
      if dimension.split("_")[0].lower() in wanted_langs:
        selected.append(entry)
  return selected


def select_apks_entries(
  names: Sequence[str],
  primary_abi: str,
  supported_abis: Sequence[str],
  device_dpi: int,
  wanted_langs: Collection[str],
  modules: str | None = None,
) -> list[str]:
  """Picks the entries of an `.apks` bundle to install on a device.

  This is what `bundletool install-apks` decides on a desktop. A universal
  or standalone APK wins if the bundle has one; otherwise the splits matching
  the device's ABI, screen density and languages are chosen per module.
  """
  apk_names = [n for n in names if n.endswith(".apk")]
  if "universal.apk" in apk_names:
    return ["universal.apk"]

  standalones = [n for n in apk_names if n.startswith("standalones/")]
  if standalones:
    abi_matches = [n for n in standalones if primary_abi in n] or standalones
    return [sorted(abi_matches)[0]]

  splits = [n for n in apk_names if n.startswith("splits/")]
  if not splits:
    if len(apk_names) == 1:
      return apk_names
    raise ValueError(
      f"No installable APK entries found in archive: {names[:10]}"
    )

  by_module = _group_splits_by_module(splits, _wanted_modules(modules))
  selected = []
  for module in sorted(by_module):
    selected.extend(
      _select_module_splits(
        by_module[module],
        primary_abi,
        supported_abis,
        device_dpi,
        wanted_langs,
      )
    )
  if not selected:
    raise ValueError("No matching split APKs selected from .apks bundle.")
  return selected


def _pm_install_session(
  adb: pyodide_adb.PyodideAdb,
  local_apks: Sequence[tuple[str, pth.LocalPath]],
  allow_downgrade: bool = False,
  grant_permissions: bool = False,
) -> None:
  """Installs `(name, local file)` pairs as one `pm` install session.

  The session always replaces a package that is already installed.
  """
  adb.shell("rm", "-rf", _REMOTE_INSTALL_DIR, check=False)
  adb.shell("mkdir", "-p", _REMOTE_INSTALL_DIR)

  create_args = ["pm", "install-create", "-r"]
  if allow_downgrade:
    create_args.append("-d")
  if grant_permissions:
    create_args.append("-g")
  create_out = adb.shell_stdout(*create_args).strip()
  match = re.search(r"\[(\d+)\]", create_out)
  if not match:
    adb.shell("rm", "-rf", _REMOTE_INSTALL_DIR, check=False)
    raise RuntimeError(f"pm install-create failed: {create_out}")
  session_id = match.group(1)

  try:
    for index, (entry_name, local_path) in enumerate(local_apks):
      _pm_install_write(adb, session_id, index, entry_name, local_path)
    commit_out = adb.shell_stdout("pm", "install-commit", session_id).strip()
    if not commit_out.startswith("Success"):
      raise RuntimeError(f"pm install-commit failed: {commit_out}")
  except Exception:
    adb.shell("pm", "install-abandon", session_id, check=False)
    raise
  finally:
    adb.shell("rm", "-rf", _REMOTE_INSTALL_DIR, check=False)


def _pm_install_write(
  adb: pyodide_adb.PyodideAdb,
  session_id: str,
  index: int,
  entry_name: str,
  local_path: pth.LocalPath,
) -> None:
  """Pushes one APK to the device and streams it into the session."""
  size_bytes = local_path.stat().st_size
  remote_file = f"{_REMOTE_INSTALL_DIR}/part_{index}.apk"
  safe_name = re.sub(
    r"[^A-Za-z0-9._-]",
    "_",
    f"{index}_{pth.AnyPosixPath(entry_name).name}",
  )
  adb.push(local_path, adb.path(remote_file))
  write_cmd = (
    f"pm install-write -S {size_bytes} {session_id} "
    f"{shlex.quote(safe_name)} - < "
    f"{shlex.quote(remote_file)}"
  )
  write_out = adb.shell_stdout(write_cmd, shell=True).strip()  # noqa: S604
  adb.shell("rm", "-f", remote_file, check=False)
  if not write_out.startswith("Success"):
    raise RuntimeError(f"pm install-write failed for {entry_name}: {write_out}")


def _uninstall(
  self: pyodide_adb.PyodideAdb, package_name: str, missing_ok: bool = False
) -> None:
  if not package_name:
    raise ValueError("Got empty package name")
  out = self.shell_stdout("pm", "uninstall", package_name, check=False).strip()
  if not out.startswith("Success") and not missing_ok:
    raise RuntimeError(f"Could not uninstall {package_name}: {out}")


def _install_apk(
  self: pyodide_adb.PyodideAdb,
  apk: pth.AnyPath,
  allow_downgrade: bool = False,
  replace: bool = False,
  grant_permissions: bool = False,
) -> None:
  # An install session replaces an installed package whether asked to or
  # not.
  del replace
  local_apk = self._host_platform.local_path(apk)
  if not self._host_platform.exists(local_apk):
    raise ValueError(f"APK {apk} does not exist.")
  logging.info("Installing APK %s onto device...", local_apk.name)
  _pm_install_session(
    self,
    [(local_apk.name, local_apk)],
    allow_downgrade,
    grant_permissions,
  )


@dataclasses.dataclass(frozen=True)
class _DeviceTraits:
  """What decides which splits of an `.apks` bundle fit a device."""

  primary_abi: str
  supported_abis: list[str]
  dpi: int
  languages: set[str]


def _device_traits(adb: pyodide_adb.PyodideAdb) -> _DeviceTraits:
  abi_list = (
    adb.getprop("ro.product.cpu.abilist")
    or adb.getprop("ro.product.cpu.abi")
    or _DEFAULT_ABI_LIST
  )
  supported_abis = [
    abi.strip().replace("-", "_") for abi in abi_list.split(",") if abi.strip()
  ]
  primary_abi = supported_abis[0] if supported_abis else _DEFAULT_ABI
  density = adb.getprop("ro.sf.lcd_density") or str(_DEFAULT_DPI)
  locale = (
    adb.getprop("persist.sys.locale")
    or adb.getprop("ro.product.locale")
    or _DEFAULT_LOCALE
  )
  primary_language = (
    re.split(r"[-_]", locale.strip())[0].lower() or _DEFAULT_LANGUAGE
  )
  return _DeviceTraits(
    primary_abi=primary_abi,
    supported_abis=supported_abis,
    dpi=int(density) if density.isdigit() else _DEFAULT_DPI,
    languages={_DEFAULT_LANGUAGE, primary_language},
  )


def _extract_and_install_apks(
  adb: pyodide_adb.PyodideAdb,
  local_apks: pth.LocalPath,
  device: _DeviceTraits,
  modules: str | None,
  allow_downgrade: bool,
) -> None:
  with zipfile.ZipFile(str(local_apks), "r") as bundle:
    chosen = select_apks_entries(
      bundle.namelist(),
      device.primary_abi,
      device.supported_abis,
      device.dpi,
      device.languages,
      modules,
    )
    logging.info(
      "Installing %d split APK(s) from %s...", len(chosen), local_apks.name
    )
    with tempfile.TemporaryDirectory(prefix="cb_apks_") as tmp_dir:
      pairs = []
      for index, member in enumerate(chosen):
        extracted = pth.LocalPath(tmp_dir) / f"{index}.apk"
        with bundle.open(member) as src, extracted.open("wb") as dst:
          while chunk := src.read(_COPY_CHUNK_BYTES):
            dst.write(chunk)
        pairs.append(
          (
            pth.AnyPosixPath(member).name,
            adb._host_platform.local_path(extracted),  # noqa: SLF001
          )
        )
      _pm_install_session(adb, pairs, allow_downgrade)


def _install_apks(
  self: pyodide_adb.PyodideAdb,
  apks: pth.AnyPath,
  allow_downgrade: bool = False,
  modules: str | None = None,
) -> None:
  local_apks = self._host_platform.local_path(apks)
  if not self._host_platform.exists(local_apks):
    raise ValueError(f"APKS {apks} does not exist.")
  device = _device_traits(self)
  try:
    _extract_and_install_apks(
      self, local_apks, device, modules, allow_downgrade
    )
  except RuntimeError as first_error:
    if modules not in (None, _ALL_MODULES):
      raise
    logging.warning(
      "Full-module install failed (%s); retrying core base,chrome splits...",
      first_error,
    )
    _extract_and_install_apks(
      self, local_apks, device, _CORE_MODULES, allow_downgrade
    )


def wrap_install_archive(original: _InstallArchive) -> _InstallArchive:
  """Deletes downloaded browser archives once they are installed.

  The archives live in Pyodide's in-memory file system, so keeping them
  around would keep holding the page's memory.
  """

  def install_and_clean_up(
    self: chrome_downloader.ChromeDownloaderAndroid,
    archive_path: pth.LocalPath,
  ) -> None:
    try:
      original(self, archive_path)
    finally:
      for path in (
        archive_path,
        archive_path.with_suffix(self.LIBRARY_ARCHIVE_SUFFIX),
      ):
        with contextlib.suppress(OSError):
          if path.exists():
            path.unlink()

  return install_and_clean_up


def _input_with_timeout(
  self: input_helper.StdinCoordinator,
  timeout: dt.timedelta = input_helper._DEFAULT_TIMEOUT,  # noqa: SLF001
) -> str | None:
  """Reads a line from the page's console instead of from `sys.stdin`."""
  del self
  timeout_ms = int(max(0.0, timeout.total_seconds()) * 1000)
  return runtime.read_stdin("", timeout_ms)


class _PageWprBannerDismisser(WprBannerDismisser):
  """Reads a WPR archive's metadata without WPR's `httparchive` tool."""

  @classmethod
  @override
  def read_metadata(
    cls, host_platform: Platform, archive_path: pth.LocalPath
  ) -> str:
    del host_platform
    # A WPR archive is a gzipped JSON object; see the Archive struct in
    # third_party/webpagereplay/src/webpagereplay/archive.go.
    with gzip.open(archive_path, "rt", encoding="utf-8") as f:
      return json.load(f).get("Metadata", "")


def _run_wpr_on_device() -> None:
  config_cls = cb_network.NetworkConfig
  # pyrefly: ignore[bad-assignment]
  config_cls.create_network = wrap_create_network(config_cls.create_network)


def _install_packages_with_pm() -> None:
  adb_cls = pyodide_adb.PyodideAdb
  adb_cls.uninstall = _uninstall
  adb_cls.install_apk = _install_apk
  adb_cls.install_apks = _install_apks


def _clean_up_installed_archives() -> None:
  downloader_cls = chrome_downloader.ChromeDownloaderAndroid
  # pyrefly: ignore[bad-assignment]
  downloader_cls._install_archive = wrap_install_archive(  # noqa: SLF001
    downloader_cls._install_archive  # noqa: SLF001
  )


def _read_wpr_metadata_in_python() -> None:
  WprBannerDismisser.read_metadata = _PageWprBannerDismisser.read_metadata


def _read_stdin_from_console() -> None:
  input_helper.StdinCoordinator.input_with_timeout = _input_with_timeout
  input_helper.PosixStdinCoordinator.input_with_timeout = _input_with_timeout


def apply() -> None:
  """Applies every patch. Call exactly once; see the module docstring."""
  _run_wpr_on_device()
  _install_packages_with_pm()
  _clean_up_installed_archives()
  _read_wpr_metadata_in_python()
  _read_stdin_from_console()
