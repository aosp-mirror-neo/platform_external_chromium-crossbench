# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Prepares a fresh Pyodide interpreter for running Crossbench.

The page calls `install()` once, after the core Pyodide packages (numpy,
pandas, protobuf) are loaded and before the Crossbench sources are mounted.
"""

import sys
from typing import Final

from . import host, runtime
from .shims import (
  hjson,
  immutabledict,
  module_stubs,
  ordered_set,
  perfetto,
  requests,
  scipy_stats,
  tabulate,
  xlsxwriter,
)

try:
  from google.protobuf import runtime_version as protobuf_runtime_version
except ImportError:
  protobuf_runtime_version = None

# Where the page mounts the Crossbench checkout and its generated protobuf
# modules.
_CROSSBENCH_ROOT: Final[str] = "/"
_PROTOBUF_GEN_DIR: Final[str] = "/third_party/protoc/gen"


def _add_crossbench_to_sys_path() -> None:
  sys.path.insert(0, _CROSSBENCH_ROOT)
  sys.path.insert(0, _PROTOBUF_GEN_DIR)


def _disable_protobuf_version_check() -> None:
  """Accepts generated protobuf code from a newer protoc than the runtime.

  Crossbench's checked-in `_pb2` modules may be ahead of the protobuf runtime
  that Pyodide ships.
  """
  if protobuf_runtime_version is None:
    return
  protobuf_runtime_version.ValidateProtobufRuntimeVersion = (
    lambda *args, **kwargs: None
  )


def install() -> None:
  """Installs every stand-in and runtime adaptation, in a fixed order."""
  _add_crossbench_to_sys_path()
  _disable_protobuf_version_check()
  module_stubs.install_finder()
  scipy_stats.install()
  immutabledict.install()
  tabulate.install()
  xlsxwriter.install()
  module_stubs.install_json_support()
  hjson.install(host.parse_hjson)
  requests.install(host.http_get)
  ordered_set.install()
  perfetto.install(host)
  runtime.configure_logging()
  runtime.install_interruptible_sleep()
  runtime.install_stdin_bridge()
