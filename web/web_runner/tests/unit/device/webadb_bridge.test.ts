// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {type AdbCredentialStore} from '@yume-chan/adb';
import {type AdbDaemonWebUsbDevice} from '@yume-chan/adb-daemon-webusb';
import {beforeEach, describe, expect, it, vi} from 'vitest';

// Stand-ins for the ADB library: a connection whose end can be triggered.
// Declared with `vi.hoisted`, since `vi.mock` runs before the imports.
const {FakeAdb, fakeAdbs, authState} = vi.hoisted(() => {
  class FakeAdb {
    serial = 'PHONE1';
    banner: {model?: string} = {model: 'Pixel 9 Pro'};
    closeCalls = 0;
    createSocket?: (spec: string) => Promise<unknown>;
    subprocess?: unknown;
    private endTransport: () => void = () => {};
    readonly disconnected = new Promise<void>((resolve) => {
      this.endTransport = resolve;
    });

    constructor() {
      fakeAdbs.push(this);
    }

    /** Simulates the cable being pulled. */
    unplug(): void {
      this.endTransport();
    }

    async close(): Promise<void> {
      this.closeCalls++;
      this.endTransport();
    }
  }

  const fakeAdbs: FakeAdb[] = [];
  const authState: {impl: (...args: unknown[]) => Promise<unknown>} = {
    impl: async () => ({}),
  };

  return {FakeAdb, fakeAdbs, authState};
});

vi.mock(
    '@yume-chan/adb',
    () => ({
      Adb: FakeAdb,
      AdbDaemonTransport: {
        authenticate: (...args: unknown[]) => authState.impl(...args),
      },
    }));

// Imported after the mock is declared; vitest hoists `vi.mock` above it.
import {formatWebUsbConnectError, WebAdbBridge} from '../../../src/device/webadb_bridge';

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

type FakeUsbDevice = AdbDaemonWebUsbDevice&{
  rawClose: ReturnType<typeof vi.fn>;
  writableAbort: ReturnType<typeof vi.fn>;
  readableCancel: ReturnType<typeof vi.fn>;
};

function fakeDevice(name: string|null = 'Pixel USB'): FakeUsbDevice {
  const rawClose = vi.fn().mockResolvedValue(undefined);
  const writableAbort = vi.fn().mockResolvedValue(undefined);
  const readableCancel = vi.fn().mockResolvedValue(undefined);
  return {
    serial: 'PHONE1',
    name: name ?? undefined,
    raw: {close: rawClose},
    rawClose,
    writableAbort,
    readableCancel,
    connect: async () => ({
      writable: {abort: writableAbort},
      readable: {cancel: readableCancel},
    }),
  } as unknown as FakeUsbDevice;
}

describe('WebAdbBridge connection loss and error cleanup', () => {
  beforeEach(() => {
    fakeAdbs.length = 0;
    authState.impl = async () => ({});
  });

  function setUp() {
    const bridge = new WebAdbBridge({} as unknown as AdbCredentialStore);
    const lost = vi.fn();
    bridge.onUnexpectedDisconnect = lost;
    return {bridge, lost};
  }

  it('notices when the device goes away', async () => {
    const {bridge, lost} = setUp();
    await bridge.connect(fakeDevice());
    expect(bridge.isConnected).toBe(true);
    expect(bridge.deviceName).toBe('Pixel 9 Pro');

    fakeAdbs[0].unplug();
    await settle();
    expect(bridge.isConnected).toBe(false);
    expect(bridge.serial).toBeNull();
    expect(lost).toHaveBeenCalledTimes(1);
  });

  it('does not report a deliberate disconnect as a loss', async () => {
    const {bridge, lost} = setUp();
    await bridge.connect(fakeDevice());
    await bridge.disconnect();
    await settle();
    expect(bridge.isConnected).toBe(false);
    expect(fakeAdbs[0].closeCalls).toBe(1);
    expect(lost).not.toHaveBeenCalled();
  });

  it('ignores the end of a connection that was already replaced', async () => {
    const {bridge, lost} = setUp();
    await bridge.connect(fakeDevice());
    await bridge.disconnect();
    await bridge.connect(fakeDevice());

    // The first connection's transport finishes closing late.
    fakeAdbs[0].unplug();
    await settle();
    expect(bridge.isConnected).toBe(true);
    expect(lost).not.toHaveBeenCalled();

    fakeAdbs[1].unplug();
    await settle();
    expect(bridge.isConnected).toBe(false);
    expect(lost).toHaveBeenCalledTimes(1);
  });

  it('closes opened USB streams and handle when authentication fails',
     async () => {
       authState.impl = async () => {
         throw new Error('RSA key rejected on device');
       };
       const {bridge} = setUp();
       const dev = fakeDevice();

       await expect(bridge.connect(dev))
           .rejects.toThrow('RSA key rejected on device');
       expect(bridge.isConnected).toBe(false);
       expect(dev.writableAbort).toHaveBeenCalledTimes(1);
       expect(dev.readableCancel).toHaveBeenCalledTimes(1);
       expect(dev.rawClose).toHaveBeenCalledTimes(1);
     });

  it('closes opened USB handle when authentication times out', async () => {
    authState.impl = () => new Promise(() => {});
    const {bridge} = setUp();
    const dev = fakeDevice();

    await expect(bridge.connect(dev, {
      authTimeoutMs: 25
    })).rejects.toThrow('Timed out waiting for USB debugging authorization');
    expect(bridge.isConnected).toBe(false);
    expect(dev.rawClose).toHaveBeenCalledTimes(1);
  });

  it('rewrites WebUSB interface-busy errors to mention adb kill-server', () => {
    const msg = formatWebUsbConnectError(
        new Error('The device is already in used by another program'));
    expect(msg).toContain('adb kill-server');
    expect(msg).not.toContain('in used');

    expect(formatWebUsbConnectError(
               new Error('NetworkError: Unable to claim interface.')))
        .toContain('adb kill-server');
    expect(formatWebUsbConnectError(new Error('Cable unplugged')))
        .toBe('Cable unplugged');
  });

  it('fetches WPR generate-200 and DevTools /json/version over ADB sockets',
     async () => {
       const {bridge} = setUp();
       await bridge.connect(fakeDevice());

       const openedSpecs: string[] = [];
       const writtenRequests: string[] = [];
       fakeAdbs[0].createSocket = async (spec: string) => {
         openedSpecs.push(spec);
         const responsePayload = spec.startsWith('tcp:') ?
             'HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n' :
             'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n' +
                 '{"webSocketDebuggerUrl":"ws://127.0.0.1/devtools/browser/1"}';
         return {
           readable: new ReadableStream<Uint8Array>({
             start(ctrl) {
               ctrl.enqueue(new TextEncoder().encode(responsePayload));
               ctrl.close();
             },
           }),
           writable: new WritableStream<Uint8Array>({
             write(chunk) {
               writtenRequests.push(new TextDecoder().decode(chunk));
             },
           }),
           close: async () => {},
         };
       };

       const wprRes = await bridge.httpGetOverSocket(
           'tcp:40153', '/web-page-replay-generate-200', '127.0.0.1:40153');
       expect(wprRes).toEqual({status: 200, text: ''});

       const dtVer = await bridge.getDevToolsVersion();
       expect(dtVer.webSocketDebuggerUrl)
           .toBe('ws://127.0.0.1/devtools/browser/1');
       expect(openedSpecs).toEqual([
         'tcp:40153', 'localabstract:chrome_devtools_remote'
       ]);
       expect(writtenRequests[0])
           .toContain('GET /web-page-replay-generate-200 HTTP/1.1');
       expect(writtenRequests[1]).toContain('GET /json/version HTTP/1.1');
     });

  it('prompts for authorization only if authentication takes long',
     async () => {
       vi.useFakeTimers();
       try {
         authState.impl = () => new Promise(() => {});
         const {bridge} = setUp();
         const onAuthPrompt = vi.fn();
         const connecting =
             bridge.connect(fakeDevice(), {onAuthPrompt, authTimeoutMs: 5000});
         const failure = expect(connecting).rejects.toThrow(/Timed out/);
         await vi.advanceTimersByTimeAsync(1499);
         expect(onAuthPrompt).not.toHaveBeenCalled();
         await vi.advanceTimersByTimeAsync(1);
         expect(onAuthPrompt).toHaveBeenCalledTimes(1);
         await vi.advanceTimersByTimeAsync(3500);
         await failure;

         authState.impl = async () => ({});
         const quickPrompt = vi.fn();
         await bridge.connect(fakeDevice(), {onAuthPrompt: quickPrompt});
         await vi.advanceTimersByTimeAsync(60_000);
         expect(quickPrompt).not.toHaveBeenCalled();
         expect(bridge.isConnected).toBe(true);
       } finally {
         vi.useRealTimers();
       }
     });

  it('needs a device to connect to, and a connection for commands',
     async () => {
       const {bridge} = setUp();
       await expect(bridge.connect())
           .rejects.toThrow('No USB device provided or selected.');
       const notConnected =
           'ADB device is not connected. Call connect() first.';
       await expect(bridge.shell('id')).rejects.toThrow(notConnected);
       await expect(bridge.push('/a/b', new Uint8Array(0)))
           .rejects.toThrow(notConnected);
       await expect(bridge.pull('/a/b')).rejects.toThrow(notConnected);
       await expect(bridge.spawnProcess('id')).rejects.toThrow(notConnected);
       await expect(bridge.createDevToolsSocket())
           .rejects.toThrow(notConnected);
       await expect(bridge.httpGetOverSocket('tcp:1', '/'))
           .rejects.toThrow(notConnected);
       await expect(bridge.discoverDevToolsSocket())
           .rejects.toThrow(notConnected);
       expect(bridge.deviceName).toBeNull();
     });

  it('falls back to the USB product name for the device name', async () => {
    const {bridge} = setUp();
    await bridge.connect(fakeDevice());
    fakeAdbs[0].banner = {model: '  '};
    expect(bridge.deviceName).toBe('Pixel USB');
    fakeAdbs[0].banner = {model: undefined};
    expect(bridge.deviceName).toBe('Pixel USB');
  });

  it('has no device name if neither ADB nor USB provide one', async () => {
    const {bridge} = setUp();
    // WebUSB devices without a product string have no name.
    const dev = fakeDevice(null);
    await bridge.connect(dev);
    fakeAdbs[0].banner = {model: undefined};
    expect(bridge.deviceName).toBeNull();
  });

  /** Makes the connected device run processes that never end by themselves. */
  function fakeProcesses(adb: {subprocess?: unknown}) {
    const kills: string[] = [];
    const stdin: string[] = [];
    adb.subprocess = {
      shellProtocol: {
        spawn: async (cmd: string) => ({
          stdin: new WritableStream<Uint8Array>({
            write(chunk) {
              stdin.push(new TextDecoder().decode(chunk));
            },
          }),
          stdout: new ReadableStream<Uint8Array>({
            start(ctrl) {
              ctrl.enqueue(new TextEncoder().encode(`started ${cmd}\n`));
            },
          }),
          stderr: new ReadableStream<Uint8Array>(),
          exited: new Promise<number>(() => {}),
          kill: async () => {
            kills.push(cmd);
          },
        }),
      },
    };
    return {kills, stdin};
  }

  it('runs device processes, and kills them when disconnecting', async () => {
    const {bridge} = setUp();
    await bridge.connect(fakeDevice());
    const {kills, stdin} = fakeProcesses(fakeAdbs[0]);

    const first = await bridge.spawnProcess('logcat');
    const second = await bridge.spawnProcess('wpr');
    expect([first, second]).toEqual([1, 2]);
    await settle();
    expect(bridge.readProcessLog(second, 0)).toEqual({
      text: 'started wpr\n',
      nextOffset: 12,
      isExited: false,
      exitCode: null,
    });
    await bridge.writeProcessStdin(first, 'q');
    await bridge.closeProcessStdin(first);
    expect(stdin).toEqual(['q']);

    await bridge.killProcess(first);
    expect(kills).toEqual(['logcat']);
    expect(() => bridge.readProcessLog(first, 0)).toThrow(/not found/);

    await bridge.disconnect();
    expect(kills).toEqual(['logcat', 'wpr']);
    expect(() => bridge.readProcessLog(second, 0)).toThrow(/not found/);
    expect(fakeAdbs[0].closeCalls).toBe(1);
  });

  it('forgets device processes, unkilled, when the device goes away',
     async () => {
       const {bridge} = setUp();
       await bridge.connect(fakeDevice());
       const {kills} = fakeProcesses(fakeAdbs[0]);
       const procId = await bridge.spawnProcess('logcat');

       fakeAdbs[0].unplug();
       await settle();
       expect(kills).toEqual([]);
       expect(() => bridge.readProcessLog(procId, 0)).toThrow(/not found/);

       // Ids are not reused on the next connection.
       await bridge.connect(fakeDevice());
       fakeProcesses(fakeAdbs[1]);
       expect(await bridge.spawnProcess('logcat')).toBe(procId + 1);
     });

  it('finds the DevTools socket through the shell', async () => {
    const {bridge} = setUp();
    await bridge.connect(fakeDevice());
    const commands: string[] = [];
    fakeAdbs[0].subprocess = {
      noneProtocol: {
        spawnWait: async (cmd: string) => {
          commands.push(cmd);
          return new TextEncoder().encode(
              'x @other\nx @chrome_devtools_remote_77\n');
        },
      },
    };
    expect(await bridge.discoverDevToolsSocket())
        .toBe('localabstract:chrome_devtools_remote_77');
    expect(commands).toEqual(['cat /proc/net/unix']);
  });
});
