// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {httpGetOverStream, parseHttpResponse, type SocketHttpRequest} from '../../../src/device/socket_http';

import {FakeSocketStream} from './fake_socket_stream';

function request(overrides: Partial<SocketHttpRequest> = {}):
    SocketHttpRequest {
  return {
    socketSpec: 'tcp:8080',
    pathAndQuery: '/status',
    hostHeader: 'localhost',
    timeoutMs: 2000,
    ...overrides,
  };
}

/**
 * A socket that sends `chunks` once the request has been written. A null
 * chunk is the end of the stream.
 */
function respondingSocket(...chunks: Array<string|Uint8Array|null>):
    FakeSocketStream {
  const sock = new FakeSocketStream();
  sock.onWrite = () => {
    for (const chunk of chunks) {
      if (typeof chunk === 'string') {
        sock.pushServerText(chunk);
      } else {
        sock.pushServerChunk(chunk);
      }
    }
  };
  return sock;
}

describe('httpGetOverStream', () => {
  it('writes an HTTP/1.1 GET request that asks to close', async () => {
    const sock =
        respondingSocket('HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n');
    await httpGetOverStream(
        sock, request({pathAndQuery: '/a?b=c', hostHeader: '127.0.0.1:8080'}));
    expect(sock.writtenText())
        .toBe(
            'GET /a?b=c HTTP/1.1\r\n' +
            'Host: 127.0.0.1:8080\r\n' +
            'Connection: close\r\n\r\n');
  });

  it('adds the leading slash that a path lacks', async () => {
    const sock =
        respondingSocket('HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n');
    await httpGetOverStream(sock, request({pathAndQuery: 'json/version'}));
    expect(sock.writtenText()).toContain('GET /json/version HTTP/1.1\r\n');
  });

  it('stops at Content-Length without waiting for the stream to end',
     async () => {
       const sock = respondingSocket(
           'HTTP/1.1 404 Not Found\r\ncontent-length: 5\r\n\r\n', 'he', 'llo');
       const started = Date.now();
       const response = await httpGetOverStream(sock, request());
       expect(response).toEqual({status: 404, text: 'hello'});
       expect(Date.now() - started).toBeLessThan(1000);
       expect(sock.closed).toBe(true);
     });

  it('counts Content-Length in bytes, not in characters', async () => {
    const body = new TextEncoder().encode('é€');
    expect(body.byteLength).toBe(5);
    const sock = respondingSocket(
        'HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\n', body.subarray(0, 1),
        body.subarray(1, 3), body.subarray(3));
    const response = await httpGetOverStream(sock, request());
    expect(response).toEqual({status: 200, text: 'é€'});
  });

  it('stops at a JSON-looking body without Content-Length', async () => {
    const sock = respondingSocket(
        'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{"webSocket',
        'DebuggerUrl":"ws://x"}\n');
    const started = Date.now();
    const response = await httpGetOverStream(sock, request());
    expect(response).toEqual({
      status: 200,
      text: '{"webSocketDebuggerUrl":"ws://x"}\n',
    });
    expect(Date.now() - started).toBeLessThan(1000);
  });

  it('reads to the end of the stream if nothing says the body is complete',
     async () => {
       const sock =
           respondingSocket('HTTP/1.0 200 OK\r\n\r\nplain ', 'text', null);
       const response = await httpGetOverStream(sock, request());
       expect(response).toEqual({status: 200, text: 'plain text'});
     });

  it('returns what arrived when time is up', async () => {
    const sock = respondingSocket('HTTP/1.1 200 OK\r\n\r\npartial');
    const started = Date.now();
    const response = await httpGetOverStream(sock, request({timeoutMs: 60}));
    expect(response).toEqual({status: 200, text: 'partial'});
    expect(Date.now() - started).toBeGreaterThanOrEqual(50);
    expect(sock.closed).toBe(true);
  });

  it('fails, naming the socket, if no header end arrived in time', async () => {
    const silent = new FakeSocketStream();
    await expect(httpGetOverStream(silent, request({timeoutMs: 20})))
        .rejects.toThrow(
            'Invalid HTTP response from tcp:8080 /status: ' +
            'header end not found');
    expect(silent.closed).toBe(true);

    const truncated = respondingSocket('HTTP/1.1 200 OK\r\nContent-', null);
    await expect(httpGetOverStream(truncated, request()))
        .rejects.toThrow(/header end not found/);
  });

  it('closes the stream when writing fails, and passes the failure on',
     async () => {
       const sock = new FakeSocketStream();
       sock.write = async () => {
         throw new Error('socket gone');
       };
       await expect(httpGetOverStream(sock, request()))
           .rejects.toThrow('socket gone');
       expect(sock.closed).toBe(true);
     });

  it('ignores a failure to close the stream', async () => {
    const sock =
        respondingSocket('HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n');
    sock.close = async () => {
      throw new Error('already closed');
    };
    expect(await httpGetOverStream(sock, request()))
        .toEqual({status: 200, text: ''});
  });
});

describe('parseHttpResponse', () => {
  it('splits status and body', () => {
    expect(parseHttpResponse(
               'HTTP/1.1 503 Service Unavailable\r\nX: y\r\n\r\nbusy\r\n\r\n',
               'src'))
        .toEqual({status: 503, text: 'busy\r\n\r\n'});
  });

  it('assumes 200 for a status line it does not understand', () => {
    expect(parseHttpResponse('ICY OK\r\n\r\nbody', 'src'))
        .toEqual({status: 200, text: 'body'});
    expect(parseHttpResponse('\r\n\r\nbody', 'src'))
        .toEqual({status: 200, text: 'body'});
  });

  it('rejects text without a header end', () => {
    expect(() => parseHttpResponse('HTTP/1.1 200 OK\r\n', 'tcp:1 /x'))
        .toThrow('Invalid HTTP response from tcp:1 /x: header end not found');
    expect(() => parseHttpResponse('', 'tcp:1 /x')).toThrow(/header end/);
  });
});
