// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The Web Runner's own Python package (`web/web_runner/python`), bundled as
 * text so that the engine can write it into the Pyodide file system.
 */

const SOURCE_DIR_PREFIX = '../../python/';

// Vite inlines the files at build time, and Vitest does the same in tests.
const rawSources = import.meta.glob<string>(
    '../../python/**/*.py', {query: '?raw', import: 'default', eager: true});

/** The directory in the Pyodide file system to add to `sys.path`. */
export const PYTHON_SOURCE_ROOT = '/web_runner_py';

/** The Python sources, keyed by their path in the Pyodide file system. */
export const PYTHON_SOURCE_FILES: Readonly<Record<string, string>> =
    Object.fromEntries(Object.entries(rawSources).map(([path, source]) => {
      if (!path.startsWith(SOURCE_DIR_PREFIX)) {
        throw new Error(`Unexpected Python source path: ${path}`);
      }
      const relativePath = path.slice(SOURCE_DIR_PREFIX.length);
      return [`${PYTHON_SOURCE_ROOT}/${relativePath}`, source];
    }));
