// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Node-backed `PyodideRuntime` and `BinAssetLoader` for running `PyodideEngine`
 * inside Vitest without a browser or dev server.
 */

import * as fs from 'node:fs';
import {createRequire} from 'node:module';
import * as path from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {type loadPyodide, type PyodideInterface} from 'pyodide';

import {type PyodideOutput, type PyodideRuntime} from '../../src/engine/pyodide_runtime';
import {DEFAULT_DEVICE_SERIAL, type WebAdbDevice} from '../../src/engine/webadb_facade';
import {type BinAssetLoader} from '../../src/util/bin_assets';

type LoadPyodideOptions = NonNullable<Parameters<typeof loadPyodide>[0]>;
type LoadPyodideFn = (options?: LoadPyodideOptions) =>
    Promise<PyodideInterface>;

const SUPPORT_DIR = path.dirname(fileURLToPath(import.meta.url));
const PUBLIC_DIR = path.resolve(SUPPORT_DIR, '../../public');

const nodeRequire = createRequire(import.meta.url);

interface UndiciModule {
  fetch?: typeof fetch;
  Headers?: typeof Headers;
  Request?: typeof Request;
  Response?: typeof Response;
}

function installUndiciFetchIfAvailable(): void {
  try {
    const undici = nodeRequire('undici') as UndiciModule;
    if (undici.fetch) {
      Object.assign(globalThis, {
        fetch: undici.fetch,
        Headers: undici.Headers,
        Request: undici.Request,
        Response: undici.Response,
      });
    }
  } catch {
    // Node's built-in fetch remains in place if undici is absent.
  }
}

function resolvePublicAssetPath(assetPath: string): string {
  const clean = assetPath.split('?')[0].replace(/^\/+/, '');
  return path.resolve(PUBLIC_DIR, clean);
}

/** Loads `/bin/*` files directly from `web/web_runner/public/bin/` on disk. */
export const nodeBinAssetLoader: BinAssetLoader = {
  async fetchBytes(assetPath: string): Promise<Uint8Array> {
    return new Uint8Array(fs.readFileSync(resolvePublicAssetPath(assetPath)));
  },

  importModule(assetPath: string): Promise<unknown> {
    const fileUrl = pathToFileURL(resolvePublicAssetPath(assetPath)).href;
    return import(/* @vite-ignore */ fileUrl);
  },
};

/** Boots Pyodide from the locally installed `pyodide` npm package. */
export const nodePyodideRuntime: PyodideRuntime = {
  async boot(output: PyodideOutput): Promise<PyodideInterface> {
    installUndiciFetchIfAvailable();
    const pyodideEntry = nodeRequire.resolve('pyodide');
    const pyodideUrl = pathToFileURL(pyodideEntry).href;
    const mod = (await import(/* @vite-ignore */ pyodideUrl)) as {
      loadPyodide: LoadPyodideFn;
    };
    return await mod.loadPyodide({
      indexURL: `${path.dirname(pyodideEntry)}/`,
      stdout: output.stdout,
      stderr: output.stderr,
    });
  },

  async loadPackages(pyodide: PyodideInterface, names: readonly string[]):
      Promise<void> {
        await pyodide.loadPackage([...names]);
      },
};

/** Builds a `WebAdbDevice` with sensible no-op defaults for engine tests. */
export function createStubWebAdbDevice(overrides: Partial<WebAdbDevice> = {}):
    WebAdbDevice {
  return {
    serial: DEFAULT_DEVICE_SERIAL,
    gcsGetMetadata: () => '',
    gcsDownloadFile: () => {},
    root: () => {},
    unroot: () => {},
    push: () => {},
    pull: () => {},
    shell: () => new Uint8Array(0),
    startDevTools: () => 'OK',
    stopDevTools: () => 'OK',
    switchTab: () => 'session-1',
    sendCdpCommand: () => '{}',
    spawnProcess: () => 1,
    writeProcessStdin: () => {},
    closeProcessStdin: () => {},
    readProcessLog: () =>
        JSON.stringify({text: '', nextOffset: 0, isExited: true, exitCode: 0}),
    killProcess: () => {},
    ...overrides,
  };
}
