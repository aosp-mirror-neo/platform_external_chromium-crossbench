#!/usr/bin/env vpython3
# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import dataclasses
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import uuid
from typing import TYPE_CHECKING, Final

from immutabledict import immutabledict

if TYPE_CHECKING:
  from collections.abc import Mapping, Sequence

FILE_PATH: Final = pathlib.Path(__file__).resolve()
REPO_DIR: Final = FILE_PATH.parents[2]
LOADLINE_WEB_RUNNER_DIR: Final = REPO_DIR / "web" / "loadline_web_runner"
WEB_RUNNER_DIR: Final = REPO_DIR / "web" / "web_runner"
NODE_DIR: Final = REPO_DIR / "third_party" / "node"

# Match other standalone tests/**/runner.py scripts: add REPO_DIR to sys.path
# so `vpython3 tests/web/runner.py` works without PYTHONPATH.
if str(REPO_DIR) not in sys.path:
  sys.path.insert(0, str(REPO_DIR))

from tests import result_sink  # noqa: E402

_VITEST_STATUS_MAP: Final[immutabledict[str, result_sink.ResultStatus]] = (
  immutabledict(
    {
      "passed": result_sink.ResultStatus.PASS,
      "failed": result_sink.ResultStatus.FAIL,
      "skipped": result_sink.ResultStatus.SKIP,
      "pending": result_sink.ResultStatus.SKIP,
      "todo": result_sink.ResultStatus.SKIP,
    }
  )
)


@dataclasses.dataclass(frozen=True)
class WebProject:
  path: pathlib.Path
  # Vitest file filters, relative to `path`. Empty runs every test.
  test_filters: tuple[str, ...] = ()


WEB_PROJECTS: Final[tuple[WebProject, ...]] = (
  WebProject(LOADLINE_WEB_RUNNER_DIR),
  WebProject(
    WEB_RUNNER_DIR,
    test_filters=("tests/unit/", "tests/page/", "tests/engine/"),
  ),
)


def _node_bin_dir() -> pathlib.Path:
  # CIPD infra/3pp/tools/nodejs/${platform} places executables at the package
  # root on Windows and under bin/ on POSIX (unlike Chromium's GCS layout).
  if sys.platform == "win32":
    return NODE_DIR
  return NODE_DIR / "bin"


def _require_node_executable(
  name: str,
  node_bin_dir: pathlib.Path,
) -> pathlib.Path:
  path = shutil.which(name, path=str(node_bin_dir))
  if not path:
    raise RuntimeError(
      f"Required executable {name!r} not found in {node_bin_dir}. "
      "Did you run `gclient sync`?"
    )
  return pathlib.Path(path)


def _run_cmd(
  cmd: Sequence[str | pathlib.Path],
  cwd: pathlib.Path,
  env: dict[str, str],
) -> None:
  rel_cwd = cwd.relative_to(REPO_DIR)
  formatted_cmd = " ".join(str(part) for part in cmd)
  print(f"\n=== [{rel_cwd}] {formatted_cmd} ===", flush=True)
  subprocess.run(cmd, cwd=cwd, env=env, check=True)


def _build_test_result(
  test_id: str,
  rel_path: str,
  status: result_sink.ResultStatus,
  duration_ms: float,
  failure_text: str = "",
) -> dict[str, object]:
  expected = status in (
    result_sink.ResultStatus.PASS,
    result_sink.ResultStatus.SKIP,
  )
  duration_s = max(0.0, duration_ms / 1000.0)
  nav_html = result_sink.ResultSinkPlugin.build_nav_html(rel_path)
  entry: dict[str, object] = {
    "testId": test_id,
    "resultId": uuid.uuid4().hex[:16],
    "status": status.value,
    "expected": expected,
    "duration": f"{duration_s:.6f}s",
    "testMetadata": {
      "name": test_id,
      "location": {
        "repo": result_sink.REPO_URL,
        "fileName": f"//{rel_path}",
      },
    },
    "summaryHtml": nav_html,
  }
  if status != result_sink.ResultStatus.FAIL:
    return entry

  stripped_failure = failure_text.strip()
  primary_error = stripped_failure or "Test failed"
  entry["failureReason"] = {
    "primaryErrorMessage": result_sink.ResultSinkPlugin.truncate_summary(
      primary_error
    ),
  }
  if stripped_failure:
    artifact_id = result_sink.ArtifactId.TRACEBACK.value
    entry["artifacts"] = {
      artifact_id: result_sink.ResultSinkPlugin.encode_text_artifact(
        failure_text
      ),
    }
    section_html = result_sink.SECTION_HTML_TEMPLATE.format(
      escaped_title="Stack Trace",
      artifact_id=artifact_id,
    )
    entry["summaryHtml"] = f"{nav_html}{section_html}"
  return entry


def _parse_assertion_result(
  rel_path: str,
  assertion: Mapping[str, object],
  suite_error: str | None = None,
) -> dict[str, object]:
  raw_ancestors = assertion.get("ancestorTitles")
  ancestors: list[str] = []
  if isinstance(raw_ancestors, list):
    ancestors = [str(title) for title in raw_ancestors]
  title = str(assertion.get("title", ""))
  case_name = " > ".join([*ancestors, title])
  test_id = f"{rel_path}{result_sink.NODE_ID_SEPARATOR}{case_name}"

  raw_status = str(assertion.get("status", "failed"))
  status = _VITEST_STATUS_MAP.get(raw_status, result_sink.ResultStatus.FAIL)

  raw_duration = assertion.get("duration")
  duration_ms = 0.0
  if isinstance(raw_duration, (int, float)):
    duration_ms = float(raw_duration)

  raw_failures = assertion.get("failureMessages")
  failure_parts: list[str] = []
  if isinstance(raw_failures, list):
    failure_parts = [str(msg) for msg in raw_failures]
  if suite_error:
    status = result_sink.ResultStatus.FAIL
    failure_parts.append(suite_error)

  return _build_test_result(
    test_id=test_id,
    rel_path=rel_path,
    status=status,
    duration_ms=duration_ms,
    failure_text="\n\n".join(failure_parts),
  )


def _build_suite_failure(
  rel_path: str,
  suite: Mapping[str, object],
  message: str,
) -> dict[str, object]:
  start_time = suite.get("startTime")
  end_time = suite.get("endTime")
  duration_ms = 0.0
  if isinstance(start_time, (int, float)) and isinstance(
    end_time, (int, float)
  ):
    duration_ms = float(end_time) - float(start_time)
  return _build_test_result(
    test_id=rel_path,
    rel_path=rel_path,
    status=result_sink.ResultStatus.FAIL,
    duration_ms=duration_ms,
    failure_text=message,
  )


def _parse_suite(suite: Mapping[str, object]) -> list[dict[str, object]]:
  suite_name = str(suite.get("name", ""))
  rel_path = result_sink.ResultSinkPlugin.resolve_repo_rel_path(suite_name)
  suite_message = str(suite.get("message") or "")
  raw_assertions = suite.get("assertionResults")
  assertions: list[Mapping[str, object]] = []
  if isinstance(raw_assertions, list):
    for assertion in raw_assertions:
      if not isinstance(assertion, dict):
        raise ValueError(
          "Expected assertion object in Vitest 'assertionResults'"
        )
      assertions.append(assertion)

  if not assertions:
    if suite.get("status") != "failed":
      return []
    return [_build_suite_failure(rel_path, suite, suite_message)]

  has_failed_assertion = any(
    _VITEST_STATUS_MAP.get(
      str(assertion.get("status", "failed")),
      result_sink.ResultStatus.FAIL,
    )
    == result_sink.ResultStatus.FAIL
    for assertion in assertions
  )
  suite_error: str | None = None
  if suite.get("status") == "failed" and (
    not has_failed_assertion or suite_message
  ):
    suite_error = suite_message or "Suite hook failed"

  return [
    _parse_assertion_result(rel_path, assertion, suite_error)
    for assertion in assertions
  ]


def parse_vitest_report(
  report: Mapping[str, object],
) -> list[dict[str, object]]:
  raw_suites = report.get("testResults")
  if not isinstance(raw_suites, list):
    raise ValueError("Expected 'testResults' list in Vitest JSON report")

  results: list[dict[str, object]] = []
  for suite in raw_suites:
    if not isinstance(suite, dict):
      raise ValueError("Expected suite object in Vitest 'testResults'")
    results.extend(_parse_suite(suite))
  return results


def _run_vitest(
  project_dir: pathlib.Path,
  npm: pathlib.Path,
  env: dict[str, str],
  luci_context: result_sink.LuciContext | None,
  test_filters: Sequence[str] = (),
) -> None:
  if not (luci_context and luci_context.result_sink):
    cmd: list[str | pathlib.Path] = [npm, "test"]
    if test_filters:
      cmd.extend(["--", *test_filters])
    _run_cmd(cmd, project_dir, env)
    return

  with tempfile.TemporaryDirectory() as tmp_dir:
    report_path = pathlib.Path(tmp_dir) / "vitest-results.json"
    cmd = [
      npm,
      "test",
      "--",
      *test_filters,
      "--reporter=default",
      "--reporter=json",
      f"--outputFile.json={report_path}",
    ]
    try:
      _run_cmd(cmd, project_dir, env)
    finally:
      if report_path.is_file():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if isinstance(report, dict):
          results = parse_vitest_report(report)
          result_sink.ResultSinkPlugin.upload_results(results, luci_context)


def run_web_project_tests(
  project: WebProject,
  npm: pathlib.Path,
  npx: pathlib.Path,
  env: dict[str, str],
  luci_context: result_sink.LuciContext | None = None,
) -> None:
  _run_cmd([npm, "ci"], project.path, env)
  _run_cmd([npx, "tsc", "--noEmit"], project.path, env)
  _run_vitest(project.path, npm, env, luci_context, project.test_filters)


def main() -> int:
  node_bin_dir = _node_bin_dir()
  _require_node_executable("node", node_bin_dir)
  npm = _require_node_executable("npm", node_bin_dir)
  npx = _require_node_executable("npx", node_bin_dir)

  env = os.environ.copy()
  if existing_path := env.get("PATH"):
    env["PATH"] = f"{node_bin_dir}{os.pathsep}{existing_path}"
  else:
    env["PATH"] = str(node_bin_dir)
  # Disable Vitest's interactive progress spinner in non-TTY bot logs.
  env.setdefault("CI", "true")

  luci_context = result_sink.LuciContext.from_env()
  # Run every project even if an earlier one fails, so that one CQ run
  # reports the failures of all of them.
  failed_dirs: list[str] = []
  for project in WEB_PROJECTS:
    try:
      run_web_project_tests(project, npm, npx, env, luci_context)
    except subprocess.CalledProcessError:
      failed_dirs.append(project.path.relative_to(REPO_DIR).as_posix())
  if failed_dirs:
    failed = ", ".join(failed_dirs)
    print(f"\nWeb tests failed in: {failed}", file=sys.stderr, flush=True)
    return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())
