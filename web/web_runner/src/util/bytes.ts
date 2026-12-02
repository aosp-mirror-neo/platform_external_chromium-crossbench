// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Shared `Uint8Array` concatenation and `ReadableStream<Uint8Array>` helpers.
 */

export function concatBytes(chunks: ReadonlyArray<Uint8Array>): Uint8Array {
  if (chunks.length === 0) {
    return new Uint8Array(0);
  }
  if (chunks.length === 1) {
    return chunks[0];
  }
  let totalLen = 0;
  for (const chunk of chunks) {
    totalLen += chunk.byteLength;
  }
  const out = new Uint8Array(totalLen);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return out;
}

export function appendBytes(base: Uint8Array, chunk: Uint8Array): Uint8Array {
  return base.byteLength === 0 ? chunk : concatBytes([base, chunk]);
}

export async function readStreamBytes(
    stream: ReadableStream<Uint8Array>,
    onProgress?: (loaded: number) => void,
    ): Promise<Uint8Array> {
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let loaded = 0;
  while (true) {
    const {done, value} = await reader.read();
    if (done) {
      break;
    }
    if (value && value.byteLength > 0) {
      chunks.push(value);
      loaded += value.byteLength;
      onProgress?.(loaded);
    }
  }
  return concatBytes(chunks);
}
