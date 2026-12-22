# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

import base64
import contextlib
import functools
import io
import json
import pathlib
import subprocess
import unittest
from typing import TYPE_CHECKING
from unittest import mock

import requests

from tests import result_sink, test_helper
from tests.web import runner as web_runner

if TYPE_CHECKING:
  from collections.abc import Sequence


def _fake_subprocess_run(
  failing_dir: pathlib.Path | None,
  cmd: Sequence[str | pathlib.Path],
  *,
  cwd: pathlib.Path,
  **_kwargs: object,
) -> subprocess.CompletedProcess[bytes]:
  if cwd == failing_dir:
    raise subprocess.CalledProcessError(1, list(cmd))
  return subprocess.CompletedProcess(list(cmd), 0)


def _run_main(
  projects: tuple[web_runner.WebProject, ...],
  failing_dir: pathlib.Path | None = None,
) -> tuple[int, list[tuple[pathlib.Path, list[str | pathlib.Path]]], str]:
  side_effect = functools.partial(_fake_subprocess_run, failing_dir)
  stderr = io.StringIO()
  with (
    mock.patch.object(web_runner, "WEB_PROJECTS", projects),
    mock.patch.object(
      web_runner,
      "_require_node_executable",
      side_effect=lambda name, _node_bin_dir: pathlib.Path(name),
    ),
    mock.patch.object(result_sink.LuciContext, "from_env", return_value=None),
    mock.patch.object(subprocess, "run", side_effect=side_effect) as mock_run,
    contextlib.redirect_stderr(stderr),
  ):
    exit_code = web_runner.main()
  calls: list[tuple[pathlib.Path, list[str | pathlib.Path]]] = [
    (call.kwargs["cwd"], list(call.args[0])) for call in mock_run.call_args_list
  ]
  return exit_code, calls, stderr.getvalue()


class WebRunnerTestCase(unittest.TestCase):
  def _decode_artifact(
    self,
    artifacts: dict[str, object],
    artifact_id: str,
  ) -> str:
    artifact = artifacts[artifact_id]
    self.assertIsInstance(artifact, dict)
    contents = artifact["contents"]
    self.assertIsInstance(contents, str)
    return base64.b64decode(contents).decode("utf-8")

  def test_parse_vitest_report_passed_failed_skipped(self) -> None:
    test_file = (
      web_runner.REPO_DIR
      / "web"
      / "loadline_web_runner"
      / "tests"
      / "sample.test.ts"
    )
    long_error = "Error: boom\n" + ("x" * 1200)
    report: dict[str, object] = {
      "testResults": [
        {
          "name": str(test_file),
          "status": "failed",
          "assertionResults": [
            {
              "ancestorTitles": ["Suite", "Nested"],
              "title": "passes",
              "status": "passed",
              "duration": 12.5,
              "failureMessages": [],
            },
            {
              "ancestorTitles": ["Suite"],
              "title": "fails",
              "status": "failed",
              "duration": 5.0,
              "failureMessages": [long_error],
            },
            {
              "ancestorTitles": [],
              "title": "is skipped",
              "status": "pending",
              "duration": None,
              "failureMessages": [],
            },
            {
              "ancestorTitles": [],
              "title": "is todo",
              "status": "todo",
              "duration": None,
              "failureMessages": [],
            },
          ],
        }
      ]
    }

    results = web_runner.parse_vitest_report(report)
    self.assertEqual(len(results), 4)

    rel_path = "web/loadline_web_runner/tests/sample.test.ts"
    passed = results[0]
    self.assertEqual(passed["testId"], f"{rel_path}::Suite > Nested > passes")
    self.assertEqual(passed["status"], "PASS")
    self.assertTrue(passed["expected"])
    self.assertEqual(passed["duration"], "0.012500s")
    self.assertNotIn("failureReason", passed)
    self.assertNotIn("artifacts", passed)
    metadata = passed["testMetadata"]
    self.assertIsInstance(metadata, dict)
    self.assertEqual(
      metadata["location"],
      {"repo": result_sink.REPO_URL, "fileName": f"//{rel_path}"},
    )

    failed = results[1]
    self.assertEqual(failed["testId"], f"{rel_path}::Suite > fails")
    self.assertEqual(failed["status"], "FAIL")
    self.assertFalse(failed["expected"])
    self.assertEqual(failed["duration"], "0.005000s")
    failure_reason = failed["failureReason"]
    self.assertIsInstance(failure_reason, dict)
    primary_msg = failure_reason["primaryErrorMessage"]
    self.assertIsInstance(primary_msg, str)
    self.assertLessEqual(
      len(primary_msg.encode("utf-8")), result_sink.MAX_FAILURE_REASON_BYTES
    )
    self.assertTrue(primary_msg.endswith(result_sink.TRUNCATED_SUFFIX))
    artifacts = failed["artifacts"]
    self.assertIsInstance(artifacts, dict)
    self.assertEqual(
      self._decode_artifact(artifacts, result_sink.ArtifactId.TRACEBACK.value),
      long_error,
    )
    summary_html = failed["summaryHtml"]
    self.assertIsInstance(summary_html, str)
    self.assertIn('artifact-id="traceback"', summary_html)

    for skipped, title in ((results[2], "is skipped"), (results[3], "is todo")):
      self.assertEqual(skipped["testId"], f"{rel_path}::{title}")
      self.assertEqual(skipped["status"], "SKIP")
      self.assertTrue(skipped["expected"])
      self.assertEqual(skipped["duration"], "0.000000s")

  def test_parse_vitest_report_suite_level_failure(self) -> None:
    test_file = (
      web_runner.REPO_DIR
      / "web"
      / "loadline_web_runner"
      / "tests"
      / "broken.test.ts"
    )
    report: dict[str, object] = {
      "testResults": [
        {
          "name": str(test_file),
          "status": "failed",
          "message": "SyntaxError: Unexpected token",
          "startTime": 1000.0,
          "endTime": 1250.0,
          "assertionResults": [],
        }
      ]
    }

    results = web_runner.parse_vitest_report(report)
    self.assertEqual(len(results), 1)
    entry = results[0]
    rel_path = "web/loadline_web_runner/tests/broken.test.ts"
    self.assertEqual(entry["testId"], rel_path)
    self.assertEqual(entry["status"], "FAIL")
    self.assertFalse(entry["expected"])
    self.assertEqual(entry["duration"], "0.250000s")
    failure_reason = entry["failureReason"]
    self.assertIsInstance(failure_reason, dict)
    self.assertEqual(
      failure_reason["primaryErrorMessage"], "SyntaxError: Unexpected token"
    )

  def test_parse_vitest_report_hook_failure_with_passing_assertions(
    self,
  ) -> None:
    test_file = (
      web_runner.REPO_DIR
      / "web"
      / "loadline_web_runner"
      / "tests"
      / "hook_fail.test.ts"
    )
    report: dict[str, object] = {
      "testResults": [
        {
          "name": str(test_file),
          "status": "failed",
          "message": "cleanup failed in top-level afterAll",
          "startTime": 100.0,
          "endTime": 150.0,
          "assertionResults": [
            {
              "ancestorTitles": ["Suite"],
              "title": "passes first",
              "status": "passed",
              "duration": 1.0,
              "failureMessages": [],
            },
            {
              "ancestorTitles": ["Suite"],
              "title": "passes second",
              "status": "passed",
              "duration": 2.0,
              "failureMessages": [],
            },
          ],
        }
      ]
    }

    results = web_runner.parse_vitest_report(report)
    self.assertEqual(len(results), 2)
    rel_path = "web/loadline_web_runner/tests/hook_fail.test.ts"
    for entry, title in (
      (results[0], "passes first"),
      (results[1], "passes second"),
    ):
      self.assertEqual(entry["testId"], f"{rel_path}::Suite > {title}")
      self.assertEqual(entry["status"], "FAIL")
      self.assertFalse(entry["expected"])
      failure_reason = entry["failureReason"]
      self.assertIsInstance(failure_reason, dict)
      self.assertEqual(
        failure_reason["primaryErrorMessage"],
        "cleanup failed in top-level afterAll",
      )

  def test_parse_vitest_report_describe_hook_failure_empty_message(
    self,
  ) -> None:
    test_file = (
      web_runner.REPO_DIR
      / "web"
      / "loadline_web_runner"
      / "tests"
      / "describe_hook_fail.test.ts"
    )
    report: dict[str, object] = {
      "testResults": [
        {
          "name": str(test_file),
          "status": "failed",
          "message": "",
          "startTime": 100.0,
          "endTime": 120.0,
          "assertionResults": [
            {
              "ancestorTitles": ["Suite"],
              "title": "passes",
              "status": "skipped",
              "duration": None,
              "failureMessages": [],
            }
          ],
        }
      ]
    }

    results = web_runner.parse_vitest_report(report)
    self.assertEqual(len(results), 1)
    rel_path = "web/loadline_web_runner/tests/describe_hook_fail.test.ts"
    self.assertEqual(results[0]["testId"], f"{rel_path}::Suite > passes")
    self.assertEqual(results[0]["status"], "FAIL")
    self.assertFalse(results[0]["expected"])
    failure_reason = results[0]["failureReason"]
    self.assertIsInstance(failure_reason, dict)
    self.assertEqual(failure_reason["primaryErrorMessage"], "Suite hook failed")

  def test_upload_results_to_result_sink_batches(self) -> None:
    luci_ctx = result_sink.LuciContext(
      {"result_sink": {"address": "127.0.0.1:4321", "auth_token": "tok"}}
    )
    total = result_sink.RESULTS_BATCH_SIZE + 5
    results: list[dict[str, object]] = [
      {"testId": f"t{i}", "status": "PASS"} for i in range(total)
    ]

    ok_response = mock.MagicMock(status_code=200)
    with mock.patch.object(
      requests.Session, "post", return_value=ok_response
    ) as mock_post:
      uploaded = result_sink.ResultSinkPlugin.upload_results(results, luci_ctx)

    self.assertEqual(uploaded, total)
    self.assertEqual(mock_post.call_count, 2)
    first_call = mock_post.call_args_list[0]
    self.assertEqual(
      first_call.args[0],
      "http://127.0.0.1:4321/prpc/luci.resultsink.v1.Sink/ReportTestResults",
    )
    self.assertEqual(
      len(first_call.kwargs["json"]["testResults"]),
      result_sink.RESULTS_BATCH_SIZE,
    )
    second_call = mock_post.call_args_list[1]
    self.assertEqual(len(second_call.kwargs["json"]["testResults"]), 5)

  def test_upload_results_handles_http_and_request_errors(self) -> None:
    luci_ctx = result_sink.LuciContext(
      {"result_sink": {"address": "127.0.0.1:4321", "auth_token": "tok"}}
    )
    results: list[dict[str, object]] = [{"testId": "t0", "status": "PASS"}]

    err_response = mock.MagicMock(status_code=500, text="internal error")
    with mock.patch.object(requests.Session, "post", return_value=err_response):
      self.assertEqual(
        result_sink.ResultSinkPlugin.upload_results(results, luci_ctx), 0
      )

    with mock.patch.object(
      requests.Session, "post", side_effect=requests.ConnectionError("refused")
    ):
      self.assertEqual(
        result_sink.ResultSinkPlugin.upload_results(results, luci_ctx), 0
      )

  def test_upload_results_noop_without_result_sink(self) -> None:
    empty_ctx = result_sink.LuciContext({})
    with mock.patch.object(requests.Session, "post") as mock_post:
      uploaded = result_sink.ResultSinkPlugin.upload_results(
        [{"testId": "t0"}], empty_ctx
      )
    self.assertEqual(uploaded, 0)
    mock_post.assert_not_called()

  def test_run_vitest_without_result_sink(self) -> None:
    npm = pathlib.Path("npm")
    with mock.patch.object(subprocess, "run") as mock_run:
      web_runner._run_vitest(web_runner.LOADLINE_WEB_RUNNER_DIR, npm, {}, None)
    mock_run.assert_called_once_with(
      [npm, "test"],
      cwd=web_runner.LOADLINE_WEB_RUNNER_DIR,
      env={},
      check=True,
    )

  def test_run_vitest_uploads_even_on_failure(self) -> None:
    luci_ctx = result_sink.LuciContext(
      {"result_sink": {"address": "127.0.0.1:4321", "auth_token": "tok"}}
    )
    test_file = web_runner.LOADLINE_WEB_RUNNER_DIR / "tests" / "failing.test.ts"
    sample_report = {
      "testResults": [
        {
          "name": str(test_file),
          "status": "failed",
          "assertionResults": [
            {
              "ancestorTitles": [],
              "title": "boom",
              "status": "failed",
              "duration": 2.0,
              "failureMessages": ["AssertionError"],
            }
          ],
        }
      ]
    }

    def fake_run(
      cmd: Sequence[str | pathlib.Path], **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
      prefix = "--outputFile.json="
      out_args = [
        arg for arg in cmd if isinstance(arg, str) and arg.startswith(prefix)
      ]
      self.assertEqual(len(out_args), 1)
      out_path = pathlib.Path(out_args[0].removeprefix(prefix))
      out_path.write_text(json.dumps(sample_report), encoding="utf-8")
      raise subprocess.CalledProcessError(1, list(cmd))

    with (
      mock.patch.object(subprocess, "run", side_effect=fake_run),
      mock.patch.object(
        result_sink.ResultSinkPlugin, "upload_results", return_value=1
      ) as mock_upload,
      self.assertRaises(subprocess.CalledProcessError),
    ):
      web_runner._run_vitest(
        web_runner.LOADLINE_WEB_RUNNER_DIR, pathlib.Path("npm"), {}, luci_ctx
      )

    mock_upload.assert_called_once()
    uploaded_results = mock_upload.call_args.args[0]
    self.assertEqual(len(uploaded_results), 1)
    self.assertEqual(uploaded_results[0]["status"], "FAIL")

  def test_run_vitest_with_test_filters(self) -> None:
    npm = pathlib.Path("npm")
    with mock.patch.object(subprocess, "run") as mock_run:
      web_runner._run_vitest(
        web_runner.LOADLINE_WEB_RUNNER_DIR, npm, {}, None, ("tests/unit/",)
      )
    mock_run.assert_called_once_with(
      [npm, "test", "--", "tests/unit/"],
      cwd=web_runner.LOADLINE_WEB_RUNNER_DIR,
      env={},
      check=True,
    )

  def test_run_vitest_with_test_filters_and_result_sink(self) -> None:
    luci_ctx = result_sink.LuciContext(
      {"result_sink": {"address": "127.0.0.1:4321", "auth_token": "tok"}}
    )
    npm = pathlib.Path("npm")
    with mock.patch.object(subprocess, "run") as mock_run:
      web_runner._run_vitest(
        web_runner.LOADLINE_WEB_RUNNER_DIR, npm, {}, luci_ctx, ("tests/unit/",)
      )
    mock_run.assert_called_once()
    cmd = mock_run.call_args.args[0]
    self.assertEqual(cmd[:4], [npm, "test", "--", "tests/unit/"])
    self.assertEqual(cmd[4:6], ["--reporter=default", "--reporter=json"])

  def test_main_runs_all_web_projects(self) -> None:
    project_a = web_runner.REPO_DIR / "web" / "project_a"
    project_b = web_runner.REPO_DIR / "web" / "project_b"
    projects = (
      web_runner.WebProject(project_a),
      web_runner.WebProject(project_b, test_filters=("tests/page/",)),
    )
    exit_code, calls, stderr = _run_main(projects)
    self.assertEqual(exit_code, 0)
    npm = pathlib.Path("npm")
    npx = pathlib.Path("npx")
    self.assertEqual(
      calls,
      [
        (project_a, [npm, "ci"]),
        (project_a, [npx, "tsc", "--noEmit"]),
        (project_a, [npm, "test"]),
        (project_b, [npm, "ci"]),
        (project_b, [npx, "tsc", "--noEmit"]),
        (project_b, [npm, "test", "--", "tests/page/"]),
      ],
    )
    self.assertEqual(stderr, "")

  def test_main_runs_remaining_projects_after_failure(self) -> None:
    project_a = web_runner.REPO_DIR / "web" / "project_a"
    project_b = web_runner.REPO_DIR / "web" / "project_b"
    projects = (
      web_runner.WebProject(project_a),
      web_runner.WebProject(project_b),
    )
    exit_code, calls, stderr = _run_main(projects, failing_dir=project_a)
    self.assertEqual(exit_code, 1)
    self.assertEqual(
      [cwd for cwd, _ in calls],
      [project_a] + [project_b] * 3,
    )
    self.assertIn("web/project_a", stderr)
    self.assertNotIn("web/project_b", stderr)

  def test_main_reports_all_failed_projects(self) -> None:
    project_a = web_runner.REPO_DIR / "web" / "project_a"
    project_b = web_runner.REPO_DIR / "web" / "project_b"
    projects = (
      web_runner.WebProject(project_a),
      web_runner.WebProject(project_b),
    )
    with mock.patch.object(
      web_runner,
      "run_web_project_tests",
      side_effect=subprocess.CalledProcessError(1, ["npm"]),
    ):
      exit_code, _, stderr = _run_main(projects)
    self.assertEqual(exit_code, 1)
    self.assertIn("web/project_a, web/project_b", stderr)


if __name__ == "__main__":
  test_helper.run_pytest(__file__)
