// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it, vi} from 'vitest';

import {pyValueToBytes} from '../../src/engine/py_values';
import {PyodideEngine} from '../../src/engine/pyodide_engine';
import {readCrossbenchFilesFromDisk} from '../support/crossbench_sources';
import {createStubWebAdbDevice, nodeBinAssetLoader, nodePyodideRuntime} from '../support/node_pyodide';

describe('PyodideEngine integration (Real WASM)', () => {
  it('introspects Crossbench CLI, runs BatchTraceProcessor, reads WPR ' +
         'archive metadata, and packages upload tarballs',
     async () => {
       const mockDevice = createStubWebAdbDevice({
         serial: 'mock-usb-device',
         shell: vi.fn().mockReturnValue(new Uint8Array(0)),
         push: vi.fn(),
         pull: vi.fn(),
       });

       const streamLogs: Array<{stream: string; msg: string}> = [];
       const engine = new PyodideEngine({
         runtime: nodePyodideRuntime,
         assets: nodeBinAssetLoader,
         device: mockDevice,
         onLog: (msg, _level, stream) => {
           streamLogs.push({stream: stream || 'stdout', msg});
         },
       });

       await engine.init();
       engine.mountFiles(readCrossbenchFilesFromDisk());

       // 1. Runtime CLI introspection discovers LoadLine, Web Power,
       // Speedometer, JetStream, MotionMark, and typed flags.
       const catalog = engine.introspectCli();
       expect(catalog.benchmarks.length).toBeGreaterThan(30);

       const storiesOf = (name: string) =>
           catalog.benchmarks.find((b) => b.name === name)!;
       expect(storiesOf('loadline2-phone').stories).toEqual([
         'amazon_product',
         'cnn_article',
         'wikipedia_article',
         'globo_homepage',
         'google_search_result',
       ]);
       expect(storiesOf('loadline2-phone').defaultStories)
           .toEqual(storiesOf('loadline2-phone').stories);
       expect(storiesOf('loadline2-tablet').stories).toContain('google_doc');
       expect(storiesOf('loadline2-tablet').stories).not.toContain('blank');

       const webPower = catalog.benchmarks.find((b) => b.name === 'web-power');
       expect(webPower).toBeDefined();
       expect(webPower!.defaultUploadBucket)
           .toBe('gs://web-power-crossbench-export/');
       expect(webPower!.archives.length).toBeGreaterThan(0);
       expect(webPower!.archives.some((a) => a.url.includes('#'))).toBe(true);
       const archiveFor = (story: string) =>
           webPower!.archives.filter((a) => a.stories?.includes(story));
       expect(archiveFor('idle-cnn').length).toBe(1);
       expect(archiveFor('idle-cnn')[0].label).toBe('cnn');
       expect(archiveFor('idle-cnn')[0].stories).toContain('scroll-cnn');
       expect(archiveFor('media-playback-youtube')[0].url).toContain('youtube');
       expect(archiveFor('idle-allrecipes').length).toBe(1);
       for (const archive of webPower!.archives) {
         const sites = archive.label.split(', ');
         expect(new Set(sites).size).toBe(sites.length);
       }
       const webPowerIdle =
           catalog.benchmarks.find((b) => b.name === 'web-power-idle');
       expect(webPowerIdle!.archives.some((a) => a.url.includes('youtube')))
           .toBe(false);
       expect(
           webPower!.flags.some((f) => f.primaryFlag === '--allow-build-type'))
           .toBe(true);
       expect(
           webPower!.flags.some(
               (f) => f.primaryFlag === '--stabilization-time'))
           .toBe(true);
       expect(
           webPower!.flags.find((f) => f.primaryFlag === '--inline-ratio')
               ?.kind)
           .toBe('number');

       const classifiedKinds = await engine.runScript(`
import argparse, functools, inspect, json
from cb_web_runner import cli_catalog

try:
    inspect.signature(vars)
except ValueError:
    pass
else:
    raise AssertionError("expected inspect.signature(vars) to raise ValueError")

def parse_count(v: str) -> int: return int(v)
def parse_ratio(v: str) -> float: return float(v)
def parse_flag(v: str) -> bool: return bool(v)
def parse_seed(v: str) -> str | int | None: return v
def parse_fwd_param(v: MissingMod.MissingType) -> int: return 1
def parse_fwd_ret(v: str) -> MissingReturn: return v
def parse_scaled(scale: float, v: str) -> float: return scale * float(v)

def parse_duration(v: str) -> str: return v

parser = argparse.ArgumentParser(add_help=False)
actions = {
    "int_fn": parser.add_argument("--a", type=parse_count),
    "float_fn": parser.add_argument("--b", type=parse_ratio),
    "bool_fn": parser.add_argument("--c", type=parse_flag),
    "union_fn": parser.add_argument("--d", type=parse_seed),
    "fwd_param": parser.add_argument("--e", type=parse_fwd_param),
    "fwd_ret": parser.add_argument("--f", type=parse_fwd_ret),
    "none": parser.add_argument("--g", type=None),
    "partial": parser.add_argument("--h", type=functools.partial(parse_scaled, 2.0)),
    "builtin_int": parser.add_argument("--i", type=int),
    "builtin_float": parser.add_argument("--j", type=float),
    "builtin_str": parser.add_argument("--k", type=str),
    "no_sig": parser.add_argument("--l", type=vars),
    "append_int": parser.add_argument("--m", action="append", type=parse_count),
    "nargs_plus_int": parser.add_argument("--n", nargs="+", type=int),
    "append_duration": parser.add_argument("--o", action="append", type=parse_duration),
}
result = {
    name: cli_catalog._classify_kind(action)[0]
    for name, action in actions.items()
}
result["returns_number_int"] = cli_catalog._returns_number(int)
result["returns_number_none"] = cli_catalog._returns_number(None)
json.dumps(result)
`);
       expect(JSON.parse(String(classifiedKinds))).toEqual({
         int_fn: 'number',
         float_fn: 'number',
         bool_fn: 'string',
         union_fn: 'string',
         fwd_param: 'number',
         fwd_ret: 'string',
         none: 'string',
         partial: 'number',
         builtin_int: 'number',
         builtin_float: 'number',
         builtin_str: 'string',
         no_sig: 'string',
         append_int: 'multi',
         nargs_plus_int: 'multi',
         append_duration: 'multi',
         returns_number_int: false,
         returns_number_none: false,
       });

       const loadline1Phone =
           catalog.benchmarks.find((b) => b.name === 'loadline-phone');
       expect(loadline1Phone).toBeDefined();
       expect(loadline1Phone!.archives[0]?.url)
           .toBe(
               'gs://chrome-partner-loadline/' +
               'archive_phone_deterministic_20260331.wprgo');
       const loadline1Tablet =
           catalog.benchmarks.find((b) => b.name === 'loadline-tablet');
       expect(loadline1Tablet?.archives[0]?.url)
           .toBe(
               'gs://chrome-partner-loadline/' +
               'archive_tablet_deterministic.wprgo');
       const loadline1Fast =
           catalog.benchmarks.find((b) => b.name === 'loadline-phone-fast');
       expect(loadline1Fast?.archives[0]?.url)
           .toBe(loadline1Phone!.archives[0]?.url);

       const loadlinePhone =
           catalog.benchmarks.find((b) => b.name === 'loadline2-phone');
       expect(loadlinePhone).toBeDefined();
       expect(loadlinePhone!.archives[0]?.url)
           .toBe('gs://chrome-partner-loadline/archive_phone_20260331.wprgo');

       const wprOnDevice = await engine.runScript(`
from cb_web_runner import crossbench_patches
from crossbench.cli.config import network as cb_network

_seen = []
def _record(self, browser_platform):
    _seen.append(self.run_on_device)
_create_network = crossbench_patches.wrap_create_network(_record)

class _Platform:
    def __init__(self, is_remote):
        self.is_remote = is_remote

_wpr = cb_network.NetworkConfig(
    type=cb_network.NetworkType.WPR, url="gs://bucket/a.wprgo"
)
_create_network(_wpr, _Platform(True))
_create_network(_wpr, _Platform(False))
_create_network(
    cb_network.NetworkConfig(type=cb_network.NetworkType.LIVE),
    _Platform(True),
)
str(_seen)
`);
       expect(wprOnDevice).toBe('[True, False, False]');

       // 2. Verify stdout vs stderr stream observability.
       await engine.runScript(`
import sys
print("hello-from-stdout", flush=True)
print("hello-from-stderr", file=sys.stderr, flush=True)
`);
       expect(streamLogs.some(
                  (e) => e.stream === 'stdout' &&
                      e.msg.includes('hello-from-stdout')))
           .toBe(true);
       expect(streamLogs.some(
                  (e) => e.stream === 'stderr' &&
                      e.msg.includes('hello-from-stderr')))
           .toBe(true);

       // 3. Verify that Web Power reads the metadata of a WPR archive
       // inside real Pyodide, where it cannot run WPR's httparchive tool.
       const metaOut = await engine.runScript(`
import gzip, json, os
from crossbench import path as pth
from crossbench.benchmarks.web_power.wpr_helpers import WprBannerDismisser
from crossbench.plt.pyodide import PyodidePlatform

os.makedirs("/tmp_wpr", exist_ok=True)
with gzip.open("/tmp_wpr/sample.wprgo", "wb") as fh:
    fh.write(json.dumps({
        "Metadata": 'Dismisser target: button,button,"Accept",https://example.com/'
    }).encode("utf-8"))

WprBannerDismisser.read_metadata(
    PyodidePlatform(), pth.LocalPath("/tmp_wpr/sample.wprgo")
)
`);
       expect(String(metaOut))
           .toBe(
               'Dismisser target: button,button,"Accept",https://example.com/');

       // ResultsDB works with dummy sqlalchemy in Pyodide.
       const resultsDbOut = await engine.runScript(`
import os
from crossbench import path as pth
from crossbench.results_db.db import ResultsDB

os.makedirs("/tmp_results_db", exist_ok=True)
results_db = ResultsDB(pth.LocalPath("/tmp_results_db/results.db"))
str(results_db.is_in_memory)
`);
       expect(String(resultsDbOut)).toBe('False');

       // 4. Verify BatchTraceProcessor.query_and_flatten, signed int64
       // decoding, and multi-query SQL package inclusion against real WASM.
       const btpJson = await engine.runScript(`
import json
from crossbench.benchmarks.web_power.probe import WebPowerProbe
from crossbench.probes.trace_processor.helper import CBTraceProcessorConfig
from crossbench.probes.trace_processor.query_config import QUERIES_DIR
from perfetto.batch_trace_processor.api import BatchTraceProcessor
from perfetto.trace_processor.api import TraceProcessor
from perfetto.trace_uri_resolver.resolver import TraceUriResolver

t1 = TraceUriResolver.Result(
    b"", metadata={"cb_story": "idle-cnn", "cb_run": 0}
)
t2 = TraceUriResolver.Result(
    b"", metadata={"cb_story": "scroll-msn", "cb_run": 1}
)
with BatchTraceProcessor(traces=[t1, t2]) as btp:
    df = btp.query_and_flatten("SELECT 123 AS avg_power_mw, -1 AS open_dur")

q_cfg = WebPowerProbe._get_query_config()
rails_sql = q_cfg.resolve_for_device_model("Pixel 9 Pro").sql
cpu_sql = (QUERIES_DIR / "web_power/cpu_time.sql").read_text()
with TraceProcessor(trace=b"", config=CBTraceProcessorConfig()) as tp:
    rails_cols = list(tp.query(rails_sql).column_names)
    cpu_cols = list(tp.query(cpu_sql).column_names)

json.dumps({
    "rows": df.to_dict(orient="records"),
    "rails_cols": rails_cols,
    "cpu_cols": cpu_cols,
})
`);
       const btpParsed = JSON.parse(String(btpJson)) as {
         rows: unknown[];
         rails_cols: string[];
         cpu_cols: string[];
       };
       expect(btpParsed.rows).toEqual([
         {avg_power_mw: 123, open_dur: -1, cb_story: 'idle-cnn', cb_run: 0},
         {avg_power_mw: 123, open_dur: -1, cb_story: 'scroll-msn', cb_run: 1},
       ]);
       expect(btpParsed.rails_cols).toEqual([
         'power_rail_name',
         'avg_power_mw',
       ]);
       expect(btpParsed.cpu_cols).toEqual(['thread_name', 'cpu_time_ms']);

       // 5. Verify createUploadArchive, per-story archive export, Speedometer
       // summary synthesis, and Web Power diagnostic notes.
       await engine.runScript(`
import json, os
os.makedirs("/results/run_01/trace_processor", exist_ok=True)
os.makedirs(
    "/results/run_01/chrome/stories/idle-cnn/0/0_default", exist_ok=True
)
os.makedirs(
    "/results/run_01/chrome/stories/idle-ajnews/0/0_default", exist_ok=True
)
with open("/results/run_01/cb.results.json", "w", encoding="utf-8") as fh:
    json.dump({"benchmark": "web-power"}, fh)
with open(
    "/results/run_01/chrome/stories/idle-cnn/0/0_default/"
    "cb.system.details.json",
    "w",
    encoding="utf-8",
) as fh:
    json.dump({"Android": {"ro.product.model": "Pixel 11 Pro"}}, fh)
with open("/results/run_01/power_scores.csv", "w", encoding="utf-8") as fh:
    fh.write(
        "cb_browser,cb_story,odpm_total_mw,bits_cpu_mw\\n"
        "chrome,idle-cnn,,\\n"
        "chrome,idle-ajnews,,\\n"
    )
with open(
    "/results/run_01/trace_processor/web_power_cpu_time.csv",
    "w",
    encoding="utf-8",
) as fh:
    fh.write(
        "thread_name,cpu_time_ms,cb_browser,cb_story\\n"
        "CrRendererMain,42.5,chrome,idle-cnn\\n"
        "CrRendererMain,31.0,chrome,idle-ajnews\\n"
    )
with open("/results/run_01/speedometer_3.1.json", "w", encoding="utf-8") as fh:
    json.dump({
        "chrome": {
            "data": {
                "TodoMVC-JavaScript-ES5": {"average": 55.0, "stddev": 1.2},
                "TodoMVC-JavaScript-ES5/Sync": {"average": 12.0, "stddev": 0.5},
                "Iteration-0/Score": {"average": 24.0, "stddev": 0.0},
                "Geomean": {"average": 24.5, "stddev": 0.4},
                "Score": {"average": 24.5, "stddev": 0.4},
            }
        }
    }, fh)
with open("/results/run_01/speedometer_3.1.csv", "w", encoding="utf-8") as fh:
    fh.write("raw,noisy\\n1,2\\n")
`);
       const summary = engine.getResultsSummary('/results/run_01');
       expect(summary.deviceModel).toBe('Pixel 11 Pro');
       expect(summary.stories?.map((s) => s.storyName)).toEqual([
         'idle-ajnews',
         'idle-cnn',
       ]);

       const spTable =
           summary.tables.find((t) => t.filename === 'speedometer_3.1.json');
       expect(spTable).toBeDefined();
       expect(spTable!.csvText).toContain('TodoMVC-JavaScript-ES5');
       expect(spTable!.csvText).toContain('Score');
       expect(spTable!.csvText).not.toContain('Iteration-0');
       expect(summary.tables.some((t) => t.filename === 'speedometer_3.1.csv'))
           .toBe(false);

       const powerTable =
           summary.tables.find((t) => t.filename === 'power_scores.csv');
       expect(powerTable?.notes?.some((n) => n.includes('Pixel 11 Pro')))
           .toBe(true);
       expect(powerTable?.notes?.some((n) => n.includes('BITS'))).toBe(true);

       const cpuTable = summary.tables.find(
           (t) => t.filename === 'trace_processor/web_power_cpu_time.csv');
       expect(cpuTable).toBeDefined();

       const tarPayload = engine.createUploadArchive('/results/run_01');
       expect(tarPayload.filename).toMatch(/\.tar\.gz$/);
       expect(tarPayload.bytes[0]).toBe(0x1f);
       expect(tarPayload.bytes[1]).toBe(0x8b);

       const storyZip = engine.exportResultsZip('/results/run_01', 'idle-cnn');
       engine.mountBinaryFile('/tmp/story_only.zip', storyZip);
       const zipInspection = await engine.runScript(`
import json, zipfile
with zipfile.ZipFile("/tmp/story_only.zip", "r") as zf:
    names = sorted(zf.namelist())
    scores = zf.read("power_scores.csv").decode("utf-8")
json.dumps({"names": names, "scores": scores})
`);
       const zipParsed = JSON.parse(String(zipInspection)) as {
         names: string[];
         scores: string;
       };
       expect(zipParsed.names.some((n) => n.includes('idle-cnn'))).toBe(true);
       expect(zipParsed.names.some((n) => n.includes('idle-ajnews')))
           .toBe(false);
       expect(zipParsed.scores).toContain('idle-cnn');
       expect(zipParsed.scores).not.toContain('idle-ajnews');

       // 6. Verify ChromeDownloaderAndroid end-to-end in Pyodide WASM and
       // verify Crossbench patches are applied exactly once.
       engine.introspectCli();
       const wrappedOnce = await engine.runScript(`
from crossbench.cli.config import network as cb_network

_original = cb_network.NetworkConfig.create_network.__closure__[0].cell_contents
_original.__closure__ is None
`);
       expect(wrappedOnce).toBe(true);

       const apksBytes = pyValueToBytes(await engine.runScript(`
import io, zipfile
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as zf:
    for name in (
        "splits/base-master.apk",
        "splits/base-arm64_v8a.apk",
        "splits/base-armeabi_v7a.apk",
        "splits/base-mdpi.apk",
        "splits/base-xxhdpi.apk",
        "splits/base-en.apk",
        "splits/base-fr.apk",
        "splits/chrome-master.apk",
    ):
        zf.writestr(name, f"APK:{name}".encode("utf-8"))
buf.getvalue()
`));

       const shellCommands: string[] = [];
       const pushedNames: string[] = [];
       let canaryInstalled = false;

       engine.setHostHooks({
         httpGet: vi.fn((url: string) => {
           expect(url).toContain('versionhistory.googleapis.com');
           return {
             status: 200,
             text: JSON.stringify({
               versions: [
                 {version: '157.0.8104.0'},
                 {version: '157.0.8103.0'},
               ],
             }),
           };
         }),
       });
       mockDevice.gcsGetMetadata = vi.fn((url: string) => {
         if (url.includes('157.0.8104.0')) {
           return '';
         }
         if (url.endsWith('157.0.8103.0/high-arm_64/ChromeCanary.apks')) {
           return JSON.stringify(
               {md5Hash: 'canarymd5==', size: apksBytes.length});
         }
         return '';
       });
       mockDevice.gcsDownloadFile = vi.fn((url: string, dest: string) => {
         expect(url).toContain('157.0.8103.0/high-arm_64/ChromeCanary.apks');
         engine.mountBinaryFile(dest, apksBytes);
       });
       mockDevice.push = vi.fn((src: string, _dest: string) => {
         pushedNames.push(src);
       });
       mockDevice.shell = vi.fn((cmd: string) => {
         shellCommands.push(cmd);
         if (cmd.includes('ro.product.cpu.abi')) {
           return 'arm64-v8a\n';
         }
         if (cmd.includes('ro.sf.lcd_density')) {
           return '420\n';
         }
         if (cmd.includes('locale')) {
           return 'en-US\n';
         }
         if (cmd.includes('package list packages')) {
           return canaryInstalled ?
               'package:com.android.chrome\npackage:com.chrome.canary\n' :
               'package:com.android.chrome\n';
         }
         if (cmd.includes('pm path com.chrome.canary')) {
           return canaryInstalled ? 'package:/data/app/base.apk\n' : '';
         }
         if (cmd.includes('dumpsys package com.chrome.canary')) {
           return '    versionName=157.0.8103.0\n';
         }
         if (cmd.includes('install-create')) {
           return 'Success: created install session [777]\n';
         }
         if (cmd.includes('install-write')) {
           return 'Success: streamed bytes\n';
         }
         if (cmd.includes('install-commit')) {
           canaryInstalled = true;
           return 'Success\n';
         }
         if (cmd.includes('pm uninstall')) {
           return 'Failure [DELETE_FAILED_INTERNAL_ERROR]\n';
         }
         return '';
       });

       const dlResultJson = await engine.runScript(`
import glob, json
from crossbench.browsers.chrome.downloader import ChromeDownloader
from crossbench.plt.pyodide_adb import PyodideAndroidAdbPlatform

plat = PyodideAndroidAdbPlatform(bypass_oobe=True)
installed_pkg = ChromeDownloader.load("chrome-canary-m157", plat)
leftover = glob.glob("/root/.cache/crossbench/browser_archive/*.apks")
json.dumps({"pkg": str(installed_pkg), "leftover": leftover})
`);
       const dlResult = JSON.parse(String(dlResultJson)) as {
         pkg: string;
         leftover: string[];
       };
       expect(dlResult.pkg).toBe('com.chrome.canary');
       expect(dlResult.leftover).toEqual([]);
       expect(pushedNames.length).toBe(5);
       const writeCmds =
           shellCommands.filter((c) => c.includes('pm install-write'));
       expect(writeCmds.length).toBe(5);
       expect(writeCmds.some((c) => c.includes('base-arm64_v8a.apk')))
           .toBe(true);
       expect(writeCmds.some((c) => c.includes('base-xxhdpi.apk'))).toBe(true);
       expect(writeCmds.some((c) => c.includes('base-armeabi_v7a.apk')))
           .toBe(false);
       expect(writeCmds.some((c) => c.includes('base-fr.apk'))).toBe(false);

       // Verify tabulate shim and Student-t quantile accuracy.
       const shimCheckJson = await engine.runScript(`
import json
import pandas as pd
from scipy.stats import t as scipy_t
from tabulate import tabulate
from cb_web_runner import crossbench_patches

df = pd.DataFrame({"metric": ["lcp"], "ms": [123.456]}, index=["r1"])
t_df = tabulate(df, showindex=True, tablefmt="github", floatfmt=".1f")
t_rows = tabulate(
    [["colA", "colB"], ["v1", 2.5]], headers="firstrow", tablefmt="plain"
)
univ = crossbench_patches.select_apks_entries(
    ["universal.apk", "splits/base-master.apk"],
    "arm64_v8a", ["arm64_v8a"], 420, {"en"},
)
standalone = crossbench_patches.select_apks_entries(
    [
        "standalones/standalone-armeabi_v7a.apk",
        "standalones/standalone-arm64_v8a.apk",
    ],
    "arm64_v8a", ["arm64_v8a"], 420, {"en"},
)
json.dumps({
    "t_df": t_df,
    "t_rows": t_rows,
    "t_975_df9": round(float(scipy_t.ppf(0.975, 9)), 6),
    "univ": univ,
    "standalone": standalone,
})
`);
       const shimCheck = JSON.parse(String(shimCheckJson)) as {
         t_df: string;
         t_rows: string;
         t_975_df9: number;
         univ: string[];
         standalone: string[];
       };
       expect(shimCheck.t_df).toContain('r1');
       expect(shimCheck.t_df).toContain('123.5');
       expect(shimCheck.t_df).toContain(' | ');
       expect(shimCheck.t_rows).toContain('colA');
       expect(shimCheck.t_rows).toContain('v1');
       expect(shimCheck.t_975_df9).toBeCloseTo(2.262157, 5);
       expect(shimCheck.univ).toEqual(['universal.apk']);
       expect(shimCheck.standalone).toEqual([
         'standalones/standalone-arm64_v8a.apk',
       ]);

       // Verify colorama DummyMeta.__str__ and structured readStdin bridging.
       const seenPrompts: Array<{prompt: string; timeoutMs: number}> = [];
       engine.setHostHooks({
         readStdin: (prompt: string, timeoutMs: number) => {
           seenPrompts.push({prompt, timeoutMs});
           return timeoutMs > 0 ? {kind: 'timeout'} : {kind: 'line', text: 'y'};
         },
       });
       const promptCheckJson = await engine.runScript(`
import colorama
import datetime as dt
import json
from crossbench.cli.ui import ui
from crossbench.helper import input_helper

colored = f"{colorama.Fore.RED}Warning text{colorama.Fore.RESET}"
ans = ui.prompt("Build mismatch. Continue?", "[Yn]", color=colorama.Fore.RED)
timed = input_helper.input_with_timeout(dt.timedelta(milliseconds=250))
json.dumps({"colored": colored, "ans": ans, "timed": timed})
`);
       const promptCheck = JSON.parse(String(promptCheckJson)) as {
         colored: string;
         ans: string;
         timed: string|null;
       };
       expect(promptCheck.colored).toBe('Warning text');
       expect(promptCheck.ans).toBe('y');
       expect(promptCheck.timed).toBeNull();
       expect(seenPrompts).toEqual([
         {prompt: 'Build mismatch. Continue? [Yn]', timeoutMs: 0},
         {prompt: '', timeoutMs: 250},
       ]);
     },
     60_000);

  it('selects APK splits, computes t quantiles and renders tables',
     async () => {
       const engine = new PyodideEngine({
         runtime: nodePyodideRuntime,
         assets: nodeBinAssetLoader,
       });
       await engine.init();
       engine.mountFiles(readCrossbenchFilesFromDisk());

       const reportJson = await engine.runScript(`
import json
from scipy.stats import t as student_t
from tabulate import tabulate
from cb_web_runner import crossbench_patches

SPLITS = [
    "splits/base-master.apk",
    "splits/base-arm64_v8a_2.apk",
    "splits/base-armeabi_v7a.apk",
    "splits/base-hdpi.apk",
    "splits/base-xhdpi.apk",
    "splits/base-en.apk",
    "splits/base-de.apk",
    "splits/base-pt_rBR.apk",
    "splits/extra-master.apk",
    "splits/extra-xxxhdpi.apk",
    "toc.pb",
]

def select(*args, **kwargs):
    try:
        return crossbench_patches.select_apks_entries(*args, **kwargs)
    except ValueError as e:
        return f"ValueError: {e}"

json.dumps({
    "all": select(SPLITS, "arm64_v8a", ["arm64_v8a"], 280, {"en", "pt"}),
    "base_only": select(
        SPLITS, "riscv64", ["riscv64", "armeabi_v7a"], 999, {"de"}, "base"
    ),
    "single": select(["only.apk", "toc.pb"], "arm64_v8a", [], 420, set()),
    "none": select(["toc.pb"], "arm64_v8a", [], 420, set()),
    "no_match": select(SPLITS, "arm64_v8a", [], 420, {"en"}, "missing"),
    "quantiles": [
        student_t.ppf(0.975, 1),
        student_t.ppf(0.975, 2),
        student_t.ppf(0.975, 30),
        student_t.ppf(0.025, 9),
        student_t.ppf(0.5, 9),
        student_t.cdf(2.262157, 9),
        student_t.sf(2.262157, 9),
    ],
    "dict": tabulate({"a": [1, 2], "b": ["x"]}, tablefmt="presto"),
    "records": tabulate([{"k": 1.5}, {"k": None, "extra": True}]),
    "headers": tabulate([[1, "two"]], headers=["n", "name"], tablefmt="github"),
    "empty": tabulate([]),
})
`);
       const report = JSON.parse(String(reportJson)) as {
         all: string[];
         base_only: string[];
         single: string[];
         none: string;
         no_match: string[];
         quantiles: number[];
         dict: string;
         records: string;
         headers: string;
         empty: string;
       };
       expect(report.all).toEqual([
         'splits/base-arm64_v8a_2.apk',
         'splits/base-en.apk',
         'splits/base-master.apk',
         'splits/base-pt_rBR.apk',
         'splits/base-xhdpi.apk',
         'splits/extra-master.apk',
         'splits/extra-xxxhdpi.apk',
       ]);
       expect(report.base_only).toEqual([
         'splits/base-armeabi_v7a.apk',
         'splits/base-de.apk',
         'splits/base-master.apk',
         'splits/base-xhdpi.apk',
       ]);
       expect(report.single).toEqual(['only.apk']);
       expect(report.none).toContain('No installable APK entries');
       expect(report.no_match).toEqual([
         'splits/base-arm64_v8a_2.apk',
         'splits/base-en.apk',
         'splits/base-master.apk',
         'splits/base-xhdpi.apk',
       ]);

       const [q1, q2, q30, qLow, qMid, cdf, sf] = report.quantiles;
       expect(q1).toBeCloseTo(12.706205, 5);
       expect(q2).toBeCloseTo(4.302653, 5);
       expect(q30).toBeCloseTo(2.042272, 5);
       expect(qLow).toBeCloseTo(-2.262157, 5);
       expect(qMid).toBe(0);
       expect(cdf).toBeCloseTo(0.975, 6);
       expect(sf).toBeCloseTo(0.025, 6);

       expect(report.dict).toBe('a | b\n- | -\n1 | x\n2 |');
       expect(report.records).toBe('k    extra\n1.5\n     True');
       expect(report.headers).toBe('n | name\n- | ----\n1 | two');
       expect(report.empty).toBe('');
     },
     60_000);

  it('passes a user gesture on to the device\'s DevTools', async () => {
    const sendCdpCommand = vi.fn().mockReturnValue(
        JSON.stringify({result: {type: 'number', value: 42}}));
    const engine = new PyodideEngine({
      runtime: nodePyodideRuntime,
      assets: nodeBinAssetLoader,
      device: createStubWebAdbDevice({
        // Crossbench asks the device which packages it has, and for the
        // browser's version.
        shell: (cmd: string) => new TextEncoder().encode(
            cmd.includes('list packages') ? 'package:com.android.chrome\n' :
                                            'versionName=158.0.8127.42\n'),
        sendCdpCommand,
      }),
    });
    await engine.init();
    engine.mountFiles(readCrossbenchFilesFromDisk());

    const value = await engine.runScript(`
from crossbench.browsers.cdp_android import CdpAndroidBrowser
from crossbench.browsers.settings import Settings
from crossbench.plt.pyodide_adb import PyodideAndroidAdbPlatform

platform = PyodideAndroidAdbPlatform()
browser = CdpAndroidBrowser(
    label="cdp-chrome",
    path=platform.path("com.android.chrome"),
    settings=Settings(platform=platform),
)
browser.js_with_user_gesture("return 42;")
`);
    expect(Number(value)).toBe(42);

    const [method, params] = sendCdpCommand.mock.calls.at(-1)!;
    expect(method).toBe('Runtime.evaluate');
    expect(JSON.parse(String(params))).toEqual({
      expression: '(function(){return 42;}).apply(window, [])',
      returnByValue: true,
      userGesture: true,
    });
  }, 60_000);
});
