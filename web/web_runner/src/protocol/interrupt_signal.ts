// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The user's request to stop a run, visible to the page and to the engine
 * worker at once.
 *
 * It holds two flags in eight bytes of memory:
 * - "pending": an interrupt has been requested and nothing has reacted to it
 *   yet. This is the byte Pyodide polls to raise `KeyboardInterrupt`, in
 *   the encoding Pyodide expects (2, the number of SIGINT).
 * - "raised": an interrupt was requested at some point since `clear()`. It
 *   stays set after the pending flag was consumed, so that the end of a run
 *   can tell "stopped by the user" from "failed".
 *
 * With `SharedArrayBuffer` both sides see the same memory. Without it the
 * signal still works within one thread, which is all that tests need.
 */

const SIGINT = 2;
const PENDING_BYTE = 0;
const RAISED_OFFSET = 4;
const SIGNAL_BYTES = 8;

/** The message of the error that abandons a blocked host call. */
export const INTERRUPTED_MESSAGE =
    'BenchmarkExecutionInterrupted: Stopped by user';

function allocate(): SharedArrayBuffer|ArrayBuffer {
  return typeof SharedArrayBuffer === 'undefined' ?
      new ArrayBuffer(SIGNAL_BYTES) :
      new SharedArrayBuffer(SIGNAL_BYTES);
}

export class InterruptSignal {
  private pending: Uint8Array;
  private raised: Int32Array;

  /** Pass another signal's `sharedBuffer` to observe that signal. */
  constructor(private buffer: SharedArrayBuffer|ArrayBuffer = allocate()) {
    this.pending = new Uint8Array(buffer, PENDING_BYTE, 1);
    this.raised = new Int32Array(buffer, RAISED_OFFSET, 1);
  }

  /** Binds this signal to a shared buffer received during worker `init`. */
  attach(buffer: SharedArrayBuffer): void {
    this.buffer = buffer;
    this.pending = new Uint8Array(buffer, PENDING_BYTE, 1);
    this.raised = new Int32Array(buffer, RAISED_OFFSET, 1);
  }

  /** The memory to hand to the other thread, or null if it is not shared. */
  get sharedBuffer(): SharedArrayBuffer|null {
    return typeof SharedArrayBuffer !== 'undefined' &&
            this.buffer instanceof SharedArrayBuffer ?
        this.buffer :
        null;
  }

  /** The view to pass to Pyodide's `setInterruptBuffer`. */
  get pyodideInterruptBuffer(): Uint8Array {
    return this.pending;
  }

  /** Requests an interrupt. */
  trigger(): void {
    Atomics.store(this.raised, 0, 1);
    Atomics.store(this.pending, 0, SIGINT);
  }

  /** True while a requested interrupt has not been reacted to. */
  isInterrupted(): boolean {
    return Atomics.load(this.pending, 0) === SIGINT;
  }

  /** True if an interrupt was requested since the last `clear()`. */
  wasInterrupted(): boolean {
    return Atomics.load(this.raised, 0) === 1;
  }

  /** Marks the pending interrupt as handled; it stays on record. */
  acknowledge(): void {
    Atomics.store(this.raised, 0, 1);
    Atomics.store(this.pending, 0, 0);
  }

  /** Acknowledges a pending interrupt and reports whether there was one. */
  consume(): boolean {
    if (!this.isInterrupted()) {
      return false;
    }
    this.acknowledge();
    return true;
  }

  /** Forgets everything, before the next run. */
  clear(): void {
    Atomics.store(this.raised, 0, 0);
    Atomics.store(this.pending, 0, 0);
  }
}
