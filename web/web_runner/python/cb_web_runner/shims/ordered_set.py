# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Stand-in for the `ordered_set` package."""

from typing import TYPE_CHECKING

from . import module_stubs

if TYPE_CHECKING:
  from collections.abc import Iterable


class OrderedSet(list):
  """A list that only adds items it does not hold yet."""

  def add(self, item: object) -> None:
    if item not in self:
      self.append(item)

  def discard(self, item: object) -> None:
    if item in self:
      self.remove(item)

  def update(self, iterable: Iterable[object]) -> None:
    for item in iterable:
      self.add(item)


def install() -> None:
  module_stubs.register_module("ordered_set", OrderedSet=OrderedSet)
