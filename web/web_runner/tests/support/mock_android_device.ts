// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * A scripted stand-in for an Android device behind `js.webadb`. It answers the
 * shell commands, CDP calls and process RPCs that Crossbench issues during a
 * benchmark run, so whole runs can execute inside Pyodide in Node without
 * hardware.
 */

import * as fs from 'node:fs';
import * as path from 'node:path';
import {fileURLToPath} from 'node:url';
import {vi} from 'vitest';

import {type EmscriptenFs} from '../../src/engine/emscripten_fs';
import {type EngineHostHooks} from '../../src/engine/pyodide_engine';
import {type WebAdbDevice} from '../../src/engine/webadb_facade';

const SUPPORT_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(SUPPORT_DIR, '../../../..');

/** Minimal valid Perfetto trace: one `TracePacket {timestamp: 1}`. */
const MINIMAL_PERFETTO_TRACE = new Uint8Array([0x0a, 0x02, 0x08, 0x01]);

const SPEEDOMETER_METRICS = {
  'TodoMVC-JavaScript-ES5': {mean: 45.0},
  'TodoMVC-JavaScript-ES5/Adding100Items': {mean: 20.0},
  'Iteration-0-Total': {mean: 45.0},
  Geomean: {mean: 45.0},
  Score: {mean: 22.2},
};

const ELEMENT_RECT_RESULT = {
  count: 1,
  device_pixel_ratio: 3,
  window_outer_width: 360,
  window_outer_height: 800,
  window_inner_width: 360,
  window_inner_height: 700,
  screen_width: 360,
  screen_height: 800,
  screen_avail_width: 360,
  screen_avail_height: 760,
  window_offset_x: 0,
  window_offset_y: 0,
  element_rect: {left: 0, top: 0, width: 360, height: 700},
};

type PullTargetFs = Pick<EmscriptenFs, 'analyzePath'|'mkdirTree'|'writeFile'>;

interface MockDeviceOptions {
  installedPackages?: string[];
  gcsMetadata?: {name: string; md5Hash: string; size: number};
  gcsObjectBytes?: Uint8Array;
  settings?: Record<string, string>;
}

/** A mock device plus the state tests assert on. */
export interface MockAndroidDevice {
  device: WebAdbDevice;
  host: EngineHostHooks;
  shellCommands: string[];
  remoteFiles: Set<string>;
  spawnedCommands: Map<number, string>;
  settings: Map<string, string>;
  attachFs(pyFs: PullTargetFs): void;
}

function evaluateResult(paramsJson: string): unknown {
  if (paramsJson.includes('window.benchmarkClient.metrics')) {
    return {type: 'string', value: JSON.stringify(SPEEDOMETER_METRICS)};
  }
  if (paramsJson.includes('element_rect')) {
    return {type: 'object', value: ELEMENT_RECT_RESULT};
  }
  return {type: 'boolean', value: true};
}

function sendCdpCommand(method: string, paramsJson?: string): string {
  switch (method) {
    case 'Target.getTargets':
      return JSON.stringify({
        targetInfos: [{
          targetId: 'tab123',
          type: 'page',
          title: 'Mock Page',
          url: 'about:blank',
          webSocketDebuggerUrl: 'ws://localhost:9222/devtools/page/tab123',
        }],
      });
    case 'Page.navigate':
      return JSON.stringify({frameId: 'frame123'});
    case 'Runtime.evaluate':
      return JSON.stringify({result: evaluateResult(paramsJson ?? '')});
    default:
      return JSON.stringify({});
  }
}

const SHELL_REPLIES: ReadonlyArray<readonly[string, string]> = [
  ['getprop ro.build.version.release', '14\n'],
  ['getprop ro.build.version.sdk', '34\n'],
  ['getprop ro.product.model', 'Pixel 8\n'],
  ['getprop ro.product.cpu.abi', 'arm64-v8a\n'],
  ['getprop ro.build.type', 'userdebug\n'],
  ['getprop', '[ro.build.version.release]: [14]\n'],
  ['get-current-user', '0\n'],
  ['list users', 'UserInfo{0:null:4c13} running\n'],
  ['dumpsys package', 'versionName=120.0.6099.144\n'],
  ['dumpsys window', 'mAppBounds=Rect(0, 0 - 1080, 2400)\n'],
  ['dumpsys power', 'mHoldingDisplaySuspendBlocker=true\n'],
  ['dumpsys battery', 'level: 100\ntemperature: 250\n'],
  [
    'meminfo',
    'Total RAM: 8,000,000K (status normal)\n' +
        ' Free RAM: 4,000,000K (1,000,000K cached pss + ' +
        '1,000,000K cached kernel + 2,000,000K free)\n',
  ],
  ['uname -m', 'aarch64\n'],
  ['which perfetto', '/system/bin/perfetto\n'],
  ['mktemp -d', '/data/local/tmp/cb_wpr_tmp\n'],
  ['am set-debug-app', 'Success\n'],
  [
    'am start',
    'Starting: Intent { act=android.intent.action.VIEW ' +
        'dat=about:blank pkg=com.android.chrome }\n',
  ],
  ['pm clear', 'Success\n'],
  ['am stop-app', 'Success\n'],
  ['am force-stop', 'Success\n'],
];

function readDisplayProto(): Uint8Array {
  const buffer = fs.readFileSync(
      path.join(REPO_ROOT, 'tests/crossbench/plt/pb/display/1080p.pb'));
  return new Uint8Array(buffer.buffer, buffer.byteOffset, buffer.byteLength);
}

/** Builds a mock device that behaves like an idle arm64 Android phone. */
export function createMockAndroidDevice(options: MockDeviceOptions = {}):
    MockAndroidDevice {
  const encoder = new TextEncoder();
  const installedPackages = options.installedPackages ??
      ['com.android.chrome', 'com.google.android.apps.chrome'];
  const shellCommands: string[] = [];
  const remoteFiles = new Set<string>(['/system/bin/perfetto']);
  const spawnedCommands = new Map<number, string>();
  let nextPid = 200;
  let pyFs: PullTargetFs|null = null;

  const settings = new Map<string, string>([
    ['global/device_provisioned', '1'],
    ...Object.entries(options.settings ?? {}),
  ]);

  const settingsReply = (cmd: string): string|null => {
    const words =
        cmd.replace(/^cmd\s+/, '').replace(/\s--user\s+\S+/, '').split(/\s+/);
    const [tool, verb, namespace, key, ...value] = words;
    if (tool !== 'settings' && tool !== 'device_config') {
      return null;
    }
    const prefix = tool === 'settings' ? '' : 'device_config:';
    const storeKey = `${prefix}${namespace}/${key}`;
    switch (verb) {
      case 'get':
        return `${settings.get(storeKey) ?? 'null'}\n`;
      case 'put':
        settings.set(storeKey, value.join(' '));
        return '';
      case 'delete':
        settings.delete(storeKey);
        return '';
      case 'list': {
        const scope = namespace ? `${prefix}${namespace}/` : prefix;
        return [...settings.entries()]
            .filter(([name]) => name.startsWith(scope))
            .map(([name, val]) => `${name.slice(scope.length)}=${val}\n`)
            .join('');
      }
      default:
        return '';
    }
  };

  // The dark theme, which `cmd uimode night [value]` reads and sets.
  let nightMode = 'no';
  const nightModeReply = (cmd: string): string|null => {
    const match = /^cmd uimode night(?:\s+(\S+))?\s*$/.exec(cmd);
    if (!match) {
      return null;
    }
    nightMode = match[1] ?? nightMode;
    return `Night mode: ${nightMode}\n`;
  };

  const shell = (cmd: string, input?: string): Uint8Array => {
    shellCommands.push(cmd);
    const fromSettings = settingsReply(cmd) ?? nightModeReply(cmd);
    if (fromSettings !== null) {
      return encoder.encode(fromSettings);
    }
    if (cmd.includes('list packages')) {
      return encoder.encode(
          installedPackages.map((name) => `package:${name}\n`).join(''));
    }
    if (cmd.includes('dumpsys window displays --proto')) {
      return readDisplayProto();
    }
    if (cmd.startsWith('perfetto --background')) {
      const outMatch = cmd.match(/--out\s+(\S+)/);
      if (outMatch) {
        remoteFiles.add(outMatch[1]);
      }
      return encoder.encode('9999\n');
    }
    if (cmd.includes('[ -f ') || cmd.includes('[ -e ')) {
      const exists = [...remoteFiles].some((file) => cmd.includes(file));
      return encoder.encode(exists ? '1\n' : '');
    }
    if (cmd.includes('tee /sys/kernel/tracing/trace_marker') && !input) {
      throw new Error(`Hanging tee command without stdin input: ${cmd}`);
    }
    const reply = SHELL_REPLIES.find(([needle]) => cmd.includes(needle));
    return encoder.encode(reply ? reply[1] : '');
  };

  const writeLocalFile = (dest: string, data: Uint8Array): void => {
    if (!pyFs) {
      return;
    }
    const dir = dest.substring(0, dest.lastIndexOf('/'));
    if (dir && !pyFs.analyzePath(dir).exists) {
      pyFs.mkdirTree(dir);
    }
    pyFs.writeFile(dest, data);
  };

  const pull = (_src: string, dest: string): void =>
      writeLocalFile(dest, MINIMAL_PERFETTO_TRACE);

  const readProcessLog = (id: number): string => {
    const isWpr = (spawnedCommands.get(id) ?? '').includes('wpr');
    return JSON.stringify({
      text: isWpr ? 'Starting server on http://127.0.0.1:8080\n' +
              'Starting server on https://127.0.0.1:8443\n' :
                    '',
      nextOffset: isWpr ? 1 : 0,
      isExited: false,
      exitCode: null,
    });
  };

  const device: WebAdbDevice = {
    serial: 'mock-usb-device',
    root: vi.fn(),
    unroot: vi.fn(),
    shell: vi.fn(shell),
    push: vi.fn((_src: string, dest: string) => {
      remoteFiles.add(dest);
    }),
    pull: vi.fn(pull),
    startDevTools: vi.fn(() => 'devtools-socket-1234'),
    stopDevTools: vi.fn(() => 'ok'),
    switchTab: vi.fn(() => 'ws://localhost:9222/devtools/page/tab123'),
    sendCdpCommand: vi.fn(sendCdpCommand),
    spawnProcess: vi.fn((cmd: string) => {
      const pid = ++nextPid;
      spawnedCommands.set(pid, cmd);
      return pid;
    }),
    writeProcessStdin: vi.fn(),
    closeProcessStdin: vi.fn(),
    readProcessLog: vi.fn(readProcessLog),
    killProcess: vi.fn(),
    gcsGetMetadata: vi.fn(() => JSON.stringify(options.gcsMetadata ?? {})),
    gcsDownloadFile: vi.fn((_url: string, dest: string) => {
      writeLocalFile(dest, options.gcsObjectBytes ?? new Uint8Array(0));
    }),
  };

  const host: EngineHostHooks = {
    httpGet: vi.fn(() => ({status: 200, text: ''})),
  };

  return {
    device,
    host,
    shellCommands,
    remoteFiles,
    spawnedCommands,
    settings,
    attachFs: (target: PullTargetFs) => {
      pyFs = target;
    },
  };
}
