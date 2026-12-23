// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Orchestrates a single Crossbench run: browser package check & Milestone
 * resolution, OAuth + WPR recording preflight, worker execution, and result
 * batch collection.
 */

import {isGcsAuthError} from '../cloud/gcs_client';
import {GCS_READONLY_SCOPE, getEffectiveAccessToken, signInWithGooglePopup} from '../cloud/gis_auth';
import {type WebAdbBridge} from '../device/webadb_bridge';
import {formatBenchmarkVariantName, WEB_POWER_VERSION_FLAG} from '../model/benchmark_groups';
import {browserArgRequiresGcsDownload, isAndroidPackageListed, latestInstallFallback, resolveLatestBrowserSpec} from '../model/browser_spec';
import {missingBrowserHint} from '../model/log_lines';
import {formatWorkerDeviceId} from '../model/results_format';
import {type ResultBatchOptions} from '../model/results_history';
import {type RunConfigModel} from '../model/run_config';
import {type ConsoleController} from '../ui/console_ui';
import {type RecordingsController} from '../ui/recordings_ui';
import {type ResultsController} from '../ui/results_ui';
import {errorMessage} from '../util/errors';

import {decodeShellBytes, type DeviceSession} from './device_session';
import {type EngineClient} from './engine_client';
import {type EngineLoader} from './engine_loader';
import {type RunProgressTracker} from './run_progress_tracker';

export interface BenchmarkRunnerDeps {
  webAdb: WebAdbBridge;
  deviceSession: DeviceSession;
  engineLoader: EngineLoader;
  runConfig: RunConfigModel;
  recordings: RecordingsController;
  resultsCtrl: ResultsController;
  consoleCtrl: ConsoleController;
  progress: RunProgressTracker;
  onRunStateChanged: () => void;
}

export class BenchmarkRunner {
  private isCheckingBrowser = false;

  constructor(private readonly deps: BenchmarkRunnerDeps) {}

  async execute(): Promise<void> {
    const {
      deviceSession,
      engineLoader,
      runConfig,
      recordings,
      resultsCtrl,
      consoleCtrl,
      progress,
    } = this.deps;

    if (!deviceSession.isConnected) {
      consoleCtrl.append(
          'Connect an Android device over WebUSB before running.', 'error',
          'system');
      return;
    }

    if (this.isCheckingBrowser) {
      return;
    }
    this.isCheckingBrowser = true;
    let browserOverride: string|null = null;
    try {
      browserOverride = await this.browserOverrideForRun();
    } catch (error) {
      consoleCtrl.append(errorMessage(error), 'error', 'system');
      return;
    } finally {
      this.isCheckingBrowser = false;
    }

    const args = runConfig.getBenchmarkArgs(browserOverride ?? undefined);
    if (args.length === 0) {
      consoleCtrl.append('No benchmark specified.', 'error', 'system');
      return;
    }

    const needsWprSignIn = recordings.needsSignInToDownload();
    const needsBrowserDownload = browserArgRequiresGcsDownload(
        browserOverride ?? runConfig.getState().browser);
    const needsRunTimeOAuth = needsWprSignIn || needsBrowserDownload;
    const probeUrl =
        needsWprSignIn ? recordings.probeArchiveUrl() ?? undefined : undefined;
    const initialSignIn = needsRunTimeOAuth && !getEffectiveAccessToken() ?
        signInWithGooglePopup({
          scope: GCS_READONLY_SCOPE,
          context: needsWprSignIn ? 'wpr' : undefined,
          probeUrl,
        }) :
        null;

    const startedAt = new Date();
    const activeBench = runConfig.getActiveBenchmark();
    const versionFlag = runConfig.getState().flagValues[WEB_POWER_VERSION_FLAG];
    const variantName = formatBenchmarkVariantName(
        activeBench, typeof versionFlag === 'string' ? versionFlag : undefined);
    const benchmarkName = variantName || args[0] || 'benchmark';
    const deviceName = deviceSession.connectedDeviceName;
    const deviceSerial = deviceSession.serial;
    const batchOptions: ResultBatchOptions = {
      benchmarkName,
      startedAt,
      deviceName,
      deviceSerial,
    };

    recordings.clearAuthError();
    progress.beginRun();
    resultsCtrl.beginNewRun();
    let previousRunDir: string|null = null;
    let client: EngineClient|null = engineLoader.client;
    this.deps.onRunStateChanged();

    try {
      await recordings.ensureBeforeRun(initialSignIn);

      if (!engineLoader.isReady) {
        progress.setProgress(1, 'Waiting for Pyodide engine warmup...');
      }
      client = await engineLoader.ensureReady();

      await client.setDeviceId(
          formatWorkerDeviceId(deviceName, deviceSerial, startedAt));

      previousRunDir = await this.latestRunDir(client);
      progress.setProgress(2, `Running: ./cb.py ${args.join(' ')}`);
      consoleCtrl.append(
          `>>> Executing: ./cb.py ${args.join(' ')}`, 'info', 'system');

      const outcome = await client.runBenchmark(args);
      progress.finishCountdown();
      if (outcome === 'INTERRUPTED') {
        progress.setProgress(0, 'Interrupted by user');
        consoleCtrl.append(
            'Benchmark execution interrupted.', 'warn', 'system');
      } else {
        progress.setProgress(100, 'Completed');
        consoleCtrl.append(
            'Benchmark completed successfully.', 'success', 'system');
      }
      await this.renderNewResultsSummary(client, previousRunDir, batchOptions);
    } catch (error) {
      progress.finishCountdown();
      progress.setProgress(
          0,
          isGcsAuthError(error) ? 'Authorization failed (see banner above)' :
                                  'Failed (see console)');
      const message = errorMessage(error);
      consoleCtrl.append(message, 'error', 'stderr');
      const hint = missingBrowserHint(message);
      if (hint) {
        consoleCtrl.append(hint, 'warn', 'system');
      }
      if (client &&
          await this.renderNewResultsSummary(
              client, previousRunDir, {...batchOptions, failed: true})) {
        consoleCtrl.append(
            'The logs and any partial results of the failed run can be ' +
                'downloaded below.',
            'info', 'system');
      }
    } finally {
      consoleCtrl.cancelPendingInput();
      resultsCtrl.finishRun();
      progress.endRun();
      this.deps.onRunStateChanged();
    }
  }

  private async latestBrowserIfMissing(): Promise<string|null> {
    const fallback =
        latestInstallFallback(this.deps.runConfig.getState().browser);
    if (!fallback) {
      return null;
    }
    let listing = '';
    try {
      listing = decodeShellBytes(await this.deps.webAdb.shell(
          `pm list packages ${fallback.androidPackage}`));
    } catch {
      return null;
    }
    if (isAndroidPackageListed(listing, fallback.androidPackage)) {
      return null;
    }
    this.deps.consoleCtrl.append(
        `${fallback.name} is not installed on this device; ` +
            'downloading and installing its latest build.',
        'info', 'system');
    return fallback.latestSpec;
  }

  private async browserOverrideForRun(): Promise<string|null> {
    const selected = this.deps.runConfig.getState().browser;
    const wanted = (await this.latestBrowserIfMissing()) ?? selected;
    const resolved = await resolveLatestBrowserSpec(wanted);
    if (resolved !== wanted) {
      this.deps.consoleCtrl.append(
          `Resolved ${wanted} to ${resolved}.`, 'info', 'system');
    }
    return resolved === selected ? null : resolved;
  }

  private async latestRunDir(client: EngineClient): Promise<string> {
    try {
      return (await client.getResultsSummary()).runDir;
    } catch {
      return '';
    }
  }

  private async renderNewResultsSummary(
      client: EngineClient, previousRunDir: string|null,
      batchOptions: ResultBatchOptions): Promise<boolean> {
    if (previousRunDir === null) {
      return false;
    }
    try {
      const summary = await client.getResultsSummary();
      if (!summary.runDir || summary.runDir === previousRunDir) {
        return false;
      }
      this.deps.resultsCtrl.renderSummary(summary, batchOptions);
      return true;
    } catch {
      return false;
    }
  }
}
