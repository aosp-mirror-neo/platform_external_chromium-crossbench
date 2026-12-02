// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Prepares all static binary and metadata assets under `public/bin/`:
 * 1. Perfetto Trace Processor WebAssembly + ES module wrapper.
 * 2. WebPageReplay `wpr` binary for `android/arm64`.
 * 3. Pre-built `cli_catalog.json` from `cb_web_runner.cli_catalog`.
 */

import {dirname, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';

import {buildWprAndroid} from './build_wpr.mjs';
import {generateStaticCliCatalog} from './generate_cli_catalog.mjs';
import {preparePerfettoWasm} from './perfetto_assets.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const WEB_ROOT = resolve(__dirname, '..');
const REPO_ROOT = resolve(WEB_ROOT, '../..');
const PUBLIC_BIN = resolve(WEB_ROOT, 'public/bin');
const ANDROID_ARM64_BIN = resolve(PUBLIC_BIN, 'android/arm64');
const WEB_RUNNER_PYTHON_DIR = resolve(WEB_ROOT, 'python');

async function main() {
  try {
    console.log('=== Preparing Crossbench Web Runner Binaries ===');
    await preparePerfettoWasm(PUBLIC_BIN);
    buildWprAndroid(REPO_ROOT, ANDROID_ARM64_BIN);
    generateStaticCliCatalog(REPO_ROOT, WEB_RUNNER_PYTHON_DIR, PUBLIC_BIN);
    console.log('=== All binaries & CLI catalog successfully prepared ===');
  } catch (err) {
    console.error('ERROR: Failed to prepare binaries:', err);
    process.exit(1);
  }
}

await main();
