# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Stand-in for the `tabulate` package.

It renders plain, column-aligned tables. The fancier table formats of the
real package all come out as the same simple layout, with ` | ` between
columns for the formats that draw vertical lines.
"""

from typing import TYPE_CHECKING, Final, Protocol, runtime_checkable

from . import module_stubs

if TYPE_CHECKING:
  from collections.abc import Iterable, Mapping, Sequence

type _Row = list[object]
type _Table = tuple[list[str], list[_Row]]
type _Headers = str | Sequence[object]

_PIPE_SEPARATED_FORMATS: Final[tuple[str, ...]] = (
  "presto",
  "github",
  "fancy_grid",
)


class _Values(Protocol):
  def tolist(self) -> list[list[object]]: ...


@runtime_checkable
class _DataFrameLike(Protocol):
  """What is used of a pandas `DataFrame`, without importing pandas."""

  columns: Iterable[object]
  values: _Values
  index: Iterable[object]


def _frame_table(frame: _DataFrameLike, showindex: object) -> _Table:
  cols = [str(c) for c in list(frame.columns)]
  raw_rows = frame.values.tolist()
  if showindex is not True:
    return cols, [list(r) for r in raw_rows]
  index_values = list(frame.index)
  rows = [[index_values[i], *r] for i, r in enumerate(raw_rows)]
  return ["", *cols], rows


def _mapping_table(columns: Mapping[object, object]) -> _Table:
  cols = [str(k) for k in columns]
  col_lists = [
    list(v) if isinstance(v, (list, tuple)) else [v] for v in columns.values()
  ]
  row_count = max((len(c) for c in col_lists), default=0)
  rows = [
    [c[row] if row < len(c) else "" for c in col_lists]
    for row in range(row_count)
  ]
  return cols, rows


def _records_table(
  records: Sequence[Mapping[object, object]], headers: _Headers
) -> _Table:
  if headers == "keys" or not headers:
    keys = list(dict.fromkeys(k for record in records for k in record))
  else:
    keys = list(headers)
  rows = [[record.get(k, "") for k in keys] for record in records]
  return [str(k) for k in keys], rows


def _rows_table(seq: Sequence[object], headers: _Headers) -> _Table:
  rows = [list(r) if isinstance(r, (list, tuple)) else [r] for r in seq]
  if headers == "firstrow" and rows:
    return [str(c) for c in rows[0]], rows[1:]
  if isinstance(headers, (list, tuple)) and headers:
    return [str(h) for h in headers], rows
  return [], rows


def _to_table(
  tabular_data: object, headers: _Headers, showindex: object
) -> _Table:
  if isinstance(tabular_data, _DataFrameLike):
    return _frame_table(tabular_data, showindex)
  if isinstance(tabular_data, dict):
    return _mapping_table(tabular_data)
  # Anything else that is given is a sequence of rows.
  seq = list(tabular_data or [])  # pyrefly: ignore[bad-argument-type]
  if seq and isinstance(seq[0], dict):
    return _records_table(seq, headers)
  return _rows_table(seq, headers)


def _format_cell(value: object, floatfmt: str) -> str:
  if value is None:
    return ""
  if not isinstance(value, float):
    return str(value)
  try:
    return format(value, floatfmt)
  except TypeError, ValueError:
    # An unusable float format falls back to the default rendering.
    return str(value)


def _render(cols: list[str], rows: list[list[str]], tablefmt: str) -> str:
  col_count = max([len(cols)] + [len(r) for r in rows] + [0])
  if col_count == 0:
    return ""
  widths = [
    max(
      [len(cols[i]) if i < len(cols) else 0]
      + [len(r[i]) if i < len(r) else 0 for r in rows]
    )
    for i in range(col_count)
  ]
  sep = " | " if tablefmt in _PIPE_SEPARATED_FORMATS else "  "

  def pad_row(row: list[str]) -> str:
    return sep.join(
      (row[i] if i < len(row) else "").ljust(widths[i])
      for i in range(col_count)
    ).rstrip()

  lines = []
  if cols:
    lines.append(pad_row(cols))
    if tablefmt != "plain":
      lines.append(sep.join("-" * w for w in widths).rstrip())
  lines.extend(pad_row(r) for r in rows)
  return "\n".join(lines)


def tabulate(
  tabular_data: object,
  headers: _Headers = (),
  tablefmt: str = "plain",
  floatfmt: str = "g",
  showindex: object = "default",
  **kwargs: object,
) -> str:
  """Formats a `DataFrame`, a dict of columns or a list of rows as text."""
  del kwargs
  cols, rows = _to_table(tabular_data, headers, showindex)
  str_rows = [[_format_cell(c, floatfmt) for c in r] for r in rows]
  return _render(cols, str_rows, tablefmt)


def install() -> None:
  module_stubs.register_module("tabulate", tabulate=tabulate)
