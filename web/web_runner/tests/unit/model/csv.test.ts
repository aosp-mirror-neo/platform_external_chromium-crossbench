// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {parseCsvRows} from '../../../src/model/csv';

describe('parseCsvRows', () => {
  it('parses RFC-4180 CSV rows', () => {
    const csv = 'cb_browser,cb_story,odpm_total_mw\n' +
        '"chrome,canary",idle-cnn,245.5\n' +
        'total,geomean,210.0\n';
    const rows = parseCsvRows(csv);
    expect(rows).toEqual([
      ['cb_browser', 'cb_story', 'odpm_total_mw'],
      ['chrome,canary', 'idle-cnn', '245.5'],
      ['total', 'geomean', '210.0'],
    ]);
  });

  it('reads quoted quotes and line breaks, and any line ending', () => {
    expect(parseCsvRows('a,"say ""hi""","two\nlines"\r\nb,c,d\rlast,,'))
        .toEqual([
          ['a', 'say "hi"', 'two\nlines'],
          ['b', 'c', 'd'],
          ['last', '', ''],
        ]);
  });

  it('leaves out rows with only blank cells', () => {
    expect(parseCsvRows('a,b\n\n , \nc,d')).toEqual([['a', 'b'], ['c', 'd']]);
    expect(parseCsvRows('')).toEqual([]);
  });
});
