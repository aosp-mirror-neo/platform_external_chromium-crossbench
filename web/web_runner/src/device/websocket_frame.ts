// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Encoding and decoding of WebSocket frames (RFC 6455), as far as the
 * DevTools connection needs them.
 */

export const WEBSOCKET_OPCODE_TEXT = 1;
export const WEBSOCKET_OPCODE_CLOSE = 8;

export interface WebSocketFrame {
  fin: boolean;
  opcode: number;
  payload: Uint8Array;
  /** Length of the whole frame, header included. */
  bytesConsumed: number;
}

/** Encodes a single, final text frame. Clients must mask their frames. */
export function encodeWebSocketFrame(
    payload: string|Uint8Array, masked: boolean = true): Uint8Array {
  const data =
      typeof payload === 'string' ? new TextEncoder().encode(payload) : payload;

  const length = data.length;
  let headerLength = 2;

  if (length > 65535) {
    headerLength += 8;
  } else if (length > 125) {
    headerLength += 2;
  }

  if (masked) {
    headerLength += 4;
  }

  const frame = new Uint8Array(headerLength + length);
  frame[0] = 0x80 | WEBSOCKET_OPCODE_TEXT;  // FIN bit set.

  let offset = 2;
  if (length > 65535) {
    frame[1] = masked ? 0x80 | 127 : 127;
    const view = new DataView(frame.buffer, frame.byteOffset);
    view.setBigUint64(2, BigInt(length), false);
    offset = 10;
  } else if (length > 125) {
    frame[1] = masked ? 0x80 | 126 : 126;
    const view = new DataView(frame.buffer, frame.byteOffset);
    view.setUint16(2, length, false);
    offset = 4;
  } else {
    frame[1] = masked ? 0x80 | length : length;
  }

  if (masked) {
    const maskKey = new Uint8Array(4);
    crypto.getRandomValues(maskKey);
    frame.set(maskKey, offset);
    offset += 4;

    for (let i = 0; i < length; i++) {
      frame[offset + i] = data[i] ^ maskKey[i % 4];
    }
  } else {
    frame.set(data, offset);
  }

  return frame;
}

/**
 * Decodes the frame at the start of `buffer`. Returns null if the buffer
 * does not hold a complete frame yet.
 */
export function decodeWebSocketFrame(buffer: Uint8Array): WebSocketFrame|null {
  if (buffer.length < 2) {
    return null;
  }

  const fin = (buffer[0] & 0x80) !== 0;
  const opcode = buffer[0] & 0x0f;
  const isMasked = (buffer[1] & 0x80) !== 0;
  let payloadLen = buffer[1] & 0x7f;

  let offset = 2;
  if (payloadLen === 126) {
    if (buffer.length < 4) {
      return null;
    }
    payloadLen = (buffer[2] << 8) | buffer[3];
    offset = 4;
  } else if (payloadLen === 127) {
    if (buffer.length < 10) {
      return null;
    }
    const view =
        new DataView(buffer.buffer, buffer.byteOffset, buffer.byteLength);
    const bigLen = view.getBigUint64(2, false);
    if (bigLen > BigInt(Number.MAX_SAFE_INTEGER)) {
      throw new Error('WebSocket frame payload exceeds MAX_SAFE_INTEGER');
    }
    payloadLen = Number(bigLen);
    offset = 10;
  }

  let maskOffset = -1;
  if (isMasked) {
    if (buffer.length < offset + 4) {
      return null;
    }
    maskOffset = offset;
    offset += 4;
  }

  const totalLen = offset + payloadLen;
  if (buffer.length < totalLen) {
    return null;
  }

  const payload = new Uint8Array(payloadLen);
  if (isMasked) {
    for (let i = 0; i < payloadLen; i++) {
      payload[i] = buffer[offset + i] ^ buffer[maskOffset + (i % 4)];
    }
  } else {
    payload.set(buffer.subarray(offset, totalLen));
  }

  return {fin, opcode, payload, bytesConsumed: totalLen};
}
