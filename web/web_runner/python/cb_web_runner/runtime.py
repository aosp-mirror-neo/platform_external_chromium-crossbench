# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Adapts the interpreter to running inside the page.

Python runs on a worker thread that cannot be preempted, so anything that
waits (sleeping, reading the console) has to poll the page for a stop
request and for input.
"""

import builtins
import logging
import sys
import time
from typing import Final

from . import host

_SLEEP_POLL_SECONDS: Final[float] = 0.05

# Captured at import time, so that installing twice cannot wrap twice.
_ORIGINAL_SLEEP: Final = time.sleep
_ORIGINAL_INPUT: Final = builtins.input


def configure_logging() -> None:
  """Sends log records to stdout, which the page shows in its console."""
  logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    stream=sys.stdout,
    force=True,
  )


def interruptible_sleep(secs: float) -> None:
  """Sleeps in short steps, raising `KeyboardInterrupt` on a stop request."""
  host.check_interrupted()
  start = time.time()
  while time.time() - start < secs:
    host.check_interrupted()
    step = min(_SLEEP_POLL_SECONDS, secs - (time.time() - start))
    if step <= 0:
      break
    _ORIGINAL_SLEEP(step)


def read_stdin(prompt: object = "", timeout_ms: int = 0) -> str | None:
  """Reads a line from the page's console.

  Returns None if `timeout_ms` is positive and passes without input. Raises
  `EOFError` if the console was closed. Falls back to the interpreter's own
  `input` if no host console is attached.
  """
  host.check_interrupted()
  text = "" if prompt is None else str(prompt)
  if text:
    print(text, flush=True)
  reply = host.read_stdin(text, int(timeout_ms))
  host.check_interrupted()
  kind = reply.get("kind", "unavailable")
  if kind == "unavailable":
    return _ORIGINAL_INPUT(text)
  if kind == "timeout":
    return None
  if kind == "eof":
    raise EOFError("Console stdin closed")
  return str(reply.get("text", ""))


def console_input(prompt: object = "") -> str:
  """Replacement for `input`, reading from the page's console."""
  answer = read_stdin(prompt, 0)
  return "" if answer is None else answer


def install_interruptible_sleep() -> None:
  time.sleep = interruptible_sleep  # pyrefly: ignore[bad-assignment]


def install_stdin_bridge() -> None:
  builtins.input = console_input
