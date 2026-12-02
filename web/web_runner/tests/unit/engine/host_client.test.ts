// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {HostCallError, HostClient} from '../../../src/engine/host_client';
import {INTERRUPTED_MESSAGE, InterruptSignal} from '../../../src/protocol/interrupt_signal';
import {type ReplyValue, writeSyncError, writeSyncReply} from '../../../src/protocol/sync_channel';
import {type HostCallMessage} from '../../../src/protocol/worker_protocol';

/**
 * A page that answers at once, from inside `postMessage`. A real page
 * answers later from another thread; a single-threaded test cannot, as the
 * client blocks the thread while it waits.
 */
function immediatePage(answer: (message: HostCallMessage) => ReplyValue) {
  const received: HostCallMessage[] = [];
  const post = (message: HostCallMessage) => {
    received.push(message);
    try {
      writeSyncReply(message.channel, answer(message));
    } catch (error) {
      writeSyncError(message.channel, (error as Error).message);
    }
  };
  return {post, received};
}

describe('HostClient', () => {
  it('sends the method and arguments, and returns bytes as bytes', () => {
    const page = immediatePage(() => new Uint8Array([1, 2, 3]));
    const client = new HostClient(page.post, new InterruptSignal());

    const stdout = client.call('shell', 'getprop ro.product.model', 'input');

    expect(stdout).toEqual(new Uint8Array([1, 2, 3]));
    expect(page.received).toHaveLength(1);
    expect(page.received[0].method).toBe('shell');
    expect(page.received[0].args).toEqual([
      'getprop ro.product.model', 'input'
    ]);
  });

  it('returns structured replies with their types', () => {
    const page = immediatePage((message) => {
      switch (message.method) {
        case 'spawnProcess':
          return 7;
        case 'readProcessLog':
          return {text: 'log', nextOffset: 3, isExited: true, exitCode: 0};
        case 'gcsGetMetadata':
          return null;
        default:
          return undefined;
      }
    });
    const client = new HostClient(page.post, new InterruptSignal());

    expect(client.call('spawnProcess', 'wpr replay')).toBe(7);
    expect(client.call('readProcessLog', 7, 0)).toEqual({
      text: 'log',
      nextOffset: 3,
      isExited: true,
      exitCode: 0,
    });
    expect(client.call('gcsGetMetadata', 'gs://bucket/missing')).toBeNull();
  });

  it('reuses one channel for consecutive calls', () => {
    const page = immediatePage((message) => String(message.args[0]));
    const client = new HostClient(page.post, new InterruptSignal());

    expect(client.call('switchTab', 'https://a.example'))
        .toBe('https://a.example');
    expect(client.call('switchTab', 'b')).toBe('b');
    expect(page.received[0].channel).toBe(page.received[1].channel);
  });

  it('throws a HostCallError naming the method when the page fails', () => {
    const page = immediatePage(() => {
      throw new Error('ADB device is not connected.');
    });
    const client = new HostClient(page.post, new InterruptSignal());

    let caught: unknown;
    try {
      client.call('pushFile', '/data/local/tmp/wpr', new Uint8Array(1));
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(HostCallError);
    expect((caught as HostCallError).method).toBe('pushFile');
    expect((caught as HostCallError).reason)
        .toBe('ADB device is not connected.');
    expect((caught as HostCallError).message)
        .toBe('Host call pushFile failed: ADB device is not connected.');
  });

  it('does not call the page when an interrupt is pending', () => {
    const page = immediatePage(() => 'unused');
    const signal = new InterruptSignal();
    const client = new HostClient(page.post, signal);
    signal.trigger();

    expect(() => client.call('startDevTools')).toThrow(INTERRUPTED_MESSAGE);
    expect(page.received).toHaveLength(0);
    // The interrupt was consumed, and stays on record.
    expect(signal.isInterrupted()).toBe(false);
    expect(signal.wasInterrupted()).toBe(true);
  });

  it('abandons a call that is interrupted while the page is busy', () => {
    const signal = new InterruptSignal();
    // The page never answers; the user interrupts instead.
    const client = new HostClient(() => signal.trigger(), signal);

    expect(() => client.call('readStdin', 'Continue?', 0))
        .toThrow(INTERRUPTED_MESSAGE);
  });

  it('discards a reply that arrives together with an interrupt', () => {
    const signal = new InterruptSignal();
    const page = immediatePage(() => {
      signal.trigger();
      return 'answered';
    });
    const client = new HostClient(page.post, signal);

    expect(() => client.call('switchTab', 'about:blank'))
        .toThrow(INTERRUPTED_MESSAGE);
  });
});
