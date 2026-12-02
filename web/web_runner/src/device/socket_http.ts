// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * A minimal HTTP/1.1 GET over a socket on the device, for the small replies
 * of servers running there (DevTools, WebPageReplay).
 */

import {type DevToolsSocketStream} from './devtools_discovery';

const HEADER_END = '\r\n\r\n';
// A read gets at least this long, even right before the deadline.
const MIN_READ_WAIT_MS = 50;

export interface SocketHttpRequest {
  /** Names the socket in error messages, e.g. `tcp:8080`. */
  socketSpec: string;
  pathAndQuery: string;
  hostHeader: string;
  /** How long to wait for the response to be complete. */
  timeoutMs: number;
}

export interface SocketHttpResponse {
  status: number;
  text: string;
}

/**
 * Collects the bytes of a response and tells when it is complete, so that
 * reading need not wait for servers that keep the connection open.
 */
class ResponseAccumulator {
  private readonly decoder = new TextDecoder();
  private text = '';
  private totalBytes = 0;
  private headerBytes: number|null = null;
  private expectedBodyBytes: number|null = null;

  /** Adds received bytes. Returns whether the response looks complete. */
  append(chunk: Uint8Array): boolean {
    this.totalBytes += chunk.byteLength;
    this.text += this.decoder.decode(chunk, {stream: true});

    const headerEnd = this.text.indexOf(HEADER_END);
    if (headerEnd === -1) {
      return false;
    }
    if (this.headerBytes === null) {
      this.headerBytes = this.readHeaders(this.text.slice(0, headerEnd));
    }
    if (this.expectedBodyBytes !== null &&
        this.totalBytes - this.headerBytes >= this.expectedBodyBytes) {
      return true;
    }
    // A body that is a whole JSON object is taken to be complete as well:
    // not every server announces the length.
    const body = this.text.slice(headerEnd + HEADER_END.length).trim();
    return body.startsWith('{') && body.endsWith('}');
  }

  /** Returns everything received, as text. */
  finish(): string {
    return this.text + this.decoder.decode();
  }

  /** Notes the announced body length. Returns the headers' byte length. */
  private readHeaders(headers: string): number {
    const lengthMatch = headers.match(/(?:^|\r\n)content-length:\s*(\d+)/i);
    this.expectedBodyBytes = lengthMatch ? Number(lengthMatch[1]) : null;
    return new TextEncoder().encode(`${headers}${HEADER_END}`).byteLength;
  }
}

/** Reads a chunk. Returns null at the end of the stream or after `waitMs`. */
async function readChunkWithin(
    stream: DevToolsSocketStream, waitMs: number): Promise<Uint8Array|null> {
  let timerId: ReturnType<typeof setTimeout>|undefined;
  const timedOut = new Promise<null>((resolve) => {
    timerId = setTimeout(() => resolve(null), waitMs);
  });
  try {
    return await Promise.race([stream.read(), timedOut]);
  } finally {
    clearTimeout(timerId);
  }
}

/**
 * Reads until the response is complete, the stream ends or time is up, and
 * returns whatever arrived until then.
 */
async function readResponseText(
    stream: DevToolsSocketStream, timeoutMs: number): Promise<string> {
  const response = new ResponseAccumulator();
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const waitMs = Math.max(MIN_READ_WAIT_MS, deadline - Date.now());
    const chunk = await readChunkWithin(stream, waitMs);
    if (!chunk || response.append(chunk)) {
      break;
    }
  }
  return response.finish();
}

/**
 * Splits a response into status and body. `source` names where it came from
 * in the error for a response without a header end.
 */
export function parseHttpResponse(
    responseText: string, source: string): SocketHttpResponse {
  const headerEnd = responseText.indexOf(HEADER_END);
  if (headerEnd === -1) {
    throw new Error(
        `Invalid HTTP response from ${source}: header end not found`);
  }
  const statusLine = responseText.slice(0, responseText.indexOf('\r\n'));
  const statusMatch = statusLine.match(/^HTTP\/\d+\.\d+\s+(\d{3})/);
  return {
    status: statusMatch ? Number(statusMatch[1]) : 200,
    text: responseText.slice(headerEnd + HEADER_END.length),
  };
}

/**
 * Sends a GET request over `stream` and reads the response. Closes the
 * stream afterwards, whether or not that worked.
 */
export async function httpGetOverStream(
    stream: DevToolsSocketStream,
    request: SocketHttpRequest): Promise<SocketHttpResponse> {
  const path = request.pathAndQuery.startsWith('/') ?
      request.pathAndQuery :
      `/${request.pathAndQuery}`;
  try {
    const requestText = `GET ${path} HTTP/1.1\r\n` +
        `Host: ${request.hostHeader}\r\n` +
        'Connection: close\r\n\r\n';
    await stream.write(new TextEncoder().encode(requestText));
    const responseText = await readResponseText(stream, request.timeoutMs);
    return parseHttpResponse(responseText, `${request.socketSpec} ${path}`);
  } finally {
    await stream.close().catch(() => {});
  }
}
