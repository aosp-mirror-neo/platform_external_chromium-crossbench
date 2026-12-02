# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Exports and summarises the results of Crossbench runs for the page.

The page offers a results directory as a `.zip` download, as the `.tar.gz`
that `crossbench upload-results` would send, and shows the score tables of
the latest run. Each can be limited to a single story of the run.
"""

import contextlib
import csv
import io
import json
import os
import shutil
import tempfile
import zipfile
from typing import TYPE_CHECKING, Final

from crossbench import path as pth
from crossbench.benchmarks.web_power.probe import WebPowerProbe
from crossbench.probes.metric import Metric
from crossbench.uploader import results_uploader

if TYPE_CHECKING:
  from collections.abc import Iterator, Sequence

  type _Table = dict[str, object]

_RESULTS_ROOTS: Final[tuple[str, ...]] = ("/results", "results")
# Symlinks that Crossbench keeps next to the run directories.
_RUN_ALIASES: Final[tuple[str, ...]] = ("latest", "first", "last")
_RESULTS_JSON: Final[str] = "cb.results.json"
_SYSTEM_DETAILS_GLOB: Final[str] = "*/stories/*/*/*/cb.system.details.json"
_STORY_COLUMN: Final[str] = "cb_story"
_TRACE_PROCESSOR_DIR: Final[str] = "trace_processor"

_POWER_SCORES_CSV: Final[str] = "power_scores.csv"
# Score files shown under a friendly title, in display order.
_SCORE_TABLES: Final[tuple[tuple[str, str], ...]] = (
  ("LoadLine Score", "loadline_probe.csv"),
  ("Benchmark Score", "benchmark_score.csv"),
  ("Web Power Scores", _POWER_SCORES_CSV),
  ("JetStream", "jetstream_probe.csv"),
  ("MotionMark", "motionmark_probe.csv"),
)
_CPU_TIME_CSV: Final[str] = "web_power_cpu_time.csv"
_POWER_RAILS_CSV: Final[str] = "power_rails.csv"
_MAX_TABLES: Final[int] = 6
_MAX_EXTRA_CSV_BYTES: Final[int] = 256 * 1024
_MISSING_VALUES: Final[tuple[str, ...]] = (
  "",
  "nan",
  "none",
  "null",
  "no data",
)
# Unix file type bits of a symbolic link with mode 0777, for zip entries.
_ZIP_SYMLINK_MODE: Final[int] = 0o120777
_ZIP_CREATED_ON_UNIX: Final[int] = 3


def _sorted_names(directory: pth.LocalPath) -> list[str]:
  return sorted(entry.name for entry in directory.iterdir())


def _is_real_dir(path: pth.LocalPath) -> bool:
  return not path.is_symlink() and path.is_dir()


def _latest_run_dir(base: pth.LocalPath) -> pth.LocalPath:
  latest_link = base / "latest"
  if latest_link.exists():
    return latest_link.resolve()
  run_dirs = [
    entry
    for entry in base.iterdir()
    if entry.name not in _RUN_ALIASES and entry.is_dir()
  ]
  if run_dirs:
    return max(run_dirs, key=lambda run_dir: run_dir.stat().st_mtime)
  return base.absolute()


def resolve_target_dir(explicit_dir: str | None = None) -> pth.LocalPath:
  """Finds the results directory to work on: the given or the latest run."""
  if explicit_dir and explicit_dir != "None":
    explicit_path = pth.LocalPath(explicit_dir)
    if explicit_path.exists():
      return explicit_path.resolve()
  for root in _RESULTS_ROOTS:
    base = pth.LocalPath(root)
    if base.exists():
      return _latest_run_dir(base)
  raise FileNotFoundError("No Crossbench results directory found.")


def _copy_or_filter_csv(
  src: pth.LocalPath, dst: pth.LocalPath, story_name: str
) -> None:
  """Copies a file; of a per-story CSV, only the rows of `story_name`."""
  if not src.name.endswith(".csv"):
    shutil.copy2(src, dst)
    return
  try:
    with src.open("r", encoding="utf-8", newline="") as csv_file:
      rows = list(csv.reader(csv_file))
  except Exception:  # noqa: BLE001
    # Whatever makes the file unreadable as CSV, it is exported unchanged.
    shutil.copy2(src, dst)
    return
  if not rows or _STORY_COLUMN not in rows[0]:
    shutil.copy2(src, dst)
    return
  story_index = rows[0].index(_STORY_COLUMN)
  filtered = [rows[0]] + [
    row
    for row in rows[1:]
    if len(row) > story_index and row[story_index] == story_name
  ]
  with dst.open("w", encoding="utf-8", newline="") as out_file:
    csv.writer(out_file).writerows(filtered)


def _stage_story_dirs(
  target_dir: pth.LocalPath, stage_dir: pth.LocalPath, story_name: str
) -> bool:
  """Copies the story's directory of every browser; False if none has it."""
  matched = False
  for browser in _sorted_names(target_dir):
    browser_dir = target_dir / browser
    if not _is_real_dir(browser_dir):
      continue
    story_src = browser_dir / "stories" / story_name
    if not story_src.is_dir():
      continue
    matched = True
    dst_stories = stage_dir / browser / "stories"
    dst_stories.mkdir(parents=True, exist_ok=True)
    browser_summary = browser_dir / _RESULTS_JSON
    if browser_summary.is_file():
      shutil.copy2(browser_summary, stage_dir / browser / _RESULTS_JSON)
    shutil.copytree(story_src, dst_stories / story_name, symlinks=True)
  return matched


def _stage_merged_files(
  target_dir: pth.LocalPath, stage_dir: pth.LocalPath, story_name: str
) -> None:
  """Copies the run-level files, narrowing merged CSVs to the story."""
  for name in _sorted_names(target_dir):
    src = target_dir / name
    if src.is_symlink():
      continue
    if src.is_file():
      _copy_or_filter_csv(src, stage_dir / name, story_name)
      continue
    if name != _TRACE_PROCESSOR_DIR or not src.is_dir():
      continue
    dst_dir = stage_dir / _TRACE_PROCESSOR_DIR
    dst_dir.mkdir(parents=True, exist_ok=True)
    for query_result in _sorted_names(src):
      query_src = src / query_result
      if query_src.is_file() and not query_src.is_symlink():
        _copy_or_filter_csv(query_src, dst_dir / query_result, story_name)


def _stage_story_subset(
  target_dir: pth.LocalPath, stage_dir: pth.LocalPath, story_name: str
) -> None:
  """Builds a results directory in `stage_dir` holding one story only."""
  if not _stage_story_dirs(target_dir, stage_dir, story_name):
    raise FileNotFoundError(
      f"Story results not found for '{story_name}' in {target_dir}"
    )
  _stage_merged_files(target_dir, stage_dir, story_name)


def _write_zip_symlink(
  archive: zipfile.ZipFile, arcname: str, link_target: str
) -> None:
  info = zipfile.ZipInfo(arcname)
  info.create_system = _ZIP_CREATED_ON_UNIX
  info.external_attr = _ZIP_SYMLINK_MODE << 16
  archive.writestr(info, link_target)


def _link_target(link: pth.LocalPath) -> str:
  # `Path.readlink()` would normalise the target; the archive keeps it as is.
  return os.readlink(link)  # noqa: PTH115


def _zip_directory(source_dir: pth.LocalPath) -> bytes:
  """Zips a directory, storing symlinks as symlinks."""
  buffer = io.BytesIO()
  with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
    # `Path.walk()` reports symlinks to directories as files, which would
    # change the order of the archive's entries.
    for root_str, dir_names, file_names in os.walk(source_dir):
      root = pth.LocalPath(root_str)
      for dir_name in list(dir_names):
        directory = root / dir_name
        if directory.is_symlink():
          _write_zip_symlink(
            archive,
            str(directory.relative_to(source_dir)),
            _link_target(directory),
          )
          dir_names.remove(dir_name)
      for file_name in file_names:
        file = root / file_name
        arcname = str(file.relative_to(source_dir))
        if file.is_symlink():
          _write_zip_symlink(archive, arcname, _link_target(file))
        elif file.is_file():
          archive.write(file, arcname)
  return buffer.getvalue()


def _create_upload_archive(source_dir: pth.LocalPath) -> dict[str, str | bytes]:
  if (source_dir / _RESULTS_JSON).is_file():
    validated = results_uploader.result_dir(source_dir)
  else:
    validated = source_dir.resolve()
  with tempfile.TemporaryDirectory() as tmp_dir:
    # The uploader has no public way to build the archive without sending it.
    archive_path = results_uploader._create_archive(  # noqa: SLF001
      validated, pth.LocalPath(tmp_dir)
    )
    return {
      "filename": archive_path.name,
      "bytes": archive_path.read_bytes(),
    }


@contextlib.contextmanager
def _export_dir(
  run_dir: str | None, story_name: str | None
) -> Iterator[pth.LocalPath]:
  """Yields the directory to export: the run, or a copy with one story."""
  target_dir = resolve_target_dir(run_dir)
  if not (story_name and story_name.strip()):
    yield target_dir
    return
  with tempfile.TemporaryDirectory() as stage_dir_str:
    stage_dir = pth.LocalPath(stage_dir_str)
    _stage_story_subset(target_dir, stage_dir, story_name.strip())
    yield stage_dir


def export_zip(
  run_dir: str | None = None, story_name: str | None = None
) -> bytes:
  """Returns a run's results as the bytes of a zip file."""
  with _export_dir(run_dir, story_name) as source_dir:
    return _zip_directory(source_dir)


def export_tar_gz(
  run_dir: str | None = None, story_name: str | None = None
) -> dict[str, str | bytes]:
  """Returns the upload archive of a run as `{filename, bytes}`."""
  with _export_dir(run_dir, story_name) as source_dir:
    return _create_upload_archive(source_dir)


def _is_column_empty(
  headers: Sequence[str], rows: Sequence[Sequence[str]], column: str
) -> bool:
  """Whether a column exists and holds no value in any row."""
  if column not in headers:
    return False
  index = headers.index(column)
  return all(
    index >= len(row) or (row[index] or "").strip().lower() in _MISSING_VALUES
    for row in rows
  )


def _has_power_rail_mapping(device_model: str) -> bool:
  try:
    query_config = WebPowerProbe._get_query_config()  # noqa: SLF001
    return bool(query_config.resolve_for_device_model(device_model))
  except Exception:  # noqa: BLE001
    # The note is only a hint: if the lookup fails, assume a mapping exists.
    return True


def _has_power_rail_rows(target_dir: pth.LocalPath) -> bool:
  rails_csv = target_dir / _TRACE_PROCESSOR_DIR / _POWER_RAILS_CSV
  if not rails_csv.is_file():
    return False
  try:
    with rails_csv.open("r", encoding="utf-8") as rails_file:
      return sum(1 for line in rails_file if line.strip()) > 1
  except OSError, UnicodeDecodeError:
    return False


def _odpm_note(target_dir: pth.LocalPath, device_model: str) -> str | None:
  """Explains why `odpm_total_mw` is empty, if a reason can be told."""
  if device_model and not _has_power_rail_mapping(device_model):
    return (
      f"odpm_total_mw has no values because public Crossbench has "
      f"no ODPM power-rail SQL mapping for '{device_model}' "
      f"(public mappings cover Pixel 9, 9a, 10, and 10a)."
    )
  if _has_power_rail_rows(target_dir):
    return None
  device_suffix = f" on '{device_model}'" if device_model else ""
  return (
    f"odpm_total_mw has no values because Perfetto recorded "
    f"no android.power_rails counters during the measured "
    f"interval{device_suffix}."
  )


def _power_score_notes(
  target_dir: pth.LocalPath, csv_text: str, device_model: str
) -> list[str]:
  """Explains empty columns of the Web Power score table."""
  try:
    rows = list(csv.reader(io.StringIO(csv_text)))
  except csv.Error:
    return []
  if len(rows) < 2:
    return []
  headers, data_rows = rows[0], rows[1:]

  notes = []
  if _is_column_empty(headers, data_rows, "odpm_total_mw"):
    odpm_note = _odpm_note(target_dir, device_model)
    if odpm_note:
      notes.append(odpm_note)

  bits_columns = [
    c for c in ("bits_cpu_mw", "bits_soc_total_mw") if c in headers
  ]
  if bits_columns and all(
    _is_column_empty(headers, data_rows, c) for c in bits_columns
  ):
    notes.append(
      "bits_cpu_mw and bits_soc_total_mw only populate when an "
      "external BITS hardware power monitor (--probe=bits) is attached."
    )
  return notes


def _read_device_model(details_path: pth.LocalPath) -> str:
  with details_path.open("r", encoding="utf-8") as details_file:
    details = json.load(details_file)
  android = details.get("Android")
  model = None
  if isinstance(android, dict):
    model = android.get("ro.product.model")
  model = model or details.get("model")
  if isinstance(model, str):
    return model.strip()
  return ""


def _find_device_model(target_dir: pth.LocalPath) -> str:
  """Returns the device model recorded by the first run that has one."""
  for details_path in sorted(target_dir.glob(_SYSTEM_DETAILS_GLOB), key=str):
    try:
      model = _read_device_model(details_path)
    except Exception:  # noqa: BLE001, S112
      # The file's content is not under our control; try the next run.
      continue
    if model:
      return model
  return ""


def _list_stories(target_dir: pth.LocalPath) -> list[dict[str, str]]:
  stories = []
  for browser in _sorted_names(target_dir):
    browser_dir = target_dir / browser
    stories_root = browser_dir / "stories"
    if not _is_real_dir(browser_dir) or not stories_root.is_dir():
      continue
    for story in _sorted_names(stories_root):
      story_dir = stories_root / story
      if not _is_real_dir(story_dir):
        continue
      stories.append(
        {
          "storyName": story,
          "browserName": browser,
          "storyDir": str(story_dir),
        }
      )
  return stories


def _speedometer_cell(browser_data: dict, metric_name: str) -> str:
  metric = browser_data.get("data", {}).get(metric_name, {})
  if isinstance(metric, dict) and "average" in metric:
    return Metric.format(metric["average"], metric.get("stddev"))
  return ""


def _speedometer_csv(json_path: pth.LocalPath) -> str | None:
  """Renders a Speedometer result as CSV, or None if there is nothing to show.

  The table has a row per test and a column per browser.
  """
  with json_path.open("r", encoding="utf-8") as json_file:
    data = json.load(json_file)
  if not isinstance(data, dict) or not data:
    return None
  first_data = next(iter(data.values())).get("data")
  if not isinstance(first_data, dict):
    return None
  metric_names = [
    name
    for name in first_data
    if "/" not in name
    and not name.startswith("Iteration-")
    and name != "Geomean"
  ]
  if not metric_names:
    return None
  buffer = io.StringIO()
  writer = csv.writer(buffer)
  writer.writerow(["Metric", *data.keys()])
  for name in metric_names:
    writer.writerow(
      [name, *[_speedometer_cell(browser, name) for browser in data.values()]]
    )
  return buffer.getvalue()


def _speedometer_tables(
  target_dir: pth.LocalPath, seen_paths: set[pth.LocalPath]
) -> list[_Table]:
  tables: list[_Table] = []
  for name in _sorted_names(target_dir):
    if not (name.startswith("speedometer") and name.endswith(".json")):
      continue
    json_path = target_dir / name
    if not json_path.is_file():
      continue
    try:
      csv_text = _speedometer_csv(json_path)
    except Exception:  # noqa: BLE001, S112
      # The file's shape depends on the Speedometer version; skip it rather
      # than lose the whole summary.
      continue
    if csv_text is None:
      continue
    tables.append(
      {"title": "Speedometer", "filename": name, "csvText": csv_text}
    )
    # The raw CSV next to it holds the same data in a noisier form.
    matching_csv = target_dir / (name[: -len(".json")] + ".csv")
    if matching_csv.is_file():
      seen_paths.add(matching_csv.resolve())
  return tables


def _score_tables(
  target_dir: pth.LocalPath, seen_paths: set[pth.LocalPath], device_model: str
) -> list[_Table]:
  tables: list[_Table] = []
  for title, name in _SCORE_TABLES:
    csv_path = target_dir / name
    if not csv_path.is_file():
      continue
    seen_paths.add(csv_path.resolve())
    csv_text = csv_path.read_text(encoding="utf-8")
    table: _Table = {"title": title, "filename": name, "csvText": csv_text}
    if name == _POWER_SCORES_CSV:
      notes = _power_score_notes(target_dir, csv_text, device_model)
      if notes:
        table["notes"] = notes
    tables.append(table)
  return tables


def _cpu_time_tables(
  target_dir: pth.LocalPath, seen_paths: set[pth.LocalPath]
) -> list[_Table]:
  csv_path = target_dir / _TRACE_PROCESSOR_DIR / _CPU_TIME_CSV
  if not csv_path.is_file():
    return []
  seen_paths.add(csv_path.resolve())
  csv_text = csv_path.read_text(encoding="utf-8")
  if sum(1 for line in csv_text.splitlines() if line.strip()) <= 1:
    return []
  return [
    {
      "title": "Web Power Chrome CPU Time",
      "filename": f"{_TRACE_PROCESSOR_DIR}/{_CPU_TIME_CSV}",
      "csvText": csv_text,
    }
  ]


def _extra_csv_tables(
  target_dir: pth.LocalPath, seen_paths: set[pth.LocalPath], limit: int
) -> list[_Table]:
  """Lists other small CSV files of the run, up to `limit` of them."""
  tables: list[_Table] = []
  for name in _sorted_names(target_dir):
    if len(tables) >= limit:
      break
    csv_path = target_dir / name
    resolved = csv_path.resolve()
    if (
      name.endswith(".csv")
      and resolved not in seen_paths
      and csv_path.is_file()
      and csv_path.stat().st_size <= _MAX_EXTRA_CSV_BYTES
    ):
      seen_paths.add(resolved)
      tables.append(
        {
          "title": name,
          "filename": name,
          "csvText": csv_path.read_text(encoding="utf-8"),
        }
      )
  return tables


def _collect_tables(
  target_dir: pth.LocalPath, device_model: str
) -> list[_Table]:
  seen_paths: set[pth.LocalPath] = set()
  tables = _speedometer_tables(target_dir, seen_paths)
  tables += _score_tables(target_dir, seen_paths, device_model)
  tables += _cpu_time_tables(target_dir, seen_paths)
  tables += _extra_csv_tables(target_dir, seen_paths, _MAX_TABLES - len(tables))
  return tables


def collect_summary(run_dir: str | None = None) -> dict[str, object]:
  """Describes a run for the page: its stories and its score tables."""
  try:
    target_dir = resolve_target_dir(run_dir)
  except FileNotFoundError:
    return {"runDir": "", "tables": [], "stories": []}
  device_model = _find_device_model(target_dir)
  summary: dict[str, object] = {
    "runDir": str(target_dir),
    "tables": _collect_tables(target_dir, device_model),
    "stories": _list_stories(target_dir),
  }
  if device_model:
    summary["deviceModel"] = device_model
  return summary


def collect_summary_json(run_dir: str | None = None) -> str:
  return json.dumps(collect_summary(run_dir))
