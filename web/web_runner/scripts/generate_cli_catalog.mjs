// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Pre-generates `public/bin/cli_catalog.json` via host `vpython3` using the
 * shared `cb_web_runner.cli_catalog` module so the UI renders benchmarks and
 * CLI flags instantaneously before Pyodide finishes warming up.
 */

import {spawnSync} from 'node:child_process';
import {mkdirSync, writeFileSync} from 'node:fs';
import {delimiter} from 'node:path';

import {resolveSafeDest} from './perfetto_assets.mjs';

const CLI_CATALOG_MODULE = 'cb_web_runner.cli_catalog';

export function generateStaticCliCatalog(repoRoot, pythonDir, publicBinDir) {
  mkdirSync(publicBinDir, {recursive: true});
  const catalogDest = resolveSafeDest(publicBinDir, 'cli_catalog.json');

  const pythonPath = [repoRoot, pythonDir];
  if (process.env.PYTHONPATH) {
    pythonPath.push(process.env.PYTHONPATH);
  }
  const res = spawnSync(
      '/usr/bin/env',
      ['vpython3', '-m', CLI_CATALOG_MODULE],
      {
        cwd: repoRoot,
        encoding: 'utf-8',
        maxBuffer: 32 * 1024 * 1024,
        env: {...process.env, PYTHONPATH: pythonPath.join(delimiter)},
      },
  );

  if (res.status === 0 && res.stdout) {
    const lines = res.stdout.trim().split('\n');
    const jsonLine = lines[lines.length - 1];
    JSON.parse(jsonLine);
    writeFileSync(catalogDest, jsonLine, 'utf-8');
    console.log(`Generated static CLI catalog at ${catalogDest}`);
  } else {
    console.warn(
        `Static CLI catalog generation skipped (Pyodide fallback will run): ${
            res.stderr || res.error?.message || ''}`);
  }
}
