// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Chrome DevTools Socket Stream and Target Discovery Utilities.
 */

/** The socket Chrome listens on unless it was told to use another one. */
export const DEFAULT_DEVTOOLS_SOCKET = 'localabstract:chrome_devtools_remote';

/** The reply of DevTools to `/json/version`. */
export interface DevToolsVersionInfo {
  webSocketDebuggerUrl?: string;
  [key: string]: unknown;
}

export interface DevToolsSocketStream {
  write(data: Uint8Array): Promise<void>;
  read(): Promise<Uint8Array|null>;
  close(): Promise<void>;
}

export class WebAdbSocketStream implements DevToolsSocketStream {
  private readonly reader: ReadableStreamDefaultReader<Uint8Array>;
  private readonly writer: WritableStreamDefaultWriter<Uint8Array>;

  constructor(
      readable: ReadableStream<Uint8Array>,
      writable: WritableStream<Uint8Array>,
      private readonly closeCallback?: () => Promise<void>) {
    this.reader = readable.getReader();
    this.writer = writable.getWriter();
  }

  async write(data: Uint8Array): Promise<void> {
    await this.writer.write(data);
  }

  async read(): Promise<Uint8Array|null> {
    const result = await this.reader.read();
    if (result.done) {
      return null;
    }
    return result.value;
  }

  async close(): Promise<void> {
    try {
      await this.writer.close();
    } catch {
      // Writer may already be closed or errored.
    } finally {
      this.writer.releaseLock();
    }

    try {
      await this.reader.cancel();
    } catch {
      // Reader may already be closed or errored.
    } finally {
      this.reader.releaseLock();
    }

    if (this.closeCallback) {
      await this.closeCallback();
    }
  }
}

/**
 * Finds Chrome's DevTools socket in the contents of `/proc/net/unix`.
 * Returns it in the form that ADB opens sockets by.
 */
export function findDevToolsSocket(unixSockets: string): string {
  for (const line of unixSockets.split('\n')) {
    const match = line.match(/@(chrome_devtools_remote(?:_\d+)?)/);
    if (match) {
      return `localabstract:${match[1]}`;
    }
  }
  throw new Error(
      'No Chrome DevTools socket found in /proc/net/unix. ' +
      'Ensure Chrome is running on the device with debugging enabled.');
}

/**
 * Parses the body of a `/json/version` reply. `socketName` says where it
 * came from in error messages.
 */
export function parseDevToolsVersion(
    body: string, socketName: string): DevToolsVersionInfo {
  const bodyText = body.trim();
  if (!bodyText) {
    throw new Error(
        `Empty HTTP response body from ${socketName} /json/version`);
  }
  try {
    // Not validated: `getBrowserUpgradePath` checks the field it needs.
    return JSON.parse(bodyText);
  } catch {
    throw new Error(
        `Failed to parse DevTools version JSON from ${socketName}.`);
  }
}

export function getBrowserUpgradePath(
    versionInfo?: {webSocketDebuggerUrl?: string;}): string {
  if (!versionInfo?.webSocketDebuggerUrl) {
    throw new Error(
        'Missing webSocketDebuggerUrl in DevTools version response.');
  }
  const idx = versionInfo.webSocketDebuggerUrl.indexOf('/devtools/browser');
  if (idx === -1) {
    throw new Error(
        `Invalid webSocketDebuggerUrl: "${versionInfo.webSocketDebuggerUrl}" ` +
        'does not contain "/devtools/browser".');
  }
  return versionInfo.webSocketDebuggerUrl.slice(idx);
}
