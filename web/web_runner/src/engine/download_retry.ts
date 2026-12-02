// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Retries for the start-up downloads from the Pyodide CDN.
 *
 * A single dropped request used to surface much later as an unrelated error
 * such as `No module named 'pandas'`, because Pyodide's `loadPackage()` logs
 * download failures instead of throwing. These helpers retry a few times and
 * then fail with a message that names the actual problem.
 */

import {errorMessage} from '../util/errors';

export const DOWNLOAD_ATTEMPTS = 3;
const DOWNLOAD_RETRY_DELAY_MS = 1000;

export interface RetryOptions {
  attempts?: number;
  delayMs?: number;
  onRetry?: (attempt: number, error: unknown) => void;
}

/** The subset of the Pyodide interface needed to load packages. */
export interface PackageLoader {
  loadPackage(names: string[]): Promise<unknown>;
  loadedPackages?: Record<string, unknown>;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * Runs `fn` until it succeeds, at most `attempts` times. `fn` receives the
 * zero-based attempt number. The last error is rethrown.
 */
export async function withRetry<T>(
    fn: (attempt: number) => Promise<T>,
    options: RetryOptions = {}): Promise<T> {
  const attempts = options.attempts ?? DOWNLOAD_ATTEMPTS;
  const delayMs = options.delayMs ?? DOWNLOAD_RETRY_DELAY_MS;
  let lastError: unknown = new Error('No attempts were made');
  for (let attempt = 0; attempt < attempts; attempt++) {
    try {
      return await fn(attempt);
    } catch (error) {
      lastError = error;
      if (attempt + 1 >= attempts) {
        break;
      }
      options.onRetry?.(attempt + 1, error);
      await sleep(delayMs * (attempt + 1));
    }
  }
  throw lastError;
}

/** Returns the names in `names` that Pyodide has not loaded. */
export function missingPackages(
    loader: PackageLoader, names: readonly string[]): string[] {
  const loaded = loader.loadedPackages;
  if (!loaded) {
    // Hosts that do not report loaded packages cannot be checked.
    return [];
  }
  return names.filter((name) => !Object.hasOwn(loaded, name));
}

/**
 * Loads Pyodide packages, retrying the ones that failed to download, and
 * throws a descriptive error if some are still missing afterwards.
 */
export async function loadPackagesWithRetry(
    loader: PackageLoader, names: readonly string[], source: string,
    options: RetryOptions = {}): Promise<void> {
  let pending = [...names];
  try {
    await withRetry(async () => {
      await loader.loadPackage(pending);
      pending = missingPackages(loader, pending);
      if (pending.length > 0) {
        throw new Error(`not downloaded: ${pending.join(', ')}`);
      }
    }, options);
  } catch (error) {
    throw new Error(
        `Could not download Python packages from ${source} ` +
        `(${errorMessage(error)}). Check your network connection and ` +
        'reload the page.');
  }
}
