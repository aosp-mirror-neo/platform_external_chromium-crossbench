// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it, vi} from 'vitest';

import {serveHostCall} from '../../../src/app/host_server';
import {type AsyncHostApi} from '../../../src/protocol/host_api';
import {INTERRUPTED_MESSAGE, InterruptSignal} from '../../../src/protocol/interrupt_signal';
import {createSyncChannel, resetSyncChannel, waitForSyncReply} from '../../../src/protocol/sync_channel';
import {type HostCallMessage} from '../../../src/protocol/worker_protocol';

const noPoll = () => {};

/** A host API whose every service fails unless a test replaces it. */
function makeApi(overrides: Partial<AsyncHostApi>): AsyncHostApi {
  const unexpected = async(): Promise<never> => {
    throw new Error('unexpected host call');
  };
  return {
    shell: unexpected,
    pushFile: unexpected,
    pullFileChunk: unexpected,
    startDevTools: unexpected,
    stopDevTools: unexpected,
    switchTab: unexpected,
    sendCdpCommand: unexpected,
    spawnProcess: unexpected,
    writeProcessStdin: unexpected,
    closeProcessStdin: unexpected,
    readProcessLog: unexpected,
    killProcess: unexpected,
    gcsGetMetadata: unexpected,
    gcsDownloadChunk: unexpected,
    httpGet: unexpected,
    readStdin: unexpected,
    ...overrides,
  };
}

function hostCall(method: string, args: unknown[] = []): HostCallMessage {
  const channel = createSyncChannel(1024);
  resetSyncChannel(channel);
  return {kind: 'hostCall', method, args, channel};
}

describe('serveHostCall', () => {
  it('passes the arguments on and answers with bytes', async () => {
    const shell = vi.fn(async () => new TextEncoder().encode('Pixel 9\n'));
    const message = hostCall('shell', ['getprop ro.product.model']);

    await serveHostCall(message, makeApi({shell}), new InterruptSignal());

    expect(shell).toHaveBeenCalledWith('getprop ro.product.model');
    expect(waitForSyncReply(message.channel, noPoll))
        .toEqual(new TextEncoder().encode('Pixel 9\n'));
  });

  it('answers with structured values', async () => {
    const api = makeApi({
      httpGet: async (url) => ({status: 200, text: `body of ${url}`}),
      killProcess: async () => {},
    });

    const get = hostCall('httpGet', ['http://127.0.0.1:8080/json']);
    await serveHostCall(get, api, new InterruptSignal());
    expect(waitForSyncReply(get.channel, noPoll)).toEqual({
      status: 200,
      text: 'body of http://127.0.0.1:8080/json',
    });

    const kill = hostCall('killProcess', [3]);
    await serveHostCall(kill, api, new InterruptSignal());
    expect(waitForSyncReply(kill.channel, noPoll)).toBeNull();
  });

  it('keeps `this` for services that are methods', async () => {
    class Services {
      private readonly prefix = 'tab:';
      async switchTab(url: string): Promise<string> {
        return this.prefix + url;
      }
    }
    const services = new Services();
    const api = makeApi({switchTab: services.switchTab.bind(services)});
    const message = hostCall('switchTab', ['about:blank']);

    await serveHostCall(message, api, new InterruptSignal());

    expect(waitForSyncReply(message.channel, noPoll)).toBe('tab:about:blank');
  });

  it('reports a failing service to the worker', async () => {
    const api = makeApi({
      pullFileChunk: async () => {
        throw new Error('no such file');
      },
    });
    const message = hostCall('pullFileChunk', ['/sdcard/trace', 0, 16]);

    await serveHostCall(message, api, new InterruptSignal());

    expect(() => waitForSyncReply(message.channel, noPoll))
        .toThrow('no such file');
  });

  it('rejects a method that is not part of the host API', async () => {
    // `toString` exists on every object, but is not a host method.
    for (const method of ['formatDevice', 'toString', '__proto__']) {
      const message = hostCall(method);
      await serveHostCall(message, makeApi({}), new InterruptSignal());
      expect(() => waitForSyncReply(message.channel, noPoll))
          .toThrow(`Unknown host method: ${method}`);
    }
  });

  it('reports a reply that does not fit instead of leaving the worker blocked',
     async () => {
       const api = makeApi({shell: async () => new Uint8Array(4096)});
       const message = hostCall('shell', ['cat big']);

       await serveHostCall(message, api, new InterruptSignal());

       expect(() => waitForSyncReply(message.channel, noPoll))
           .toThrow(/exceeds the channel capacity/);
     });

  it('answers with an interrupt, without running the service', async () => {
    const shell = vi.fn(async () => new Uint8Array(0));
    const signal = new InterruptSignal();
    signal.trigger();
    const message = hostCall('shell', ['sleep 100']);

    await serveHostCall(message, makeApi({shell}), signal);

    expect(shell).not.toHaveBeenCalled();
    expect(() => waitForSyncReply(message.channel, noPoll))
        .toThrow(INTERRUPTED_MESSAGE);
  });
});
