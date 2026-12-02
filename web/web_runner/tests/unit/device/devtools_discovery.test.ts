// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {DEFAULT_DEVTOOLS_SOCKET, findDevToolsSocket, getBrowserUpgradePath, parseDevToolsVersion, WebAdbSocketStream} from '../../../src/device/devtools_discovery';

describe('DevTools discovery', () => {
  it('extracts /devtools/browser upgrade path from DevTools JSON', () => {
    expect(getBrowserUpgradePath({
      webSocketDebuggerUrl: 'ws://127.0.0.1:9222/devtools/browser/abc-123',
    })).toBe('/devtools/browser/abc-123');
  });

  it('rejects version info without a usable debugger URL', () => {
    expect(() => getBrowserUpgradePath(undefined))
        .toThrow('Missing webSocketDebuggerUrl');
    expect(() => getBrowserUpgradePath({}))
        .toThrow('Missing webSocketDebuggerUrl');
    expect(() => getBrowserUpgradePath({
             webSocketDebuggerUrl: 'ws://127.0.0.1/devtools/page/1',
           }))
        .toThrow('does not contain "/devtools/browser"');
  });

  it('finds the DevTools socket among the unix sockets', () => {
    const unixSockets = [
      'Num       RefCount Protocol Flags    Type St Inode Path',
      '0000000000000000: 00000002 00000000 00010000 0001 01 12345 ' +
          '@jdwp-control',
      '0000000000000000: 00000002 00000000 00010000 0001 01 23456 ' +
          '@chrome_devtools_remote_4242',
      '0000000000000000: 00000002 00000000 00010000 0001 01 34567 ' +
          '@chrome_devtools_remote',
    ].join('\n');
    expect(findDevToolsSocket(unixSockets))
        .toBe('localabstract:chrome_devtools_remote_4242');
    expect(findDevToolsSocket('x @chrome_devtools_remote\n'))
        .toBe(DEFAULT_DEVTOOLS_SOCKET);
  });

  it('says so if there is no DevTools socket', () => {
    expect(() => findDevToolsSocket('x @webview_devtools_remote_1\n'))
        .toThrow('No Chrome DevTools socket found in /proc/net/unix.');
    expect(() => findDevToolsSocket('')).toThrow(/Ensure Chrome is running/);
  });

  it('parses the /json/version body', () => {
    const info = parseDevToolsVersion(
        ' {"Browser":"Chrome/1","webSocketDebuggerUrl":"ws://h/devtools/' +
            'browser/1"}\r\n',
        'localabstract:sock');
    expect(info.webSocketDebuggerUrl).toBe('ws://h/devtools/browser/1');
    expect(info.Browser).toBe('Chrome/1');
  });

  it('rejects an empty or malformed /json/version body', () => {
    expect(() => parseDevToolsVersion(' \r\n', 'localabstract:sock'))
        .toThrow(
            'Empty HTTP response body from localabstract:sock /json/version');
    expect(() => parseDevToolsVersion('<html>', 'localabstract:sock'))
        .toThrow(
            'Failed to parse DevTools version JSON from localabstract:sock.');
  });
});

describe('WebAdbSocketStream', () => {
  function setUp() {
    const written: Uint8Array[] = [];
    let serverSide!: ReadableStreamDefaultController<Uint8Array>;
    let writableClosed = false;
    let closeCallbackCalls = 0;
    const stream = new WebAdbSocketStream(
        new ReadableStream<Uint8Array>({
          start(controller) {
            serverSide = controller;
          },
        }),
        new WritableStream<Uint8Array>({
          write(chunk) {
            written.push(chunk);
          },
          close() {
            writableClosed = true;
          },
        }),
        async () => {
          closeCallbackCalls++;
        });
    return {
      stream,
      written,
      serverSide,
      isWritableClosed: () => writableClosed,
      closeCallbackCalls: () => closeCallbackCalls,
    };
  }

  it('reads chunks until the end, which it reports as null', async () => {
    const {stream, serverSide} = setUp();
    serverSide.enqueue(new Uint8Array([1, 2]));
    serverSide.enqueue(new Uint8Array([3]));
    serverSide.close();
    expect(await stream.read()).toEqual(new Uint8Array([1, 2]));
    expect(await stream.read()).toEqual(new Uint8Array([3]));
    expect(await stream.read()).toBeNull();
  });

  it('writes chunks through', async () => {
    const {stream, written} = setUp();
    await stream.write(new Uint8Array([7, 8]));
    expect(written).toEqual([new Uint8Array([7, 8])]);
  });

  it('closes both directions and then the socket', async () => {
    const {stream, isWritableClosed, closeCallbackCalls} = setUp();
    const pendingRead = stream.read();
    await stream.close();
    expect(isWritableClosed()).toBe(true);
    expect(await pendingRead).toBeNull();
    expect(closeCallbackCalls()).toBe(1);
  });

  it('still closes the socket if the streams have already failed', async () => {
    const {stream, serverSide, closeCallbackCalls} = setUp();
    serverSide.error(new Error('transport lost'));
    await expect(stream.read()).rejects.toThrow('transport lost');
    await stream.close();
    expect(closeCallbackCalls()).toBe(1);
  });
});
