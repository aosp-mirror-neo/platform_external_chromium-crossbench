// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The messages exchanged between the page and the engine worker.
 *
 * The page calls the engine through `EngineApi`; each call is one request
 * message answered by exactly one reply. Independently of that, the worker
 * sends log lines, and host calls that the page answers over a
 * `sync_channel`.
 */

import {type CliCatalog} from '../model/catalog';

export type LogLevel = 'info'|'warn'|'error'|'success';
export type LogStream = 'stdout'|'stderr'|'system';

/** Receives a line for the live console. */
export type LogHandler = (text: string, level?: LogLevel, stream?: LogStream) =>
    void;

/** A table of scores that a run produced, as CSV text. */
export interface ResultsTableSummary {
  title: string;
  filename: string;
  csvText: string;
  /** Explanations shown above the table, such as why a column is empty. */
  notes?: string[];
}

export interface StoryResultSummary {
  storyName: string;
  browserName: string;
  storyDir: string;
}

export interface BenchmarkResultsSummary {
  /** Results directory of the run, or '' if there is none yet. */
  runDir: string;
  tables: ResultsTableSummary[];
  stories?: StoryResultSummary[];
  deviceModel?: string;
}

/** A `.tar.gz` of results, named as Crossbench's uploader names it. */
export interface UploadArchive {
  filename: string;
  bytes: Uint8Array;
}

/** How a benchmark run ended. A failed run rejects instead. */
export type RunOutcome = 'SUCCESS'|'INTERRUPTED';

/** What the page may ask of the engine. */
export interface EngineApi {
  /**
   * Boots Pyodide. `interruptBuffer` is the shared memory of the page's
   * `InterruptSignal`, or null where shared memory is unavailable.
   */
  init(interruptBuffer: SharedArrayBuffer|null): void;
  /** Writes text files, keyed by absolute path, into the engine's files. */
  mountFiles(files: Record<string, string>): void;
  mountBinaryFile(path: string, data: Uint8Array): void;
  /** Describes every benchmark and flag of the Crossbench CLI. */
  introspectCli(): CliCatalog;
  /** Names the device in results; Crossbench records it as the serial. */
  setDeviceId(deviceId: string): void;
  /** Runs `cb.py` with `args`. */
  runBenchmark(args: string[]): RunOutcome;
  /**
   * Zips a results directory, or only one story of it. Without `runDir`
   * the latest run is used.
   */
  exportResultsZip(runDir?: string, storyName?: string): Uint8Array;
  createUploadArchive(runDir?: string, storyName?: string): UploadArchive;
  getResultsSummary(runDir?: string): BenchmarkResultsSummary;
}

export type EngineMethod = keyof EngineApi;

/** `EngineApi` as seen from the page, where every call is asynchronous. */
export type AsyncEngineApi = {
  [M in EngineMethod]: (...args: Parameters<EngineApi[M]>) =>
      Promise<ReturnType<EngineApi[M]>>;
};

/** Page to worker. */
export type EngineRequest = {
  [M in EngineMethod]: {id: number; method: M; args: Parameters<EngineApi[M]>};
}[EngineMethod];

interface EngineReplyOk {
  kind: 'reply';
  id: number;
  ok: true;
  result: unknown;
}

interface EngineReplyError {
  kind: 'reply';
  id: number;
  ok: false;
  error: string;
}

interface EngineLogMessage {
  kind: 'log';
  text: string;
  level: LogLevel;
  stream: LogStream;
}

/**
 * A request to the page, which the worker blocks on. The page writes its
 * answer into `channel`; see `sync_channel.ts`.
 */
export interface HostCallMessage {
  kind: 'hostCall';
  method: string;
  args: unknown[];
  channel: SharedArrayBuffer;
}

/** Worker to page. */
export type EngineMessage =
    EngineReplyOk|EngineReplyError|EngineLogMessage|HostCallMessage;
