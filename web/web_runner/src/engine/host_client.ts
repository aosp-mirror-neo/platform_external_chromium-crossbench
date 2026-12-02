// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Worker side of the host API: calls a service of the page and blocks until
 * it answers.
 */

import {type HostApi, type HostMethod} from '../protocol/host_api';
import {INTERRUPTED_MESSAGE, type InterruptSignal} from '../protocol/interrupt_signal';
import {createSyncChannel, resetSyncChannel, SyncReplyError, waitForSyncReply} from '../protocol/sync_channel';
import {type HostCallMessage} from '../protocol/worker_protocol';

/** Thrown when a host call failed on the page. */
export class HostCallError extends Error {
  constructor(readonly method: HostMethod, readonly reason: string) {
    super(`Host call ${method} failed: ${reason}`);
    this.name = 'HostCallError';
  }
}

export class HostClient {
  // Allocated on first use: it is large, and never needed where the page's
  // services are replaced by a stand-in.
  private channel: SharedArrayBuffer|null = null;

  /**
   * `post` sends a message to the page. `signal` abandons a call that the
   * user interrupts while the worker is blocked in it.
   */
  constructor(
      private readonly post: (message: HostCallMessage) => void,
      private readonly signal: InterruptSignal) {}

  call<M extends HostMethod>(method: M, ...args: Parameters<HostApi[M]>):
      ReturnType<HostApi[M]> {
    this.throwIfInterrupted();
    this.channel ??= createSyncChannel();
    resetSyncChannel(this.channel);
    this.post({kind: 'hostCall', method, args, channel: this.channel});
    try {
      // The page answers with the type that `HostApi` declares for `method`.
      return waitForSyncReply(this.channel, () => this.throwIfInterrupted()) as
          ReturnType<HostApi[M]>;
    } catch (error) {
      if (error instanceof SyncReplyError) {
        throw new HostCallError(method, error.message);
      }
      throw error;
    }
  }

  private throwIfInterrupted(): void {
    if (this.signal.consume()) {
      throw new Error(INTERRUPTED_MESSAGE);
    }
  }
}
