// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Top-level composition root of the Crossbench Web Runner page.
 * Wires models, views, device session, host services, and Pyodide engine.
 */

import {GCS_READONLY_SCOPE, GIS_STORAGE_KEYS} from '../cloud/gis_auth';
import {DeviceLockRegistry} from '../device/device_locks';
import {WebAdbBridge} from '../device/webadb_bridge';
import {type BenchmarkDescriptor} from '../model/catalog';
import {chooseAvailableBrowser, type InstalledBrowserInfo, isBrowserRunnableOnDevice} from '../model/installed_browsers';
import {visibleLogText} from '../model/log_lines';
import {RunConfigModel} from '../model/run_config';
import {BenchmarkPickerView} from '../ui/benchmark_picker_view';
import {BrowserControlsView} from '../ui/browser_controls_view';
import {ConsoleController} from '../ui/console_ui';
import {bindDebugMenu} from '../ui/debug_menu';
import {requireElement, setVisible} from '../ui/dom';
import {FlagGridView} from '../ui/flag_grid_view';
import {GisAuthControlGroup} from '../ui/gis_auth_ui';
import {OverrideCountView} from '../ui/override_count_view';
import {QuickControlsView} from '../ui/quick_controls_view';
import {RecordingsController} from '../ui/recordings_ui';
import {ResultsController} from '../ui/results_ui';
import {bindRememberedSections} from '../ui/section_memory';
import {StoryPickerView} from '../ui/story_picker_view';
import {bindThemeSwitch} from '../ui/theme_switch';
import {bindUiModeSwitch} from '../ui/ui_mode';

import {BenchmarkRunner} from './benchmark_runner';
import {DeviceSession} from './device_session';
import {EngineLoader} from './engine_loader';
import {HostServices} from './host_services';
import {RunProgressTracker} from './run_progress_tracker';

const AUTH_STATUS_REFRESH_INTERVAL_MS = 30_000;
const APP_REVEAL_TIMEOUT_MS = 1500;

export interface WebRunnerAppDeps {
  webAdb?: WebAdbBridge;
  deviceLocks?: DeviceLockRegistry;
  createWorker?: () => Worker;
  loadVirtualFiles?: () => Promise<Record<string, string>>;
}

export class WebRunnerApp {
  private readonly appContainer: HTMLDivElement;
  private readonly deviceRunBar: HTMLDivElement;
  private readonly runConfirmBar: HTMLDivElement;
  private readonly runConfirmRemember: HTMLInputElement;
  private readonly runConfirmCancelBtn: HTMLButtonElement;
  private readonly runConfirmRunBtn: HTMLButtonElement;
  private readonly runButton: HTMLButtonElement;
  private readonly stopButton: HTMLButtonElement;

  private readonly consoleCtrl = new ConsoleController();
  private readonly runConfig = new RunConfigModel();
  private readonly progress: RunProgressTracker;
  private readonly recordings: RecordingsController;
  private readonly downloadAuthUi: GisAuthControlGroup;
  private readonly resultsCtrl: ResultsController;
  private readonly deviceSession: DeviceSession;
  private readonly engineLoader: EngineLoader;
  private readonly benchmarkRunner: BenchmarkRunner;
  private browserControlsView: BrowserControlsView|null = null;

  private benchmarkChangeDone: Promise<void> = Promise.resolve();
  private readonly teardowns: Array<() => void> = [];

  constructor(deps: WebRunnerAppDeps = {}) {
    const webAdb = deps.webAdb ?? new WebAdbBridge();
    const deviceLocks = deps.deviceLocks ?? new DeviceLockRegistry();

    this.appContainer = requireElement('app-container', HTMLDivElement);
    this.deviceRunBar = requireElement('device-run-bar', HTMLDivElement);
    this.runConfirmBar = requireElement('run-confirm', HTMLDivElement);
    this.runConfirmRemember =
        requireElement('run-confirm-remember', HTMLInputElement);
    this.runConfirmCancelBtn =
        requireElement('btn-run-confirm-cancel', HTMLButtonElement);
    this.runConfirmRunBtn =
        requireElement('btn-run-confirm-run', HTMLButtonElement);
    this.runButton = requireElement('btn-run-benchmark', HTMLButtonElement);
    this.stopButton = requireElement('btn-stop-benchmark', HTMLButtonElement);

    this.progress = new RunProgressTracker(
        (id, text) => this.consoleCtrl.updateEntryText(id, text));

    this.recordings = new RecordingsController({
      log: (text, level, stream) =>
          this.consoleCtrl.append(text, level, stream),
      isBenchmarkRunning: () => this.progress.isRunning,
      setRunProgress: (pct, label) => this.progress.setProgress(pct, label),
      refreshAuthUi: () => this.refreshAuthUi(),
      setSignInCovered: (covered) =>
          this.downloadAuthUi.setSignInCovered(covered),
      requiredArchives: () => this.runConfig.getRequiredArchives(),
    });

    this.downloadAuthUi = new GisAuthControlGroup({
      target: 'download',
      scope: GCS_READONLY_SCOPE,
      clusterId: 'download-auth-cluster',
      badgeId: 'auth-status-badge',
      renewBtnId: 'btn-gis-renew',
      signInBtnId: 'btn-gis-signin',
      signOutBtnId: 'btn-gis-signout',
      manualInputId: 'manual-token-input',
      saveManualBtnId: 'btn-save-manual-token',
      signInLabel: 'Sign in with Google',
      contextLabel: 'GCS download',
      popupContext: 'wpr',
      probeUrl: () => this.recordings.probeArchiveUrl(),
      onChanged: () => this.handleCredentialsChanged(),
      onSignOut: () => {
        this.recordings.clearAuthError();
        this.refreshAuthUi();
        void this.recordings.render();
      },
      onLog: (text, level, stream) =>
          this.consoleCtrl.append(text, level, stream),
    });

    const hostServices = new HostServices({
      adb: webAdb,
      loadGcsObject: (url) => this.recordings.bytesForWorker(url),
      readStdin: (prompt, timeoutMs) => this.progress.withStdinPrompt(
          () => this.consoleCtrl.requestInput(prompt, timeoutMs)),
      log: (text, level, stream) =>
          this.consoleCtrl.append(text, level, stream),
    });

    this.engineLoader = new EngineLoader({
      hostApi: hostServices,
      onWorkerLog: (msg, level, stream) => {
        const text = visibleLogText(msg);
        if (!text) {
          return;
        }
        this.progress.finishCountdown();
        this.progress.handleLogLine(text);
        const entryId =
            this.consoleCtrl.append(text, level || 'info', stream || 'stdout');
        this.progress.maybeStartCountdown(text, entryId);
      },
      onSystemLog: (text, level, stream) =>
          this.consoleCtrl.append(text, level, stream),
      onCatalogLoaded: async (benchmarks) => {
        this.runConfig.setCatalog(benchmarks);
        await this.benchmarkChangeDone;
      },
      onStateChanged: () => this.updateRunControls(),
      createWorker: deps.createWorker,
      loadVirtualFiles: deps.loadVirtualFiles,
    });

    this.resultsCtrl = new ResultsController(
        () => this.engineLoader.client,
        (msg, lvl, strm) => this.consoleCtrl.append(msg, lvl, strm),
        () => this.refreshAuthUi(),
    );

    this.deviceSession = new DeviceSession({
      webAdb,
      deviceLocks,
      log: (text, level, stream) =>
          this.consoleCtrl.append(text, level, stream),
      isBenchmarkRunning: () => this.progress.isRunning,
      onDisconnected: () => this.consoleCtrl.cancelPendingInput(),
      onStateChanged: () => this.updateRunControls(),
      onBrowsersChanged: (connected, browsers) =>
          this.handleDeviceBrowsersChanged(connected, browsers),
    });

    this.benchmarkRunner = new BenchmarkRunner({
      webAdb,
      deviceSession: this.deviceSession,
      engineLoader: this.engineLoader,
      runConfig: this.runConfig,
      recordings: this.recordings,
      resultsCtrl: this.resultsCtrl,
      consoleCtrl: this.consoleCtrl,
      progress: this.progress,
      onRunStateChanged: () => {
        this.deviceSession.updateUi();
        this.updateRunControls();
      },
    });

    this.runConfig.subscribe((change) => {
      this.setRunConfirmVisible(false);
      this.updateRunControls();
      void this.recordings.refresh();
      if (change.benchmarkChanged) {
        this.benchmarkChangeDone = this.handleActiveBenchmarkChanged(
            this.runConfig.getActiveBenchmark());
      }
    });
  }

  async init(): Promise<void> {
    this.consoleCtrl.bindDom();
    this.createRunConfigViews();
    this.resultsCtrl.bindDom();
    this.deviceSession.bindDom();
    bindRememberedSections();
    bindUiModeSwitch();
    bindThemeSwitch();
    bindDebugMenu();
    this.bindAuthAndArchiveDom();
    this.bindExecutionDom();

    this.refreshAuthUi();
    this.deviceSession.updateUi();
    this.updateRunControls();

    const deviceStateShown = this.deviceSession.watchDevicesHeldByOtherTabs();
    const catalogShown = this.engineLoader.loadStaticCliCatalog();
    void this.revealAppWhenSettled([deviceStateShown, catalogShown]);

    this.engineLoader.startWarmup();
  }

  dispose(): void {
    for (const teardown of this.teardowns.splice(0)) {
      teardown();
    }
    this.deviceSession.dispose();
    this.recordings.dispose();
    this.progress.finishCountdown();
  }

  private createRunConfigViews(): void {
    new BenchmarkPickerView(this.runConfig);
    this.browserControlsView = new BrowserControlsView(this.runConfig);
    new StoryPickerView(this.runConfig);
    new QuickControlsView(this.runConfig);
    new FlagGridView(this.runConfig);
    new OverrideCountView(this.runConfig);
  }

  private handleDeviceBrowsersChanged(
      connected: boolean,
      browsers: readonly InstalledBrowserInfo[]|null): void {
    if (connected && browsers) {
      const current = this.runConfig.getState().browser;
      const chosen = chooseAvailableBrowser(current, browsers);
      if (chosen && chosen !== current) {
        this.runConfig.setBrowser(chosen, 'installed', '');
      }
    }
    this.browserControlsView?.setDeviceBrowsers(connected, browsers);
    this.updateRunControls();
  }

  private bindAuthAndArchiveDom(): void {
    this.downloadAuthUi.bindDom();
    this.recordings.bindDom();

    const onStorage = (event: Event) => {
      const key = (event as StorageEvent).key;
      if (!key || key === GIS_STORAGE_KEYS.download ||
          key === GIS_STORAGE_KEYS.upload) {
        this.handleCredentialsChanged();
      }
    };
    window.addEventListener('storage', onStorage);
    this.teardowns.push(() => window.removeEventListener('storage', onStorage));

    const timer = window.setInterval(
        () => this.refreshAuthUi(), AUTH_STATUS_REFRESH_INTERVAL_MS);
    this.teardowns.push(() => window.clearInterval(timer));
  }

  private bindExecutionDom(): void {
    this.runButton.addEventListener('click', () => {
      if (this.runConfig.needsRunConfirmation()) {
        this.setRunConfirmVisible(true);
        return;
      }
      void this.benchmarkRunner.execute();
    });
    this.runConfirmCancelBtn.addEventListener('click', () => {
      this.setRunConfirmVisible(false);
    });
    this.runConfirmRunBtn.addEventListener('click', () => {
      if (this.runConfirmRemember.checked) {
        this.runConfig.stopAskingBeforeRuns();
      }
      this.setRunConfirmVisible(false);
      void this.benchmarkRunner.execute();
    });
    this.stopButton.addEventListener('click', () => {
      this.consoleCtrl.cancelPendingInput();
      const client = this.engineLoader.client;
      if (client) {
        client.interrupt();
        this.consoleCtrl.append(
            'Sent interrupt signal to running benchmark...', 'warn', 'system');
      }
    });
  }

  private async revealAppWhenSettled(pending: Array<Promise<unknown>>):
      Promise<void> {
    const timeout = new Promise<void>((resolve) => {
      window.setTimeout(resolve, APP_REVEAL_TIMEOUT_MS);
    });
    await Promise.race([Promise.allSettled(pending), timeout]);
    this.appContainer.classList.remove('app-pending');
  }

  private async handleActiveBenchmarkChanged(bench: BenchmarkDescriptor|null):
      Promise<void> {
    this.resultsCtrl.applySuggestedUploadBucket(
        bench?.defaultUploadBucket || '');
    await this.recordings.resetForBenchmarkChange();
  }

  private handleCredentialsChanged(): void {
    this.refreshAuthUi();
    this.recordings.onCredentialsChanged();
  }

  private refreshAuthUi(): void {
    this.downloadAuthUi.refresh();
    this.resultsCtrl.refreshUploadAuthUI();
    this.recordings.syncUi();
  }

  private setRunConfirmVisible(visible: boolean): void {
    this.deviceRunBar.classList.toggle('confirming', visible);
    setVisible(this.runConfirmBar, visible);
  }

  private updateRunControls(): void {
    const connected = this.deviceSession.isConnected;
    const engineReady = this.engineLoader.isReady;
    const engineError = this.engineLoader.hasError;
    if (!connected || !engineReady) {
      this.setRunConfirmVisible(false);
    }
    const running = this.progress.isRunning;
    this.browserControlsView?.setDisabled(running);
    this.progress.syncIdleEngineStatus(engineReady, engineError);

    const browserRunnable = connected &&
        isBrowserRunnableOnDevice(
                                this.runConfig.getState().browser,
                                this.deviceSession.installedBrowsers);
    const runnable = browserRunnable && engineReady && !engineError;

    setVisible(this.runButton, !running);
    this.runButton.disabled = !runnable;
    if (engineError) {
      this.runButton.textContent = 'Engine Error';
      this.runButton.title = 'Engine failed to initialize (see Live Console)';
    } else if (!engineReady) {
      this.runButton.textContent = 'Loading Engine…';
      this.runButton.title = 'Waiting for Engine: Ready before running';
    } else {
      this.runButton.textContent = 'Clear Data and Run Benchmark';
      if (!connected) {
        this.runButton.title = 'Connect an Android device above before running';
      } else if (!browserRunnable) {
        this.runButton.title =
            'Install Chrome or Chromium on the device, then reconnect';
      } else {
        this.runButton.title = '';
      }
    }
    setVisible(this.stopButton, running);
    this.stopButton.disabled = !running;
  }
}
