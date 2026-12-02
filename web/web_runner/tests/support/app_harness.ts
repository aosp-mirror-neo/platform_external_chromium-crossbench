// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Stand-ins for the two things the Web Runner page cannot have in a unit
 * test: the Pyodide engine running in a Web Worker, and an Android device on
 * WebUSB. With them the whole page, `WebRunnerApp` on the real `index.html`,
 * can be driven through its buttons.
 */

import * as fs from 'node:fs';
import * as path from 'node:path';

import {type WebAdbBridge} from '../../src/device/webadb_bridge';
import {type BenchmarkDescriptor, type BenchmarkFamily, type CliCatalog, type CliFlagDescriptor} from '../../src/model/catalog';
import {type BenchmarkResultsSummary, type EngineMessage, type EngineRequest, type RunOutcome} from '../../src/protocol/worker_protocol';

/** Replaces the document body with the one in `index.html`. */
export function loadIndexHtmlBody(): void {
  const html =
      fs.readFileSync(path.resolve(__dirname, '../../index.html'), 'utf-8');
  const body = html.match(/<body[^>]*>([\s\S]*?)<\/body>/i)?.[0] ?? '';
  const withoutScripts =
      body.replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '');
  const parsed = new DOMParser().parseFromString(withoutScripts, 'text/html');
  document.body.replaceChildren(...Array.from(parsed.body.childNodes));
}

/** Lets pending promise callbacks and zero-delay timers run. */
export async function settle(rounds = 5): Promise<void> {
  for (let i = 0; i < rounds; i++) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
}

function inferFamily(name: string): BenchmarkFamily {
  for (const family
           of ['loadline', 'web-power', 'speedometer', 'jetstream',
               'motionmark'] as const) {
    if (name.startsWith(family)) {
      return family;
    }
  }
  return 'other';
}

/** A CLI flag descriptor with sensible defaults for tests. */
export function makeFlag(
    primaryFlag: string,
    overrides: Partial<CliFlagDescriptor> = {}): CliFlagDescriptor {
  return {
    primaryFlag,
    flags: [primaryFlag],
    dest: primaryFlag.replace(/^-+/, '').replace(/-/g, '_'),
    group: 'Runner',
    kind: 'string',
    help: '',
    defaultValue: null,
    ...overrides,
  };
}

/** A benchmark descriptor with only the fields a test cares about set. */
export function makeBenchmarkDescriptor(
    name: string,
    overrides: Partial<BenchmarkDescriptor> = {}): BenchmarkDescriptor {
  return {
    name,
    aliases: [],
    summary: name,
    family: inferFamily(name),
    stories: [],
    defaultStories: [],
    archives: [],
    defaultUploadBucket: '',
    defaultRepetitions: null,
    flags: [],
    ...overrides,
  };
}

/**
 * The engine side of the worker protocol, scripted. It answers every request
 * of `EngineClient`; a benchmark run prints `runLogLines`, optionally waits
 * for `releaseRun()`, and then ends as `runOutcome` says.
 */
export class FakeEngineWorker {
  onmessage: ((event: MessageEvent<EngineMessage>) => void)|null = null;
  onerror: ((event: ErrorEvent) => void)|null = null;
  onmessageerror: ((event: MessageEvent) => void)|null = null;

  /** Every request received, in order. */
  readonly requests: EngineRequest[] = [];
  runLogLines: string[] = [];
  /** 'SUCCESS', 'INTERRUPTED', or an Error to fail the run with. */
  runOutcome: RunOutcome|Error = 'SUCCESS';
  /** When true, a run blocks after its log lines until `releaseRun()`. */
  holdRun = false;
  summary: BenchmarkResultsSummary = {runDir: '', tables: [], stories: []};

  private releaseHeldRun: (() => void)|null = null;
  private runCount = 0;

  constructor(private readonly catalog: CliCatalog) {}

  /** The command lines of the benchmark runs requested so far. */
  get benchmarkRuns(): string[][] {
    return this.requests
        .filter(
            (req): req is Extract<EngineRequest, {method: 'runBenchmark'}> =>
                req.method === 'runBenchmark')
        .map((req) => req.args[0]);
  }

  releaseRun(): void {
    this.releaseHeldRun?.();
    this.releaseHeldRun = null;
  }

  postMessage(request: EngineRequest): void {
    this.requests.push(request);
    void this.answer(request);
  }

  terminate(): void {}

  private emit(message: EngineMessage): void {
    this.onmessage?.({data: message} as MessageEvent<EngineMessage>);
  }

  private async answer(request: EngineRequest): Promise<void> {
    // Replies always arrive asynchronously, as from a real worker.
    await Promise.resolve();
    const {id} = request;
    switch (request.method) {
      case 'introspectCli':
        this.emit({kind: 'reply', id, ok: true, result: this.catalog});
        return;
      case 'getResultsSummary':
        this.emit({kind: 'reply', id, ok: true, result: this.summary});
        return;
      case 'exportResultsZip':
        this.emit({kind: 'reply', id, ok: true, result: new Uint8Array([1])});
        return;
      case 'createUploadArchive':
        this.emit({
          kind: 'reply',
          id,
          ok: true,
          result: {filename: 'results.tar.gz', bytes: new Uint8Array([1])},
        });
        return;
      case 'runBenchmark':
        await this.runBenchmark(id);
        return;
      case 'init':
      case 'mountFiles':
      case 'mountBinaryFile':
      case 'setDeviceId':
        this.emit({kind: 'reply', id, ok: true, result: undefined});
        return;
    }
  }

  private async runBenchmark(id: number): Promise<void> {
    for (const text of this.runLogLines) {
      this.emit({kind: 'log', text, level: 'info', stream: 'stderr'});
    }
    if (this.holdRun) {
      await new Promise<void>((resolve) => {
        this.releaseHeldRun = resolve;
      });
    }
    if (this.runOutcome instanceof Error) {
      this.emit({kind: 'reply', id, ok: false, error: this.runOutcome.message});
      return;
    }
    // Each run leaves a results directory of its own behind.
    this.runCount++;
    this.summary = {...this.summary, runDir: `/results/run_${this.runCount}`};
    this.emit({kind: 'reply', id, ok: true, result: this.runOutcome});
  }
}

/** A fake device connection plus the knobs tests turn. */
export interface FakeWebAdb {
  bridge: WebAdbBridge;
  /** Every shell command issued, in order. */
  shellCommands: string[];
  /** Packages that `pm list packages` reports. */
  installedPackages: string[];
  /** Package `versionName`s reported by `dumpsys package <pkg>`. */
  installedVersions: Record<string, string>;
  /** Devices the site already has WebUSB permission for. */
  knownSerials: string[];
  /** Simulates the cable being pulled while connected. */
  unplug(): void;
}

/** A `WebAdbBridge` for one authorised phone that connects instantly. */
export function createFakeWebAdb(): FakeWebAdb {
  const encoder = new TextEncoder();
  const serial = 'FAKE0001';
  let connected = false;
  const fake: FakeWebAdb = {
    bridge: null as unknown as WebAdbBridge,
    shellCommands: [],
    installedPackages: ['com.android.chrome'],
    installedVersions: {'com.android.chrome': '155.0.7049.38'},
    knownSerials: [],
    unplug: () => {
      connected = false;
      bridge.onUnexpectedDisconnect?.();
    },
  };
  const bridge = {
    onUnexpectedDisconnect: null as (() => void) | null,
    get isConnected() {
      return connected;
    },
    get serial() {
      return connected ? serial : null;
    },
    get deviceName() {
      return connected ? 'Fake Phone' : null;
    },
    requestDevice: async () => ({serial}),
    listKnownDevices: async () =>
        fake.knownSerials.map((known) => ({serial: known})),
    connect: async () => {
      connected = true;
    },
    disconnect: async () => {
      connected = false;
    },
    shell: async (cmd: string) => {
      fake.shellCommands.push(cmd);
      if (cmd.includes('getprop ro.product.model')) {
        return encoder.encode('Pixel Test\n');
      }
      if (cmd.startsWith('pm list packages')) {
        return encoder.encode(
            fake.installedPackages.map((name) => `package:${name}\n`).join(''));
      }
      if (cmd.startsWith('dumpsys package ')) {
        const pkg = /^dumpsys package ([^\s|]+)/.exec(cmd)?.[1] ?? '';
        const ver = fake.installedVersions[pkg];
        return encoder.encode(ver ? `    versionName=${ver}\n` : '');
      }
      return encoder.encode('');
    },
  };
  fake.bridge = bridge as unknown as WebAdbBridge;
  return fake;
}
