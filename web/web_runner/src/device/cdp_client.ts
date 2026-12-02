// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Chrome DevTools Protocol (CDP) Client over WebADB socket stream.
 */

import {appendBytes} from '../util/bytes';
import {errorMessage} from '../util/errors';

import {type DevToolsSocketStream} from './devtools_discovery';
import {decodeWebSocketFrame, encodeWebSocketFrame, WEBSOCKET_OPCODE_CLOSE, WEBSOCKET_OPCODE_TEXT, type WebSocketFrame} from './websocket_frame';

const HTTP_HEADER_END = '\r\n\r\n';

interface CdpRequest {
  id: number;
  method: string;
  params?: Record<string, unknown>;
  sessionId?: string;
}

interface CdpError {
  code?: unknown;
  message?: unknown;
  data?: unknown;
}

/** A message from DevTools. Only replies to requests carry an `id`. */
interface CdpMessage {
  id?: unknown;
  result?: unknown;
  error?: CdpError;
}

interface PendingRequest {
  resolve: (result: unknown) => void;
  reject: (error: Error) => void;
}

function parseCdpMessage(messageJson: string): CdpMessage|null {
  try {
    const parsed: unknown = JSON.parse(messageJson);
    return typeof parsed === 'object' && parsed !== null ? parsed : null;
  } catch {
    // Malformed CDP message frames are ignored.
    return null;
  }
}

function describeCdpError(error: CdpError): string {
  let data = '';
  if (error.data) {
    data = typeof error.data === 'string' ? error.data :
                                            JSON.stringify(error.data);
  }
  const suffix = data ? ` (${data})` : '';
  return `CDP Error ${error.code}: ${error.message}${suffix}`;
}

function sessionIdOf(result: unknown): string|null {
  if (typeof result !== 'object' || result === null ||
      !('sessionId' in result)) {
    return null;
  }
  return typeof result.sessionId === 'string' && result.sessionId ?
      result.sessionId :
      null;
}

export class CdpClient {
  private nextId = 1;
  private readonly pendingRequests = new Map<number, PendingRequest>();
  private readLoopRunning = false;
  private activeSessionId: string|null = null;

  private socket: DevToolsSocketStream|null;

  constructor(socket: DevToolsSocketStream) {
    this.socket = socket;
  }

  get isConnected(): boolean {
    return this.socket !== null && this.readLoopRunning;
  }

  async connect(upgradePath?: string): Promise<void> {
    if (!this.socket) {
      throw new Error('CDP client has been disconnected');
    }

    const initialBuffer = upgradePath ?
        await this.performHttpUpgrade(this.socket, upgradePath) :
        new Uint8Array(0);

    if (!this.readLoopRunning) {
      this.readLoopRunning = true;
      void this.runReadLoop(initialBuffer);
    }
  }

  async initBrowserSession(): Promise<string> {
    const res =
        await this
            .send<{targetInfos?: Array<{targetId: string; type: string}>}>(
                'Target.getTargets');
    let targetId = res?.targetInfos?.find((t) => t.type === 'page')?.targetId;
    if (!targetId) {
      const created = await this.send<{targetId: string}>(
          'Target.createTarget', {url: 'about:blank'});
      targetId = created?.targetId;
    }
    if (!targetId) {
      throw new Error('Failed to find or create page target');
    }
    return await this.attachTargetSession(targetId);
  }

  async switchTab(url: string = 'about:blank'): Promise<string> {
    const createRes =
        await this.send<{targetId: string}>('Target.createTarget', {url});
    const targetId = createRes?.targetId;
    if (!targetId) {
      throw new Error('Target.createTarget failed');
    }
    const sessionId = await this.attachTargetSession(targetId);
    try {
      await this.send('Target.activateTarget', {targetId});
    } catch {
      // Non-fatal on headless/background Android views.
    }
    return sessionId;
  }

  /**
   * Sends a command and returns its result, which the caller declares the
   * shape of. Commands outside the `Target` and `Browser` domains go to the
   * session that was attached last, unless `sessionId` says otherwise.
   */
  async send<T = unknown>(
      method: string, params?: Record<string, unknown>,
      sessionId?: string): Promise<T> {
    const socket = this.socket;
    if (!socket || !this.readLoopRunning) {
      throw new Error('CDP client is not connected to a socket');
    }

    const id = this.nextId++;
    const sid = this.sessionIdFor(method, sessionId);
    const request: CdpRequest = {
      id,
      method,
      params,
      ...(sid ? {sessionId: sid} : {}),
    };
    const frame = encodeWebSocketFrame(JSON.stringify(request), true);
    const reply = new Promise<unknown>((resolve, reject) => {
      this.pendingRequests.set(id, {resolve, reject});
    });

    try {
      await socket.write(frame);
    } catch (err) {
      this.pendingRequests.delete(id);
      throw err;
    }

    const result = await reply;
    if (method === 'Target.attachToTarget') {
      this.activeSessionId = sessionIdOf(result) ?? this.activeSessionId;
    }
    // DevTools results are untyped JSON: `T` is the caller's claim.
    return result as T;
  }

  async disconnect(): Promise<void> {
    this.readLoopRunning = false;
    this.terminatePendingRequests(new Error('CDP client disconnected'));
    if (this.socket) {
      const sock = this.socket;
      this.socket = null;
      await sock.close();
    }
  }

  private sessionIdFor(method: string, sessionId?: string): string|undefined {
    if (sessionId !== undefined) {
      return sessionId;
    }
    if (method.startsWith('Target.') || method.startsWith('Browser.')) {
      return undefined;
    }
    return this.activeSessionId ?? undefined;
  }

  /** Attaches to a target. `send()` makes its session the active one. */
  private async attachTargetSession(targetId: string): Promise<string> {
    const attachRes =
        await this.send<{sessionId: string}>('Target.attachToTarget', {
          targetId,
          flatten: true,
        });
    const sessionId = attachRes?.sessionId;
    if (!sessionId) {
      throw new Error(
          `Target.attachToTarget failed to return a sessionId for target ` +
          `${targetId}`);
    }
    return sessionId;
  }

  /**
   * Asks the server to switch to the WebSocket protocol. Returns the bytes
   * that arrived after the HTTP response: the start of the first frame.
   */
  private async performHttpUpgrade(
      socket: DevToolsSocketStream, upgradePath: string): Promise<Uint8Array> {
    const nonceBytes = new Uint8Array(16);
    crypto.getRandomValues(nonceBytes);
    const key = btoa(String.fromCharCode(...nonceBytes));
    const reqText = `GET ${upgradePath} HTTP/1.1\r\n` +
        'Host: localhost\r\n' +
        'Upgrade: websocket\r\n' +
        'Connection: Upgrade\r\n' +
        `Sec-WebSocket-Key: ${key}\r\n` +
        'Sec-WebSocket-Version: 13\r\n\r\n';

    await socket.write(new TextEncoder().encode(reqText));

    let headerBuffer: Uint8Array = new Uint8Array(0);
    while (true) {
      const chunk = await socket.read();
      if (!chunk) {
        throw new Error(
            'Socket closed while waiting for ' +
            'HTTP 101 WebSocket Upgrade response');
      }
      headerBuffer = appendBytes(headerBuffer, chunk);

      const text = new TextDecoder().decode(headerBuffer);
      const headerEndIndex = text.indexOf(HTTP_HEADER_END);
      if (headerEndIndex !== -1) {
        if (!text.slice(0, headerEndIndex).includes('101 ')) {
          throw new Error('HTTP WebSocket Upgrade failed.');
        }
        return headerBuffer.slice(headerEndIndex + HTTP_HEADER_END.length);
      }
    }
  }

  /** Dispatches incoming frames until the connection ends. Never rejects. */
  private async runReadLoop(initialBuffer: Uint8Array): Promise<void> {
    let buffer = initialBuffer;

    try {
      while (this.readLoopRunning && this.socket) {
        let frame: WebSocketFrame|null;
        while ((frame = decodeWebSocketFrame(buffer))) {
          buffer = buffer.subarray(frame.bytesConsumed);
          if (frame.opcode === WEBSOCKET_OPCODE_TEXT) {
            this.handleIncomingMessage(new TextDecoder().decode(frame.payload));
          } else if (frame.opcode === WEBSOCKET_OPCODE_CLOSE) {
            this.terminatePendingRequests(new Error(
                'WebSocket connection closed by remote (close frame)'));
            return;
          }
        }

        const chunk = await this.socket.read();
        if (chunk === null) {
          this.terminatePendingRequests(
              new Error('CDP socket closed (EOF received)'));
          return;
        }

        buffer = appendBytes(buffer, chunk);
      }
    } catch (err) {
      this.terminatePendingRequests(
          new Error(`CDP read loop error: ${errorMessage(err)}`));
    } finally {
      this.readLoopRunning = false;
    }
  }

  private handleIncomingMessage(messageJson: string): void {
    const message = parseCdpMessage(messageJson);
    if (!message || typeof message.id !== 'number') {
      return;
    }
    const pending = this.pendingRequests.get(message.id);
    if (!pending) {
      return;
    }
    this.pendingRequests.delete(message.id);
    if (message.error) {
      pending.reject(new Error(describeCdpError(message.error)));
    } else {
      pending.resolve(message.result);
    }
  }

  private terminatePendingRequests(error: Error): void {
    for (const {reject} of this.pendingRequests.values()) {
      reject(error);
    }
    this.pendingRequests.clear();
  }
}
