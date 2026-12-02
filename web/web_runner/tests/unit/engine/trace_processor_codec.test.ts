// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {decodeQueryResult, ProtoWriter} from '../../../src/engine/trace_processor_codec';

describe('TraceProcessor Protobuf Codec', () => {
  it('decodes Perfetto QueryResult protobuf batches across cell types', () => {
    const f64 = new Uint8Array(8);
    new DataView(f64.buffer).setFloat64(0, 42.5, true);

    const batch = new ProtoWriter();
    // Cell types: 2=varint, 3=float64, 4=string, 1=null, 5=blob.
    batch.writeBytesField(1, new Uint8Array([2, 3, 4, 1, 5]));
    batch.writeBytesField(2, new Uint8Array([99]));
    batch.writeBytesField(3, f64);
    batch.writeBytesField(4, new Uint8Array([0xde, 0xad]));
    batch.writeStringField(5, 'idle-cnn\0');
    batch.writeVarintField(6, 1);

    const outer = new ProtoWriter();
    for (const col of ['power_mw', 'volts', 'story', 'note', 'raw']) {
      outer.writeStringField(1, col);
    }
    outer.writeNestedMessage(3, batch);

    const parsed = decodeQueryResult(outer.finish());
    expect(parsed.columns).toEqual([
      'power_mw',
      'volts',
      'story',
      'note',
      'raw',
    ]);
    expect(parsed.rows).toEqual([
      [99, 42.5, 'idle-cnn', null, new Uint8Array([0xde, 0xad])],
    ]);
  });
});
