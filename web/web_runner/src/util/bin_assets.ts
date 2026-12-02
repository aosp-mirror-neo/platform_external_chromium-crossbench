// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Versioned URLs and loading of the binary and static assets under `/bin`
 * (`public/bin/`).
 *
 * Those files are served with a one-year immutable cache lifetime, so every
 * request must carry a version that changes whenever the content does. The
 * build injects a content hash per file, plus a per-build fallback for files
 * it did not see, so that an unversioned URL is never cached for a year.
 */

declare const __BIN_ASSET_VERSIONS__: Record<string, string>|undefined;
declare const __BIN_ASSET_FALLBACK_VERSION__: string|undefined;

/** Returns `path` with `?v=<version>` appended, when a version is known. */
export function versionedUrl(
    path: string, versions: Readonly<Record<string, string>>,
    fallbackVersion: string): string {
  const key = path.startsWith('/') ? path : `/${path}`;
  const version =
      Object.hasOwn(versions, key) ? versions[key] : fallbackVersion;
  if (!version) {
    return key;
  }
  return `${key}?v=${encodeURIComponent(version)}`;
}

/** Returns the cache-safe URL for a file under `/bin`. */
export function binAssetUrl(path: string): string {
  const versions = typeof __BIN_ASSET_VERSIONS__ !== 'undefined' ?
      (__BIN_ASSET_VERSIONS__ ?? {}) :
      {};
  const fallbackVersion =
      typeof __BIN_ASSET_FALLBACK_VERSION__ !== 'undefined' ?
      (__BIN_ASSET_FALLBACK_VERSION__ ?? '') :
      '';
  return versionedUrl(path, versions, fallbackVersion);
}

/**
 * How the engine gets at the files under `/bin`. It is handed to the engine
 * so that it can run where there is no site to fetch them from.
 */
export interface BinAssetLoader {
  fetchBytes(path: string): Promise<Uint8Array>;
  /** Imports an ES module and returns its namespace. */
  importModule(path: string): Promise<unknown>;
}

function sitePath(path: string): string {
  return path.startsWith('/') ? path : `/${path}`;
}

/** Loads `/bin` files from the site that serves the page. */
export const webBinAssetLoader: BinAssetLoader = {
  async fetchBytes(path: string): Promise<Uint8Array> {
    const response = await fetch(binAssetUrl(path));
    if (!response.ok) {
      throw new Error(
          `Failed to fetch ${sitePath(path)}: ` +
          `HTTP ${response.status} ${response.statusText}`);
    }
    return new Uint8Array(await response.arrayBuffer());
  },

  importModule(path: string): Promise<unknown> {
    // An absolute URL. Vite's dev server rewrites root-relative dynamic
    // imports into module requests, and refuses those for files in /public.
    const moduleUrl = new URL(binAssetUrl(path), location.href).href;
    return import(/* @vite-ignore */ moduleUrl);
  },
};
