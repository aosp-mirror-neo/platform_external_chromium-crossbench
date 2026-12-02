// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {type Adb} from '@yume-chan/adb';
import {describe, expect, it} from 'vitest';

import {pullFile, pushFile, runShell, spawnDeviceProcess} from '../../../src/device/adb_commands';
import {readStreamBytes} from '../../../src/util/bytes';

const encoder = new TextEncoder();
const decoder = new TextDecoder();

function streamOf(text: string): ReadableStream<Uint8Array> {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(text));
      controller.close();
    },
  });
}

/** Records what is written to it, and whether it was closed. */
class StdinRecorder {
  text = '';
  closed = false;
  readonly stream = new WritableStream<Uint8Array>({
    write: (chunk) => {
      this.text += decoder.decode(chunk);
    },
    close:
        () => {
          this.closed = true;
        },
  });
}

interface FakeDevice {
  adb: Adb;
  commands: string[];
  stdin: StdinRecorder;
  killCalls: number;
  syncDisposals: number;
  pushed: Array<{filename: string, permission: number, data: Uint8Array}>;
}

/**
 * A device whose commands print `out:<cmd>` (and `err:<cmd>` to stderr) and
 * exit with `exitCode`. Without the shell protocol the two are one stream.
 */
function fakeDevice(options: {shellProtocol: boolean, exitCode?: number}):
    FakeDevice {
  const device: FakeDevice = {
    adb: null as unknown as Adb,
    commands: [],
    stdin: new StdinRecorder(),
    killCalls: 0,
    syncDisposals: 0,
    pushed: [],
  };
  const kill = () => {
    device.killCalls++;
  };
  const shellProtocol = {
    spawn: async (cmd: string) => {
      device.commands.push(cmd);
      return {
        stdin: device.stdin.stream,
        stdout: streamOf(`out:${cmd}`),
        stderr: streamOf(`err:${cmd}`),
        exited: Promise.resolve(options.exitCode ?? 0),
        kill,
      };
    },
    spawnWait: async (cmd: string) => {
      device.commands.push(cmd);
      return {
        stdout: encoder.encode(`out:${cmd}`),
        stderr: encoder.encode(`err:${cmd}`),
        exitCode: options.exitCode ?? 0,
      };
    },
  };
  const noneProtocol = {
    spawn: async (cmd: string) => {
      device.commands.push(cmd);
      return {
        stdin: device.stdin.stream,
        output: streamOf(`out:${cmd}err:${cmd}`),
        exited: Promise.resolve(undefined),
        kill,
      };
    },
    spawnWait: async (cmd: string) => {
      device.commands.push(cmd);
      return encoder.encode(`out:${cmd}err:${cmd}`);
    },
  };
  const sync = {
    write: async (file: {
      filename: string,
      permission: number,
      file: ReadableStream<Uint8Array>
    }) => {
      device.pushed.push({
        filename: file.filename,
        permission: file.permission,
        data: await readStreamBytes(file.file),
      });
    },
    read: (filename: string) => {
      if (filename === '/missing') {
        return new ReadableStream<Uint8Array>({
          start(controller) {
            controller.error(new Error('No such file'));
          },
        });
      }
      return streamOf(`contents of ${filename}`);
    },
    dispose: async () => {
      device.syncDisposals++;
    },
  };
  // Only the members that the commands use are faked.
  device.adb = {
    subprocess: {
      shellProtocol: options.shellProtocol ? shellProtocol : undefined,
      noneProtocol,
    },
    sync: async () => sync,
  } as unknown as Adb;
  return device;
}

describe('spawnDeviceProcess', () => {
  it('keeps stdout and stderr apart with the shell protocol', async () => {
    const device = fakeDevice({shellProtocol: true, exitCode: 7});
    const process = await spawnDeviceProcess(device.adb, 'ls');
    expect(device.commands).toEqual(['ls']);
    expect(decoder.decode(await readStreamBytes(process.stdout)))
        .toBe('out:ls');
    expect(process.stderr).not.toBeNull();
    expect(decoder.decode(await readStreamBytes(process.stderr!)))
        .toBe('err:ls');
    expect(await process.exited).toBe(7);
    await process.kill();
    expect(device.killCalls).toBe(1);
  });

  it('has one output and exit code 0 without the shell protocol', async () => {
    const device = fakeDevice({shellProtocol: false});
    const process = await spawnDeviceProcess(device.adb, 'ls');
    expect(device.commands).toEqual(['ls']);
    expect(decoder.decode(await readStreamBytes(process.stdout)))
        .toBe('out:lserr:ls');
    expect(process.stderr).toBeNull();
    expect(await process.exited).toBe(0);
    await process.kill();
    expect(device.killCalls).toBe(1);
  });
});

describe('runShell', () => {
  it('returns stdout only with the shell protocol', async () => {
    const device = fakeDevice({shellProtocol: true, exitCode: 1});
    expect(decoder.decode(await runShell(device.adb, 'id'))).toBe('out:id');
    expect(device.stdin.closed).toBe(false);
  });

  it('returns the mixed output without the shell protocol', async () => {
    const device = fakeDevice({shellProtocol: false});
    expect(decoder.decode(await runShell(device.adb, 'id')))
        .toBe('out:iderr:id');
  });

  it('feeds input to stdin and closes it', async () => {
    for (const shellProtocol of [true, false]) {
      const device = fakeDevice({shellProtocol});
      const output = await runShell(device.adb, 'cat', 'some input');
      expect(decoder.decode(output))
          .toBe(shellProtocol ? 'out:cat' : 'out:caterr:cat');
      expect(device.stdin.text).toBe('some input');
      expect(device.stdin.closed).toBe(true);
    }
  });

  it('closes stdin for empty input, which differs from no input', async () => {
    const device = fakeDevice({shellProtocol: true});
    await runShell(device.adb, 'cat', '');
    expect(device.stdin.text).toBe('');
    expect(device.stdin.closed).toBe(true);
  });
});

describe('pushFile and pullFile', () => {
  it('creates the directory, then writes the file as executable', async () => {
    const device = fakeDevice({shellProtocol: true});
    const data = new Uint8Array([1, 2, 3]);
    await pushFile(device.adb, '/data/local/tmp/it\'s/wpr', data);
    expect(device.commands).toEqual([
      'mkdir -p -- \'/data/local/tmp/it\'\\\'\'s\'',
    ]);
    expect(device.pushed).toEqual([
      {filename: '/data/local/tmp/it\'s/wpr', permission: 0o755, data},
    ]);
    expect(device.syncDisposals).toBe(1);
  });

  it('creates no directory for a file name without one', async () => {
    const device = fakeDevice({shellProtocol: true});
    await pushFile(device.adb, 'file', new Uint8Array([1]));
    await pushFile(device.adb, '/file', new Uint8Array([1]));
    expect(device.commands).toEqual([]);
    expect(device.pushed.map((file) => file.filename)).toEqual([
      'file', '/file'
    ]);
  });

  it('pulls a file, and lets go of the sync connection', async () => {
    const device = fakeDevice({shellProtocol: true});
    expect(decoder.decode(await pullFile(device.adb, '/sdcard/trace')))
        .toBe('contents of /sdcard/trace');
    expect(device.syncDisposals).toBe(1);

    await expect(pullFile(device.adb, '/missing'))
        .rejects.toThrow('No such file');
    expect(device.syncDisposals).toBe(2);
  });
});
