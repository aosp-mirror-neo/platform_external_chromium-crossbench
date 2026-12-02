// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {createSyncChannel, resetSyncChannel, SyncReplyError, waitForSyncReply, writeSyncError, writeSyncReply} from '../../../src/protocol/sync_channel';

const noPoll = () => {};

describe('sync channel', () => {
  it('carries bytes unchanged', () => {
    const channel = createSyncChannel(64);
    resetSyncChannel(channel);
    writeSyncReply(channel, new Uint8Array([0, 255, 7]));
    expect(waitForSyncReply(channel, noPoll)).toEqual(new Uint8Array([
      0, 255, 7
    ]));
  });

  it('carries an empty byte reply as bytes, not as nothing', () => {
    const channel = createSyncChannel(64);
    resetSyncChannel(channel);
    writeSyncReply(channel, new Uint8Array(0));
    expect(waitForSyncReply(channel, noPoll)).toEqual(new Uint8Array(0));
  });

  it('carries JSON values, with their types', () => {
    const channel = createSyncChannel(256);
    for (const value
             of [42,
                 'text with "quotes" and ünïcödé',
                 true,
                 null,
                 {status: 200, nested: {list: [1, 'two', null]}},
    ]) {
      resetSyncChannel(channel);
      writeSyncReply(channel, value);
      expect(waitForSyncReply(channel, noPoll)).toEqual(value);
    }
  });

  it('turns a reply without a value into null', () => {
    const channel = createSyncChannel(64);
    resetSyncChannel(channel);
    writeSyncReply(channel, undefined);
    expect(waitForSyncReply(channel, noPoll)).toBeNull();
  });

  it('throws the error the page answered with', () => {
    const channel = createSyncChannel(64);
    resetSyncChannel(channel);
    writeSyncError(channel, 'device unplugged');
    expect(() => waitForSyncReply(channel, noPoll))
        .toThrowError(new SyncReplyError('device unplugged'));
  });

  it('refuses a reply that does not fit, leaving the request pending', () => {
    const channel = createSyncChannel(4);
    resetSyncChannel(channel);
    expect(() => writeSyncReply(channel, new Uint8Array(5)))
        .toThrow(/exceeds the channel capacity of 4 bytes/);

    // The page reports the failure instead, which always fits.
    writeSyncError(channel, 'too large to send');
    expect(() => waitForSyncReply(channel, noPoll)).toThrow('too ');
  });

  it('does not leak a previous reply into the next one', () => {
    const channel = createSyncChannel(64);
    resetSyncChannel(channel);
    writeSyncReply(channel, 'a long first reply');
    waitForSyncReply(channel, noPoll);

    resetSyncChannel(channel);
    writeSyncReply(channel, 'short');
    expect(waitForSyncReply(channel, noPoll)).toBe('short');
  });

  it('polls while waiting and lets the poll abandon the wait', () => {
    const channel = createSyncChannel(64);
    resetSyncChannel(channel);
    let polls = 0;
    const interruptOnThirdPoll = () => {
      polls++;
      if (polls === 3) {
        throw new Error('interrupted');
      }
    };
    // Nobody replies, so only the poll can end the wait.
    expect(() => waitForSyncReply(channel, interruptOnThirdPoll, 1))
        .toThrow('interrupted');
    expect(polls).toBe(3);
  });

  it('polls once more when the reply is already in', () => {
    const channel = createSyncChannel(64);
    resetSyncChannel(channel);
    writeSyncReply(channel, 'ready');
    let polls = 0;
    expect(waitForSyncReply(channel, () => {
      polls++;
    })).toBe('ready');
    expect(polls).toBe(1);
  });
});
