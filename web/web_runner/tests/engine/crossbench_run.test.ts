// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * End-to-end benchmark runs: the real Crossbench CLI inside real Pyodide,
 * driving a scripted Android device. Covers the paths a Web Runner user takes,
 * from the command line the page builds to the results it shows.
 */

import * as crypto from 'node:crypto';
import * as zlib from 'node:zlib';
import {beforeAll, describe, expect, it} from 'vitest';

import {PyodideEngine} from '../../src/engine/pyodide_engine';
import {type CliCatalog} from '../../src/model/catalog';
import {missingBrowserHint} from '../../src/model/log_lines';
import {RunConfigModel} from '../../src/model/run_config';
import {type RunOutcome} from '../../src/protocol/worker_protocol';
import {readCrossbenchFilesFromDisk} from '../support/crossbench_sources';
import {createMockAndroidDevice, type MockAndroidDevice} from '../support/mock_android_device';
import {nodeBinAssetLoader, nodePyodideRuntime} from '../support/node_pyodide';

const RUN_TIMEOUT_MS = 120_000;

const encoder = new TextEncoder();
const DUMMY_WPR_ARCHIVE =
    new Uint8Array(zlib.gzipSync(JSON.stringify({Requests: {}, Certs: {}})));
const DUMMY_WPR_MD5_B64 =
    crypto.createHash('md5').update(DUMMY_WPR_ARCHIVE).digest('base64');

describe('Crossbench runs in Pyodide against a mock device', () => {
  let engine: PyodideEngine;
  let mock: MockAndroidDevice;
  let catalog: CliCatalog;
  const logs: string[] = [];

  /** Runs the CLI with `time.sleep` stubbed out, so waits cost nothing. */
  async function runWithoutSleeping(args: string[]): Promise<RunOutcome> {
    await engine.runScript(
        'import time; _real_sleep = time.sleep; time.sleep = lambda s: None');
    try {
      return engine.runBenchmark(args);
    } finally {
      await engine.runScript('time.sleep = _real_sleep');
    }
  }

  /** Puts a fake recording where the WPR downloader caches `gs://` files. */
  async function cacheRecording(stem: string): Promise<void> {
    const safeMd5 = String(await engine.runScript(`
from crossbench import path as pth
pth.safe_filename(${JSON.stringify(DUMMY_WPR_MD5_B64)})
`));
    engine.mountBinaryFile(
        `/cache/wpr/${stem}_${safeMd5}.wprgo`, DUMMY_WPR_ARCHIVE);
  }

  beforeAll(async () => {
    mock = createMockAndroidDevice({
      gcsMetadata: {
        name: 'archive.wprgo',
        md5Hash: DUMMY_WPR_MD5_B64,
        size: DUMMY_WPR_ARCHIVE.length,
      },
      gcsObjectBytes: DUMMY_WPR_ARCHIVE,
    });
    engine = new PyodideEngine({
      runtime: nodePyodideRuntime,
      assets: nodeBinAssetLoader,
      device: mock.device,
      host: mock.host,
      onLog: (msg) => {
        logs.push(msg);
      },
    });
    await engine.init();
    mock.attachFs(engine.fs);
    engine.mountFiles(readCrossbenchFilesFromDisk());
    engine.mountBinaryFile(
        '/cache/webpagereplay/android/arm64/wpr',
        encoder.encode('mock-wpr-bin'));
    catalog = engine.introspectCli();
  }, RUN_TIMEOUT_MS);

  it('describes a benchmark through the CLI', () => {
    engine.runBenchmark(['describe', 'loadline2-phone']);
    expect(logs.some((line) => line.includes('loadline2-phone'))).toBe(true);
  }, RUN_TIMEOUT_MS);

  it('runs the loading benchmark on a live page', () => {
    const result = engine.runBenchmark([
      'loading',
      '--browser',
      'cdp:chrome',
      '--url',
      'https://www.google.com',
      '--env-validation=warn',
      '--fast',
      '--throw',
    ]);
    expect(result).toBe('SUCCESS');
    expect(mock.device.startDevTools).toHaveBeenCalled();
    expect(mock.device.sendCdpCommand).toHaveBeenCalled();
    expect(mock.device.shell)
        .toHaveBeenCalledWith(
            'tee /sys/kernel/tracing/trace_marker',
            expect.stringContaining('crossbench-iteration-start'));
  }, RUN_TIMEOUT_MS);

  it('runs LoadLine 2 from a recording replayed on the device', async () => {
    await cacheRecording('archive_phone_20260331');
    const result = await runWithoutSleeping([
      'loadline2-phone',
      '--browser',
      'cdp:chrome',
      '--repeat',
      '1',
      '--stories=amazon_product',
      '--env-validation=warn',
      '--throw',
    ]);
    expect(result).toBe('SUCCESS');
    const spawned = [...mock.spawnedCommands.values()];
    expect(spawned.some((cmd) => cmd.includes('wpr'))).toBe(true);
    expect(logs.some((line) => line.includes('Could not find llvm-symbolizer')))
        .toBe(false);

    const summary = engine.getResultsSummary();
    expect(summary.runDir).toContain('loadline2-phone');
    expect(summary.stories?.map((story) => story.storyName)).toEqual([
      'combined',
    ]);
    expect(summary.tables.map((table) => table.filename))
        .toContain('benchmark_score.csv');
    const zipBytes = engine.exportResultsZip();
    expect(Array.from(zipBytes.slice(0, 2))).toEqual([0x50, 0x4b]);
    const upload = engine.createUploadArchive();
    expect(upload.filename).toMatch(/\.tar\.gz$/);
    expect(Array.from(upload.bytes.slice(0, 2))).toEqual([0x1f, 0x8b]);
  }, RUN_TIMEOUT_MS);

  it('runs the command line the page builds for Speedometer', async () => {
    await cacheRecording('archive_speedometer_3.1_20261113');
    const flagCtrl = new RunConfigModel(null);
    flagCtrl.setCatalog(catalog.benchmarks);
    flagCtrl.selectBenchmark('speedometer_3.1');
    const pageArgs = flagCtrl.getBenchmarkArgs();
    expect(pageArgs.slice(0, 3)).toEqual([
      'speedometer_3.1',
      '--browser',
      'cdp:chrome',
    ]);
    expect(pageArgs.join(' ')).toContain('archive_speedometer_3.1');
    expect(pageArgs).not.toContain('--live');

    const result = await runWithoutSleeping([
      ...pageArgs,
      '--repeat',
      '1',
      '--stories=TodoMVC-JavaScript-ES5',
      '--throw',
    ]);
    expect(result).toBe('SUCCESS');

    const summary = engine.getResultsSummary();
    const scores = summary.tables.find(
        (table) => table.filename.startsWith('speedometer'));
    expect(scores).toBeDefined();
    expect(scores!.csvText).toContain('Score');

    const sheetXml = String(await engine.runScript(`
import glob
import zipfile
[xlsx_path] = glob.glob(${JSON.stringify(summary.runDir + '/*.xlsx')})
with zipfile.ZipFile(xlsx_path) as archive:
    names = archive.namelist()
    sheet = archive.read("xl/worksheets/sheet1.xml").decode()
assert "[Content_Types].xml" in names and "xl/workbook.xml" in names, names
sheet
`));
    expect(sheetXml).toContain('<t>Score</t>');
    expect(sheetXml).toMatch(/<v>[0-9.]+<\/v>/);
  }, RUN_TIMEOUT_MS);

  it('writes spreadsheets that are valid workbooks', async () => {
    const report = String(await engine.runScript(`
import json
import zipfile
from xml.etree import ElementTree

import xlsxwriter
from xlsxwriter.utility import xl_rowcol_to_cell

workbook = xlsxwriter.Workbook("/tmp/standin.xlsx")
sheet = workbook.add_worksheet()
number_format = workbook.add_format({"num_format": "0.000"})
sheet.write(0, 0, 'Metric <&> "quoted"')
sheet.write_number(1, 1, 1.5, number_format)
sheet.write_formula(1, 27, "=((B2/B2)-1)", number_format)
sheet.set_column(0, 0, 30)
workbook.close()

namespace = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
with zipfile.ZipFile("/tmp/standin.xlsx") as archive:
    names = sorted(archive.namelist())
    for name in names:
        ElementTree.fromstring(archive.read(name))
    root = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
cells = {
    cell.get("r"): "".join(cell.itertext())
    for cell in root.iterfind(".//m:c", namespace)
}
json.dumps({
    "names": names,
    "cells": cells,
    "refs": [xl_rowcol_to_cell(0, 0), xl_rowcol_to_cell(9, 26)],
})
`));
    const {names, cells, refs} = JSON.parse(report) as {
      names: string[];
      cells: Record<string, string>;
      refs: string[];
    };
    expect(names).toEqual([
      '[Content_Types].xml',
      '_rels/.rels',
      'xl/_rels/workbook.xml.rels',
      'xl/workbook.xml',
      'xl/worksheets/sheet1.xml',
    ]);
    expect(cells).toEqual({
      A1: 'Metric <&> "quoted"',
      B2: '1.5',
      AB2: '((B2/B2)-1)',
    });
    expect(refs).toEqual(['A1', 'AA10']);
  }, RUN_TIMEOUT_MS);

  it('runs Web Power, applying and restoring device settings', async () => {
    const flagCtrl = new RunConfigModel(null);
    flagCtrl.setCatalog(catalog.benchmarks);
    flagCtrl.selectBenchmark('web-power');
    const firstCommand = mock.shellCommands.length;

    const result = await runWithoutSleeping([
      ...flagCtrl.getBenchmarkArgs(),
      '--stories=idle-cnn',
      '--fast',
    ]);
    expect(result).toBe('SUCCESS');

    expect(mock.device.gcsDownloadFile).toHaveBeenCalled();
    expect([...mock.remoteFiles].some((file) => file.endsWith('.wprgo')))
        .toBe(true);

    const commands = mock.shellCommands.slice(firstCommand);
    expect(commands).toContain('settings put global airplane_mode_on 1');
    expect(mock.settings.has('global/airplane_mode_on')).toBe(false);

    const summary = engine.getResultsSummary();
    expect(summary.runDir).toContain('web-power');
    expect(summary.stories?.map((story) => story.storyName)).toEqual([
      'web-power-idle-cnn',
    ]);
    const tableText = summary.tables.map((table) => table.csvText).join('\n');
    expect(tableText).toContain('odpm_total_mw');
  }, RUN_TIMEOUT_MS);

  it('explains a browser that is not installed on the device', () => {
    let failure: Error|null = null;
    try {
      engine.runBenchmark([
        'loading',
        '--browser',
        'cdp:chrome-beta',
        '--url',
        'https://www.google.com',
        '--env-validation=warn',
        '--fast',
      ]);
    } catch (err) {
      failure = err instanceof Error ? err : new Error(String(err));
    }
    expect(failure).not.toBeNull();
    const hint = missingBrowserHint(failure!.message);
    expect(hint).toContain('com.chrome.beta');
  }, RUN_TIMEOUT_MS);

  it('stops a run when the user interrupts it', () => {
    const startDevTools = mock.device.startDevTools;
    mock.device.startDevTools = () => {
      engine.interrupt();
      return 'devtools-socket-1234';
    };
    try {
      const result = engine.runBenchmark([
        'loading',
        '--browser',
        'cdp:chrome',
        '--url',
        'https://www.google.com',
        '--env-validation=warn',
        '--fast',
      ]);
      expect(result).toBe('INTERRUPTED');
    } finally {
      mock.device.startDevTools = startDevTools;
      engine.clearInterrupt();
    }
  }, RUN_TIMEOUT_MS);
});
