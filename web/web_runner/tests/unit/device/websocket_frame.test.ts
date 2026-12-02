// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {decodeWebSocketFrame, encodeWebSocketFrame, WEBSOCKET_OPCODE_CLOSE, WEBSOCKET_OPCODE_TEXT} from '../../../src/device/websocket_frame';

describe('WebSocket framing', () => {
  it('encodes and decodes masked WebSocket frames across payload sizes', () => {
    for (const len of [12, 300, 70_000]) {
      const text = 'x'.repeat(len);
      const frame = encodeWebSocketFrame(text, true);
      const decoded = decodeWebSocketFrame(frame);
      expect(decoded).not.toBeNull();
      expect(decoded!.fin).toBe(true);
      expect(decoded!.opcode).toBe(1);
      expect(new TextDecoder().decode(decoded!.payload)).toBe(text);
    }
  });

  it('masks by default and leaves unmasked payloads readable', () => {
    const masked = encodeWebSocketFrame('hello');
    expect(masked[1] & 0x80).toBe(0x80);
    expect(masked.length).toBe(2 + 4 + 5);

    const unmasked = encodeWebSocketFrame('hello', false);
    expect(Array.from(unmasked)).toEqual([
      0x81, 5, ...new TextEncoder().encode('hello')
    ]);
  });

  it('uses the header size that the payload length needs', () => {
    expect(encodeWebSocketFrame('x'.repeat(125), false).length).toBe(2 + 125);
    expect(encodeWebSocketFrame('x'.repeat(126), false).length).toBe(4 + 126);
    expect(encodeWebSocketFrame('x'.repeat(65_535), false).length)
        .toBe(4 + 65_535);
    expect(encodeWebSocketFrame('x'.repeat(65_536), false).length)
        .toBe(10 + 65_536);
  });

  it('reports an incomplete frame as not there yet', () => {
    for (const len of [5, 300, 70_000]) {
      for (const masked of [true, false]) {
        const frame = encodeWebSocketFrame('x'.repeat(len), masked);
        const cuts = [0, 1, 2, 3, 5, 9, 11, frame.length - 1];
        for (const cut of cuts.filter((cut) => cut < frame.length)) {
          expect(decodeWebSocketFrame(frame.subarray(0, cut))).toBeNull();
        }
      }
    }
  });

  it('consumes only the first of several buffered frames', () => {
    const first = encodeWebSocketFrame('one', false);
    const second = encodeWebSocketFrame('second', false);
    const buffer = new Uint8Array(first.length + second.length);
    buffer.set(first);
    buffer.set(second, first.length);

    const decoded = decodeWebSocketFrame(buffer)!;
    expect(new TextDecoder().decode(decoded.payload)).toBe('one');
    expect(decoded.bytesConsumed).toBe(first.length);
    const rest = decodeWebSocketFrame(buffer.subarray(decoded.bytesConsumed))!;
    expect(new TextDecoder().decode(rest.payload)).toBe('second');
    expect(rest.opcode).toBe(WEBSOCKET_OPCODE_TEXT);
  });

  it('decodes a frame that starts in the middle of a larger buffer', () => {
    const frame = encodeWebSocketFrame('x'.repeat(70_000), true);
    const padded = new Uint8Array(frame.length + 7);
    padded.set(frame, 7);
    const decoded = decodeWebSocketFrame(padded.subarray(7))!;
    expect(decoded.payload.length).toBe(70_000);
    expect(decoded.bytesConsumed).toBe(frame.length);
  });

  it('decodes close frames and non-final frames', () => {
    const close = decodeWebSocketFrame(new Uint8Array([0x88, 0x00]))!;
    expect(close.opcode).toBe(WEBSOCKET_OPCODE_CLOSE);
    expect(close.fin).toBe(true);
    expect(close.payload.length).toBe(0);

    const fragment = decodeWebSocketFrame(new Uint8Array([0x01, 0x01, 0x41]))!;
    expect(fragment.fin).toBe(false);
    expect(Array.from(fragment.payload)).toEqual([0x41]);
  });

  it('refuses payload lengths that cannot be represented', () => {
    const frame = new Uint8Array(10);
    frame[0] = 0x81;
    frame[1] = 127;
    frame.fill(0xff, 2);
    expect(() => decodeWebSocketFrame(frame)).toThrow(/MAX_SAFE_INTEGER/);
  });
});
