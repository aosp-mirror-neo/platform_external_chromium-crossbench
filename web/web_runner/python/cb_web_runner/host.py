# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Typed Python wrapper around the `cb_web_runner_host` JavaScript module.

Crossbench itself talks to `js.webadb` (`crossbench/plt/pyodide*.py`). The Web
Runner's own Python package talks exclusively to `cb_web_runner_host`, which
`PyodideEngine` always registers with a complete set of functions.
"""

import json
from typing import TYPE_CHECKING, Final, TypedDict

# Registered with Pyodide by the Web Runner's engine at runtime.
import cb_web_runner_host  # pyrefly: ignore[missing-import]

if TYPE_CHECKING:
  from collections.abc import Mapping, Sequence

INTERRUPTED_MESSAGE: Final[str] = "Benchmark execution interrupted by user"


class HttpReply(TypedDict):
  status: int
  text: str


class StdinReply(TypedDict, total=False):
  kind: str
  text: str


def is_interrupted() -> bool:
  """Whether the user asked to stop and nothing has acted on it yet."""
  return bool(cb_web_runner_host.is_interrupted())


def was_interrupted() -> bool:
  """Whether the user asked to stop at any point during the current run."""
  return bool(cb_web_runner_host.was_interrupted())


def acknowledge_interrupt() -> None:
  """Tells the engine that the pending stop request is being acted on."""
  cb_web_runner_host.acknowledge_interrupt()


def check_interrupted() -> None:
  """Raises `KeyboardInterrupt` if the user asked to stop."""
  if not is_interrupted():
    return
  acknowledge_interrupt()
  raise KeyboardInterrupt(INTERRUPTED_MESSAGE)


def http_get(url: str) -> HttpReply:
  """Fetches `url` via the host page."""
  payload: HttpReply = json.loads(str(cb_web_runner_host.http_get(url)))
  return payload


def read_stdin(prompt: str, timeout_ms: int) -> StdinReply:
  """Requests one line of console input from the host page."""
  payload: StdinReply = json.loads(
    str(cb_web_runner_host.read_stdin(prompt, int(timeout_ms)))
  )
  return payload


def parse_hjson(text: str) -> str:
  """Converts HJSON text to JSON text with the page's parser."""
  return str(cb_web_runner_host.parseHjson(text))


def tp_reset() -> None:
  """Drops the trace that the page's trace processor holds."""
  cb_web_runner_host.tp_reset()


def tp_parse(chunk: bytes) -> None:
  """Feeds the next chunk of a trace to the page's trace processor."""
  cb_web_runner_host.tp_parse(chunk)


def tp_finalize() -> None:
  """Tells the page's trace processor that the trace is complete."""
  cb_web_runner_host.tp_finalize()


def tp_register_sql_package(
  name: str, modules: Sequence[Mapping[str, str]]
) -> None:
  """Registers `{name, sql}` modules as a Perfetto SQL package."""
  cb_web_runner_host.tp_register_sql_package(name, modules)


def tp_query(sql: str) -> str:
  """Runs a query; returns JSON of `{columns, rows}` or `{error}`."""
  return str(cb_web_runner_host.tp_query(sql))
