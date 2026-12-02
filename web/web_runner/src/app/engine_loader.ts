// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Boots the Pyodide Web Worker in the background, mounts Crossbench sources
 * and the Android WPR binary, and loads the pre-built CLI catalog.
 */

import {type BenchmarkDescriptor, type CliCatalog} from '../model/catalog';
import {type AsyncHostApi} from '../protocol/host_api';
import {type LogHandler} from '../protocol/worker_protocol';
import {requireElement, setStatusBadge} from '../ui/dom';
import {binAssetUrl} from '../util/bin_assets';
import {errorMessage} from '../util/errors';

import {EngineClient} from './engine_client';

async function loadCrossbenchVirtualFiles(): Promise<Record<string, string>> {
  const mod = await import('virtual:crossbench-files');
  return mod.default;
}

function createPyodideWorker(): Worker {
  return new Worker(
      new URL('../engine/worker.ts', import.meta.url), {type: 'module'});
}

export interface EngineLoaderOptions {
  hostApi: AsyncHostApi;
  onWorkerLog: LogHandler;
  onSystemLog: LogHandler;
  onCatalogLoaded(benchmarks: BenchmarkDescriptor[]): Promise<void>;
  onStateChanged(): void;
  createWorker?: () => Worker;
  loadVirtualFiles?: () => Promise<Record<string, string>>;
}

export class EngineLoader {
  private readonly badge: HTMLSpanElement;
  private readonly createWorker: () => Worker;
  private readonly loadVirtualFiles: () => Promise<Record<string, string>>;
  private engineClient: EngineClient|null = null;
  private readyPromise: Promise<void>|null = null;
  private ready = false;
  private failed = false;
  private hasCatalogLoaded = false;

  constructor(private readonly options: EngineLoaderOptions) {
    this.badge = requireElement('engine-status-badge', HTMLSpanElement);
    this.createWorker = options.createWorker ?? createPyodideWorker;
    this.loadVirtualFiles =
        options.loadVirtualFiles ?? loadCrossbenchVirtualFiles;
  }

  get client(): EngineClient|null {
    return this.engineClient;
  }

  get isReady(): boolean {
    return this.ready;
  }

  get hasError(): boolean {
    return this.failed;
  }

  startWarmup(): void {
    this.readyPromise = this.warmUpInBackground();
    this.readyPromise.catch(() => {});
  }

  async ensureReady(): Promise<EngineClient> {
    if (!this.ready) {
      this.readyPromise ??= this.warmUpInBackground();
      await this.readyPromise;
    }
    if (!this.engineClient) {
      throw new Error('Pyodide worker is unavailable.');
    }
    return this.engineClient;
  }

  async loadStaticCliCatalog(): Promise<void> {
    try {
      const resp = await fetch(binAssetUrl('/bin/cli_catalog.json'));
      if (!resp.ok) {
        return;
      }
      const catalog = (await resp.json()) as CliCatalog;
      if (Array.isArray(catalog?.benchmarks) && catalog.benchmarks.length > 0) {
        this.hasCatalogLoaded = true;
        await this.options.onCatalogLoaded(catalog.benchmarks);
        this.options.onSystemLog(
            `Loaded Crossbench ${catalog.version} catalog (${
                catalog.benchmarks.length} benchmarks & CLI schemas).`,
            'success', 'system');
      }
    } catch {
      // Fall back to Pyodide runtime introspection once warmup finishes.
    }
  }

  private async warmUpInBackground(): Promise<void> {
    this.failed = false;
    this.options.onStateChanged();
    try {
      this.setBadge(
          'Engine: Loading…', 'warning', 'Loading Pyodide WebAssembly…');
      const client = new EngineClient(
          this.createWorker(), this.options.hostApi, this.options.onWorkerLog);
      this.engineClient = client;
      await client.start();

      this.setBadge(
          'Engine: Loading…', 'warning', 'Mounting Crossbench sources…');
      const virtualFiles = await this.loadVirtualFiles();
      await client.mountFiles(virtualFiles);

      try {
        const wprResp = await fetch(binAssetUrl('/bin/android/arm64/wpr'));
        if (wprResp.ok) {
          await client.mountBinaryFile(
              '/cache/webpagereplay/android/arm64/wpr',
              new Uint8Array(await wprResp.arrayBuffer()));
        }
      } catch {
        this.options.onSystemLog(
            'Android WPR binary not found at /bin/android/arm64/wpr.', 'warn',
            'system');
      }

      if (!this.hasCatalogLoaded) {
        this.setBadge('Engine: Loading…', 'warning', 'Introspecting CLI…');
        const catalog = await client.introspectCli();
        this.hasCatalogLoaded = true;
        await this.options.onCatalogLoaded(catalog.benchmarks);
      }

      this.ready = true;
      this.setBadge(
          'Engine: Ready', 'connected', 'Pyodide WebAssembly engine ready');
      this.options.onSystemLog(
          `Pyodide WebAssembly engine ready (${
              Object.keys(virtualFiles).length} Crossbench files mounted).`,
          'success', 'system');
    } catch (error) {
      this.failed = true;
      this.setBadge(
          'Engine: Error', 'expired',
          'Engine initialization failed (see console)');
      this.options.onSystemLog(
          `Background engine initialization failed: ${errorMessage(error)}`,
          'error', 'stderr');
      throw error;
    } finally {
      this.options.onStateChanged();
    }
  }

  private setBadge(
      label: string, variant: 'connected'|'warning'|'expired',
      detail: string): void {
    setStatusBadge(this.badge, label, variant);
    this.badge.title = detail;
  }
}
