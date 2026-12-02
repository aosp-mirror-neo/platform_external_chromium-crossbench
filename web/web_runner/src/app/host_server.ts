// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Page side of the host API: runs the service a worker asked for and writes
 * the outcome into the channel the worker is blocked on.
 */

import {type AsyncHostApi, isHostMethod} from '../protocol/host_api';
import {INTERRUPTED_MESSAGE, type InterruptSignal} from '../protocol/interrupt_signal';
import {type ReplyValue, writeSyncError, writeSyncReply} from '../protocol/sync_channel';
import {type HostCallMessage} from '../protocol/worker_protocol';
import {errorMessage} from '../util/errors';

/**
 * Answers one host call. Never rejects: every failure, including a reply
 * that is too large for the channel, reaches the worker as an error, since
 * a worker left without an answer would stay blocked.
 */
export async function serveHostCall(
    message: HostCallMessage, api: AsyncHostApi,
    signal: InterruptSignal): Promise<void> {
  const {channel, method, args} = message;
  if (signal.consume()) {
    writeSyncError(channel, INTERRUPTED_MESSAGE);
    return;
  }
  try {
    if (!isHostMethod(method)) {
      throw new Error(`Unknown host method: ${method}`);
    }
    // The arguments were type-checked where the worker made the call.
    const service = api[method] as (...args: unknown[]) => Promise<ReplyValue>;
    writeSyncReply(channel, await service.apply(api, args));
  } catch (error) {
    writeSyncError(channel, errorMessage(error));
  }
}
