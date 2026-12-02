# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Stand-in for the `xlsxwriter` package.

Crossbench writes a merged `.xlsx` file and asserts that it exists, so this
writes a valid, minimal workbook: cell values and formulas, no formatting.
"""

import importlib.util
import sys
import zipfile
from typing import TYPE_CHECKING, Final
from xml.sax.saxutils import escape as xml_escape

from . import module_stubs

if TYPE_CHECKING:
  from collections.abc import Callable

_XML_HEADER: Final[str] = (
  '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
)
_SHEET_NS: Final[str] = (
  "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
)
_DOC_REL: Final[str] = (
  "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
)
_PKG_REL: Final[str] = (
  "http://schemas.openxmlformats.org/package/2006/relationships"
)
_PKG_CONTENT_TYPES: Final[str] = (
  "http://schemas.openxmlformats.org/package/2006/content-types"
)
_SHEET_MIME: Final[str] = (
  "application/vnd.openxmlformats-officedocument.spreadsheetml"
)


def _ignore_call(*args: object, **kwargs: object) -> None:
  """Accepts the formatting calls that this stand-in does not implement."""
  del args, kwargs


def xl_rowcol_to_cell(
  row: int, col: int, *args: object, **kwargs: object
) -> str:
  """Converts zero-based indices to a cell name: (0, 27) is `AB1`."""
  del args, kwargs
  name, col = "", col + 1
  while col:
    col, rem = divmod(col - 1, 26)
    name = chr(ord("A") + rem) + name
  return f"{name}{row + 1}"


class Worksheet:
  def __init__(self) -> None:
    # Maps (row, col) to the cell's XML after `<c r="...">`'s attributes.
    self._cells: Final[dict[tuple[int, int], str]] = {}

  def write(
    self, row: int, col: int, val: object, *args: object, **kwargs: object
  ) -> None:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
      self.write_number(row, col, val, *args, **kwargs)
    elif isinstance(val, str) and val.startswith("="):
      self.write_formula(row, col, val, *args, **kwargs)
    else:
      self.write_string(row, col, val, *args, **kwargs)

  def write_string(
    self, row: int, col: int, val: object, *args: object, **kwargs: object
  ) -> None:
    del args, kwargs
    self._cells[(row, col)] = (
      f' t="inlineStr"><is><t>{xml_escape(str(val))}</t></is>'
    )

  def write_number(
    self, row: int, col: int, val: float, *args: object, **kwargs: object
  ) -> None:
    del args, kwargs
    self._cells[(row, col)] = f"><v>{float(val)!r}</v>"

  def write_formula(
    self, row: int, col: int, formula: object, *args: object, **kwargs: object
  ) -> None:
    del args, kwargs
    self._cells[(row, col)] = f"><f>{xml_escape(str(formula).lstrip('='))}</f>"

  def __getattr__(self, name: str) -> Callable[..., None]:
    del name
    return _ignore_call

  def to_xml(self) -> str:
    rows: dict[int, list[str]] = {}
    for (row, col), body in sorted(self._cells.items()):
      rows.setdefault(row, []).append(
        f'<c r="{xl_rowcol_to_cell(row, col)}"{body}</c>'
      )
    sheet_data = "".join(
      f'<row r="{row + 1}">{"".join(cells)}</row>'
      for row, cells in rows.items()
    )
    return (
      f'{_XML_HEADER}<worksheet xmlns="{_SHEET_NS}">'
      f"<sheetData>{sheet_data}</sheetData></worksheet>"
    )


class Workbook:
  def __init__(self, path: object, *args: object, **kwargs: object) -> None:
    del args, kwargs
    self._path: Final[str] = str(path)
    self._sheets: Final[list[tuple[str, Worksheet]]] = []

  def add_worksheet(
    self, name: str | None = None, *args: object, **kwargs: object
  ) -> Worksheet:
    del args, kwargs
    sheet = Worksheet()
    self._sheets.append((name or f"Sheet{len(self._sheets) + 1}", sheet))
    return sheet

  def __getattr__(self, name: str) -> Callable[..., None]:
    del name
    return _ignore_call

  def _content_types_xml(self) -> str:
    overrides = "".join(
      f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
      f'ContentType="{_SHEET_MIME}.worksheet+xml"/>'
      for i in self._sheet_numbers()
    )
    return (
      f'{_XML_HEADER}<Types xmlns="{_PKG_CONTENT_TYPES}">'
      '<Default Extension="rels" ContentType='
      '"application/vnd.openxmlformats-package.relationships+xml"/>'
      '<Default Extension="xml" ContentType="application/xml"/>'
      '<Override PartName="/xl/workbook.xml" '
      f'ContentType="{_SHEET_MIME}.sheet.main+xml"/>{overrides}</Types>'
    )

  def _root_rels_xml(self) -> str:
    return (
      f'{_XML_HEADER}<Relationships xmlns="{_PKG_REL}">'
      f'<Relationship Id="rId1" Type="{_DOC_REL}/officeDocument"'
      ' Target="xl/workbook.xml"/></Relationships>'
    )

  def _workbook_xml(self) -> str:
    sheets = "".join(
      f'<sheet name="{xml_escape(name, {chr(34): "&quot;"})}" '
      f'sheetId="{i}" r:id="rId{i}"/>'
      for i, (name, _) in zip(self._sheet_numbers(), self._sheets, strict=True)
    )
    return (
      f'{_XML_HEADER}<workbook xmlns="{_SHEET_NS}" '
      f'xmlns:r="{_DOC_REL}"><sheets>{sheets}</sheets>'
      "</workbook>"
    )

  def _workbook_rels_xml(self) -> str:
    relationships = "".join(
      f'<Relationship Id="rId{i}" Type="{_DOC_REL}/worksheet" '
      f'Target="worksheets/sheet{i}.xml"/>'
      for i in self._sheet_numbers()
    )
    return (
      f'{_XML_HEADER}<Relationships xmlns="{_PKG_REL}">'
      f"{relationships}</Relationships>"
    )

  def _sheet_numbers(self) -> range:
    return range(1, len(self._sheets) + 1)

  def close(self) -> None:
    """Writes the workbook file."""
    with zipfile.ZipFile(self._path, "w", zipfile.ZIP_DEFLATED) as zf:
      zf.writestr("[Content_Types].xml", self._content_types_xml())
      zf.writestr("_rels/.rels", self._root_rels_xml())
      zf.writestr("xl/workbook.xml", self._workbook_xml())
      zf.writestr("xl/_rels/workbook.xml.rels", self._workbook_rels_xml())
      for i, (_, sheet) in zip(
        self._sheet_numbers(), self._sheets, strict=True
      ):
        zf.writestr(f"xl/worksheets/sheet{i}.xml", sheet.to_xml())


def _has_real_xlsxwriter() -> bool:
  return (
    "xlsxwriter" in sys.modules
    or importlib.util.find_spec("xlsxwriter") is not None
  )


def install() -> None:
  """Registers the stand-in, unless the real package is available."""
  if _has_real_xlsxwriter():
    return
  module_stubs.register_module("xlsxwriter", is_package=True, Workbook=Workbook)
  module_stubs.register_module(
    "xlsxwriter.utility", xl_rowcol_to_cell=xl_rowcol_to_cell
  )
