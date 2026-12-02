// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * What the engine worker may ask of the page.
 *
 * The worker runs Crossbench, but only the page can reach the device (WebUSB
 * is not available in workers), Cloud Storage credentials, and the user. One
 * interface describes those services; the worker calls them synchronously
 * through `HostClient`, and the page implements them asynchronously in
 * `HostServices`.
 */

import {type JsonObject, type JsonValue} from './sync_channel';

/** Output of a long-running device process since a given offset. */
export interface ProcessLogChunk {
  text: string;
  /** Offset to pass to the next read. */
  nextOffset: number;
  isExited: boolean;
  exitCode: number|null;
}

export interface HttpReply {
  status: number;
  text: string;
}

/** The parts of a Cloud Storage object's metadata that Crossbench reads. */
export interface GcsObjectInfo {
  name: string;
  md5Hash: string;
  size: number;
}

/** The outcome of a DevTools protocol command. */
export type CdpReply = {
  result: JsonValue
}|{error: string};

/** What the user did when asked for a line of input. */
export type StdinReply = {
  kind: 'line'; text: string
}|{kind: 'timeout'}|{kind: 'eof'};

export interface HostApi {
  /** Runs a shell command on the device and returns its stdout. */
  shell(command: string, stdin?: string): Uint8Array;
  pushFile(devicePath: string, data: Uint8Array): void;
  /**
   * Returns at most `length` bytes of a device file, starting at `offset`.
   * A chunk shorter than `length` is the last one.
   */
  pullFileChunk(devicePath: string, offset: number, length: number): Uint8Array;

  /** Connects to the DevTools of the browser running on the device. */
  startDevTools(): void;
  stopDevTools(): void;
  /** Opens `url` in a new tab and returns its DevTools session id. */
  switchTab(url: string): string;
  sendCdpCommand(method: string, params: JsonObject): CdpReply;

  /** Starts a long-running device process and returns its id. */
  spawnProcess(command: string): number;
  writeProcessStdin(processId: number, data: string): void;
  closeProcessStdin(processId: number): void;
  readProcessLog(processId: number, offset: number): ProcessLogChunk;
  killProcess(processId: number): void;

  /** Returns null when the object does not exist. */
  gcsGetMetadata(url: string): GcsObjectInfo|null;
  /** Chunked like `pullFileChunk`. */
  gcsDownloadChunk(url: string, offset: number, length: number): Uint8Array;

  httpGet(url: string): HttpReply;

  /** Asks the user for a line. A `timeoutMs` of 0 waits indefinitely. */
  readStdin(prompt: string, timeoutMs: number): StdinReply;
}

export type HostMethod = keyof HostApi;

/** `HostApi` as the page implements it. */
export type AsyncHostApi = {
  [M in HostMethod]: (...args: Parameters<HostApi[M]>) =>
      Promise<ReturnType<HostApi[M]>>;
};

const HOST_METHOD_TABLE: Record<HostMethod, true> = {
  shell: true,
  pushFile: true,
  pullFileChunk: true,
  startDevTools: true,
  stopDevTools: true,
  switchTab: true,
  sendCdpCommand: true,
  spawnProcess: true,
  writeProcessStdin: true,
  closeProcessStdin: true,
  readProcessLog: true,
  killProcess: true,
  gcsGetMetadata: true,
  gcsDownloadChunk: true,
  httpGet: true,
  readStdin: true,
};

/** Tells a method name that arrived in a message from one made up. */
export function isHostMethod(name: string): name is HostMethod {
  return Object.hasOwn(HOST_METHOD_TABLE, name);
}
