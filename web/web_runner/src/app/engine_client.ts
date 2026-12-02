// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The page's handle on the engine worker: typed calls into the engine, and
 * the engine's log lines and host calls coming back.
 */

import {type CliCatalog} from '../model/catalog';
import {type AsyncHostApi} from '../protocol/host_api';
import {InterruptSignal} from '../protocol/interrupt_signal';
import {type BenchmarkResultsSummary, type EngineApi, type EngineMessage, type EngineMethod, type EngineRequest, type LogHandler, type RunOutcome, type UploadArchive} from '../protocol/worker_protocol';

import {serveHostCall} from './host_server';

interface PendingCall {
  resolve(result: unknown): void;
  reject(error: Error): void;
}

export class EngineClient {
  private nextId = 1;
  private readonly pending = new Map<number, PendingCall>();
  private readonly signal = new InterruptSignal();

  /**
   * `hostApi` serves the requests the engine makes while it runs, and
   * `onLog` receives what it prints.
   */
  constructor(
      private readonly worker: Worker,
      private readonly hostApi: AsyncHostApi,
      private readonly onLog: LogHandler,
  ) {
    worker.onmessage = (event: MessageEvent<EngineMessage>) => {
      this.handleMessage(event.data);
    };
    worker.onerror = (event: ErrorEvent) => {
      const detail = event.message ||
          'Web Worker failed to load or threw an uncaught error.';
      this.failAllPending(`Worker error: ${detail}`);
    };
    worker.onmessageerror = () => {
      this.failAllPending('Worker message deserialization error.');
    };
  }

  /** Boots Pyodide in the worker. */
  start(): Promise<void> {
    return this.call('init', this.signal.sharedBuffer);
  }

  /** Asks a running benchmark to stop. */
  interrupt(): void {
    this.signal.trigger();
  }

  mountFiles(files: Record<string, string>): Promise<void> {
    return this.call('mountFiles', files);
  }

  mountBinaryFile(path: string, data: Uint8Array): Promise<void> {
    return this.call('mountBinaryFile', path, data);
  }

  introspectCli(): Promise<CliCatalog> {
    return this.call('introspectCli');
  }

  setDeviceId(deviceId: string): Promise<void> {
    return this.call('setDeviceId', deviceId);
  }

  runBenchmark(args: string[]): Promise<RunOutcome> {
    return this.call('runBenchmark', args);
  }

  exportResultsZip(runDir?: string, storyName?: string): Promise<Uint8Array> {
    return this.call('exportResultsZip', runDir, storyName);
  }

  createUploadArchive(runDir?: string, storyName?: string):
      Promise<UploadArchive> {
    return this.call('createUploadArchive', runDir, storyName);
  }

  getResultsSummary(runDir?: string): Promise<BenchmarkResultsSummary> {
    return this.call('getResultsSummary', runDir);
  }

  private call<M extends EngineMethod>(
      method: M,
      ...args: Parameters<EngineApi[M]>): Promise<ReturnType<EngineApi[M]>> {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      // The worker answers with the type `EngineApi` declares for `method`.
      this.pending.set(
          id, {resolve: resolve as (result: unknown) => void, reject});
      const request = {id, method, args} as EngineRequest;
      this.worker.postMessage(request);
    });
  }

  private handleMessage(message: EngineMessage): void {
    switch (message.kind) {
      case 'log':
        this.onLog(message.text, message.level, message.stream);
        return;
      case 'hostCall':
        void serveHostCall(message, this.hostApi, this.signal);
        return;
      case 'reply':
        this.settle(message);
        return;
    }
  }

  private settle(reply: Extract<EngineMessage, {kind: 'reply'}>): void {
    const call = this.pending.get(reply.id);
    if (!call) {
      return;
    }
    this.pending.delete(reply.id);
    if (reply.ok) {
      call.resolve(reply.result);
    } else {
      call.reject(new Error(reply.error));
    }
  }

  private failAllPending(reason: string): void {
    this.onLog(reason, 'error', 'stderr');
    for (const call of this.pending.values()) {
      call.reject(new Error(reason));
    }
    this.pending.clear();
  }
}
