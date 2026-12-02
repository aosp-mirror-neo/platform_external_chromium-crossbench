// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {type DeviceProcess} from '../../../src/device/adb_commands';
import {DeviceProcessRegistry} from '../../../src/device/device_process_registry';

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

/** A device process that the test plays the part of. */
class FakeProcess implements DeviceProcess {
  readonly stdin: WritableStream<Uint8Array>;
  readonly stdout: ReadableStream<Uint8Array>;
  readonly stderr: ReadableStream<Uint8Array>|null;
  readonly exited: Promise<number>;
  readonly stdinText: string[] = [];
  stdinClosed = false;
  killCalls = 0;
  killError: Error|null = null;
  private stdoutController!: ReadableStreamDefaultController<Uint8Array>;
  private stderrController!: ReadableStreamDefaultController<Uint8Array>;
  private resolveExited!: (code: number) => void;
  private rejectExited!: (error: Error) => void;

  constructor(options: {withStderr: boolean} = {withStderr: true}) {
    this.stdin = new WritableStream<Uint8Array>({
      write: (chunk) => {
        this.stdinText.push(new TextDecoder().decode(chunk));
      },
      close: () => {
        this.stdinClosed = true;
      },
    });
    this.stdout = new ReadableStream<Uint8Array>({
      start: (controller) => {
        this.stdoutController = controller;
      },
    });
    const stderr = new ReadableStream<Uint8Array>({
      start: (controller) => {
        this.stderrController = controller;
      },
    });
    this.stderr = options.withStderr ? stderr : null;
    this.exited = new Promise<number>((resolve, reject) => {
      this.resolveExited = resolve;
      this.rejectExited = reject;
    });
  }

  printBytes(bytes: Uint8Array): void {
    this.stdoutController.enqueue(bytes);
  }

  print(text: string): void {
    this.printBytes(new TextEncoder().encode(text));
  }

  printError(text: string): void {
    this.stderrController.enqueue(new TextEncoder().encode(text));
  }

  failStdout(): void {
    this.stdoutController.error(new Error('transport lost'));
  }

  exit(code: number): void {
    this.stdoutController.close();
    this.stderrController.close();
    this.resolveExited(code);
  }

  failExit(): void {
    this.rejectExited(new Error('transport lost'));
  }

  async kill(): Promise<void> {
    this.killCalls++;
    if (this.killError) {
      throw this.killError;
    }
  }
}

describe('DeviceProcessRegistry', () => {
  it('numbers processes from 1 and never reuses an id', async () => {
    const registry = new DeviceProcessRegistry();
    expect(registry.add(new FakeProcess())).toBe(1);
    expect(registry.add(new FakeProcess())).toBe(2);
    await registry.kill(2);
    registry.clear();
    expect(registry.add(new FakeProcess())).toBe(3);
  });

  it('serves the log in pieces, by offset', async () => {
    const registry = new DeviceProcessRegistry();
    const process = new FakeProcess();
    const id = registry.add(process);
    expect(registry.readLog(id, 0))
        .toEqual({text: '', nextOffset: 0, isExited: false, exitCode: null});

    process.print('hello ');
    await settle();
    const first = registry.readLog(id, 0);
    expect(first).toEqual(
        {text: 'hello ', nextOffset: 6, isExited: false, exitCode: null});

    process.print('world');
    await settle();
    expect(registry.readLog(id, first.nextOffset).text).toBe('world');
    expect(registry.readLog(id, 0).text).toBe('hello world');
    expect(registry.readLog(id, 3).text).toBe('lo world');
  });

  it('returns nothing, and the current end, for an offset at or past the end',
     async () => {
       const registry = new DeviceProcessRegistry();
       const process = new FakeProcess();
       const id = registry.add(process);
       process.print('abc');
       await settle();
       expect(registry.readLog(id, 3)).toMatchObject({text: '', nextOffset: 3});
       expect(registry.readLog(id, 99))
           .toMatchObject({text: '', nextOffset: 3});
     });

  it('interleaves stdout and stderr in the order they arrive', async () => {
    const registry = new DeviceProcessRegistry();
    const process = new FakeProcess();
    const id = registry.add(process);
    process.print('out1 ');
    await settle();
    process.printError('err1 ');
    await settle();
    process.print('out2');
    await settle();
    expect(registry.readLog(id, 0).text).toBe('out1 err1 out2');
  });

  it('collects the single output of a process without stderr', async () => {
    const registry = new DeviceProcessRegistry();
    const process = new FakeProcess({withStderr: false});
    const id = registry.add(process);
    process.print('mixed output');
    await settle();
    expect(registry.readLog(id, 0).text).toBe('mixed output');
  });

  it('decodes characters that are split across chunks', async () => {
    const registry = new DeviceProcessRegistry();
    const process = new FakeProcess();
    const id = registry.add(process);
    const bytes = new TextEncoder().encode('a€b');
    process.printBytes(bytes.subarray(0, 2));
    await settle();
    expect(registry.readLog(id, 0).text).toBe('a');
    process.printBytes(bytes.subarray(2));
    await settle();
    expect(registry.readLog(id, 0).text).toBe('a€b');
  });

  it('records the exit code', async () => {
    const registry = new DeviceProcessRegistry();
    const ok = new FakeProcess();
    const failing = new FakeProcess();
    const okId = registry.add(ok);
    const failingId = registry.add(failing);
    failing.print('oops');
    ok.exit(0);
    failing.exit(3);
    await settle();
    expect(registry.readLog(okId, 0))
        .toEqual({text: '', nextOffset: 0, isExited: true, exitCode: 0});
    expect(registry.readLog(failingId, 0))
        .toEqual({text: 'oops', nextOffset: 4, isExited: true, exitCode: 3});
  });

  it('reports exit code 1 if waiting for the process fails', async () => {
    const registry = new DeviceProcessRegistry();
    const process = new FakeProcess();
    const id = registry.add(process);
    process.print('before');
    await settle();
    process.failStdout();
    process.failExit();
    await settle();
    expect(registry.readLog(id, 0))
        .toEqual({text: 'before', nextOffset: 6, isExited: true, exitCode: 1});
  });

  it('writes to stdin as often as asked, and then closes it', async () => {
    const registry = new DeviceProcessRegistry();
    const process = new FakeProcess();
    const id = registry.add(process);
    await registry.writeStdin(id, 'line 1\n');
    await registry.writeStdin(id, 'line 2\n');
    expect(process.stdinText).toEqual(['line 1\n', 'line 2\n']);
    expect(process.stdinClosed).toBe(false);

    await registry.closeStdin(id);
    expect(process.stdinClosed).toBe(true);
  });

  it('refuses to write to a process that has exited', async () => {
    const registry = new DeviceProcessRegistry();
    const process = new FakeProcess();
    const id = registry.add(process);
    process.exit(0);
    await settle();
    await expect(registry.writeStdin(id, 'late'))
        .rejects.toThrow('Process #1 has already exited.');
    expect(process.stdinText).toEqual([]);
  });

  it('rejects unknown ids in every operation', async () => {
    const registry = new DeviceProcessRegistry();
    const notFound = 'Process #7 not found in active processes.';
    expect(() => registry.readLog(7, 0)).toThrow(notFound);
    await expect(registry.writeStdin(7, 'x')).rejects.toThrow(notFound);
    await expect(registry.closeStdin(7)).rejects.toThrow(notFound);
    await expect(registry.kill(7)).rejects.toThrow(notFound);
  });

  it('kills a process and forgets it', async () => {
    const registry = new DeviceProcessRegistry();
    const process = new FakeProcess();
    const id = registry.add(process);
    await registry.kill(id);
    expect(process.killCalls).toBe(1);
    expect(() => registry.readLog(id, 0)).toThrow(/not found/);
    await expect(registry.kill(id)).rejects.toThrow(/not found/);
  });

  it('forgets a process even if killing it fails', async () => {
    const registry = new DeviceProcessRegistry();
    const process = new FakeProcess();
    process.killError = new Error('kill failed');
    const id = registry.add(process);
    await expect(registry.kill(id)).rejects.toThrow('kill failed');
    expect(() => registry.readLog(id, 0)).toThrow(/not found/);
  });

  it('kills all processes, stopping at the first failure', async () => {
    const registry = new DeviceProcessRegistry();
    const processes = [new FakeProcess(), new FakeProcess(), new FakeProcess()];
    const ids = processes.map((process) => registry.add(process));
    await registry.killAll();
    expect(processes.map((process) => process.killCalls)).toEqual([1, 1, 1]);
    for (const id of ids) {
      expect(() => registry.readLog(id, 0)).toThrow(/not found/);
    }

    const stubborn = [new FakeProcess(), new FakeProcess()];
    stubborn[0].killError = new Error('kill failed');
    const [, survivorId] = stubborn.map((process) => registry.add(process));
    await expect(registry.killAll()).rejects.toThrow('kill failed');
    expect(stubborn[1].killCalls).toBe(0);
    expect(registry.readLog(survivorId, 0).isExited).toBe(false);
  });

  it('forgets all processes without killing them on clear()', () => {
    const registry = new DeviceProcessRegistry();
    const process = new FakeProcess();
    const id = registry.add(process);
    registry.clear();
    expect(process.killCalls).toBe(0);
    expect(() => registry.readLog(id, 0)).toThrow(/not found/);
  });
});
