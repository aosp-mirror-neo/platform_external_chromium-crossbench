# Copyright 2023 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import logging
import os
import plistlib
import re
import shutil
import stat
import tempfile
import zipfile
from typing import (
  TYPE_CHECKING,
  ClassVar,
  Final,
  Iterable,
  NamedTuple,
  override,
)

from crossbench import path as pth
from crossbench.browsers.version import BrowserVersion, UnknownBrowserVersion
from crossbench.cli.ui import ui
from crossbench.plt.bin import Binaries

if TYPE_CHECKING:
  from crossbench.plt.base import Platform


class ArchiveUrlCandidate(NamedTuple):
  version: BrowserVersion
  url: str | None = None


class IncompatibleVersionError(ValueError):
  pass


class Downloader(abc.ABC):
  ARCHIVE_SUFFIX: ClassVar[str] = ""
  ANY_MARKER: Final = 9999
  APP_VERSION_RE: ClassVar[re.Pattern] = re.compile(r"(?P<version>[\d\.ab]+)")

  @classmethod
  @abc.abstractmethod
  def name(cls) -> str:
    pass

  @classmethod
  @abc.abstractmethod
  def _get_loader_cls(
    cls, browser_platform: Platform
  ) -> type[Downloader] | None:
    pass

  @classmethod
  def is_valid(
    cls, path_or_identifier: pth.AnyPathLike, browser_platform: Platform
  ) -> bool:
    if loader_cls := cls._get_loader_cls(browser_platform):
      return loader_cls.is_valid(path_or_identifier, browser_platform)
    return False

  @classmethod
  @abc.abstractmethod
  def is_valid_version(cls, path_or_identifier: str) -> bool:
    pass

  @classmethod
  def load(
    cls,
    archive_path_or_version_identifier: str | pth.LocalPath,
    browser_platform: Platform,
    reinstall: bool = False,
  ) -> pth.AnyPath:
    logging.debug(
      "Downloading chrome %s binary for %s",
      archive_path_or_version_identifier,
      browser_platform,
    )
    loader_cls: type[Downloader] | None = cls._get_loader_cls(browser_platform)
    if not loader_cls:
      raise ValueError(
        f"Downloading {cls.name()} is not supported "
        f"on {browser_platform.name} {browser_platform.machine}"
      )
    loader: Downloader = loader_cls(
      archive_path_or_version_identifier, "", "", browser_platform, reinstall
    )
    return loader.app_path

  def __init__(
    self,
    archive_path_or_version_identifier: str | pth.LocalPath,
    browser_type: str,
    platform_name: str,
    browser_platform: Platform,
    reinstall: bool = False,
  ) -> None:
    assert browser_type, "Missing browser_type"
    self._browser_type: Final[str] = browser_type
    self._browser_platform: Final[Platform] = browser_platform
    self._platform_name: str = platform_name
    assert platform_name, "Missing platform_name"
    self._reinstall: Final[bool] = reinstall
    self._archive_url: str = ""
    self._archive_path: pth.LocalPath = pth.LocalPath()
    self._out_dir: pth.LocalPath = self.host_platform.local_cache_dir(
      "browser_bin"
    )
    self._archive_dir: Final[pth.LocalPath] = (
      self.host_platform.local_cache_dir("browser_archive")
    )
    self._archive_dir.mkdir(parents=True, exist_ok=True)
    self._requested_version: BrowserVersion = UnknownBrowserVersion()
    with ui.spinner(title="BROWSER: ") as spinner:
      self._spinner: Final = spinner
      self._app_path: Final[pth.AnyPath] = self.find(
        archive_path_or_version_identifier
      )
    self._validate()

  def info(self, message: str) -> None:
    self._spinner.write(message)

  def find(
    self, archive_path_or_version_identifier: str | pth.LocalPath
  ) -> pth.AnyPath:
    version_value = os.fspath(archive_path_or_version_identifier)
    if self.is_valid_version(version_value):
      self._requested_version = self._parse_version(version_value)
      self._pre_check(self.requested_version)
      self._spinner.title = f"BROWSER {self.requested_version}: "
      return self._load_from_version()

    self._archive_path = pth.LocalPath(archive_path_or_version_identifier)
    self._pre_check()
    if not archive_path_or_version_identifier or (
      not self._archive_path.exists()
    ):
      raise ValueError(
        f"{self._browser_type} archive does not exist: {self._archive_path}"
      )
    return self._load_from_archive()

  def _validate(self) -> None:
    assert self._app_path != pth.AnyPath(), "Did not set app_path"
    assert self._is_app_installed(self._app_path), (
      f"Could not extract {self._browser_type}  binary: {self._app_path}"
    )
    self.info(f"Extracted app: {self._app_path}")

  @property
  def app_path(self) -> pth.AnyPath:
    assert self._is_app_installed(self._app_path), "Could not download browser"
    return self._app_path

  @property
  def host_platform(self) -> Platform:
    return self._browser_platform.host_platform

  @property
  def requested_version(self) -> BrowserVersion:
    return self._requested_version

  def _pre_check(self, requested_version: BrowserVersion | None = None) -> None:
    del requested_version

  def _is_app_installed(self, app_path: pth.AnyPath) -> bool:
    return self._browser_platform.search_app(app_path) is not None

  def _find_matching_installed_version(self) -> pth.AnyPath | None:
    app_path: pth.AnyPath = self._installed_app_path()
    if app_path.parts and self._is_app_installed(app_path):
      return app_path
    return None

  def _create_archive_path(self, version: BrowserVersion) -> pth.LocalPath:
    version_name = str(version).replace(" ", "_")
    return self._archive_dir / (f"{version_name}{self.ARCHIVE_SUFFIX}")

  def _load_from_version(self) -> pth.AnyPath:
    self._archive_path = self._create_archive_path(self.requested_version)
    if not self._reinstall and (
      app_path := self._find_matching_installed_version()
    ):
      if cached_version := self._validate_installed(app_path):
        self.info(f"CACHED: {cached_version} {app_path}")
        return app_path

    self._requested_version_validation()
    if not self._try_download_version_archive():
      self.info(f"CACHED DOWNLOAD: {self._archive_path}")
    self._install_archive(self._archive_path)
    return self._installed_app_path()

  def _try_download_version_archive(self) -> bool:
    if self._archive_path.exists():
      return False
    self.info("Finding archive URL")
    archive_version, archive_url = self._find_archive_url()
    if not archive_url:
      raise ValueError(
        f"Could not find matching version for {self.requested_version}"
      )
    self._archive_url = archive_url
    self._archive_path = self._create_archive_path(archive_version)
    if self._archive_path.exists():
      return False
    self.info(f"DOWNLOADING {self._archive_url}")
    with tempfile.TemporaryDirectory(prefix="cb_download_") as tmp_dir_name:
      tmp_dir = pth.LocalPath(tmp_dir_name)
      self._download_archive(self._archive_url, tmp_dir)
    return True

  @abc.abstractmethod
  def _requested_version_validation(self) -> None:
    pass

  def _load_from_archive(self) -> pth.AnyPath:
    assert not self.requested_version.is_complete
    assert self._archive_path.exists(), (
      f"Archive does not exist: {self._archive_path}"
    )
    self.info(f"EXTRACTING ARCHIVE: {self._archive_path}")
    original_out_dir = self._out_dir
    with tempfile.TemporaryDirectory(
      prefix="cb_extract_", dir=original_out_dir
    ) as tmpdir:
      # Extract input archive to temp dir for version extraction.
      self._out_dir = pth.LocalPath(tmpdir)
      temp_extracted_path = self._extract_unknown_version_archive()
      self._out_dir = original_out_dir
      # Install temporary extracted version
      versioned_path = self._extracted_path()
      app_path = self._installed_app_path()
      if self._is_app_installed(app_path):
        cached_version = self._validate_installed(app_path)
        self.info(f"CACHED: {cached_version} {app_path}")
      else:
        assert not versioned_path.exists(), f"Cannot override {versioned_path}"
        temp_extracted_path.rename(versioned_path)
    return app_path

  def _extract_unknown_version_archive(self) -> pth.LocalPath:
    assert self.requested_version.is_unknown
    temp_extracted_path = self._extracted_path()
    self._install_archive(self._archive_path)
    tmp_app_path: pth.AnyPath = self._installed_app_path()
    logging.debug("Parsing browser version: %s", tmp_app_path)
    assert self._is_app_installed(tmp_app_path), (
      f"Extraction failed, app does not exist: {tmp_app_path}"
    )
    full_version_string = self._browser_platform.app_version(tmp_app_path)
    self._requested_version = self._parse_version(full_version_string)
    return temp_extracted_path

  @abc.abstractmethod
  def _parse_version(self, version_identifier: str) -> BrowserVersion:
    pass

  def _extracted_path(self) -> pth.LocalPath:
    # TODO: support local vs remote
    return self._out_dir / str(self.requested_version).replace(" ", "_")

  @abc.abstractmethod
  def _installed_app_path(self) -> pth.AnyPath:
    pass

  def _installed_app_version(self, app_path: pth.AnyPath) -> BrowserVersion:
    raw_version = self._browser_platform.app_version(app_path)
    return self._parse_version(raw_version)

  def _validate_installed(self, app_path: pth.AnyPath) -> BrowserVersion:
    cached_version: BrowserVersion = self._installed_app_version(app_path)
    msg: str = ""
    requested_version: BrowserVersion = self.requested_version
    expected_version_str: str = str(requested_version)
    if requested_version.is_complete:
      if requested_version.contains(cached_version):
        return cached_version
      msg = (
        f"Previously downloaded browser at {app_path} "
        "might have been auto-updated.\n"
      )
    else:
      logging.debug("Validating installed milestone %s", requested_version)
      latest_milestone_version = self._find_archive_url().version
      if cached_version == latest_milestone_version:
        return cached_version
      msg = (
        f"Previously downloaded browser at {app_path} "
        f"does not match latest milestone {requested_version} "
        f"version: {latest_milestone_version}.\n"
      )
      expected_version_str = f"{requested_version}/{latest_milestone_version}"
    msg += (
      "Please delete the old version and re-install/-download it.\n"
      f"Expected: {expected_version_str} Got: {cached_version}"
    )
    logging.debug(msg)
    raise IncompatibleVersionError(msg)

  @abc.abstractmethod
  def _find_archive_url(self) -> ArchiveUrlCandidate:
    pass

  @abc.abstractmethod
  def _archive_urls(
    self, folder_url: str, version: BrowserVersion
  ) -> Iterable[ArchiveUrlCandidate]:
    pass

  @abc.abstractmethod
  def _download_archive(self, archive_url: str, tmp_dir: pth.LocalPath) -> None:
    pass

  @abc.abstractmethod
  def _install_archive(self, archive_path: pth.LocalPath) -> None:
    pass


class ArchiveHelper(abc.ABC):
  @classmethod
  def extract(
    cls,
    platform: Platform,
    archive_path: pth.LocalPath,
    dest_path: pth.LocalPath,
  ) -> pth.LocalPath:
    return cls(platform, archive_path, dest_path).run()

  def __init__(
    self,
    platform: Platform,
    archive_path: pth.LocalPath,
    dest_path: pth.LocalPath,
  ) -> None:
    self._platform: Final[Platform] = platform
    self._archive_path: Final[pth.LocalPath] = archive_path
    self._dest_path: Final[pth.LocalPath] = dest_path

  def run(self) -> pth.LocalPath:
    self._extract()
    if not self._platform.exists(self._dest_path):
      raise ValueError(f"Could not extract archive to {self._dest_path}")
    return self._dest_path

  @abc.abstractmethod
  def _extract(self) -> None:
    pass


class RPMArchiveHelper(ArchiveHelper):
  @override
  def _extract(self) -> None:
    platform = self._platform
    assert not platform.exists(self._dest_path), (
      f"{self._dest_path} already exists."
    )
    rpm2archive = Binaries.RPM2ARCHIVE.search(platform)
    tar = Binaries.TAR.search(platform)
    if rpm2archive and tar:
      self._extract_with_rpm2archive(rpm2archive, tar)
      return
    self._extract_with_rpm2cpio()

  def _extract_with_rpm2archive(
    self, rpm2archive: pth.AnyPath, tar: pth.AnyPath
  ) -> None:
    platform = self._platform
    tar_file = self._archive_path.with_suffix(".tar")
    assert not platform.exists(tar_file), f"{tar_file} already exists."
    platform.mkdir(self._archive_path.parent)
    try:
      with (
        self._archive_path.open("rb") as rpm_f,
        tar_file.open("wb") as tar_f,
      ):
        # Pass "-" to stream from stdin to stdout across RPM 4.17+ versions
        # (older rpm2archive writes a .tar/.tgz file next to filename args).
        platform.sh(
          rpm2archive, "--nocompression", "-", stdin=rpm_f, stdout=tar_f
        )
      assert platform.is_file(tar_file), (
        f"Could not extract archive: {self._archive_path}"
      )
      platform.mkdir(self._dest_path)
      try:
        platform.sh(
          tar, "--extract", "--directory", self._dest_path, "--file", tar_file
        )
      except Exception:
        platform.rm(self._dest_path, dir=True, missing_ok=True)
        raise
      if platform.is_dir(self._dest_path) and not any(
        platform.iterdir(self._dest_path)
      ):
        platform.rm(self._dest_path, dir=True, missing_ok=True)
    finally:
      platform.rm(tar_file, missing_ok=True)

  def _extract_with_rpm2cpio(self) -> None:
    platform = self._platform
    rpm2cpio = Binaries.RPM2CPIO.search(platform)
    assert rpm2cpio, "Need rpm2archive or rpm2cpio to extract .rpm archive"
    cpio = Binaries.CPIO.search(platform)
    assert cpio, "Need cpio to extract downloaded .rpm archive"
    cpio_file = self._archive_path.with_suffix(".cpio")
    assert not platform.exists(cpio_file), f"{cpio_file} already exists."
    platform.mkdir(self._archive_path.parent)
    try:
      with cpio_file.open("wb") as f:
        platform.sh(rpm2cpio, self._archive_path, stdout=f)
      assert platform.is_file(cpio_file), (
        f"Could not extract archive: {self._archive_path}"
      )
      try:
        with cpio_file.open("rb") as f:
          platform.sh(
            cpio,
            "--extract",
            "--directory",
            self._dest_path,
            "--make-directories",
            stdin=f,
          )
      except Exception:
        platform.rm(self._dest_path, dir=True, missing_ok=True)
        raise
    finally:
      platform.rm(cpio_file, missing_ok=True)


class DMGArchiveHelper(ArchiveHelper):
  @override
  def _extract(self) -> None:
    platform = self._platform
    assert platform.is_macos, "DMG are only supported on macOS."
    assert not platform.is_remote, "Remote platform not supported yet"
    result = platform.sh_stdout(
      "hdiutil", "attach", "-plist", self._archive_path
    ).strip()
    data = plistlib.loads(str.encode(result))
    dmg_path: pth.LocalPath | None = None
    for item in data["system-entities"]:
      if mount_point := item.get("mount-point"):
        dmg_path = pth.LocalPath(mount_point)
        if platform.exists(dmg_path):
          break
    if not dmg_path:
      raise ValueError("Could not mount downloaded disk image")
    apps = list(dmg_path.glob("*.app"))
    assert len(apps) == 1, "Mounted disk image contains more than 1 app"
    app = apps[0]
    try:
      logging.info("COPYING BROWSER src=%s dst=%s", app, self._dest_path)
      shutil.copytree(
        os.fspath(app),
        os.fspath(self._dest_path),
        symlinks=True,
        dirs_exist_ok=False,
      )
    finally:
      platform.sh("hdiutil", "detach", dmg_path)


class ZipArchiveHelper(ArchiveHelper):
  """Extracts zip archives while preserving POSIX executable bits and
  symlinks, which zipfile.ZipFile.extractall() silently drops."""

  # Zip archives created on POSIX systems store the entry's st_mode (file type
  # and permission bits) in the upper 16 bits of ZipInfo.external_attr. The
  # lower 16 bits hold MS-DOS attributes.
  UNIX_MODE_SHIFT: Final[int] = 16
  # Common POSIX st_mode values for zip entries.
  FILE_MODE: Final[int] = stat.S_IFREG | 0o644
  EXECUTABLE_MODE: Final[int] = stat.S_IFREG | 0o755
  SYMLINK_MODE: Final[int] = stat.S_IFLNK | 0o777

  @classmethod
  def unix_mode(cls, info: zipfile.ZipInfo) -> int:
    return info.external_attr >> cls.UNIX_MODE_SHIFT

  @classmethod
  def create_zip_info(cls, filename: str, unix_mode: int) -> zipfile.ZipInfo:
    """Create a ZipInfo entry with the given POSIX st_mode, e.g.
    EXECUTABLE_MODE or SYMLINK_MODE."""
    info = zipfile.ZipInfo(filename)
    info.external_attr = unix_mode << cls.UNIX_MODE_SHIFT
    return info

  @classmethod
  @override
  def extract(
    cls,
    platform: Platform,
    archive_path: pth.LocalPath,
    dest_path: pth.LocalPath,
    archive_subpath: pth.LocalPath | None = None,
  ) -> pth.LocalPath:
    return cls(platform, archive_path, dest_path, archive_subpath).run()

  def __init__(
    self,
    platform: Platform,
    archive_path: pth.LocalPath,
    dest_path: pth.LocalPath,
    archive_subpath: pth.LocalPath | None = None,
  ) -> None:
    super().__init__(platform, archive_path, dest_path)
    self._archive_subpath: Final[pth.LocalPath | None] = self._validate_subpath(
      archive_subpath
    )

  @classmethod
  def _validate_subpath(
    cls, archive_subpath: pth.LocalPath | None
  ) -> pth.LocalPath | None:
    if archive_subpath is None:
      return None
    if (
      archive_subpath.is_absolute()
      or bool(archive_subpath.anchor)
      or not archive_subpath.parts
      or ".." in archive_subpath.parts
    ):
      raise ValueError(f"Invalid archive subpath: {archive_subpath}")
    return archive_subpath

  @override
  def _extract(self) -> None:
    assert not self._platform.exists(self._dest_path), (
      f"{self._dest_path} already exists."
    )
    self._platform.mkdir(self._dest_path.parent)
    if not self._archive_subpath:
      self._extract_zip(self._dest_path)
    else:
      self._extract_zip_subpath(self._archive_subpath)

  def _extract_zip_subpath(self, archive_subpath: pth.LocalPath) -> None:
    with self._platform.TemporaryDirectory(
      prefix="cb_zip_", dir=self._dest_path.parent
    ) as tmp_dir:
      local_tmp_dir = self._platform.local_path(tmp_dir)
      self._extract_zip(local_tmp_dir)
      src_path = local_tmp_dir / archive_subpath
      if not self._platform.exists(src_path):
        raise ValueError(
          f"Expected {archive_subpath} in {self._archive_path}, "
          f"but {src_path} does not exist."
        )
      self._platform.rename(src_path, self._dest_path)

  def _extract_zip(self, extract_dir: pth.LocalPath) -> None:
    self._platform.mkdir(extract_dir)
    # Resolve once so that all entry paths below can be checked lexically.
    extract_dir = extract_dir.resolve()
    with zipfile.ZipFile(self._archive_path, "r") as zip_file:
      for info in zip_file.infolist():
        self._extract_zip_info(zip_file, info, extract_dir)

  def _extract_zip_info(
    self,
    zip_file: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    extract_dir: pth.LocalPath,
  ) -> None:
    target_path = (extract_dir / info.filename).resolve()
    if not target_path.is_relative_to(extract_dir):
      raise ValueError(
        f"Unsafe zip entry path outside extract dir: {info.filename}"
      )
    if zipfile.Path(zip_file, info.filename).is_symlink():
      self._extract_zip_symlink(zip_file, info, target_path, extract_dir)
      return
    extracted_item = pth.LocalPath(zip_file.extract(info, extract_dir))
    mode = self.unix_mode(info)
    if not info.is_dir() and (
      mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    ):
      self._platform.chmod(extracted_item, stat.S_IMODE(mode))

  def _extract_zip_symlink(
    self,
    zip_file: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    target_path: pth.LocalPath,
    extract_dir: pth.LocalPath,
  ) -> None:
    # Symlink entries store the link target as the entry's file contents.
    link_target = pth.LocalPath(zip_file.read(info).decode("utf-8"))
    resolved_target = (target_path.parent / link_target).resolve()
    if link_target.is_absolute() or not resolved_target.is_relative_to(
      extract_dir
    ):
      raise ValueError(
        f"Unsafe zip symlink target outside extract dir: {link_target}"
      )
    self._platform.mkdir(target_path.parent)
    self._platform.symlink_or_copy(link_target, target_path)
