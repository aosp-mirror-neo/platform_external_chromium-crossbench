// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Where the engine gets its Pyodide interpreter and Python packages from.
 * The page downloads them from the Pyodide CDN.
 */

import {type loadPyodide, type PyodideInterface} from 'pyodide';

import {errorMessage} from '../util/errors';

import {DOWNLOAD_ATTEMPTS, loadPackagesWithRetry, type RetryOptions, withRetry} from './download_retry';

type LoadPyodideOptions = NonNullable<Parameters<typeof loadPyodide>[0]>;
type LoadPyodideFn = (options?: LoadPyodideOptions) =>
    Promise<PyodideInterface>;

/** Receives what Python prints, one line at a time. */
export interface PyodideOutput {
  stdout(line: string): void;
  stderr(line: string): void;
}

export interface PyodideRuntime {
  /** Starts an interpreter that prints to `output`. */
  boot(output: PyodideOutput): Promise<PyodideInterface>;
  /** Loads packages of the Pyodide distribution into `pyodide`. */
  loadPackages(pyodide: PyodideInterface, names: readonly string[]):
      Promise<void>;
}

// TODO(security): Dynamic ES module `import()` inside a Web Worker cannot carry
// a Subresource Integrity (`integrity`) attribute in browsers today. Supply
// chain risk is mitigated by pinning the exact immutable release path
// (`v314.0.7`, matching `package.json`) and restricting `script-src` /
// `connect-src` in `firebase.json` CSP to `https://cdn.jsdelivr.net`. Self-host
// Pyodide under `/bin/pyodide` if offline or hash-verified loading is needed.
const PYODIDE_CDN_BASE = 'https://cdn.jsdelivr.net/pyodide/v314.0.7/full/';
const PYODIDE_CDN_HOST = new URL(PYODIDE_CDN_BASE).host;

function runtimeDownloadError(error: unknown): Error {
  return new Error(
      `Could not load the Pyodide runtime from ${PYODIDE_CDN_HOST} ` +
      `(${errorMessage(error)}). Check your network connection and reload ` +
      'the page.');
}

function isLoaderModule(module: unknown):
    module is {loadPyodide: LoadPyodideFn} {
  return typeof module === 'object' && module !== null &&
      typeof Reflect.get(module, 'loadPyodide') === 'function';
}

/** The pinned Pyodide release on the CDN, downloaded with retries. */
export class CdnPyodideRuntime implements PyodideRuntime {
  private readonly retryOptions: RetryOptions;

  /** `log` receives progress and retry notices for the user. */
  constructor(private readonly log: (message: string) => void) {
    this.retryOptions = {
      attempts: DOWNLOAD_ATTEMPTS,
      onRetry: (attempt, error) => {
        this.log(
            `Download from ${PYODIDE_CDN_HOST} failed (${error}); ` +
            `retrying (${attempt}/${DOWNLOAD_ATTEMPTS - 1})...`);
      },
    };
  }

  async boot(output: PyodideOutput): Promise<PyodideInterface> {
    this.log('Fetching Pyodide WebAssembly runtime...');
    const options: LoadPyodideOptions = {
      indexURL: PYODIDE_CDN_BASE,
      stdout: output.stdout,
      stderr: output.stderr,
    };
    try {
      const loader = await this.importLoader();
      return await withRetry(() => loader(options), this.retryOptions);
    } catch (error) {
      throw runtimeDownloadError(error);
    }
  }

  loadPackages(pyodide: PyodideInterface, names: readonly string[]):
      Promise<void> {
    return loadPackagesWithRetry(
        pyodide, names, PYODIDE_CDN_HOST, this.retryOptions);
  }

  private importLoader(): Promise<LoadPyodideFn> {
    return withRetry(async (attempt) => {
      // A failed module import is cached by its URL, so a retry needs a new
      // one.
      const suffix = attempt > 0 ? `?retry=${attempt}` : '';
      const module: unknown = await import(
          /* @vite-ignore */ `${PYODIDE_CDN_BASE}pyodide.mjs${suffix}`);
      if (!isLoaderModule(module)) {
        throw new Error('pyodide.mjs does not export loadPyodide');
      }
      return module.loadPyodide;
    }, this.retryOptions);
  }
}
