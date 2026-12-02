// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {sliceArchiveChunk} from '../../../src/cloud/gcs_client';
import {binAssetUrl, versionedUrl} from '../../../src/util/bin_assets';
import {appendBytes, concatBytes, readStreamBytes} from '../../../src/util/bytes';

describe('bytes helpers', () => {
  it('concatenates zero, single, and multiple byte chunks', () => {
    expect(concatBytes([])).toEqual(new Uint8Array(0));
    const single = new Uint8Array([1, 2, 3]);
    expect(concatBytes([single])).toBe(single);
    expect(concatBytes([
      new Uint8Array([1, 2]),
      new Uint8Array([3, 4, 5]),
    ])).toEqual(new Uint8Array([1, 2, 3, 4, 5]));
  });

  it('appends bytes without copying when base is empty', () => {
    const chunk = new Uint8Array([7, 8]);
    expect(appendBytes(new Uint8Array(0), chunk)).toBe(chunk);
    expect(appendBytes(new Uint8Array([5, 6]), chunk)).toEqual(new Uint8Array([
      5,
      6,
      7,
      8,
    ]));
  });

  it('reads streams and reports cumulative byte progress', async () => {
    const seen: number[] = [];
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new Uint8Array([10, 20]));
        controller.enqueue(new Uint8Array(0));
        controller.enqueue(new Uint8Array([30, 40, 50]));
        controller.close();
      },
    });
    const out = await readStreamBytes(stream, (loaded) => seen.push(loaded));
    expect(out).toEqual(new Uint8Array([10, 20, 30, 40, 50]));
    expect(seen).toEqual([2, 5]);
  });
});

describe('sliceArchiveChunk', () => {
  const data = Uint8Array.from([0, 1, 2, 3, 4, 5, 6, 7, 8, 9]);

  it('returns consecutive pieces and a short last one', () => {
    expect(Array.from(sliceArchiveChunk(data, 0, 4))).toEqual([0, 1, 2, 3]);
    expect(Array.from(sliceArchiveChunk(data, 4, 4))).toEqual([4, 5, 6, 7]);
    expect(Array.from(sliceArchiveChunk(data, 8, 4))).toEqual([8, 9]);
    expect(sliceArchiveChunk(data, 10, 4).length).toBe(0);
  });

  it('returns everything when no range is given', () => {
    expect(sliceArchiveChunk(data).length).toBe(10);
    expect(sliceArchiveChunk(data, undefined, undefined).length).toBe(10);
  });

  it('clamps out-of-range requests', () => {
    expect(sliceArchiveChunk(data, 50, 4).length).toBe(0);
    expect(Array.from(sliceArchiveChunk(data, -3, 2))).toEqual([0, 1]);
  });
});

describe('versionedUrl', () => {
  const versions = {'/bin/a.wasm': 'abc123'};

  it('appends the content version of a known file', () => {
    expect(versionedUrl('/bin/a.wasm', versions, 'build-1'))
        .toBe('/bin/a.wasm?v=abc123');
  });

  it('accepts paths without a leading slash', () => {
    expect(versionedUrl('bin/a.wasm', versions, 'build-1'))
        .toBe('/bin/a.wasm?v=abc123');
  });

  it('uses the per-build fallback for unknown files', () => {
    expect(versionedUrl('/bin/b.wasm', versions, 'build-1'))
        .toBe('/bin/b.wasm?v=build-1');
  });

  it('leaves the URL alone when no version is available', () => {
    expect(versionedUrl('/bin/b.wasm', {}, '')).toBe('/bin/b.wasm');
  });

  it('ignores inherited properties', () => {
    expect(versionedUrl('/toString', {}, '')).toBe('/toString');
  });
});

describe('binAssetUrl', () => {
  it('always versions the URL in a build', () => {
    expect(binAssetUrl('/bin/never-built.wasm'))
        .toMatch(/^\/bin\/never-built\.wasm\?v=.+/);
  });
});
