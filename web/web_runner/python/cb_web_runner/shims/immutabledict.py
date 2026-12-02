# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Stand-in for the `immutabledict` package."""

from . import module_stubs


# The class name is the package's public API.
class immutabledict(dict):  # noqa: N801
  """A hashable dict. Unlike the real one, it does not prevent mutation."""

  def __hash__(self) -> int:
    return 0


def install() -> None:
  module_stubs.register_module("immutabledict", immutabledict=immutabledict)
