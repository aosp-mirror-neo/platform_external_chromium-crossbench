// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The page as a whole: `WebRunnerApp` on the real `index.html`, driven
 * through its buttons, with a scripted engine and a fake device.
 */

import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';

import {WebRunnerApp} from '../../src/app/web_runner_app';
import * as gcsClient from '../../src/cloud/gcs_client';
import * as gisAuth from '../../src/cloud/gis_auth';
import {DeviceLockRegistry} from '../../src/device/device_locks';
import {type CliCatalog} from '../../src/model/catalog';
import {createFakeWebAdb, FakeEngineWorker, type FakeWebAdb, loadIndexHtmlBody, makeBenchmarkDescriptor, makeFlag, settle} from '../support/app_harness';

const RECORDING_URL =
    'gs://chrome-partner-loadline/archive_phone_20260331.wprgo';

const CATALOG: CliCatalog = {
  version: 'test',
  benchmarks: [
    makeBenchmarkDescriptor('loadline2-phone', {
      stories: ['amazon_product', 'cnn_article'],
      defaultStories: ['amazon_product', 'cnn_article'],
      archives: [{url: RECORDING_URL, label: 'loadline2-phone'}],
      defaultRepetitions: 50,
    }),
    // A benchmark that needs no recording and no sign-in.
    makeBenchmarkDescriptor('jetstream_3.0'),
  ],
};

const byId = <T extends HTMLElement = HTMLElement>(id: string) =>
    document.getElementById(id) as T;
const isShown = (id: string) => !byId(id).hidden;
const consoleText = () => byId('console-output')?.textContent ?? '';

function clickButtonWithText(containerId: string, text: string): void {
  const button = Array.from(byId(containerId).querySelectorAll('button'))
                     .find((candidate) => candidate.textContent === text);
  expect(button, `button "${text}" in #${containerId}`).toBeDefined();
  button!.click();
}

const SESSION: gisAuth.GisAuthSession = {
  accessToken: 'token',
  tokenType: 'Bearer',
  expiresAt: 0,
  scope: gisAuth.GCS_READONLY_SCOPE,
  email: 'user@example.com',
};

/** Signs the page's Google session in, as a completed popup would. */
function storeSession(): gisAuth.GisAuthSession {
  const session = {...SESSION, expiresAt: Date.now() + 3600_000};
  gisAuth.setStoredSession(session);
  return session;
}

/**
 * Replaces the IndexedDB archive cache and the Cloud Storage download with
 * in-memory stand-ins. Downloads fail for URLs in `failingUrls`.
 */
function fakeArchiveStore() {
  const cache = new Map<string, gcsClient.CachedGcsArchive>();
  const failingUrls = new Set<string>();
  vi.spyOn(gcsClient, 'getCachedGcsArchive')
      .mockImplementation(async (url) => cache.get(url) ?? null);
  vi.spyOn(gcsClient, 'deleteCachedGcsArchive')
      .mockImplementation(async (url) => {
        cache.delete(url);
      });
  const download =
      vi.spyOn(gcsClient, 'downloadGcsArchive')
          .mockImplementation(async (url) => {
            if (failingUrls.has(url)) {
              throw new Error(`GCS download failed (500) for ${url}`);
            }
            const archive = {
              url,
              filename: url.split('/').pop() ?? '',
              md5Hash: 'md5',
              size: 3,
              data: new Uint8Array([1, 2, 3]),
            } as gcsClient.CachedGcsArchive;
            cache.set(url, archive);
            return archive;
          });
  return {cache, failingUrls, download};
}

describe('Web Runner page', () => {
  let worker: FakeEngineWorker;
  let device: FakeWebAdb;
  let app: WebRunnerApp|null = null;

  async function startApp(): Promise<void> {
    app = new WebRunnerApp({
      webAdb: device.bridge,
      deviceLocks: new DeviceLockRegistry(null),
      createWorker: () => worker as unknown as Worker,
      loadVirtualFiles: async () => ({'/crossbench/__init__.py': ''}),
    });
    await app.init();
    await settle();
  }

  async function connectDevice(): Promise<void> {
    byId('btn-connect').click();
    await settle();
  }

  /** Whether the browser would ask before closing or reloading the page. */
  function asksBeforeLeaving(): boolean {
    const event = new Event('beforeunload', {cancelable: true});
    window.dispatchEvent(event);
    return event.defaultPrevented;
  }

  /** Presses Run and acknowledges that it wipes the browser's data. */
  function pressRun(): void {
    byId('btn-run-benchmark').click();
    byId('btn-run-confirm-run').click();
  }

  async function selectJetStream(): Promise<void> {
    byId('benchmark-suite-tabs')
        .querySelector<HTMLElement>('[data-suite-select="jetstream"]')!.click();
    await settle();
  }

  beforeEach(() => {
    localStorage.clear();
    gisAuth.clearAllAuthTokens();
    loadIndexHtmlBody();
    worker = new FakeEngineWorker(CATALOG);
    device = createFakeWebAdb();
    // The page fetches its prebuilt catalog; other assets are absent.
    vi.stubGlobal('fetch', vi.fn(async (url: string) => {
      if (String(url).includes('cli_catalog.json')) {
        return new Response(JSON.stringify(CATALOG), {status: 200});
      }
      return new Response('', {status: 404});
    }));
  });

  afterEach(() => {
    // Otherwise this app's timers would keep acting on the next test's page.
    app?.dispose();
    app = null;
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('greets a first-time visitor calmly, with one thing to do', async () => {
    await startApp();

    // The default benchmark is selected and the engine is ready.
    expect(byId<HTMLInputElement>('cli-command-input').value)
        .toMatch(/^loadline2-phone /);
    expect(byId('engine-status-badge').textContent).toBe('Engine: Ready');

    // Story Configuration's subsections start collapsed. The recordings
    // subsection header offers the sign-in the recording needs, with no
    // duplicate button beside it and nothing shown as an error.
    expect(byId('quick-stories-wrap').hasAttribute('open')).toBe(false);
    const recordings = byId('archive-details-drawer');
    expect(recordings.classList.contains('tone-info')).toBe(true);
    expect(recordings.classList.contains('tone-error')).toBe(false);
    expect(recordings.hasAttribute('open')).toBe(false);
    expect(isShown('archive-error-box')).toBe(false);
    expect(isShown('btn-cache-all-archives')).toBe(true);
    expect(byId('btn-cache-all-archives').textContent)
        .toBe('Sign in & Download');
    expect(isShown('btn-gis-signin')).toBe(false);

    // Device & Run shows the five browser slots muted in place until connected.
    expect(document.querySelector('.step-num')).toBeNull();
    expect(isShown('browser-pills')).toBe(true);
    const initialPills =
        Array.from(byId('browser-pills').querySelectorAll('button'));
    expect(initialPills.length).toBe(5);
    expect(initialPills.every((b) => b.disabled)).toBe(true);
    expect(byId('connection-status').textContent).toBe('Device: disconnected');
    expect(byId<HTMLButtonElement>('btn-run-benchmark').disabled).toBe(true);
  });

  it('signs in from the collapsed recordings subsection and downloads',
     async () => {
       const {cache} = fakeArchiveStore();
       // The first sign-in is abandoned; the second one succeeds when the
       // test lets it.
       let finishSignIn: () => void = () => {};
       const signIn =
           vi.spyOn(gisAuth, 'signInWithGooglePopup')
               .mockRejectedValueOnce(
                   new Error('Sign-in window was closed before completing.'))
               .mockImplementationOnce(() => new Promise((resolve) => {
                                         finishSignIn = () =>
                                             resolve(storeSession());
                                       }));
       await startApp();
       const signInButton = byId('btn-cache-all-archives');
       const errorBox = byId('archive-error-box');

       signInButton.click();
       await settle();
       expect(signIn).toHaveBeenCalledTimes(1);
       expect(isShown('archive-error-box')).toBe(true);
       expect(errorBox.textContent).toContain('closed before completing');
       // Clicking the summary button must not expand the subsection.
       expect(byId('archive-details-drawer').hasAttribute('open')).toBe(false);

       // Trying again clears the stale error at once, while the sign-in
       // window is still open.
       signInButton.click();
       await settle();
       expect(signIn).toHaveBeenCalledTimes(2);
       expect(isShown('archive-error-box')).toBe(false);

       finishSignIn();
       await settle(10);

       // Done: the recordings subsection reports 1/1 cached and shows the
       // signed-in account, without drawing attention to itself.
       expect(cache.has(RECORDING_URL)).toBe(true);
       expect(isShown('btn-cache-all-archives')).toBe(false);
       const pill = byId('archive-summary-badge');
       expect(isShown('archive-summary-badge')).toBe(true);
       expect(pill.textContent).toBe('1/1 cached');
       expect(pill.classList.contains('connected')).toBe(false);
       expect(byId('archive-drawer-title').textContent).toBe('WPR archives');
       expect(byId('auth-status-badge').classList.contains('connected'))
           .toBe(false);
       expect(byId('archive-details-drawer').classList.contains('tone-ready'))
           .toBe(true);
       expect(byId('auth-status-badge').textContent)
           .toContain('user@example.com');
       expect(isShown('btn-gis-signout')).toBe(true);
       expect(isShown('btn-gis-signin')).toBe(false);
       expect(isShown('archive-error-box')).toBe(false);
     });

  it('downloads recordings on its own for a signed-in visitor', async () => {
    const {cache, download} = fakeArchiveStore();
    storeSession();
    await startApp();
    // The automatic download starts shortly after the page settles.
    await vi.waitFor(() => expect(cache.has(RECORDING_URL)).toBe(true), 5000);
    await settle();

    expect(download).toHaveBeenCalledTimes(1);
    expect(byId('archive-summary-badge').textContent).toBe('1/1 cached');
    expect(isShown('btn-cache-all-archives')).toBe(false);
  });

  it('lets a cached recording be evicted and fetched again', async () => {
    const {cache, download} = fakeArchiveStore();
    storeSession();
    await startApp();
    await vi.waitFor(() => expect(cache.has(RECORDING_URL)).toBe(true), 5000);
    await settle();

    clickButtonWithText('archive-checklist', 'Evict');
    await settle();
    expect(cache.has(RECORDING_URL)).toBe(false);
    // Evicting is deliberate, so nothing is re-downloaded behind the
    // user's back, and a missing recording is not an error.
    const pill = byId('archive-summary-badge');
    expect(pill.textContent).toBe('0/1 cached');
    expect(pill.classList.contains('info')).toBe(true);
    expect(byId('archive-checklist').textContent)
        .toContain('Not cached (downloads on Run)');
    expect(download).toHaveBeenCalledTimes(1);

    // The row offers the download where Evict was; the header has no button.
    expect(isShown('btn-cache-all-archives')).toBe(false);
    clickButtonWithText('archive-checklist', 'Download');
    await settle(10);
    expect(cache.has(RECORDING_URL)).toBe(true);
    expect(download).toHaveBeenCalledTimes(2);
    expect(pill.textContent).toBe('1/1 cached');
    expect(byId('archive-checklist').textContent).toContain('Evict');
  });

  it('shows a failed download in red, opened, with a retry', async () => {
    const {cache, failingUrls} = fakeArchiveStore();
    failingUrls.add(RECORDING_URL);
    storeSession();
    await startApp();
    await vi.waitFor(
        () => expect(isShown('archive-error-box')).toBe(true), 5000);
    await settle();

    // A real failure is the one state that is red and opens the subsection.
    const recordings = byId('archive-details-drawer');
    expect(recordings.classList.contains('tone-error')).toBe(true);
    expect(recordings.hasAttribute('open')).toBe(true);
    expect(byId('archive-error-box').textContent).toContain('500');
    const retry = byId('btn-cache-all-archives');
    expect(retry.textContent).toBe('Retry Download');

    failingUrls.clear();
    retry.click();
    await settle(10);
    expect(cache.has(RECORDING_URL)).toBe(true);
    expect(isShown('archive-error-box')).toBe(false);
    expect(recordings.classList.contains('tone-ready')).toBe(true);
    // The subsection the page opened by itself closes again.
    expect(recordings.hasAttribute('open')).toBe(false);
  });

  it('lists a custom recording added by the user', async () => {
    const {cache} = fakeArchiveStore();
    storeSession();
    await startApp();
    await selectJetStream();
    expect(byId('archive-checklist').textContent)
        .toContain('runs directly without pre-recorded');

    byId<HTMLInputElement>('custom-archive-input').value =
        'gs://my-bucket/custom.wprgo';
    byId('btn-add-custom-archive').click();
    await vi.waitFor(
        () => expect(cache.has('gs://my-bucket/custom.wprgo')).toBe(true),
        5000);
    await settle();

    expect(byId('archive-checklist').textContent)
        .toContain('gs://my-bucket/custom.wprgo');
    expect(byId<HTMLInputElement>('custom-archive-input').value).toBe('');
    expect(byId('archive-summary-badge').textContent).toBe('1/1 cached');
  });

  it('downloads a missing recording as part of the run', async () => {
    const {cache, download} = fakeArchiveStore();
    storeSession();
    await startApp();
    await vi.waitFor(() => expect(cache.has(RECORDING_URL)).toBe(true), 5000);
    await settle();
    clickButtonWithText('archive-checklist', 'Evict');
    await settle();
    await connectDevice();

    pressRun();
    await settle(10);

    // The run fetched the recording first, then started the benchmark.
    expect(download).toHaveBeenCalledTimes(2);
    expect(cache.has(RECORDING_URL)).toBe(true);
    expect(consoleText()).toContain('Downloading WPR archive (1/1)');
    expect(worker.benchmarkRuns.length).toBe(1);
    expect(worker.benchmarkRuns[0][0]).toBe('loadline2-phone');
    expect(byId('run-progress-status').textContent).toBe('Completed');
  });

  it('skips WPR sign-in and archive download when --network=live is set',
     async () => {
       const {download} = fakeArchiveStore();
       const signIn = vi.spyOn(gisAuth, 'signInWithGooglePopup')
                          .mockResolvedValue(storeSession());
       gisAuth.clearAllAuthTokens();
       await startApp();
       expect(isShown('wpr-access-notice')).toBe(true);
       expect(isShown('btn-cache-all-archives')).toBe(true);

       const cli = byId<HTMLInputElement>('cli-command-input');
       cli.value = 'loadline2-phone --browser cdp:chrome --network=live';
       cli.dispatchEvent(new Event('input'));
       await settle();

       expect(isShown('wpr-access-notice')).toBe(false);
       expect(isShown('btn-cache-all-archives')).toBe(false);

       await connectDevice();
       pressRun();
       await settle(10);

       expect(signIn).not.toHaveBeenCalled();
       expect(download).not.toHaveBeenCalled();
       expect(worker.benchmarkRuns).toEqual([[
         'loadline2-phone',
         '--browser',
         'cdp:chrome',
         '--network=live',
       ]]);
       expect(byId('run-progress-status').textContent).toBe('Completed');

       // Removing --network=live restores the sign-in notice.
       cli.value = 'loadline2-phone --browser cdp:chrome';
       cli.dispatchEvent(new Event('input'));
       await settle();
       expect(isShown('wpr-access-notice')).toBe(true);
     });

  it('discovers installed browser versions on connect and auto-selects an ' +
         'available channel',
     async () => {
       device.installedPackages = ['com.chrome.canary'];
       device.installedVersions = {'com.chrome.canary': '157.0.8103.0'};
       await startApp();
       await selectJetStream();

       const pillButtons = () => Array.from(
           byId('browser-pills').querySelectorAll<HTMLButtonElement>('button'));
       expect(isShown('browser-pills')).toBe(true);
       expect(byId('browser-pills').classList.contains('unprobed')).toBe(true);
       expect(pillButtons().length).toBe(5);
       expect(pillButtons().every((b) => b.disabled)).toBe(true);

       // Connecting discovers Canary (since Stable is absent) and reveals it.
       await connectDevice();
       expect(byId('browser-pills').classList.contains('unprobed')).toBe(false);
       expect(isShown('browser-pills')).toBe(true);
       expect(byId<HTMLInputElement>('cli-command-input').value)
           .toContain('--browser cdp:chrome-canary');

       const canaryPill = () => pillButtons().find(
           (b) => b.dataset.browser === 'cdp:chrome-canary')!;
       const betaPill = () =>
           pillButtons().find((b) => b.dataset.browser === 'cdp:chrome-beta')!;
       expect(canaryPill().textContent).toContain('157.0.8103.0');
       expect(canaryPill().classList.contains('selected')).toBe(true);
       expect(betaPill().disabled).toBe(true);
       expect(betaPill().textContent).toContain('Not installed');

       // Reconnecting after installing Beta on the phone picks up Beta.
       byId('btn-disconnect').click();
       await settle();
       device.installedPackages = ['com.chrome.beta', 'com.chrome.canary'];
       device.installedVersions = {
         'com.chrome.beta': '156.0.7103.25',
         'com.chrome.canary': '157.0.8103.0',
       };
       await connectDevice();
       expect(betaPill().disabled).toBe(false);
       expect(betaPill().textContent).toContain('156.0.7103.25');

       // Clicking Beta switches the command line.
       betaPill().click();
       pressRun();
       await settle();
       expect(worker.benchmarkRuns).toEqual([[
         'jetstream_3.0',
         '--browser',
         'cdp:chrome-beta',
       ]]);

       // Connecting a device with zero browsers installed keeps Run disabled.
       byId('btn-disconnect').click();
       await settle();
       device.installedPackages = [];
       await connectDevice();
       expect(pillButtons().every((b) => b.disabled)).toBe(true);
       expect(byId<HTMLButtonElement>('btn-run-benchmark').disabled).toBe(true);
     });

  it('connects a device and runs a benchmark to completion', async () => {
    worker.holdRun = true;
    worker.runLogLines = ['RUN 1/2', 'RUN 2/2'];
    worker.summary = {
      runDir: '',
      tables: [{
        title: 'Benchmark Score',
        filename: 'benchmark_score.csv',
        csvText: 'Metric,chrome\nScore,123\n',
      }],
      stories: [],
    };
    await startApp();
    await selectJetStream();

    await connectDevice();
    expect(byId('connection-status').textContent).toBe('Device: connected');
    expect(byId('device-info').textContent).toContain('Pixel Test');
    const runButton = byId<HTMLButtonElement>('btn-run-benchmark');
    expect(runButton.disabled).toBe(false);

    // Run first asks, in place of the bar.
    runButton.click();
    expect(isShown('run-confirm')).toBe(true);
    expect(worker.benchmarkRuns.length).toBe(0);
    byId('btn-run-confirm-cancel').click();
    expect(isShown('run-confirm')).toBe(false);
    expect(worker.benchmarkRuns.length).toBe(0);

    pressRun();
    expect(isShown('run-confirm')).toBe(false);
    await settle();

    // While running: Interrupt replaces Run, the progress row pulses, and
    // the page warns against being closed.
    const progressRow = byId('run-progress-row');
    expect(isShown('btn-stop-benchmark')).toBe(true);
    expect(isShown('btn-run-benchmark')).toBe(false);
    expect(progressRow.classList.contains('is-running')).toBe(true);
    expect(progressRow.title).toContain('avoid touching the device');
    expect(isShown('running-warning-banner')).toBe(true);
    expect(asksBeforeLeaving()).toBe(true);
    expect(byId('run-progress-status').textContent).toContain('2 of 2');

    // The engine was given the command line the page shows.
    expect(worker.benchmarkRuns).toEqual([[
      'jetstream_3.0',
      '--browser',
      'cdp:chrome',
    ]]);
    expect(consoleText())
        .toContain('>>> Executing: ./cb.py jetstream_3.0 --browser cdp:chrome');

    worker.releaseRun();
    await settle();

    expect(progressRow.classList.contains('is-running')).toBe(false);
    expect(isShown('running-warning-banner')).toBe(false);
    expect(asksBeforeLeaving()).toBe(false);
    expect(byId('run-progress-status').textContent).toBe('Completed');
    expect(isShown('btn-run-benchmark')).toBe(true);
    expect(consoleText()).toContain('Benchmark completed successfully.');
    expect(isShown('results-card')).toBe(true);
    expect(byId('results-card').textContent).toContain('Score');
  });

  it('offers one-click reconnection to a device used before', async () => {
    device.knownSerials = ['FAKE0001'];
    await startApp();
    await connectDevice();
    expect(byId('connection-status').textContent).toBe('Device: connected');
    expect(isShown('btn-connect')).toBe(false);
    expect(isShown('btn-disconnect')).toBe(true);

    byId('btn-disconnect').click();
    await settle();
    expect(byId('connection-status').textContent).toBe('Device: disconnected');
    expect(byId<HTMLButtonElement>('btn-run-benchmark').disabled).toBe(true);
    // The device is remembered, so it gets its own button; the chooser
    // stays available for a different one.
    expect(byId('btn-connect').textContent).toBe('Choose another device…');

    clickButtonWithText('reconnect-buttons', 'Reconnect FAKE0001');
    await settle();
    expect(byId('connection-status').textContent).toBe('Device: connected');
    expect(byId('reconnect-buttons').childElementCount).toBe(0);
  });

  it('notices a device that is unplugged', async () => {
    await startApp();
    await selectJetStream();
    await connectDevice();
    expect(byId<HTMLButtonElement>('btn-run-benchmark').disabled).toBe(false);

    device.unplug();
    await settle();

    expect(byId('connection-status').textContent).toBe('Device: disconnected');
    expect(byId<HTMLButtonElement>('btn-run-benchmark').disabled).toBe(true);
    expect(consoleText()).toContain('The Android device was disconnected.');
  });

  it('explains a run that fails on a missing browser', async () => {
    worker.runOutcome = new Error(
        'ERROR (ValueError): Package \'com.chrome.beta\' is not installed ' +
        'on adb(device_id=\'FAKE0001\')');
    await startApp();
    await selectJetStream();
    await connectDevice();

    pressRun();
    await settle();

    expect(byId('run-progress-status').textContent)
        .toBe('Failed (see console)');
    expect(consoleText()).toContain('is not installed on adb');
    expect(consoleText())
        .toContain('Pick a browser that is already on the device.');
    expect(byId('run-progress-row').classList.contains('is-running'))
        .toBe(false);
  });

  it('asks before a run on any browser, and stops for all once told to',
     async () => {
       device.installedPackages = ['com.android.chrome', 'com.chrome.canary'];
       await startApp();
       await selectJetStream();
       await connectDevice();
       const pill = (browser: string) =>
           byId('browser-pills')
               .querySelector<HTMLButtonElement>(
                   `button[data-browser="${browser}"]`)!;

       // Canary asks, just as Stable does.
       pill('cdp:chrome-canary').click();
       byId('btn-run-benchmark').click();
       expect(isShown('run-confirm')).toBe(true);
       expect(worker.benchmarkRuns.length).toBe(0);

       byId<HTMLInputElement>('run-confirm-remember').checked = true;
       byId('btn-run-confirm-run').click();
       await settle();
       expect(worker.benchmarkRuns.length).toBe(1);

       // "Don't ask again" on Canary also covers Stable.
       pill('cdp:chrome').click();
       byId('btn-run-benchmark').click();
       expect(isShown('run-confirm')).toBe(false);
       await settle();
       expect(worker.benchmarkRuns.length).toBe(2);
     });

  it('reports an interrupted run without calling it a failure', async () => {
    worker.holdRun = true;
    worker.runOutcome = 'INTERRUPTED';
    await startApp();
    await selectJetStream();
    await connectDevice();

    pressRun();
    await settle();
    byId('btn-stop-benchmark').click();
    expect(consoleText()).toContain('Sent interrupt signal');
    worker.releaseRun();
    await settle();

    expect(byId('run-progress-status').textContent).toBe('Interrupted by user');
    expect(consoleText()).toContain('Benchmark execution interrupted.');
    expect(consoleText()).not.toContain('completed successfully');
  });

  it('keeps the Run button disabled and explains why until Engine: Ready',
     async () => {
       let finishMounting!: (files: Record<string, string>) => void;
       app = new WebRunnerApp({
         webAdb: device.bridge,
         deviceLocks: new DeviceLockRegistry(null),
         createWorker: () => worker as unknown as Worker,
         loadVirtualFiles: () => new Promise((resolve) => {
           finishMounting = resolve;
         }),
       });
       await app.init();
       await settle();
       await selectJetStream();
       await connectDevice();

       // Even with a connected device and installed Chrome, Run cannot be
       // clicked while the engine is still loading, and says why.
       const runButton = byId<HTMLButtonElement>('btn-run-benchmark');
       expect(byId('engine-status-badge').textContent).toBe('Engine: Loading…');
       expect(runButton.disabled).toBe(true);
       expect(runButton.textContent).toBe('Loading Engine…');
       expect(runButton.title).toContain('Engine: Ready');
       expect(byId('run-progress-status').textContent)
           .toBe('Waiting for Engine: Ready…');

       runButton.click();
       expect(isShown('run-confirm')).toBe(false);
       expect(worker.benchmarkRuns.length).toBe(0);

       // Once warmup finishes, the button unlocks and restores its label.
       finishMounting({'/crossbench/__init__.py': ''});
       await settle(10);

       expect(byId('engine-status-badge').textContent).toBe('Engine: Ready');
       expect(runButton.disabled).toBe(false);
       expect(runButton.textContent).toBe('Clear Data and Run Benchmark');
       expect(runButton.title).toBe('');
       expect(byId('run-progress-status').textContent).toBe('Ready');
     });

  it('switches visual themes dynamically from the footer Debug menu',
     async () => {
       await startApp();
       expect(byId('app-container').getAttribute('data-theme')).toBe('classic');

       byId('theme-switch')
           .querySelector<HTMLElement>('[data-theme="workbench"]')!.click();
       expect(byId('app-container').getAttribute('data-theme'))
           .toBe('workbench');
       expect(document.documentElement.getAttribute('data-theme'))
           .toBe('workbench');

       byId('theme-switch')
           .querySelector<HTMLElement>('[data-theme="tonal"]')!.click();
       expect(byId('app-container').getAttribute('data-theme')).toBe('tonal');
     });

  it('guides a first-time Basic-mode visitor to request WPR access and sign ' +
         'in',
     async () => {
       const {cache} = fakeArchiveStore();
       const signIn = vi.spyOn(gisAuth, 'signInWithGooglePopup')
                          .mockImplementation(async () => storeSession());
       await startApp();

       // Before signing in or connecting a device, Basic mode shows the WPR
       // access notice with the one-time form link inside Device & Run.
       expect(isShown('wpr-access-notice')).toBe(true);
       const formLink = byId('wpr-access-notice').querySelector('a');
       expect(formLink?.getAttribute('href'))
           .toBe(gcsClient.PARTNER_LOADLINE_ACCESS_FORM_URL);

       // Switching to a benchmark without WPR recordings hides the notice.
       await selectJetStream();
       expect(isShown('wpr-access-notice')).toBe(false);

       // Back on LoadLine 2, clicking Sign in & Download opens the WPR popup
       // with the archive probe URL, caches the recording, and hides the
       // notice.
       byId('benchmark-suite-tabs')
           .querySelector<HTMLElement>(
               '[data-suite-select="loadline"]')!.click();
       await settle();
       expect(isShown('wpr-access-notice')).toBe(true);

       byId('btn-basic-signin-download').click();
       await settle(10);
       expect(signIn).toHaveBeenCalledWith({
         scope: gisAuth.GCS_READONLY_SCOPE,
         context: 'wpr',
         probeUrl: RECORDING_URL,
       });
       expect(cache.has(RECORDING_URL)).toBe(true);
       expect(isShown('wpr-access-notice')).toBe(false);
     });

  it('lets a Basic-mode user recover from a wrong-account 403 by switching ' +
         'Google accounts',
     async () => {
       const cache = new Map<string, gcsClient.CachedGcsArchive>();
       vi.spyOn(gcsClient, 'getCachedGcsArchive')
           .mockImplementation(async (url) => cache.get(url) ?? null);
       vi.spyOn(gcsClient, 'deleteCachedGcsArchive')
           .mockImplementation(async (url) => {
             cache.delete(url);
           });
       vi.spyOn(gcsClient, 'downloadGcsArchive')
           .mockImplementation(async (url, token) => {
             if (token === 'wrong-account-token') {
               throw new gcsClient.GcsError(
                   'GCS authorization failed (403). wrong@personal.com does ' +
                       'not have storage.objects.get access.',
                   'metadata', 'unauthorized', {
                     bucket: gcsClient.PARTNER_LOADLINE_BUCKET,
                     status: 403,
                     authReason: 'forbidden',
                     accountEmail: 'wrong@personal.com',
                   });
             }
             const archive = {
               url,
               filename: 'phone.wprgo',
               md5Hash: 'md5',
               size: 3,
               data: new Uint8Array([1, 2, 3]),
             } as gcsClient.CachedGcsArchive;
             cache.set(url, archive);
             return archive;
           });

       const signIn = vi.spyOn(gisAuth, 'signInWithGooglePopup')
                          .mockImplementation(async () => {
                            const session: gisAuth.GisAuthSession = {
                              accessToken: 'allowed-account-token',
                              tokenType: 'Bearer',
                              expiresAt: Date.now() + 3600_000,
                              scope: gisAuth.GCS_READONLY_SCOPE,
                            };
                            gisAuth.setStoredSession(session);
                            return session;
                          });

       // Start already signed in with an unauthorized single-scope session
       // (no email on the token; the banner must read it from the 403 body).
       gisAuth.setStoredSession({
         accessToken: 'wrong-account-token',
         tokenType: 'Bearer',
         expiresAt: Date.now() + 3600_000,
         scope: gisAuth.GCS_READONLY_SCOPE,
       });
       await startApp();
       await connectDevice();

       pressRun();
       await settle(10);

       // Device & Run explains the 403 and offers Switch Google account.
       expect(byId('run-progress-status').textContent)
           .toBe('Authorization failed (see banner above)');
       expect(isShown('wpr-auth-error')).toBe(true);
       const authBanner = byId('wpr-auth-error');
       expect(authBanner.textContent).toContain('wrong@personal.com');
       expect(authBanner.querySelector('a')?.getAttribute('href'))
           .toBe(gcsClient.PARTNER_LOADLINE_ACCESS_FORM_URL);
       const switchBtn = authBanner.querySelector('button')!;
       expect(switchBtn.textContent).toBe('Switch Google account');

       // Switching signs out the bad account, signs in the allowed one,
       // downloads the archive, and clears the error banner.
       switchBtn.click();
       await vi.waitFor(
           () => expect(cache.has(RECORDING_URL)).toBe(true), 5000);
       await settle();
       expect(signIn).toHaveBeenCalledWith({
         scope: gisAuth.GCS_READONLY_SCOPE,
         context: 'wpr',
         probeUrl: RECORDING_URL,
       });
       expect(isShown('wpr-auth-error')).toBe(false);
       expect(gisAuth.getEffectiveAccessToken()).toBe('allowed-account-token');

       // Pressing Run now completes cleanly.
       pressRun();
       await settle(10);
       expect(worker.benchmarkRuns.length).toBe(1);
       expect(byId('run-progress-status').textContent).toBe('Completed');
     });

  it('lets a Basic-mode user run Web Power 2.0 from the tab switcher without ' +
         'showing an Advanced override',
     async () => {
       const wpCatalog: CliCatalog = {
         version: 'test',
         benchmarks: [
           makeBenchmarkDescriptor('loadline2-phone'),
           makeBenchmarkDescriptor('web-power', {
             flags: [
               makeFlag('--env-validation', {defaultValue: 'prompt'}),
               makeFlag('--web-power-version', {
                 group: 'Benchmark',
                 kind: 'choice',
                 choices: ['1.1', '2.0'],
                 defaultValue: '1.1',
               }),
             ],
           }),
         ],
       };
       worker = new FakeEngineWorker(wpCatalog);
       worker.summary = {
         runDir: '/results/wp2',
         tables: [{
           title: 'Power',
           filename: 'power.csv',
           csvText: 'Metric,chrome\nodpm_total_mw,100\n',
         }],
         stories: [],
       };
       vi.stubGlobal('fetch', vi.fn(async (url: string) => {
         if (String(url).includes('cli_catalog.json')) {
           return new Response(JSON.stringify(wpCatalog), {status: 200});
         }
         return new Response('', {status: 404});
       }));

       await startApp();
       const tabs = byId('benchmark-suite-tabs');
       tabs.querySelector<HTMLElement>(
               '[data-suite-menu="web-power"]')!.click();
       tabs.querySelector<HTMLElement>(
               '[data-benchmark="web-power-2.0"]')!.click();
       await settle();

       expect(isShown('advanced-override-count')).toBe(false);
       expect(
           tabs.querySelector(
                   '[data-group-id="web-power"] .suite-split-sub')!.textContent)
           .toBe('2.0');

       await connectDevice();
       pressRun();
       await settle(10);

       expect(worker.benchmarkRuns).toEqual([[
         'web-power',
         '--browser',
         'cdp:chrome',
         '--env-validation=warn',
         '--web-power-version=2.0',
       ]]);
       expect(byId('results-card')
                  .querySelector('.result-batch-title')!.textContent)
           .toContain('web-power-2.0');

       // Switching back to the default 1.1 omits --web-power-version from the
       // CLI args while still labeling the result batch web-power-1.1.
       tabs.querySelector<HTMLElement>(
               '[data-suite-menu="web-power"]')!.click();
       tabs.querySelector<HTMLElement>(
               '[data-benchmark="web-power-1.1"]')!.click();
       await settle();
       worker.summary = {
         ...worker.summary,
         runDir: '/results/wp1',
       };
       pressRun();
       await settle(10);

       expect(worker.benchmarkRuns[1]).toEqual([
         'web-power',
         '--browser',
         'cdp:chrome',
         '--env-validation=warn',
       ]);
       expect(byId('results-card')
                  .querySelector('.result-batch-title')!.textContent)
           .toContain('web-power-1.1');
     });
});
