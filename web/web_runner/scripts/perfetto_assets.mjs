// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Downloads and stamps Perfetto Trace Processor WebAssembly artifacts into
 * `public/bin`, and regenerates the importable `trace_processor_engine.mjs`.
 */

import {existsSync, mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import {resolve, sep} from 'node:path';

import {buildEngineModule, ENGINE_MODULE_FILENAME, ENGINE_SOURCE_FILENAME} from './patch_trace_processor_engine.mjs';

// Pin exact Perfetto UI release version; update periodically as needed.
const PERFETTO_VERSION = 'v58.2-add693d8b';
const PERFETTO_BASE_URL = `https://ui.perfetto.dev/${PERFETTO_VERSION}`;

// Records the Perfetto version of the downloaded files. The leading dot keeps
// it out of the deployed site.
const PERFETTO_STAMP_FILENAME = '.perfetto_version';

const ALLOWED_FILENAMES = new Set([
  PERFETTO_STAMP_FILENAME,
  'trace_processor.wasm',
  'trace_processor_memory64.wasm',
  ENGINE_SOURCE_FILENAME,
  ENGINE_MODULE_FILENAME,
  'cli_catalog.json',
]);

export function resolveSafeDest(baseDir, filename) {
  if (!ALLOWED_FILENAMES.has(filename)) {
    throw new Error(`Disallowed artifact filename: ${filename}`);
  }
  const destPath = resolve(baseDir, filename);
  if (!destPath.startsWith(baseDir + sep)) {
    throw new Error(`Resolved path escaped sandbox directory: ${destPath}`);
  }
  return destPath;
}

async function downloadFile(url, destPath) {
  console.log(`Downloading ${url} -> ${destPath}...`);
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(
        `Failed to download ${url}: ` +
            `HTTP ${response.status} ${response.statusText}`,
    );
  }
  const buffer = await response.arrayBuffer();
  writeFileSync(destPath, Buffer.from(buffer));
  console.log(
      `Saved ${destPath} (${(buffer.byteLength / 1024 / 1024).toFixed(2)} MB).`,
  );
}

/**
 * Regenerates the importable engine module from the downloaded bundle. This is
 * cheap, so it always runs, keeping the module in step with the patcher.
 */
function writePerfettoEngineModule(publicBinDir) {
  const sourcePath = resolveSafeDest(publicBinDir, ENGINE_SOURCE_FILENAME);
  const modulePath = resolveSafeDest(publicBinDir, ENGINE_MODULE_FILENAME);
  const moduleCode = buildEngineModule(readFileSync(sourcePath, 'utf-8'));
  writeFileSync(modulePath, moduleCode, 'utf-8');
  console.log(`Generated ${modulePath}`);
}

export async function preparePerfettoWasm(publicBinDir) {
  mkdirSync(publicBinDir, {recursive: true});

  const artifacts = [
    {
      url: `${PERFETTO_BASE_URL}/trace_processor.wasm`,
      filename: 'trace_processor.wasm',
    },
    {
      url: `${PERFETTO_BASE_URL}/trace_processor_memory64.wasm`,
      filename: 'trace_processor_memory64.wasm',
    },
    {
      url: `${PERFETTO_BASE_URL}/engine_bundle.js`,
      filename: ENGINE_SOURCE_FILENAME,
    },
  ];

  const stampPath = resolveSafeDest(publicBinDir, PERFETTO_STAMP_FILENAME);
  const stampedVersion =
      existsSync(stampPath) ? readFileSync(stampPath, 'utf-8').trim() : '';
  const isCurrentVersion = stampedVersion === PERFETTO_VERSION;
  if (!isCurrentVersion) {
    console.log(
        `Perfetto files are for '${stampedVersion || 'an unknown version'}', ` +
        `need ${PERFETTO_VERSION}; downloading.`);
  }
  for (const {url, filename} of artifacts) {
    const destPath = resolveSafeDest(publicBinDir, filename);
    if (!isCurrentVersion || !existsSync(destPath)) {
      await downloadFile(url, destPath);
    } else {
      console.log(`${filename} is up to date at ${destPath}`);
    }
  }
  writeFileSync(stampPath, `${PERFETTO_VERSION}\n`, 'utf-8');
  writePerfettoEngineModule(publicBinDir);
}
