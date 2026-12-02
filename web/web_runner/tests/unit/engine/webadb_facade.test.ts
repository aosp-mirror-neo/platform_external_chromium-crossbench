// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import * as nodeFs from 'node:fs';
import * as nodePath from 'node:path';
import {fileURLToPath} from 'node:url';
import {describe, expect, it} from 'vitest';

import {sliceArchiveChunk} from '../../../src/cloud/gcs_client';
import {type EmscriptenFs, type FsStream} from '../../../src/engine/emscripten_fs';
import {HostClient} from '../../../src/engine/host_client';
import {HostWebAdbDevice, WebAdbFacade} from '../../../src/engine/webadb_facade';
import {type HostMethod} from '../../../src/protocol/host_api';
import {InterruptSignal} from '../../../src/protocol/interrupt_signal';
import {FILE_TRANSFER_CHUNK_BYTES, type ReplyValue, writeSyncError, writeSyncReply} from '../../../src/protocol/sync_channel';

/** Minimal stand-in for the Emscripten file system used by `webadb_facade`. */
class FakeFs implements EmscriptenFs {
  readonly files = new Map<string, number[]>();
  readonly dirs: string[] = [];
  openStreams = 0;

  analyzePath(path: string): {exists: boolean} {
    return {exists: this.files.has(path)};
  }

  stat(): {mode: number} {
    return {mode: 0};
  }

  isFile(): boolean {
    return true;
  }

  isDir(): boolean {
    return false;
  }

  readFile(path: string): Uint8Array {
    return Uint8Array.from(this.files.get(path) ?? []);
  }

  writeFile(path: string, data: Uint8Array|string): void {
    const bytes =
        typeof data === 'string' ? new TextEncoder().encode(data) : data;
    this.files.set(path, Array.from(bytes));
  }

  mkdirTree(dir: string): void {
    this.dirs.push(dir);
  }

  open(path: string): FsStream {
    this.files.set(path, []);
    this.openStreams++;
    return {path};
  }

  write(
      stream: FsStream, bytes: Uint8Array, start: number, length: number,
      position: number): number {
    const {path} = stream as {path: string};
    const file = this.files.get(path)!;
    for (let i = 0; i < length; i++) {
      file[position + i] = bytes[start + i];
    }
    return length;
  }

  close(): void {
    this.openStreams--;
  }

  unlink(path: string): void {
    this.files.delete(path);
  }
}

type HostResponder = (method: HostMethod, args: unknown[]) => unknown;

function createHostClient(respond: HostResponder): HostClient {
  const signal = new InterruptSignal();
  return new HostClient((msg) => {
    try {
      const value = respond(msg.method as HostMethod, msg.args);
      writeSyncReply(msg.channel, value as ReplyValue);
    } catch (error) {
      writeSyncError(
          msg.channel, error instanceof Error ? error.message : String(error));
    }
  }, signal);
}

describe('HostWebAdbDevice.gcsDownloadFile', () => {
  function setUp(archive: Uint8Array, chunkBytes = 4) {
    const fs = new FakeFs();
    const requests: Array<[number, number]> = [];
    const client = createHostClient((method, args) => {
      expect(method).toBe('gcsDownloadChunk');
      const [, offset, length] = args as [string, number, number];
      requests.push([offset, length]);
      return sliceArchiveChunk(archive, offset, length);
    });
    const device = new HostWebAdbDevice(client, () => fs, chunkBytes);
    return {fs, device, requests};
  }

  it('assembles an archive larger than one chunk', () => {
    const archive = Uint8Array.from({length: 10}, (_, i) => i + 1);
    const {fs, device, requests} = setUp(archive);
    device.gcsDownloadFile('gs://bucket/a.wprgo', '/cache/wpr/a.wprgo');
    expect(requests).toEqual([[0, 4], [4, 4], [8, 4]]);
    expect(fs.files.get('/cache/wpr/a.wprgo')).toEqual(Array.from(archive));
    expect(fs.dirs).toEqual(['/cache/wpr']);
    expect(fs.openStreams).toBe(0);
  });

  it('stops after an empty chunk when the size is an exact multiple', () => {
    const archive = Uint8Array.from({length: 8}, (_, i) => i + 1);
    const {fs, device, requests} = setUp(archive);
    device.gcsDownloadFile('gs://bucket/a.wprgo', '/a.wprgo');
    expect(requests).toEqual([[0, 4], [4, 4], [8, 4]]);
    expect(fs.files.get('/a.wprgo')).toEqual(Array.from(archive));
  });

  it('reports page-side errors and leaves no file behind', () => {
    const fs = new FakeFs();
    const client = createHostClient(() => {
      throw new Error('please sign in');
    });
    const device = new HostWebAdbDevice(client, () => fs, 4);
    expect(() => device.gcsDownloadFile('gs://bucket/a.wprgo', '/a.wprgo'))
        .toThrow('please sign in');
    expect(fs.openStreams).toBe(0);
    expect(fs.files.has('/a.wprgo')).toBe(false);
  });

  it('removes a file whose transfer fails part-way', () => {
    const archive = Uint8Array.from({length: 10}, (_, i) => i + 1);
    const fs = new FakeFs();
    let calls = 0;
    const client = createHostClient((_method, args) => {
      calls++;
      if (calls === 2) {
        throw new Error('device lost');
      }
      const [, offset, length] = args as [string, number, number];
      return sliceArchiveChunk(archive, offset, length);
    });
    const device = new HostWebAdbDevice(client, () => fs, 4);
    expect(() => device.gcsDownloadFile('gs://bucket/a.wprgo', '/a.wprgo'))
        .toThrow('device lost');
    expect(fs.openStreams).toBe(0);
    expect(fs.files.has('/a.wprgo')).toBe(false);
  });
});

describe('HostWebAdbDevice.pull', () => {
  function setUpPull(file: Uint8Array, chunkBytes = 4) {
    const fs = new FakeFs();
    const requests: Array<[string, number, number]> = [];
    const client = createHostClient((method, args) => {
      expect(method).toBe('pullFileChunk');
      const [src, offset, length] = args as [string, number, number];
      requests.push([src, offset, length]);
      return sliceArchiveChunk(file, offset, length);
    });
    const device = new HostWebAdbDevice(client, () => fs, chunkBytes);
    return {fs, device, requests};
  }

  it('assembles a device file larger than one chunk', () => {
    const file = Uint8Array.from({length: 9}, (_, i) => i + 1);
    const {fs, device, requests} = setUpPull(file);
    device.pull('/sdcard/trace.pb', '/results/trace.pb');
    expect(requests).toEqual([
      ['/sdcard/trace.pb', 0, 4],
      ['/sdcard/trace.pb', 4, 4],
      ['/sdcard/trace.pb', 8, 4],
    ]);
    expect(fs.files.get('/results/trace.pb')).toEqual(Array.from(file));
    expect(fs.dirs).toEqual(['/results']);
  });

  it('writes an empty file for an empty device file', () => {
    const {fs, device} = setUpPull(new Uint8Array(0));
    device.pull('/sdcard/empty', '/results/empty');
    expect(fs.files.get('/results/empty')).toEqual([]);
  });

  it('reports a missing device file without creating anything', () => {
    const fs = new FakeFs();
    const client = createHostClient(() => {
      throw new Error('no such file');
    });
    const device = new HostWebAdbDevice(client, () => fs, 4);
    expect(() => device.pull('/sdcard/missing', '/results/missing'))
        .toThrow('no such file');
    expect(fs.files.has('/results/missing')).toBe(false);
    expect(fs.openStreams).toBe(0);
  });

  it('uses chunks that fit the shared buffer', () => {
    expect(FILE_TRANSFER_CHUNK_BYTES).toBeLessThan(32 * 1024 * 1024 - 8);
  });
});

describe('WebAdbFacade Python contract', () => {
  it('exposes every method declared on Python WebAdb protocol', () => {
    const pyodidePyPath = nodePath.resolve(
        nodePath.dirname(fileURLToPath(import.meta.url)),
        '../../../../../crossbench/plt/pyodide.py');
    const source = nodeFs.readFileSync(pyodidePyPath, 'utf8');
    const match = source.match(/class WebAdb\(Protocol\):([\s\S]*?)\nclass /);
    expect(match).not.toBeNull();
    const protocolBody = match![1];
    const methodNames = Array.from(
        protocolBody.matchAll(/^\s{2}def\s+([A-Za-z0-9_]+)\s*\(/gm),
        (m) => m[1]);
    expect(methodNames.length).toBeGreaterThanOrEqual(15);

    const fs = new FakeFs();
    const client = createHostClient(() => new Uint8Array(0));
    const facade = new WebAdbFacade(
        new HostWebAdbDevice(client, () => fs), new InterruptSignal());
    for (const method of methodNames) {
      expect(typeof Reflect.get(facade, method), `missing WebAdb.${method}`)
          .toBe('function');
    }
  });

  it('forwards metadata, DevTools, and process RPCs to the page', () => {
    const fs = new FakeFs();
    const calls: Array<[string, unknown[]]> = [];
    const client = createHostClient((method, args) => {
      calls.push([method, args]);
      switch (method) {
        case 'gcsGetMetadata':
          return {name: 'a.wprgo', md5Hash: 'abc==', size: 123};
        case 'switchTab':
          return 'session-42';
        case 'sendCdpCommand':
          return {result: {frameId: 'f1'}};
        case 'spawnProcess':
          return 42;
        case 'readProcessLog':
          return {
            text: 'ready\n',
            nextOffset: 6,
            isExited: false,
            exitCode: null
          };
        default:
          return undefined;
      }
    });
    const device = new HostWebAdbDevice(client, () => fs);

    expect(device.gcsGetMetadata('gs://bucket/a.wprgo'))
        .toBe('{"name":"a.wprgo","md5Hash":"abc==","size":123}');
    expect(device.startDevTools()).toBe('OK');
    expect(device.switchTab('https://example.com')).toBe('session-42');
    expect(device.sendCdpCommand('Page.navigate', '{"url":"about:blank"}'))
        .toBe('{"frameId":"f1"}');
    expect(device.stopDevTools()).toBe('OK');
    expect(device.spawnProcess('wpr replay')).toBe(42);
    device.writeProcessStdin(42, 'hello\n');
    device.closeProcessStdin(42);
    expect(device.readProcessLog(42, 0))
        .toBe(
            '{"text":"ready\\n","nextOffset":6,' +
            '"isExited":false,"exitCode":null}');
    device.killProcess(42);

    expect(calls).toEqual([
      ['gcsGetMetadata', ['gs://bucket/a.wprgo']],
      ['startDevTools', []],
      ['switchTab', ['https://example.com']],
      ['sendCdpCommand', ['Page.navigate', {url: 'about:blank'}]],
      ['stopDevTools', []],
      ['spawnProcess', ['wpr replay']],
      ['writeProcessStdin', [42, 'hello\n']],
      ['closeProcessStdin', [42]],
      ['readProcessLog', [42, 0]],
      ['killProcess', [42]],
    ]);
  });
});
