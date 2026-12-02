// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The Crossbench Python engine running inside Pyodide WebAssembly.
 *
 * Implements `EngineApi` without touching Web Worker globals or Node APIs;
 * `worker.ts` binds it to a dedicated worker, while tests drive it directly
 * with injected `PyodideRuntime` and `BinAssetLoader` instances.
 */

import {type PyodideInterface} from 'pyodide';
import {type PyCallable, type PyProxy} from 'pyodide/ffi';

import {type CliCatalog} from '../model/catalog';
import {type HttpReply, type StdinReply} from '../protocol/host_api';
import {InterruptSignal} from '../protocol/interrupt_signal';
import {type BenchmarkResultsSummary, type LogHandler, type RunOutcome, type UploadArchive} from '../protocol/worker_protocol';
import {type BinAssetLoader, webBinAssetLoader} from '../util/bin_assets';

import {type EmscriptenFs, ensureParentDir} from './emscripten_fs';
import {parseHjsonToJsonString} from './hjson_parser';
import {consumePyValue, isPyProxy, pyValueToBytes} from './py_values';
import {CdnPyodideRuntime, type PyodideRuntime} from './pyodide_runtime';
import {PYTHON_SOURCE_FILES, PYTHON_SOURCE_ROOT} from './python_sources';
import {TraceProcessorWasmEngine} from './trace_processor_wasm';
import {DEFAULT_DEVICE_SERIAL, type WebAdbDevice, WebAdbFacade} from './webadb_facade';

const CORE_PYTHON_PACKAGES = ['packaging', 'protobuf', 'numpy', 'pandas'];

/**
 * The JS module imported exclusively by `cb_web_runner` Python modules.
 * Crossbench itself talks only to `js.webadb`.
 */
const HOST_MODULE_NAME = 'cb_web_runner_host';

const PY_BOOTSTRAP_INSTALL = 'cb_web_runner.bootstrap.install';
const PY_CROSSBENCH_PATCHES_APPLY = 'cb_web_runner.crossbench_patches.apply';
const PY_CATALOG_JSON = 'cb_web_runner.cli_catalog.catalog_json';
const PY_RUN_CLI = 'cb_web_runner.cli_runner.run_cli';
const PY_EXPORT_ZIP = 'cb_web_runner.results.export_zip';
const PY_EXPORT_TAR_GZ = 'cb_web_runner.results.export_tar_gz';
const PY_SUMMARY_JSON = 'cb_web_runner.results.collect_summary_json';

interface SqlModule {
  name: string;
  sql: string;
}

type CliRunJsonResult = {
  ok: true; outcome: RunOutcome
}|{
  ok: false;
  error: string
};

/** Optional host services used by `cb_web_runner` Python shims. */
export interface EngineHostHooks {
  httpGet?(url: string): HttpReply;
  readStdin?(prompt: string, timeoutMs: number): StdinReply;
}

export interface PyodideEngineOptions {
  runtime?: PyodideRuntime;
  assets?: BinAssetLoader;
  device?: WebAdbDevice;
  host?: EngineHostHooks;
  signal?: InterruptSignal;
  onLog?: LogHandler;
}

function unattachedDevice(): WebAdbDevice {
  const fail = (): never => {
    throw new Error('No Android device is attached to PyodideEngine.');
  };
  return {
    serial: DEFAULT_DEVICE_SERIAL,
    gcsGetMetadata: fail,
    gcsDownloadFile: fail,
    root: fail,
    unroot: fail,
    push: fail,
    pull: fail,
    shell: fail,
    startDevTools: fail,
    stopDevTools: fail,
    switchTab: fail,
    sendCdpCommand: fail,
    spawnProcess: fail,
    writeProcessStdin: fail,
    closeProcessStdin: fail,
    readProcessLog: fail,
    killProcess: fail,
  };
}

function toSqlModule(entry: unknown, packageName: string): SqlModule {
  const read = (key: string): unknown => {
    if (entry instanceof Map) {
      return entry.get(key);
    }
    return typeof entry === 'object' && entry !== null ?
        Reflect.get(entry, key) :
        undefined;
  };
  const name = read('name');
  const sql = read('sql');
  if (typeof name !== 'string' || typeof sql !== 'string') {
    throw new Error(
        'tp_register_sql_package: invalid module entry in ' +
        `package "${packageName}"`);
  }
  return {name, sql};
}

export class PyodideEngine {
  readonly signal: InterruptSignal;
  readonly webAdb: WebAdbFacade;
  private readonly runtime: PyodideRuntime;
  private readonly tpEngine: TraceProcessorWasmEngine;
  private readonly onLog?: LogHandler;
  private host: EngineHostHooks;
  private pyodide: PyodideInterface|null = null;
  private crossbenchPatchesApplied = false;

  constructor(options: PyodideEngineOptions = {}) {
    const assets = options.assets ?? webBinAssetLoader;
    this.onLog = options.onLog;
    this.signal = options.signal ?? new InterruptSignal();
    this.host = options.host ?? {};
    this.runtime = options.runtime ??
        new CdnPyodideRuntime((msg) => this.onLog?.(msg, 'info', 'system'));
    this.tpEngine = new TraceProcessorWasmEngine(assets);
    this.webAdb =
        new WebAdbFacade(options.device ?? unattachedDevice(), this.signal);
  }

  /** Emscripten virtual file system of the booted Pyodide interpreter. */
  get fs(): EmscriptenFs {
    return this.requirePyodide().FS as unknown as EmscriptenFs;
  }

  /**
   * Replaces the optional host hooks (used by tests configuring stdin/HTTP).
   */
  setHostHooks(hooks: EngineHostHooks): void {
    this.host = hooks;
  }

  interrupt(): void {
    this.signal.trigger();
  }

  clearInterrupt(): void {
    this.signal.clear();
  }

  async init(interruptBuffer: SharedArrayBuffer|null = null): Promise<void> {
    if (interruptBuffer) {
      this.signal.attach(interruptBuffer);
    }
    const stdout = (line: string) => this.onLog?.(line, 'info', 'stdout');
    const stderr = (line: string) => this.onLog?.(line, 'error', 'stderr');
    const sysLog = (line: string) => this.onLog?.(line, 'info', 'system');

    const [pyodide] = await Promise.all([
      this.runtime.boot({stdout, stderr}),
      this.tpEngine.initialize(),
    ]);
    this.pyodide = pyodide;
    this.crossbenchPatchesApplied = false;

    pyodide.setInterruptBuffer(this.signal.pyodideInterruptBuffer);
    pyodide.setStdout({batched: stdout});
    pyodide.setStderr({batched: stderr});

    sysLog('Loading core Python packages (numpy, pandas, protobuf)...');
    await this.runtime.loadPackages(pyodide, CORE_PYTHON_PACKAGES);

    // Crossbench (`crossbench/plt/pyodide*.py`) reads the bridge as
    // `js.webadb`. Pyodide's `js` module proxies `globalThis`.
    Object.assign(globalThis, {webadb: this.webAdb});
    pyodide.registerJsModule(HOST_MODULE_NAME, this.createHostModule());
    this.installPythonPackage();
    this.callPython(PY_BOOTSTRAP_INSTALL);
  }

  mountFiles(files: Record<string, string>): void {
    const fs = this.fs;
    for (const [path, content] of Object.entries(files)) {
      ensureParentDir(fs, path);
      fs.writeFile(path, content);
    }
    this.invalidatePythonImportCaches();
  }

  mountBinaryFile(path: string, data: Uint8Array): void {
    const fs = this.fs;
    ensureParentDir(fs, path);
    fs.writeFile(path, data);
    this.invalidatePythonImportCaches();
  }

  introspectCli(): CliCatalog {
    this.ensureCrossbenchPatches();
    return JSON.parse(String(this.callPython(PY_CATALOG_JSON))) as CliCatalog;
  }

  setDeviceId(deviceId: string): void {
    this.webAdb.serial = deviceId || DEFAULT_DEVICE_SERIAL;
  }

  runBenchmark(args: string[] = []): RunOutcome {
    this.clearInterrupt();
    this.ensureCrossbenchPatches();
    const raw = String(this.callPython(PY_RUN_CLI, JSON.stringify(args)));
    const parsed = JSON.parse(raw) as CliRunJsonResult;
    if (!parsed.ok) {
      throw new Error(parsed.error);
    }
    return parsed.outcome;
  }

  exportResultsZip(runDir?: string, storyName?: string): Uint8Array {
    this.ensureCrossbenchPatches();
    return pyValueToBytes(
        this.callPython(PY_EXPORT_ZIP, runDir ?? null, storyName ?? null));
  }

  createUploadArchive(runDir?: string, storyName?: string): UploadArchive {
    this.ensureCrossbenchPatches();
    const archive =
        this.callPython(PY_EXPORT_TAR_GZ, runDir ?? null, storyName ?? null);
    if (!isPyProxy(archive)) {
      throw new Error('Unexpected upload archive from Python.');
    }
    try {
      return {
        filename: String(archive.get('filename')),
        bytes: pyValueToBytes(archive.get('bytes')),
      };
    } finally {
      archive.destroy();
    }
  }

  getResultsSummary(runDir?: string): BenchmarkResultsSummary {
    this.ensureCrossbenchPatches();
    const summaryJson = this.callPython(PY_SUMMARY_JSON, runDir ?? null);
    return JSON.parse(String(summaryJson)) as BenchmarkResultsSummary;
  }

  /**
   * Evaluates an arbitrary Python snippet (used by engine integration tests).
   */
  async runScript(script: string): Promise<unknown> {
    this.ensureCrossbenchPatchesIfMounted();
    return await this.requirePyodide().runPythonAsync(script);
  }

  private requirePyodide(): PyodideInterface {
    if (!this.pyodide) {
      throw new Error('Pyodide not initialized');
    }
    return this.pyodide;
  }

  private installPythonPackage(): void {
    const fs = this.fs;
    for (const [path, source] of Object.entries(PYTHON_SOURCE_FILES)) {
      ensureParentDir(fs, path);
      fs.writeFile(path, source);
    }
    const sysPath: PyProxy = this.requirePyodide().pyimport('sys.path');
    try {
      sysPath.insert(0, PYTHON_SOURCE_ROOT);
    } finally {
      sysPath.destroy();
    }
    this.invalidatePythonImportCaches();
  }

  private callPython(functionPath: string, ...args: unknown[]): unknown {
    const fn: PyCallable = this.requirePyodide().pyimport(functionPath);
    try {
      return fn(...args);
    } finally {
      fn.destroy();
    }
  }

  private ensureCrossbenchPatches(): void {
    if (this.crossbenchPatchesApplied) {
      return;
    }
    this.callPython(PY_CROSSBENCH_PATCHES_APPLY);
    this.crossbenchPatchesApplied = true;
  }

  private ensureCrossbenchPatchesIfMounted(): void {
    if (this.crossbenchPatchesApplied) {
      return;
    }
    if (this.fs.analyzePath('/crossbench/__init__.py').exists) {
      this.ensureCrossbenchPatches();
    }
  }

  private invalidatePythonImportCaches(): void {
    const invalidateCaches: PyCallable =
        this.requirePyodide().pyimport('importlib.invalidate_caches');
    try {
      invalidateCaches();
    } finally {
      invalidateCaches.destroy();
    }
  }

  private createHostModule(): Record<string, unknown> {
    return {
      parseHjson: parseHjsonToJsonString,
      tp_parse: (chunk: unknown) => {
        this.tpEngine.appendTraceData(pyValueToBytes(chunk));
      },
      tp_finalize: () => this.tpEngine.finalizeTraceData(),
      tp_reset: () => this.tpEngine.reset(),
      tp_register_sql_package: (packageName: string, modules: unknown) => {
        const rawModules =
            consumePyValue(modules, {dict_converter: Object.fromEntries});
        if (!Array.isArray(rawModules)) {
          throw new Error(
              'tp_register_sql_package: expected array of modules for ' +
              `package "${packageName}"`);
        }
        this.tpEngine.registerSqlPackage(
            packageName,
            rawModules.map((entry) => toSqlModule(entry, packageName)));
      },
      tp_query: (sql: string) => JSON.stringify(this.tpEngine.query(sql)),
      is_interrupted: () => this.signal.isInterrupted(),
      was_interrupted: () => this.signal.wasInterrupted(),
      acknowledge_interrupt: () => this.signal.acknowledge(),
      http_get: (url: string) => {
        if (!this.host.httpGet) {
          throw new Error(`HTTP GET bridge unavailable for ${url}`);
        }
        return JSON.stringify(this.host.httpGet(url));
      },
      read_stdin: (prompt: string, timeoutMs: number) => {
        if (!this.host.readStdin) {
          return JSON.stringify({kind: 'unavailable'});
        }
        return JSON.stringify(this.host.readStdin(prompt, timeoutMs));
      },
    };
  }
}
