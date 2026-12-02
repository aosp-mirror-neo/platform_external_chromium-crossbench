// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {loadPackagesWithRetry, missingPackages, type PackageLoader, withRetry} from '../../../src/engine/download_retry';

describe('withRetry', () => {
  it('returns the first successful result', async () => {
    const seen: number[] = [];
    const result = await withRetry(async (attempt) => {
      seen.push(attempt);
      if (attempt < 2) {
        throw new Error('flaky');
      }
      return 'ok';
    }, {attempts: 3, delayMs: 0});
    expect(result).toBe('ok');
    expect(seen).toEqual([0, 1, 2]);
  });

  it('rethrows the last error and reports each retry', async () => {
    const retries: number[] = [];
    const run = withRetry(async (attempt) => {
      throw new Error(`fail ${attempt}`);
    }, {attempts: 3, delayMs: 0, onRetry: (n) => retries.push(n)});
    await expect(run).rejects.toThrow('fail 2');
    expect(retries).toEqual([1, 2]);
  });
});

describe('loadPackagesWithRetry', () => {
  /** Mimics Pyodide, which logs download failures instead of throwing. */
  function fakeLoader(failuresByName: Record<string, number>): PackageLoader&{
    calls: string[][]
  }
  {
    const loader = {
      calls: [] as string[][],
      loadedPackages: {} as Record<string, unknown>,
      async loadPackage(names: string[]) {
        loader.calls.push([...names]);
        for (const name of names) {
          const remaining = failuresByName[name] ?? 0;
          if (remaining > 0) {
            failuresByName[name] = remaining - 1;
            continue;
          }
          loader.loadedPackages[name] = 'default channel';
        }
      },
    };
    return loader;
  }

  it('retries only the packages that are still missing', async () => {
    const loader = fakeLoader({pandas: 1});
    await loadPackagesWithRetry(
        loader, ['numpy', 'pandas'], 'cdn.example', {attempts: 3, delayMs: 0});
    expect(loader.calls).toEqual([['numpy', 'pandas'], ['pandas']]);
    expect(missingPackages(loader, ['numpy', 'pandas'])).toEqual([]);
  });

  it('names the missing packages and the source when giving up', async () => {
    const loader = fakeLoader({pandas: 9});
    const run = loadPackagesWithRetry(
        loader, ['numpy', 'pandas'], 'cdn.example', {attempts: 2, delayMs: 0});
    await expect(run).rejects.toThrow(
        'Could not download Python packages from cdn.example ' +
        '(not downloaded: pandas). Check your network connection');
    expect(loader.calls.length).toBe(2);
  });

  it('does not second-guess hosts that do not report packages', async () => {
    const calls: string[][] = [];
    const loader: PackageLoader = {
      async loadPackage(names: string[]) {
        calls.push(names);
      },
    };
    await loadPackagesWithRetry(loader, ['numpy'], 'cdn.example');
    expect(calls.length).toBe(1);
  });
});
