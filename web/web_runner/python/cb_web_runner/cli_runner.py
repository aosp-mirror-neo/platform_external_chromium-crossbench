# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Runs the Crossbench CLI and reports a structured outcome to the engine."""

import json
import sys
import traceback
from typing import Final

from crossbench.cli.cli import CrossBenchCLI

from . import host

OUTCOME_SUCCESS: Final[str] = "SUCCESS"
OUTCOME_INTERRUPTED: Final[str] = "INTERRUPTED"

# The page's device bridge fails with an error of this name when the user
# stops a run while a device call is in flight.
_INTERRUPTED_ERROR_NAME: Final[str] = "BenchmarkExecutionInterrupted"


def _was_stopped_by_user() -> bool:
  return host.was_interrupted() or host.is_interrupted()


def _flush_output() -> None:
  sys.stdout.flush()
  sys.stderr.flush()


def _ok_json(outcome: str) -> str:
  return json.dumps({"ok": True, "outcome": outcome})


def _error_json(detail: str) -> str:
  return json.dumps({"ok": False, "error": detail})


def run_cli(args_json: str) -> str:
  """Runs `crossbench` with a JSON list of arguments; returns JSON outcome."""
  try:
    CrossBenchCLI().run(json.loads(args_json))
    _flush_output()
    outcome = OUTCOME_INTERRUPTED if _was_stopped_by_user() else OUTCOME_SUCCESS
    return _ok_json(outcome)
  except SystemExit as exc:
    _flush_output()
    if _was_stopped_by_user():
      return _ok_json(OUTCOME_INTERRUPTED)
    if exc.code not in (0, None):
      return _error_json(f"SYSTEM_EXIT_{exc.code}:\n{traceback.format_exc()}")
    return _ok_json(OUTCOME_SUCCESS)
  except KeyboardInterrupt:
    return _ok_json(OUTCOME_INTERRUPTED)
  except Exception as exc:  # noqa: BLE001
    # Any failure of the run is reported to the engine as structured JSON.
    if _was_stopped_by_user() or _INTERRUPTED_ERROR_NAME in str(exc):
      return _ok_json(OUTCOME_INTERRUPTED)
    header = f"ERROR ({type(exc).__name__}: {exc}):\n"
    return _error_json(header + traceback.format_exc())
