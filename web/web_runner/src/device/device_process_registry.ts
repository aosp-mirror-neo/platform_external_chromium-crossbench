// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Keeps track of long-running processes on the device: collects what they
 * print, so that it can be read in pieces, and records how they ended.
 */

import {type DeviceProcess} from './adb_commands';

/** What a process has printed since a given offset, and its state. */
export interface ProcessLog {
  text: string;
  /** Offset to pass to the next read. */
  nextOffset: number;
  isExited: boolean;
  /** Null while the process runs. */
  exitCode: number|null;
}

interface TrackedProcess {
  process: DeviceProcess;
  logText: string;
  isExited: boolean;
  exitCode: number|null;
}

/** Appends everything `stream` produces to the log of `tracked`. */
async function collectOutput(
    stream: ReadableStream<Uint8Array>,
    tracked: TrackedProcess): Promise<void> {
  const decoder = new TextDecoder();
  try {
    const reader = stream.getReader();
    while (true) {
      const {done, value} = await reader.read();
      if (done) {
        break;
      }
      if (value && value.length > 0) {
        tracked.logText += decoder.decode(value, {stream: true});
      }
    }
    tracked.logText += decoder.decode();
  } catch {
    // Stream terminated.
  }
}

export class DeviceProcessRegistry {
  private nextProcessId = 1;
  private readonly processes = new Map<number, TrackedProcess>();

  /** Starts tracking a process. Returns the id to refer to it by. */
  add(process: DeviceProcess): number {
    const tracked: TrackedProcess = {
      process,
      logText: '',
      isExited: false,
      exitCode: null,
    };
    const procId = this.nextProcessId++;
    this.processes.set(procId, tracked);

    void collectOutput(process.stdout, tracked);
    if (process.stderr) {
      void collectOutput(process.stderr, tracked);
    }
    process.exited.then(
        (code) => {
          tracked.isExited = true;
          tracked.exitCode = code;
        },
        () => {
          tracked.isExited = true;
          tracked.exitCode = 1;
        });
    return procId;
  }

  async writeStdin(procId: number, data: string): Promise<void> {
    const tracked = this.require(procId);
    if (tracked.isExited) {
      throw new Error(`Process #${procId} has already exited.`);
    }
    const writer = tracked.process.stdin.getWriter();
    try {
      await writer.write(new TextEncoder().encode(data));
    } finally {
      writer.releaseLock();
    }
  }

  async closeStdin(procId: number): Promise<void> {
    const writer = this.require(procId).process.stdin.getWriter();
    try {
      await writer.close();
    } finally {
      writer.releaseLock();
    }
  }

  /** Returns the output from `offset` on, an offset in UTF-16 code units. */
  readLog(procId: number, offset: number): ProcessLog {
    const tracked = this.require(procId);
    const currentLen = tracked.logText.length;
    return {
      text: currentLen > offset ? tracked.logText.slice(offset) : '',
      nextOffset: currentLen,
      isExited: tracked.isExited,
      exitCode: tracked.exitCode,
    };
  }

  /** Kills a process and forgets it, even if killing it fails. */
  async kill(procId: number): Promise<void> {
    const tracked = this.require(procId);
    try {
      await tracked.process.kill();
    } finally {
      this.processes.delete(procId);
    }
  }

  /** Kills the processes one by one, stopping at the first failure. */
  async killAll(): Promise<void> {
    for (const procId of Array.from(this.processes.keys())) {
      await this.kill(procId);
    }
  }

  /** Forgets all processes without killing them: the device is gone. */
  clear(): void {
    this.processes.clear();
  }

  private require(procId: number): TrackedProcess {
    const tracked = this.processes.get(procId);
    if (!tracked) {
      throw new Error(`Process #${procId} not found in active processes.`);
    }
    return tracked;
  }
}
