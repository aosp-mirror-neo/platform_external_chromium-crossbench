// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Web Worker entry point for the Crossbench Pyodide engine.
 */

import {InterruptSignal} from '../protocol/interrupt_signal';
import {type EngineMessage, type EngineRequest, type LogLevel, type LogStream} from '../protocol/worker_protocol';
import {errorMessage} from '../util/errors';

import {HostClient} from './host_client';
import {PyodideEngine} from './pyodide_engine';
import {HostWebAdbDevice} from './webadb_facade';

interface WorkerScope {
  onmessage: ((event: MessageEvent<EngineRequest>) => void)|null;
  postMessage(message: EngineMessage, transfer?: Transferable[]): void;
}

const workerScope = self as unknown as WorkerScope;

function postLog(
    text: string, level: LogLevel = 'info',
    stream: LogStream = 'system'): void {
  workerScope.postMessage({kind: 'log', text, level, stream});
}

const signal = new InterruptSignal();
const hostClient =
    new HostClient((msg) => workerScope.postMessage(msg), signal);

let engine: PyodideEngine;
const device = new HostWebAdbDevice(hostClient, () => engine.fs);
engine = new PyodideEngine({
  device,
  host: {
    httpGet: (url) => hostClient.call('httpGet', url),
    readStdin: (prompt, timeoutMs) =>
        hostClient.call('readStdin', prompt, timeoutMs),
  },
  signal,
  onLog: postLog,
});

async function executeRequest(request: EngineRequest): Promise<unknown> {
  switch (request.method) {
    case 'init':
      return await engine.init(...request.args);
    case 'mountFiles':
      return engine.mountFiles(...request.args);
    case 'mountBinaryFile':
      return engine.mountBinaryFile(...request.args);
    case 'introspectCli':
      return engine.introspectCli();
    case 'setDeviceId':
      return engine.setDeviceId(...request.args);
    case 'runBenchmark':
      return engine.runBenchmark(...request.args);
    case 'exportResultsZip':
      return engine.exportResultsZip(...request.args);
    case 'createUploadArchive':
      return engine.createUploadArchive(...request.args);
    case 'getResultsSummary':
      return engine.getResultsSummary(...request.args);
  }
}

function transferablesForResult(result: unknown): Transferable[] {
  if (result instanceof Uint8Array && result.buffer instanceof ArrayBuffer) {
    return [result.buffer];
  }
  return [];
}

workerScope.onmessage = async (event: MessageEvent<EngineRequest>) => {
  const request = event.data;
  try {
    const result = await executeRequest(request);
    const transfer = transferablesForResult(result);
    workerScope.postMessage(
        {kind: 'reply', id: request.id, ok: true, result}, transfer);
  } catch (error) {
    const detail = errorMessage(error);
    workerScope.postMessage(
        {kind: 'reply', id: request.id, ok: false, error: detail});
  }
};
