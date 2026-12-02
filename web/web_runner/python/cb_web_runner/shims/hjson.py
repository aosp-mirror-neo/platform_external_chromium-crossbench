# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Stand-in for the `hjson` package, backed by the page's HJSON parser."""

import json
from typing import IO, TYPE_CHECKING

from . import module_stubs

if TYPE_CHECKING:
  from collections.abc import Callable

  type _PairsHook = Callable[[list[tuple[str, object]]], object]


class _Hjson:
  def __init__(self, parse_hjson: Callable[[str], str]) -> None:
    self._parse_hjson: Callable[[str], str] = parse_hjson

  def loads(
    self, s: str, object_pairs_hook: _PairsHook | None = None, **kwargs: object
  ) -> object:
    del kwargs
    return json.loads(self._parse_hjson(s), object_pairs_hook=object_pairs_hook)

  def load(
    self,
    fp: IO[str],
    object_pairs_hook: _PairsHook | None = None,
    **kwargs: object,
  ) -> object:
    return self.loads(fp.read(), object_pairs_hook=object_pairs_hook, **kwargs)


def install(parse_hjson: Callable[[str], str]) -> None:
  """Installs the stand-in; `parse_hjson` converts HJSON text to JSON text."""
  hjson = _Hjson(parse_hjson)
  module_stubs.register_module("hjson", loads=hjson.loads, load=hjson.load)
