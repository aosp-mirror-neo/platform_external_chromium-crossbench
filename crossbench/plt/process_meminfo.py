# Copyright 2025 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
from typing import TYPE_CHECKING

if TYPE_CHECKING:
  from crossbench.types import JsonDict


@dataclasses.dataclass(frozen=True)
class ProcessMeminfo:
  pid: int
  name: str
  pss_total: int
  rss_total: int
  swap_total: int
  java_heap_pss_kb: int | None = None
  native_heap_pss_kb: int | None = None
  graphics_pss_kb: int | None = None
  dalvik_heap_alloc_kb: int | None = None
  native_heap_alloc_kb: int | None = None
  view_instance_count: int | None = None
  view_root_instance_count: int | None = None
  activity_instance_count: int | None = None
  local_binder_object_count: int | None = None

  def to_json(self) -> JsonDict:
    return {
      key: value
      for key, value in dataclasses.asdict(self).items()
      if value is not None
    }
