# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import abc
import contextlib
import re
from typing import TYPE_CHECKING, Final, override

from crossbench.plt.base import Platform
from crossbench.plt.bin import Binaries

if TYPE_CHECKING:
  from collections.abc import Callable, Iterator

_ECTOOL_NUM_FANS_RE: Final[re.Pattern[str]] = re.compile(
  r"Number of fans\s*=\s*(?P<count>\d+)"
)


class EcPlatformMixin(Platform, metaclass=abc.ABCMeta):
  """Mixin for platforms with a ChromeOS Embedded Controller (`ectool`).

  Inherited by ChromeOsSshPlatform and AndroidAdbPlatform (where fan control is
  gated on `is_desktop`).
  """

  @property
  @override
  def supports_fan_control(self) -> bool:
    return True

  @contextlib.contextmanager
  @override
  def max_fan_speed(self) -> Iterator[Callable[[], None]]:
    if not self.supports_fan_control:
      yield lambda: None
      return
    if not (ectool := Binaries.ECTOOL.search(self)):
      yield lambda: None
      return
    prefix = self._root_cmd_prefix
    output = self.sh_stdout(*prefix, ectool, "pwmgetnumfans", check=False)
    match = _ECTOOL_NUM_FANS_RE.search(output)
    num_fans = int(match["count"]) if match else 0
    if num_fans <= 0:
      yield lambda: None
      return

    def pulse_fans() -> None:
      for idx in range(num_fans):
        self.sh(
          *prefix, ectool, "fanduty", "100", "--idx", str(idx), check=False
        )

    try:
      yield pulse_fans
    finally:
      self.sh(*prefix, ectool, "autofanctrl", check=False)
