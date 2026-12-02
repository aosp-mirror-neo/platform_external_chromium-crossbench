// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {InterruptSignal} from '../../../src/protocol/interrupt_signal';

describe('InterruptSignal', () => {
  it('starts with nothing requested', () => {
    const signal = new InterruptSignal();
    expect(signal.isInterrupted()).toBe(false);
    expect(signal.wasInterrupted()).toBe(false);
    expect(signal.consume()).toBe(false);
  });

  it('is seen by a second signal on the same shared memory', () => {
    const pageSignal = new InterruptSignal();
    const sharedBuffer = pageSignal.sharedBuffer;
    expect(sharedBuffer).not.toBeNull();
    const workerSignal = new InterruptSignal(sharedBuffer!);

    pageSignal.trigger();
    expect(workerSignal.isInterrupted()).toBe(true);
    expect(workerSignal.wasInterrupted()).toBe(true);
  });

  it('keeps the interrupt on record after it was consumed', () => {
    const pageSignal = new InterruptSignal();
    const workerSignal = new InterruptSignal(pageSignal.sharedBuffer!);
    pageSignal.trigger();

    expect(workerSignal.consume()).toBe(true);
    expect(workerSignal.isInterrupted()).toBe(false);
    expect(workerSignal.consume()).toBe(false);
    // The page can still tell that the run was stopped by the user.
    expect(pageSignal.wasInterrupted()).toBe(true);
  });

  it('forgets everything when cleared', () => {
    const pageSignal = new InterruptSignal();
    const workerSignal = new InterruptSignal(pageSignal.sharedBuffer!);
    pageSignal.trigger();
    workerSignal.consume();

    pageSignal.clear();
    expect(workerSignal.isInterrupted()).toBe(false);
    expect(workerSignal.wasInterrupted()).toBe(false);
  });

  it('records an interrupt that is acknowledged without being pending', () => {
    // Python acknowledges after catching KeyboardInterrupt, by which time
    // Pyodide has already reset the pending byte itself.
    const signal = new InterruptSignal();
    signal.acknowledge();
    expect(signal.isInterrupted()).toBe(false);
    expect(signal.wasInterrupted()).toBe(true);
  });

  it('exposes the pending flag in the encoding Pyodide polls', () => {
    const signal = new InterruptSignal();
    const pyodideView = signal.pyodideInterruptBuffer;
    expect(pyodideView.length).toBe(1);
    signal.trigger();
    // 2 is SIGINT.
    expect(pyodideView[0]).toBe(2);
    // Pyodide resets the byte once it raised KeyboardInterrupt.
    pyodideView[0] = 0;
    expect(signal.isInterrupted()).toBe(false);
    expect(signal.wasInterrupted()).toBe(true);
  });

  it('works on unshared memory within one thread', () => {
    const signal = new InterruptSignal(new ArrayBuffer(8));
    expect(signal.sharedBuffer).toBeNull();
    signal.trigger();
    expect(signal.consume()).toBe(true);
    expect(signal.wasInterrupted()).toBe(true);
  });
});
