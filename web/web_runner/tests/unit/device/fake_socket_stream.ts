// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {type DevToolsSocketStream} from '../../../src/device/devtools_discovery';

/**
 * A socket whose other end is the test: it supplies what the code under
 * test reads, and sees what that code writes.
 */
export class FakeSocketStream implements DevToolsSocketStream {
  private readQueue: Array<Uint8Array|null> = [];
  private readResolvers: Array<(chunk: Uint8Array|null) => void> = [];
  readonly writtenChunks: Uint8Array[] = [];
  closed = false;
  onWrite?: (chunk: Uint8Array) => void;

  /** Makes a chunk available to read. Null is the end of the stream. */
  pushServerChunk(chunk: Uint8Array|null): void {
    const waiter = this.readResolvers.shift();
    if (waiter) {
      waiter(chunk);
    } else {
      this.readQueue.push(chunk);
    }
  }

  pushServerText(text: string): void {
    this.pushServerChunk(new TextEncoder().encode(text));
  }

  writtenText(): string {
    const decoder = new TextDecoder();
    return this.writtenChunks.map((chunk) => decoder.decode(chunk)).join('');
  }

  async read(): Promise<Uint8Array|null> {
    if (this.readQueue.length > 0) {
      return this.readQueue.shift()!;
    }
    return new Promise((resolve) => {
      this.readResolvers.push(resolve);
    });
  }

  async write(data: Uint8Array): Promise<void> {
    this.writtenChunks.push(data);
    this.onWrite?.(data);
  }

  async close(): Promise<void> {
    this.closed = true;
    this.pushServerChunk(null);
  }
}
