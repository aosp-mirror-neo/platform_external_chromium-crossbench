// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {CdpClient} from '../../../src/device/cdp_client';
import {decodeWebSocketFrame, encodeWebSocketFrame} from '../../../src/device/websocket_frame';

import {FakeSocketStream} from './fake_socket_stream';

interface SentRequest {
  id: number;
  method: string;
  params?: Record<string, unknown>;
  sessionId?: string;
}

const UPGRADE_RESPONSE = 'HTTP/1.1 101 Switching Protocols\r\n' +
    'Upgrade: websocket\r\nConnection: Upgrade\r\n\r\n';

function reply(sock: FakeSocketStream, message: object): void {
  sock.pushServerChunk(encodeWebSocketFrame(JSON.stringify(message), false));
}

/**
 * A socket that completes the WebSocket upgrade, and then hands each request
 * to `respond`, recording them all.
 */
function upgradingSocket(respond: (request: SentRequest) => void = () => {}):
    {sock: FakeSocketStream, sentRequests: SentRequest[]} {
  const sock = new FakeSocketStream();
  const sentRequests: SentRequest[] = [];
  let handshakeDone = false;
  sock.onWrite = (chunk) => {
    if (!handshakeDone) {
      handshakeDone = true;
      sock.pushServerText(UPGRADE_RESPONSE);
      return;
    }
    const decoded = decodeWebSocketFrame(chunk)!;
    const request = JSON.parse(new TextDecoder().decode(decoded.payload));
    sentRequests.push(request);
    respond(request);
  };
  return {sock, sentRequests};
}

describe('CdpClient', () => {
  it('upgrades over HTTP 101, routes CDP sessions, and rejects on close',
     async () => {
       const sock = new FakeSocketStream();
       const sentRequests: SentRequest[] = [];
       let handshakeDone = false;

       sock.onWrite = (chunk) => {
         if (!handshakeDone) {
           const reqStr = new TextDecoder().decode(chunk);
           expect(reqStr).toContain('GET /devtools/browser/b1 HTTP/1.1');
           handshakeDone = true;
           sock.pushServerChunk(new TextEncoder().encode(
               'HTTP/1.1 101 Switching Protocols\r\n' +
               'Upgrade: websocket\r\nConnection: Upgrade\r\n\r\n'));
           return;
         }
         const decoded = decodeWebSocketFrame(chunk)!;
         const req = JSON.parse(new TextDecoder().decode(decoded.payload));
         sentRequests.push(req);

         if (req.method === 'Target.getTargets') {
           sock.pushServerChunk(encodeWebSocketFrame(
               JSON.stringify({
                 id: req.id,
                 result: {targetInfos: [{targetId: 't-page-1', type: 'page'}]},
               }),
               false));
         } else if (req.method === 'Target.attachToTarget') {
           sock.pushServerChunk(encodeWebSocketFrame(
               JSON.stringify({id: req.id, result: {sessionId: 'sess-42'}}),
               false));
         } else if (req.method === 'Page.navigate') {
           sock.pushServerChunk(encodeWebSocketFrame(
               JSON.stringify({id: req.id, result: {frameId: 'f-1'}}), false));
         } else if (req.method === 'Runtime.evaluate') {
           sock.pushServerChunk(encodeWebSocketFrame(
               JSON.stringify({
                 id: req.id,
                 error: {code: -32000, message: 'SyntaxError'},
               }),
               false));
         }
       };

       const client = new CdpClient(sock);
       await client.connect('/devtools/browser/b1');
       const sid = await client.initBrowserSession();
       expect(sid).toBe('sess-42');

       // Page-scoped commands automatically carry sessionId, while Target.* did
       // not.
       const navRes = await client.send<{frameId: string}>(
           'Page.navigate', {url: 'https://example.com'});
       expect(navRes.frameId).toBe('f-1');
       expect(
           sentRequests.find(
                           (r) => r.method === 'Target.getTargets')!.sessionId)
           .toBeUndefined();
       expect(sentRequests.find((r) => r.method === 'Page.navigate')!.sessionId)
           .toBe('sess-42');

       await expect(client.send('Runtime.evaluate', {
         expression: 'bad('
       })).rejects.toThrow(/CDP Error -32000: SyntaxError/);

       // Remote WebSocket close frame (opcode 8) rejects pending requests.
       sock.onWrite = undefined;
       const pending = client.send('Browser.getVersion');
       const closeFrame = new Uint8Array([0x88, 0x00]);
       sock.pushServerChunk(closeFrame);
       await expect(pending).rejects.toThrow(/close frame/);
     });

  it('is not connected, and refuses to send, before connect()', async () => {
    const client = new CdpClient(new FakeSocketStream());
    expect(client.isConnected).toBe(false);
    await expect(client.send('Browser.getVersion'))
        .rejects.toThrow('CDP client is not connected to a socket');
    await client.disconnect();
    await expect(client.connect())
        .rejects.toThrow('CDP client has been disconnected');
  });

  it('fails to connect if the server refuses the upgrade', async () => {
    const refusing = new FakeSocketStream();
    refusing.pushServerText('HTTP/1.1 404 Not Found\r\n\r\n');
    const client = new CdpClient(refusing);
    await expect(client.connect('/devtools/browser/b1'))
        .rejects.toThrow('HTTP WebSocket Upgrade failed.');
    expect(client.isConnected).toBe(false);

    const closing = new FakeSocketStream();
    closing.pushServerText('HTTP/1.1 101 Swit');
    closing.pushServerChunk(null);
    await expect(new CdpClient(closing).connect('/x'))
        .rejects.toThrow(/Socket closed while waiting/);
  });

  it('keeps the bytes that arrive right after the upgrade response',
     async () => {
       const sock = new FakeSocketStream();
       const response = new TextEncoder().encode(UPGRADE_RESPONSE);
       const frame = encodeWebSocketFrame(
           JSON.stringify({id: 1, result: {product: 'Chrome'}}), false);
       let upgraded = false;
       sock.onWrite = () => {
         if (upgraded) {
           // The rest of the reply to the first request.
           sock.pushServerChunk(frame.subarray(3));
           return;
         }
         upgraded = true;
         // The response, directly followed by the start of a frame.
         const chunk = new Uint8Array(response.length + 3);
         chunk.set(response);
         chunk.set(frame.subarray(0, 3), response.length);
         sock.pushServerChunk(chunk);
       };
       const client = new CdpClient(sock);
       await client.connect('/devtools/browser/b1');
       expect(client.isConnected).toBe(true);

       expect(await client.send('Browser.getVersion')).toEqual({
         product: 'Chrome'
       });
     });

  it('creates a page target if there is none', async () => {
    const {sock, sentRequests} = upgradingSocket((request) => {
      if (request.method === 'Target.getTargets') {
        reply(sock, {
          id: request.id,
          result: {targetInfos: [{targetId: 'worker', type: 'worker'}]},
        });
      } else if (request.method === 'Target.createTarget') {
        reply(sock, {id: request.id, result: {targetId: 'new-page'}});
      } else if (request.method === 'Target.attachToTarget') {
        reply(sock, {id: request.id, result: {sessionId: 'sess-new'}});
      }
    });
    const client = new CdpClient(sock);
    await client.connect('/devtools/browser/b1');

    expect(await client.initBrowserSession()).toBe('sess-new');
    expect(sentRequests.map((request) => request.method)).toEqual([
      'Target.getTargets', 'Target.createTarget', 'Target.attachToTarget'
    ]);
    expect(sentRequests[1].params).toEqual({url: 'about:blank'});
    expect(sentRequests[2].params)
        .toEqual({targetId: 'new-page', flatten: true});
  });

  it('switches to a new tab and survives a failing activation', async () => {
    const {sock, sentRequests} = upgradingSocket((request) => {
      if (request.method === 'Target.createTarget') {
        reply(sock, {id: request.id, result: {targetId: 'tab-2'}});
      } else if (request.method === 'Target.attachToTarget') {
        reply(sock, {id: request.id, result: {sessionId: 'sess-tab-2'}});
      } else if (request.method === 'Target.activateTarget') {
        reply(sock, {id: request.id, error: {code: -1, message: 'headless'}});
      } else {
        reply(sock, {id: request.id, result: {}});
      }
    });
    const client = new CdpClient(sock);
    await client.connect('/devtools/browser/b1');

    expect(await client.switchTab('https://example.com')).toBe('sess-tab-2');
    expect(sentRequests[0].params).toEqual({url: 'https://example.com'});

    // The new tab's session is now the default one, unless overridden.
    await client.send('Page.reload');
    await client.send('Page.reload', {}, 'other-session');
    await client.send('Browser.getVersion');
    expect(sentRequests.slice(3).map((request) => request.sessionId)).toEqual([
      'sess-tab-2', 'other-session', undefined
    ]);
  });

  it('follows a session attached through a plain send()', async () => {
    const {sock, sentRequests} = upgradingSocket((request) => {
      const result =
          request.method === 'Target.attachToTarget' ? {sessionId: 's-9'} : {};
      reply(sock, {id: request.id, result});
    });
    const client = new CdpClient(sock);
    await client.connect('/devtools/browser/b1');

    await client.send('Page.enable');
    await client.send('Target.attachToTarget', {targetId: 't', flatten: true});
    await client.send('Page.enable');
    expect(sentRequests.map((request) => request.sessionId)).toEqual([
      undefined, undefined, 's-9'
    ]);
  });

  it('includes error data, and ignores events and malformed messages',
     async () => {
       const {sock} = upgradingSocket((request) => {
         sock.pushServerChunk(encodeWebSocketFrame('not json', false));
         sock.pushServerChunk(encodeWebSocketFrame('null', false));
         reply(sock, {method: 'Page.loadEventFired', params: {}});
         reply(sock, {id: 9999, result: 'for nobody'});
         if (request.method === 'A.text') {
           reply(sock, {
             id: request.id,
             error: {code: 1, message: 'Bad', data: 'details'},
           });
         } else {
           reply(sock, {
             id: request.id,
             error: {code: 2, message: 'Worse', data: {why: 'x'}},
           });
         }
       });
       const client = new CdpClient(sock);
       await client.connect('/devtools/browser/b1');

       await expect(client.send('A.text'))
           .rejects.toThrow('CDP Error 1: Bad (details)');
       await expect(client.send('A.object'))
           .rejects.toThrow('CDP Error 2: Worse ({"why":"x"})');
     });

  it('rejects pending requests when the socket ends or on disconnect',
     async () => {
       const {sock} = upgradingSocket();
       const client = new CdpClient(sock);
       await client.connect('/devtools/browser/b1');
       const pending = client.send('Browser.getVersion');
       sock.pushServerChunk(null);
       await expect(pending).rejects.toThrow(
           'CDP socket closed (EOF received)');
       expect(client.isConnected).toBe(false);

       const second = upgradingSocket();
       const other = new CdpClient(second.sock);
       await other.connect('/devtools/browser/b1');
       const waiting = other.send('Browser.getVersion');
       const rejection =
           expect(waiting).rejects.toThrow('CDP client disconnected');
       await other.disconnect();
       await rejection;
       expect(second.sock.closed).toBe(true);
       expect(other.isConnected).toBe(false);
     });

  it('rejects pending requests when reading fails, or writing does',
     async () => {
       const sock = new FakeSocketStream();
       let failRead: (error: Error) => void = () => {};
       let reads = 0;
       const readNormally = sock.read.bind(sock);
       sock.read = () => {
         reads++;
         // The first read is the upgrade response.
         if (reads === 1) {
           return readNormally();
         }
         return new Promise((_, reject) => {
           failRead = reject;
         });
       };
       sock.pushServerText(UPGRADE_RESPONSE);
       const client = new CdpClient(sock);
       await client.connect('/devtools/browser/b1');
       const pending = client.send('Browser.getVersion');
       failRead(new Error('USB transfer failed'));
       await expect(pending).rejects.toThrow(
           'CDP read loop error: USB transfer failed');
       expect(client.isConnected).toBe(false);

       const second = upgradingSocket();
       const other = new CdpClient(second.sock);
       await other.connect('/devtools/browser/b1');
       second.sock.write = async () => {
         throw new Error('write failed');
       };
       await expect(other.send('Browser.getVersion'))
           .rejects.toThrow('write failed');
       expect(other.isConnected).toBe(true);
     });
});
