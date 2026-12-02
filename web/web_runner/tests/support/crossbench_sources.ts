// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Reads the Crossbench checkout this package lives in, for tests that mount
 * it into Pyodide the way the build's virtual file bundle does.
 */

import * as fs from 'node:fs';
import * as path from 'node:path';
import {fileURLToPath} from 'node:url';

const SUPPORT_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(SUPPORT_DIR, '../../../..');

/** Reads the Crossbench sources and configs a run needs, keyed by FS path. */
export function readCrossbenchFilesFromDisk(): Record<string, string> {
  const files: Record<string, string> = {};
  const skippedDirs = new Set(['__pycache__', 'node_modules', 'dist', '.git']);

  const scanDir = (dirPath: string, prefix: string, recursive = true): void => {
    if (!fs.existsSync(dirPath)) {
      return;
    }
    for (const entry of fs.readdirSync(dirPath, {withFileTypes: true})) {
      const fullPath = path.join(dirPath, entry.name);
      if (entry.isDirectory()) {
        if (recursive && !skippedDirs.has(entry.name)) {
          scanDir(fullPath, prefix);
        }
        continue;
      }
      if (entry.name.endsWith('.png') || entry.name === 'stdout') {
        continue;
      }
      const relPath = path.relative(path.join(REPO_ROOT, prefix), fullPath);
      const fsPath = `/${prefix}/${relPath.split(path.sep).join('/')}`;
      files[fsPath] = fs.readFileSync(fullPath, 'utf8');
    }
  };

  const scanRepoDir = (prefix: string, recursive = true): void =>
      scanDir(path.join(REPO_ROOT, prefix), prefix, recursive);

  scanRepoDir('crossbench');
  scanRepoDir('config');
  scanRepoDir('third_party/protoc');
  scanRepoDir('third_party/webpagereplay', false);
  scanRepoDir('third_party/webpagereplay/scripts', false);
  scanRepoDir('tools/protoc');
  files['/third_party/__init__.py'] = '';
  files['/tools/__init__.py'] = '';
  return files;
}
