// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * A one-reply channel over a `SharedArrayBuffer`, which lets the engine
 * worker block on an answer that the page computes asynchronously.
 *
 * Python inside Pyodide runs synchronously, so the worker cannot `await` the
 * page. It posts a request together with a channel buffer and sleeps on the
 * buffer with `Atomics.wait` until the page has written the reply into it.
 *
 * Layout: two 32-bit integers, the reply state and the payload length in
 * bytes, followed by the payload.
 */

/** A value that survives `JSON.stringify` followed by `JSON.parse`. */
export type JsonValue =
    null|boolean|number|string|JsonValue[]|{[key: string]: JsonValue};

export type JsonObject = {
  [key: string]: JsonValue
};

/** What a reply can carry: raw bytes, or anything JSON can express. */
export type ReplyValue = Uint8Array|JsonValue|undefined;

const STATE_INDEX = 0;
const LENGTH_INDEX = 1;
const HEADER_BYTES = 2 * Int32Array.BYTES_PER_ELEMENT;

const ReplyState = {
  PENDING: 0,
  BYTES: 1,
  JSON: 2,
  ERROR: 3,
} as const;

/**
 * Room for one reply. File transfers are cut into chunks of
 * `FILE_TRANSFER_CHUNK_BYTES`, which must stay below this.
 */
export const SYNC_CHANNEL_BYTES = 32 * 1024 * 1024;

/** Size of the pieces in which files cross the channel. */
export const FILE_TRANSFER_CHUNK_BYTES = 16 * 1024 * 1024;

/** Thrown by the waiting side when the page answered with an error. */
export class SyncReplyError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'SyncReplyError';
  }
}

/**
 * Allocates a channel buffer. Throws where `SharedArrayBuffer` is not
 * available, which is any page that is not cross-origin isolated.
 */
export function createSyncChannel(capacityBytes = SYNC_CHANNEL_BYTES):
    SharedArrayBuffer {
  if (typeof SharedArrayBuffer === 'undefined') {
    throw new Error(
        'Synchronous communication requires SharedArrayBuffer, which is ' +
        'unavailable in this environment.');
  }
  return new SharedArrayBuffer(HEADER_BYTES + capacityBytes);
}

/** Marks the channel as waiting for a reply. Call before posting it. */
export function resetSyncChannel(channel: SharedArrayBuffer): void {
  const header = new Int32Array(channel, 0, 2);
  Atomics.store(header, LENGTH_INDEX, 0);
  Atomics.store(header, STATE_INDEX, ReplyState.PENDING);
}

function writePayload(
    channel: SharedArrayBuffer, state: number, payload: Uint8Array): void {
  const capacity = channel.byteLength - HEADER_BYTES;
  if (payload.byteLength > capacity) {
    throw new RangeError(
        `Reply of ${payload.byteLength} bytes exceeds the channel capacity ` +
        `of ${capacity} bytes.`);
  }
  new Uint8Array(channel, HEADER_BYTES).set(payload);
  const header = new Int32Array(channel, 0, 2);
  Atomics.store(header, LENGTH_INDEX, payload.byteLength);
  Atomics.store(header, STATE_INDEX, state);
  Atomics.notify(header, STATE_INDEX);
}

/** Page side: answers the pending request with `value`. */
export function writeSyncReply(
    channel: SharedArrayBuffer, value: ReplyValue): void {
  if (value instanceof Uint8Array) {
    writePayload(channel, ReplyState.BYTES, value);
    return;
  }
  const json = JSON.stringify(value ?? null);
  writePayload(channel, ReplyState.JSON, new TextEncoder().encode(json));
}

/** Page side: answers the pending request with a failure. */
export function writeSyncError(
    channel: SharedArrayBuffer, message: string): void {
  const capacity = channel.byteLength - HEADER_BYTES;
  const bytes = new TextEncoder().encode(message);
  // An error always fits: a long message is cut rather than lost.
  writePayload(channel, ReplyState.ERROR, bytes.subarray(0, capacity));
}

function readReply(channel: SharedArrayBuffer): ReplyValue {
  const header = new Int32Array(channel, 0, 2);
  const state = Atomics.load(header, STATE_INDEX);
  const length = Atomics.load(header, LENGTH_INDEX);
  // Copied out, because the channel is reused for the next request.
  const payload = new Uint8Array(channel, HEADER_BYTES, length).slice();
  switch (state) {
    case ReplyState.BYTES:
      return payload;
    case ReplyState.JSON:
      return JSON.parse(new TextDecoder().decode(payload)) as JsonValue;
    case ReplyState.ERROR:
      throw new SyncReplyError(new TextDecoder().decode(payload));
    default:
      throw new Error(`Unexpected sync channel state: ${state}`);
  }
}

/**
 * Worker side: blocks until the page has replied, then returns the reply or
 * throws `SyncReplyError`. `onPoll` runs before each wait of `pollMs` and
 * once more when the reply is in; it may throw to abandon the wait, which
 * is how a user interrupt gets through to blocked Python code.
 */
export function waitForSyncReply(
    channel: SharedArrayBuffer, onPoll: () => void, pollMs = 100): ReplyValue {
  const header = new Int32Array(channel, 0, 2);
  while (Atomics.load(header, STATE_INDEX) === ReplyState.PENDING) {
    onPoll();
    Atomics.wait(header, STATE_INDEX, ReplyState.PENDING, pollMs);
  }
  onPoll();
  return readReply(channel);
}
