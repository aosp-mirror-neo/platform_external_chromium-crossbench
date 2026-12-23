# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import argparse
import dataclasses
import logging
import re
import zipfile
from typing import TYPE_CHECKING, Final, Self, override

from crossbench import exception
from crossbench.config import ConfigObject
from crossbench.helper import url_helper
from crossbench.parse import ObjectParser, PathParser

if TYPE_CHECKING:
  from crossbench import path as pth
  from crossbench.plt.base import Platform

EXTENSION_ID_PATTERN: Final[re.Pattern] = re.compile(r"^[a-p]{32}$")


@dataclasses.dataclass(frozen=True)
class ExtensionConfig(ConfigObject):
  VALID_EXTENSIONS = (".crx",)
  crx: pth.LocalPath | None = None
  id: str | None = None
  unpacked: pth.LocalPath | None = None

  @classmethod
  @override
  def maybe_valid_path(cls, path: pth.LocalPath) -> pth.LocalPath | None:
    if super().maybe_valid_path(path):
      return path
    manifest_path = path / "manifest.json"
    if manifest_path.is_file():
      return path
    return None

  @classmethod
  @override
  def parse_path(cls, path: pth.LocalPath, **kwargs) -> Self:
    if "," in str(path):
      raise argparse.ArgumentTypeError("Extension paths must not contain ','")
    if path.is_file():
      assert path.suffix == ".crx", (
        f"Extension files must be crx: {str(path)!r}"
      )
      return cls(crx=path, id=None, unpacked=None)
    # Extension is unpacked in a directory.
    manifest_path = path / "manifest.json"
    assert manifest_path.exists(), (
      f"Extension dirs must contain a manifest.json: {str(path)!r}"
    )
    return cls(crx=None, id=None, unpacked=path)

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    if EXTENSION_ID_PATTERN.match(value):
      return cls(crx=None, id=value, unpacked=None)

    path = PathParser.existing_path(value, name="extension path")
    return cls.parse_path(path)

  @override
  def validate(self) -> None:
    super().validate()

    set_count = sum(
      prop is not None for prop in [self.crx, self.id, self.unpacked]
    )
    if set_count != 1:
      raise ValueError("Only 1 of crx, id, unpacked should be set")

  def get_unpacked(
    self, version_str: str, tmp_dir: pth.LocalPath, host_platform: Platform
  ) -> pth.LocalPath:
    if self.unpacked:
      return self.unpacked
    if self.crx:
      logging.info("Extracting extension %s", self.crx)
      unpacked = tmp_dir / self.crx.stem
      unpacked.mkdir()
      with zipfile.ZipFile(self.crx) as zip_ref:
        zip_ref.extractall(unpacked)
      return unpacked
    if self.id:
      crx_cache = (
        host_platform.local_cache_dir(f"extension_{self.id}")
        / f"{version_str}.crx"
      )
      if not crx_cache.exists():
        logging.info("Downloading extension %s", self.id)
        crx_url = url_helper.update_url_query(
          "https://clients2.google.com/service/update2/crx",
          {
            "response": "redirect",
            "prodversion": version_str,
            "acceptformat": "crx2,crx3",
            "x": f"id={self.id}&uc",
          },
        )
        response = url_helper.get(crx_url)
        response.raise_for_status()
        crx_cache.write_bytes(response.content)
      else:
        logging.info("Loading extension from cache %s", crx_cache)

      unpacked = tmp_dir / self.id
      unpacked.mkdir()
      with zipfile.ZipFile(crx_cache) as zip_ref:
        zip_ref.extractall(unpacked)
      return unpacked
    raise RuntimeError("Unsupported ExtensionConfig type")

  def to_json(self) -> str:
    if self.unpacked:
      return str(self.unpacked)
    if self.crx:
      return str(self.crx)
    if self.id:
      return self.id
    raise RuntimeError("Unsupported ExtensionConfig type")


@dataclasses.dataclass(frozen=True)
class ExtensionListConfig(ConfigObject):
  """Configuration for a list of browser extensions.

  Each entry is parsed as an `ExtensionConfig` (an unpacked extension
  directory containing `manifest.json`, a `.crx` archive, or a 32-character
  Chrome Web Store ID). Supported input formats:

  - Single extension:
      extensions: "./my-extension"
      extensions: "./my-extension.crx"
      extensions: "abcdefghijklmnopabcdefghijklmnop"
  - Comma-separated string:
      extensions: "./ext-a,abcdefghijklmnopabcdefghijklmnop"
  - External `.hjson`/`.json` file containing a list of extensions or a
    path referencing another extension list file (relative paths resolve
    against the file containing them):
      extensions: "./extensions.hjson"
  - List mixing individual extensions and `.hjson`/`.json` list files:
      extensions: [
        "./my-extension",
        "abcdefghijklmnopabcdefghijklmnop",
        "./more-extensions.hjson",
      ]
  """

  VALID_EXTENSIONS = ExtensionConfig.VALID_EXTENSIONS
  extensions: tuple[ExtensionConfig, ...] = ()

  def to_argument_value(self) -> tuple[ExtensionConfig, ...]:
    return self.extensions

  @classmethod
  @override
  def maybe_valid_path(cls, path: pth.LocalPath) -> pth.LocalPath | None:
    return ExtensionConfig.maybe_valid_path(path)

  @classmethod
  @override
  def parse_path(cls, path: pth.LocalPath, **kwargs) -> Self:
    cls.expect_no_extra_kwargs(kwargs)
    return cls((ExtensionConfig.parse_path(path),))

  @classmethod
  @override
  def parse_str(cls, value: str) -> Self:
    if "," in value:
      return cls.parse(ObjectParser.str_list(value))
    return cls((ExtensionConfig.parse_str(value),))

  @classmethod
  @override
  def parse_dict(cls, config: dict[str, object], **kwargs) -> Self:
    cls.expect_no_extra_kwargs(kwargs)
    raise argparse.ArgumentTypeError(
      f"Cannot parse {cls.__name__} from dict: {config}"
    )

  @classmethod
  @override
  def parse_other(cls, value: object) -> Self:
    if isinstance(value, ExtensionConfig):
      return cls((value,))
    if isinstance(value, (tuple, list)):
      extensions: list[ExtensionConfig] = []
      for index, item in enumerate(value):
        with exception.annotate_argparsing(f"Parsing extensions[{index}]:"):
          extensions.extend(cls.parse(item).extensions)
      return cls(tuple(extensions))
    return super().parse_other(value)
