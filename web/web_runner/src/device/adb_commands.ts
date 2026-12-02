// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Commands on a connected ADB device: running shell commands, starting
 * processes and transferring files.
 */

import {type Adb, type AdbSocket, type AdbSyncWriteOptions} from '@yume-chan/adb';

import {readStreamBytes} from '../util/bytes';

/**
 * A process on the device, whichever ADB shell protocol started it.
 */
export interface DeviceProcess {
  readonly stdin: WritableStream<Uint8Array>;
  /** On devices without the shell protocol, this includes stderr. */
  readonly stdout: ReadableStream<Uint8Array>;
  /** Null on devices without the shell protocol. */
  readonly stderr: ReadableStream<Uint8Array>|null;
  /** The exit code. Devices without the shell protocol always report 0. */
  readonly exited: Promise<number>;
  kill(): void|PromiseLike<void>;
}

// The ADB library declares its own stream types, which mirror the web
// streams it uses at run time but are not assignable to the DOM ones. The
// three functions below are the only places that bridge the two.

/** A stream of bytes coming from the device. */
export function toDomReadable(stream: AdbSocket['readable']):
    ReadableStream<Uint8Array> {
  return stream as unknown as ReadableStream<Uint8Array>;
}

/** A stream to the device. It takes plain bytes among other things. */
export function toDomWritable(stream: AdbSocket['writable']):
    WritableStream<Uint8Array> {
  return stream as unknown as WritableStream<Uint8Array>;
}

function toAdbReadable(stream: ReadableStream<Uint8Array>):
    AdbSyncWriteOptions['file'] {
  return stream as unknown as AdbSyncWriteOptions['file'];
}

function shellQuotePosixPath(posixPath: string): string {
  return `'${posixPath.replace(/'/g, '\'\\\'\'')}'`;
}

async function writeAndClose(
    stream: WritableStream<Uint8Array>, text: string): Promise<void> {
  const writer = stream.getWriter();
  if (text) {
    await writer.write(new TextEncoder().encode(text));
  }
  await writer.close();
}

/**
 * Starts `cmd` on the device, with the shell protocol if the device has it.
 */
export async function spawnDeviceProcess(
    adb: Adb, cmd: string): Promise<DeviceProcess> {
  const shellProtocol = adb.subprocess.shellProtocol;
  if (shellProtocol) {
    const process = await shellProtocol.spawn(cmd);
    return {
      stdin: toDomWritable(process.stdin),
      stdout: toDomReadable(process.stdout),
      stderr: toDomReadable(process.stderr),
      exited: process.exited,
      kill: () => process.kill(),
    };
  }
  const process = await adb.subprocess.noneProtocol.spawn(cmd);
  return {
    stdin: toDomWritable(process.stdin),
    stdout: toDomReadable(process.output),
    stderr: null,
    exited: process.exited.then(() => 0),
    kill: () => process.kill(),
  };
}

/**
 * Runs `cmd` to completion and returns what it wrote to stdout. If `input`
 * is given, even if empty, it is fed to the command's stdin, which is then
 * closed.
 */
export async function runShell(
    adb: Adb, cmd: string, input?: string): Promise<Uint8Array> {
  if (input === undefined) {
    const shellProtocol = adb.subprocess.shellProtocol;
    if (shellProtocol) {
      return (await shellProtocol.spawnWait(cmd)).stdout;
    }
    return adb.subprocess.noneProtocol.spawnWait(cmd);
  }
  const process = await spawnDeviceProcess(adb, cmd);
  const [stdout] = await Promise.all([
    readStreamBytes(process.stdout),
    // Stderr is drained, so that the command cannot stall on it.
    process.stderr ? readStreamBytes(process.stderr) : Promise.resolve(),
    writeAndClose(process.stdin, input),
    process.exited,
  ]);
  return stdout;
}

/** Writes an executable file, creating its directory if needed. */
export async function pushFile(
    adb: Adb, remotePath: string, data: Uint8Array): Promise<void> {
  const parentDir = remotePath.substring(0, remotePath.lastIndexOf('/'));
  if (parentDir) {
    await runShell(adb, `mkdir -p -- ${shellQuotePosixPath(parentDir)}`);
  }
  const sync = await adb.sync();
  try {
    const fileStream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(data);
        controller.close();
      },
    });
    await sync.write({
      filename: remotePath,
      file: toAdbReadable(fileStream),
      permission: 0o755,
    });
  } finally {
    await sync.dispose();
  }
}

export async function pullFile(
    adb: Adb, remotePath: string): Promise<Uint8Array> {
  const sync = await adb.sync();
  try {
    return await readStreamBytes(toDomReadable(sync.read(remotePath)));
  } finally {
    await sync.dispose();
  }
}
