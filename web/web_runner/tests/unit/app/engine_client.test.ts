// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it, vi} from 'vitest';

import {EngineClient} from '../../../src/app/engine_client';
import {type AsyncHostApi} from '../../../src/protocol/host_api';
import {INTERRUPTED_MESSAGE, InterruptSignal} from '../../../src/protocol/interrupt_signal';
import {createSyncChannel, resetSyncChannel, waitForSyncReply} from '../../../src/protocol/sync_channel';
import {type EngineMessage, type EngineRequest} from '../../../src/protocol/worker_protocol';

/** The worker end of the connection, driven by the test. */
class ScriptedWorker {
  onmessage: ((event: MessageEvent<EngineMessage>) => void)|null = null;
  onerror: ((event: ErrorEvent) => void)|null = null;
  onmessageerror: ((event: MessageEvent) => void)|null = null;
  readonly requests: EngineRequest[] = [];

  postMessage(request: EngineRequest): void {
    this.requests.push(request);
  }

  send(message: EngineMessage): void {
    this.onmessage?.({data: message} as MessageEvent<EngineMessage>);
  }

  asWorker(): Worker {
    return this as unknown as Worker;
  }
}

/** Only the services a test names exist; the client must not need more. */
function hostApi(services: Partial<AsyncHostApi>): AsyncHostApi {
  return services as AsyncHostApi;
}

const noPoll = () => {};

/** Lets the promise chain of an asynchronous host call finish. */
async function flush(): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0));
}

describe('EngineClient', () => {
  it('sends each call as a request and resolves it with its reply',
     async () => {
       const worker = new ScriptedWorker();
       const client = new EngineClient(worker.asWorker(), hostApi({}), vi.fn());

       const outcome = client.runBenchmark(['speedometer_3.1', '--fast']);
       const summary = client.getResultsSummary('/results/run_1');

       expect(worker.requests).toEqual([
         {id: 1, method: 'runBenchmark', args: [['speedometer_3.1', '--fast']]},
         {id: 2, method: 'getResultsSummary', args: ['/results/run_1']},
       ]);

       // Replies may arrive in any order.
       worker.send({
         kind: 'reply',
         id: 2,
         ok: true,
         result: {runDir: '/results/run_1', tables: []},
       });
       worker.send({kind: 'reply', id: 1, ok: true, result: 'SUCCESS'});

       await expect(outcome).resolves.toBe('SUCCESS');
       await expect(summary).resolves.toEqual({
         runDir: '/results/run_1',
         tables: [],
       });
     });

  it('rejects a call whose reply is a failure', async () => {
    const worker = new ScriptedWorker();
    const client = new EngineClient(worker.asWorker(), hostApi({}), vi.fn());

    const run = client.runBenchmark(['bad']);
    worker.send({kind: 'reply', id: 1, ok: false, error: 'boom'});

    await expect(run).rejects.toThrow('boom');
  });

  it('ignores a reply to a call it does not know', () => {
    const worker = new ScriptedWorker();
    new EngineClient(worker.asWorker(), hostApi({}), vi.fn());

    expect(() => worker.send({kind: 'reply', id: 99, ok: true, result: null}))
        .not.toThrow();
  });

  it('hands the worker its interrupt memory when starting', () => {
    const worker = new ScriptedWorker();
    const client = new EngineClient(worker.asWorker(), hostApi({}), vi.fn());

    void client.start();
    const request = worker.requests[0];
    expect(request.method).toBe('init');
    const [sharedBuffer] = request.args as [SharedArrayBuffer];
    expect(sharedBuffer).toBeInstanceOf(SharedArrayBuffer);

    // What the page triggers, the worker's view of the memory sees.
    const workerSignal = new InterruptSignal(sharedBuffer);
    expect(workerSignal.isInterrupted()).toBe(false);
    client.interrupt();
    expect(workerSignal.isInterrupted()).toBe(true);
  });

  it('forwards log lines', () => {
    const worker = new ScriptedWorker();
    const onLog = vi.fn();
    new EngineClient(worker.asWorker(), hostApi({}), onLog);

    worker.send(
        {kind: 'log', text: 'RUN 1/3', level: 'info', stream: 'stderr'});

    expect(onLog).toHaveBeenCalledWith('RUN 1/3', 'info', 'stderr');
  });

  it('serves host calls and writes the answer into their channel', async () => {
    const worker = new ScriptedWorker();
    const spawnProcess = vi.fn(async () => 12);
    new EngineClient(worker.asWorker(), hostApi({spawnProcess}), vi.fn());
    const channel = createSyncChannel(256);
    resetSyncChannel(channel);

    worker.send({
      kind: 'hostCall',
      method: 'spawnProcess',
      args: ['wpr replay'],
      channel,
    });
    await flush();

    expect(spawnProcess).toHaveBeenCalledWith('wpr replay');
    expect(waitForSyncReply(channel, noPoll)).toBe(12);
  });

  it('answers a host call with the interrupt once the user asked to stop',
     async () => {
       const worker = new ScriptedWorker();
       const shell = vi.fn(async () => new Uint8Array(0));
       const client =
           new EngineClient(worker.asWorker(), hostApi({shell}), vi.fn());
       const channel = createSyncChannel(256);
       resetSyncChannel(channel);

       client.interrupt();
       worker.send({kind: 'hostCall', method: 'shell', args: ['ls'], channel});
       await flush();

       expect(shell).not.toHaveBeenCalled();
       expect(() => waitForSyncReply(channel, noPoll))
           .toThrow(INTERRUPTED_MESSAGE);
     });

  it('fails every pending call when the worker dies', async () => {
    const worker = new ScriptedWorker();
    const onLog = vi.fn();
    const client = new EngineClient(worker.asWorker(), hostApi({}), onLog);
    const start = client.start();
    const catalog = client.introspectCli();

    worker.onerror?.({message: 'out of memory'} as ErrorEvent);

    await expect(start).rejects.toThrow('Worker error: out of memory');
    await expect(catalog).rejects.toThrow('Worker error: out of memory');
    expect(onLog).toHaveBeenCalledWith(
        'Worker error: out of memory', 'error', 'stderr');
  });

  it('explains a worker that failed without saying why', async () => {
    const worker = new ScriptedWorker();
    const client = new EngineClient(worker.asWorker(), hostApi({}), vi.fn());
    const start = client.start();

    worker.onerror?.({message: ''} as ErrorEvent);

    await expect(start).rejects.toThrow(
        'Worker error: Web Worker failed to load or threw an uncaught error.');
  });

  it('fails pending calls on a message that cannot be read', async () => {
    const worker = new ScriptedWorker();
    const client = new EngineClient(worker.asWorker(), hostApi({}), vi.fn());
    const start = client.start();

    worker.onmessageerror?.({} as MessageEvent);

    await expect(start).rejects.toThrow(
        'Worker message deserialization error.');
  });
});
