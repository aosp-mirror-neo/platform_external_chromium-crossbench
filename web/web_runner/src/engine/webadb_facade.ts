// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * `js.webadb`: the one JavaScript object that Crossbench's Pyodide platform
 * (`crossbench/plt/pyodide.py` and `pyodide_adb.py`) talks to.
 *
 * Crossbench fixes the shape and the conventions of that object: methods are
 * synchronous, structured results are JSON strings, and "nothing" is an empty
 * string. The page's services (`HostApi`) are typed instead, so this module
 * is where one is turned into the other.
 */

import {type InterruptSignal} from '../protocol/interrupt_signal';
import {FILE_TRANSFER_CHUNK_BYTES, type JsonObject} from '../protocol/sync_channel';

import {type EmscriptenFs, ensureParentDir} from './emscripten_fs';
import {type HostClient} from './host_client';

/**
 * What Crossbench expects of `js.webadb`. This mirrors the `WebAdb` Protocol
 * in `crossbench/plt/pyodide.py`, member for member; the two must change
 * together.
 */
export interface WebAdb {
  /** The device's serial, which Crossbench records in results. */
  serial: string;

  /** JSON of `{name, md5Hash, size}`, or '' if the object does not exist. */
  gcsGetMetadata(url: string): string;
  /** Downloads a Cloud Storage object to `dest` in the Pyodide files. */
  gcsDownloadFile(url: string, dest: string): void;

  isInterrupted(): boolean;
  acknowledgeInterrupt(): void;

  root(): void;
  unroot(): void;
  /** Copies `src` in the Pyodide files to `dest` on the device. */
  push(src: string, dest: string): void;
  /** Copies `src` on the device to `dest` in the Pyodide files. */
  pull(src: string, dest: string): void;
  /** Returns the command's stdout. */
  shell(cmd: string, input?: string): Uint8Array|string;

  /** Returns a non-empty string once DevTools is connected. */
  startDevTools(): string;
  stopDevTools(): string;
  switchTab(url?: string): string;
  /**
   * `params` is JSON. Returns JSON of the command's result object, or of
   * `{error}` if the browser rejected the command.
   */
  sendCdpCommand(method: string, params: string): string;

  /** Returns the id of the started process. */
  spawnProcess(cmd: string): number;
  writeProcessStdin(procId: number, data: string): void;
  closeProcessStdin(procId: number): void;
  /** JSON of `{text, nextOffset, isExited, exitCode}`. */
  readProcessLog(procId: number, offset: number): string;
  killProcess(procId: number): void;
}

/**
 * The part of `js.webadb` that reaches out of the worker: to the device, its
 * browser's DevTools, and Cloud Storage. The engine adds the rest.
 */
export type WebAdbDevice = Omit<WebAdb, 'isInterrupted'|'acknowledgeInterrupt'>;

/** The serial reported until the page names the device. */
export const DEFAULT_DEVICE_SERIAL = 'webusb-device';

/**
 * Writes a file that arrives in chunks to `dest`. `fetchChunk` returns the
 * chunk at an offset; a chunk shorter than `chunkBytes` is the last one.
 * Nothing is left at `dest` if the transfer fails.
 */
function receiveFile(
    fs: EmscriptenFs, dest: string, chunkBytes: number,
    fetchChunk: (offset: number) => Uint8Array): void {
  ensureParentDir(fs, dest);
  // `dest` is opened only once the first chunk is there, so that a transfer
  // that cannot start leaves no empty file behind.
  let chunk = fetchChunk(0);
  const stream = fs.open(dest, 'w');
  let isComplete = false;
  try {
    let offset = 0;
    while (true) {
      if (chunk.length > 0) {
        fs.write(stream, chunk, 0, chunk.length, offset);
        offset += chunk.length;
      }
      if (chunk.length < chunkBytes) {
        break;
      }
      chunk = fetchChunk(offset);
    }
    isComplete = true;
  } finally {
    fs.close(stream);
    if (!isComplete) {
      removePartialFile(fs, dest);
    }
  }
}

function removePartialFile(fs: EmscriptenFs, path: string): void {
  try {
    fs.unlink(path);
  } catch {
    // The transfer already failed; that error is the one to report.
  }
}

function unsupportedAdbdMode(mode: 'root'|'unroot'): never {
  throw new Error(
      `Restarting adbd as ${mode} is not supported over WebUSB; run ` +
      `"adb ${mode}" before connecting.`);
}

/** The device-facing part of `js.webadb`, served by the page. */
export class HostWebAdbDevice implements WebAdbDevice {
  serial = DEFAULT_DEVICE_SERIAL;

  /**
   * `getFs` returns the Pyodide file system, which exists only once Pyodide
   * has started. `chunkBytes` is the size of the pieces in which files are
   * fetched from the page.
   */
  constructor(
      private readonly host: HostClient,
      private readonly getFs: () => EmscriptenFs,
      private readonly chunkBytes = FILE_TRANSFER_CHUNK_BYTES) {}

  shell(cmd: string, input?: string): Uint8Array {
    return input === undefined ? this.host.call('shell', cmd) :
                                 this.host.call('shell', cmd, input);
  }

  push(src: string, dest: string): void {
    this.host.call('pushFile', dest, this.getFs().readFile(src));
  }

  pull(src: string, dest: string): void {
    receiveFile(
        this.getFs(), dest, this.chunkBytes,
        (offset) =>
            this.host.call('pullFileChunk', src, offset, this.chunkBytes));
  }

  root(): void {
    unsupportedAdbdMode('root');
  }

  unroot(): void {
    unsupportedAdbdMode('unroot');
  }

  startDevTools(): string {
    this.host.call('startDevTools');
    return 'OK';
  }

  stopDevTools(): string {
    this.host.call('stopDevTools');
    return 'OK';
  }

  switchTab(url = 'about:blank'): string {
    return this.host.call('switchTab', url);
  }

  sendCdpCommand(method: string, params: string): string {
    const parsedParams = params ? JSON.parse(params) as JsonObject : {};
    const reply = this.host.call('sendCdpCommand', method, parsedParams);
    return JSON.stringify('error' in reply ? reply : reply.result);
  }

  spawnProcess(cmd: string): number {
    return this.host.call('spawnProcess', cmd);
  }

  writeProcessStdin(procId: number, data: string): void {
    this.host.call('writeProcessStdin', procId, data);
  }

  closeProcessStdin(procId: number): void {
    this.host.call('closeProcessStdin', procId);
  }

  readProcessLog(procId: number, offset: number): string {
    return JSON.stringify(this.host.call('readProcessLog', procId, offset));
  }

  killProcess(procId: number): void {
    this.host.call('killProcess', procId);
  }

  gcsGetMetadata(url: string): string {
    const info = this.host.call('gcsGetMetadata', url);
    return info ? JSON.stringify(info) : '';
  }

  gcsDownloadFile(url: string, dest: string): void {
    receiveFile(
        this.getFs(), dest, this.chunkBytes,
        (offset) =>
            this.host.call('gcsDownloadChunk', url, offset, this.chunkBytes));
  }
}

/**
 * The complete `js.webadb`: a device, plus what the engine itself answers,
 * which is whether the user interrupted the run.
 *
 * Every call looks its method up on `device` at the time of the call, so a
 * member of `device` can be replaced while the engine runs, as tests do.
 */
export class WebAdbFacade implements WebAdb {
  constructor(
      private readonly device: WebAdbDevice,
      private readonly signal: InterruptSignal) {}

  get serial(): string {
    return this.device.serial;
  }

  set serial(serial: string) {
    this.device.serial = serial;
  }

  isInterrupted(): boolean {
    return this.signal.isInterrupted();
  }

  acknowledgeInterrupt(): void {
    this.signal.acknowledge();
  }

  shell(cmd: string, input?: string): Uint8Array|string {
    return input === undefined ? this.device.shell(cmd) :
                                 this.device.shell(cmd, input);
  }

  push(src: string, dest: string): void {
    this.device.push(src, dest);
  }

  pull(src: string, dest: string): void {
    this.device.pull(src, dest);
  }

  root(): void {
    this.device.root();
  }

  unroot(): void {
    this.device.unroot();
  }

  startDevTools(): string {
    return this.device.startDevTools();
  }

  stopDevTools(): string {
    return this.device.stopDevTools();
  }

  switchTab(url = 'about:blank'): string {
    return this.device.switchTab(url);
  }

  sendCdpCommand(method: string, params: string): string {
    return this.device.sendCdpCommand(method, params);
  }

  spawnProcess(cmd: string): number {
    return this.device.spawnProcess(cmd);
  }

  writeProcessStdin(procId: number, data: string): void {
    this.device.writeProcessStdin(procId, data);
  }

  closeProcessStdin(procId: number): void {
    this.device.closeProcessStdin(procId);
  }

  readProcessLog(procId: number, offset: number): string {
    return this.device.readProcessLog(procId, offset);
  }

  killProcess(procId: number): void {
    this.device.killProcess(procId);
  }

  gcsGetMetadata(url: string): string {
    return this.device.gcsGetMetadata(url);
  }

  gcsDownloadFile(url: string, dest: string): void {
    this.device.gcsDownloadFile(url, dest);
  }
}
