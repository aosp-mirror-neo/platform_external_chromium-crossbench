// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The score tables of a batch of results, built from the CSV text and the
 * notes that a run produced, and the badge that says how the run ended.
 */

import {parseCsvRows} from '../model/csv';
import {formatPowerCellValue, isMissingCellValue, isTotalRowLabel} from '../model/results_format';
import {type ResultBatch} from '../model/results_history';
import {type ResultsTableSummary} from '../protocol/worker_protocol';

import {el} from './dom';

/** Says that a batch failed, or else how many stories it ran. */
export function buildBatchStatusBadge(batch: ResultBatch): HTMLElement {
  const storyCount = batch.summary.stories?.length ?? 0;
  let text = 'Completed';
  if (batch.failed) {
    text = 'Failed';
  } else if (storyCount > 0) {
    text = `${storyCount} ${storyCount === 1 ? 'story' : 'stories'}`;
  }
  return el('span', {
    className: `status-badge ${batch.failed ? 'expired' : 'connected'}`,
    text,
  });
}

function buildMissingCell(): HTMLElement {
  return el('td', null, el('span', {
              className: 'cell-missing',
              title: 'No value recorded',
              text: '—',
            }));
}

/** The cell in column `index`, whose heading is `header`. */
function buildScoreCell(
    index: number, header: string, cell: string): HTMLElement {
  if (index > 0 && isMissingCellValue(cell)) {
    return buildMissingCell();
  }
  const formatted = index > 0 ? formatPowerCellValue(header, cell) : cell;
  return el('td', {
    text: formatted,
    // A rounded value shows what was measured in its tooltip.
    title: formatted !== cell.trim() ? cell.trim() : undefined,
  });
}

function buildScoreRow(headers: string[], row: string[]): HTMLElement {
  const colCount = Math.max(headers.length, row.length);
  const cells: HTMLElement[] = [];
  for (let c = 0; c < colCount; c++) {
    cells.push(buildScoreCell(c, headers[c] ?? '', row[c] ?? ''));
  }
  return el(
      'tr', {
        className: isTotalRowLabel(row[0] || '') ? 'score-total-row' : undefined
      },
      cells);
}

function buildCsvTable(csvText: string): HTMLElement {
  const rows = parseCsvRows(csvText);
  if (rows.length === 0) {
    return el('div', {text: '(empty CSV)'});
  }
  const headers = rows[0];
  return el(
      'table',
      {className: 'score-table'},
      el('thead', null,
         el('tr', null, headers.map((col) => el('th', {text: col})))),
      el('tbody', null,
         rows.slice(1).map((row) => buildScoreRow(headers, row))),
  );
}

/** A score table under its title, with the notes that explain it. */
export function buildResultTableBlock(table: ResultsTableSummary): HTMLElement {
  return el(
      'div',
      {className: 'result-table-block'},
      el('h4', {
        className: 'result-table-heading',
        text: `${table.title} (${table.filename})`,
      }),
      table.notes && table.notes.length > 0 ?
          el('div', {className: 'result-table-notes'},
             table.notes.map((line) => el('p', {text: line}))) :
          null,
      el('div', {className: 'table-scroll-wrap'}, buildCsvTable(table.csvText)),
  );
}
