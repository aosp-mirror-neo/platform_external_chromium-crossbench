// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {type BenchmarkArchiveRef} from '../../../src/model/catalog';
import {ARCHIVE_AUTO_DOWNLOAD_DELAY_MS, type CachedRecording, type RecordingsChange, RecordingsModel} from '../../../src/model/recordings';

const PHONE = 'gs://public-bucket/phone.wprgo';
const TABLET = 'gs://public-bucket/tablet.wprgo';
const PARTNER = 'gs://partner-bucket/partner.wprgo';

const archive = (url: string, label = 'bench'): BenchmarkArchiveRef =>
    ({url, label});

/** What Cloud Storage answers to a request that lacks a sign-in. */
class AccessDenied extends Error {}

/** Lets every promise callback that is due run. */
async function settle(): Promise<void> {
  for (let i = 0; i < 100; i++) {
    await Promise.resolve();
  }
}

/**
 * A recordings model on an in-memory cache, a scripted Cloud Storage and
 * sign-in, and a timer that the test fires.
 */
class Harness {
  /** The archives that the benchmark needs. */
  required: BenchmarkArchiveRef[] = [archive(PHONE)];
  /** The access token; '' while signed out. */
  token = '';
  benchmarkRunning = false;
  /** URLs that can only be read with a token. */
  readonly restricted = new Set<string>();
  /** URLs whose download fails, with the error it fails with. */
  readonly failing = new Map<string, Error>();
  /** When set, downloads wait for it. */
  downloadGate: Promise<void>|null = null;
  /** The token a sign-in yields, or an error that it fails with. */
  signInResult: string|Error = 'token';

  readonly cache = new Map<string, CachedRecording>();
  readonly downloads: Array<{url: string, token: string}> = [];
  readonly probes: string[] = [];
  readonly logs: string[] = [];
  readonly runProgress: Array<[number, string]> = [];
  readonly changes: RecordingsChange[] = [];
  /** The labels and percentages of the watched download, as they came. */
  readonly progressSeen: Array<string|null> = [];
  signInCount = 0;
  signedInNotices = 0;
  /** The delay of the pending timer, or null when none is pending. */
  timerDelay: number|null = null;
  private timerCallback: (() => void)|null = null;

  readonly model = new RecordingsModel(
      {
        log: (text) => this.logs.push(text),
        isBenchmarkRunning: () => this.benchmarkRunning,
        setRunProgress: (percent, label) =>
            this.runProgress.push([percent, label]),
        onSignedIn: () => this.signedInNotices++,
        requiredArchives: () => this.required,
      },
      {
        getCached: async (url) => this.cache.get(url) ?? null,
        deleteCached:
            async (url) => {
              this.cache.delete(url);
            },
        download: (url, token, onProgress) =>
            this.download(url, token, onProgress),
        probeAnonymousAccess:
            async (url) => {
              this.probes.push(url);
              if (this.restricted.has(url)) {
                throw new AccessDenied('403');
              }
            },
        isAuthError: (error) => error instanceof AccessDenied,
        requiresSignIn: (url) => url.startsWith('gs://partner-bucket/'),
        accessToken: () => this.token,
        signIn: () => this.signIn(),
      },
      (callback, delayMs) => {
        this.timerCallback = callback;
        this.timerDelay = delayMs;
        return () => {
          this.timerCallback = null;
          this.timerDelay = null;
        };
      });

  constructor() {
    this.model.subscribe((change) => {
      this.changes.push(change);
      if (change === 'progress') {
        const progress = this.model.getProgress();
        this.progressSeen.push(
            progress ? `${progress.label} ${progress.percent}%` : null);
      }
    });
  }

  private async download(
      url: string, token: string,
      onProgress?: (loaded: number, total: number) => void):
      Promise<CachedRecording> {
    this.downloads.push({url, token});
    await this.downloadGate;
    const failure = this.failing.get(url);
    if (failure) {
      throw failure;
    }
    if (this.restricted.has(url) && !token) {
      throw new AccessDenied('401');
    }
    onProgress?.(0, 0);
    onProgress?.(1024 * 1024, 2 * 1024 * 1024);
    onProgress?.(2 * 1024 * 1024, 2 * 1024 * 1024);
    const cached = {size: 2 * 1024 * 1024, data: new Uint8Array([1, 2, 3])};
    this.cache.set(url, cached);
    return cached;
  }

  private async signIn(): Promise<void> {
    this.signInCount++;
    if (this.signInResult instanceof Error) {
      throw this.signInResult;
    }
    this.token = this.signInResult;
  }

  /** Fires the pending timer, as the passing of its delay would. */
  async fireTimer(): Promise<void> {
    const callback = this.timerCallback;
    expect(callback, 'a pending timer').not.toBeNull();
    this.timerCallback = null;
    this.timerDelay = null;
    callback?.();
    await settle();
  }

  /** The state of every row, by URL. */
  rowStates(): Record<string, string> {
    return Object.fromEntries(
        this.model.getRows().map((row) => [row.url, row.state]));
  }
}

describe('RecordingsModel', () => {
  describe('the archives that are needed', () => {
    it('lists what the benchmark needs and queues a download', async () => {
      const h = new Harness();
      h.required = [archive(PHONE, 'phone'), archive(TABLET, 'tablet')];
      h.cache.set(TABLET, {size: 5, data: new Uint8Array(5)});
      await h.model.refresh();

      expect(h.model.getRows()).toEqual([
        {
          url: PHONE,
          label: 'phone',
          state: 'needs-sign-in',
          isCached: false,
          cachedSize: 0,
        },
        {
          url: TABLET,
          label: 'tablet',
          state: 'cached',
          isCached: true,
          cachedSize: 5,
        },
      ]);
      expect(h.changes).toEqual(['rows']);
      expect(h.timerDelay).toBe(ARCHIVE_AUTO_DOWNLOAD_DELAY_MS);
      expect(h.model.sectionPresentation().badgeText).toBe('1/2 cached');
    });

    it('only looks at the cache again when the set changed', async () => {
      const h = new Harness();
      await h.model.refresh();
      h.cache.set(PHONE, {size: 1, data: new Uint8Array(1)});
      h.changes.length = 0;

      await h.model.refresh();
      expect(h.changes).toEqual(['status']);
      expect(h.rowStates()).toEqual({[PHONE]: 'needs-sign-in'});

      await h.model.refresh(true);
      expect(h.changes).toEqual(['status', 'rows']);
      expect(h.rowStates()).toEqual({[PHONE]: 'cached'});

      h.required = [archive(TABLET)];
      await h.model.refresh();
      expect(h.rowStates()).toEqual({[TABLET]: 'needs-sign-in'});
    });

    it('has nothing to list for a benchmark without recordings', async () => {
      const h = new Harness();
      h.required = [];
      await h.model.refresh(true);
      expect(h.model.getRows()).toEqual([]);
      expect(h.model.needsSignInToDownload()).toBe(false);
      expect(h.model.sectionPresentation().badgeText).toBeNull();
    });

    it('adds custom archives until the benchmark changes', async () => {
      const h = new Harness();
      await h.model.refresh();

      expect(h.model.addCustomArchive('https://example.com/a.wprgo'))
          .toBe(false);
      expect(h.model.addCustomArchive(PHONE)).toBe(false);
      expect(h.model.addCustomArchive(TABLET)).toBe(true);
      await settle();
      expect(h.model.getRows().map((row) => [row.url, row.label])).toEqual([
        [PHONE, 'bench'], [TABLET, 'custom']
      ]);
      expect(h.model.addCustomArchive(TABLET)).toBe(false);

      await h.model.resetForBenchmarkChange();
      expect(Object.keys(h.rowStates())).toEqual([PHONE]);
    });

    it('lists an archive once, as the benchmark names it', async () => {
      const h = new Harness();
      h.required = [archive(PHONE, 'first'), archive(PHONE, 'second')];
      await h.model.refresh();
      expect(h.model.getRows().map((row) => row.label)).toEqual(['first']);
    });

    it('keeps the result of the latest look at the cache', async () => {
      const h = new Harness();
      await h.model.refresh();
      h.changes.length = 0;

      // The second look starts while the first still reads the cache.
      const first = h.model.rescan();
      h.cache.set(PHONE, {size: 1, data: new Uint8Array(1)});
      const second = h.model.rescan();
      await Promise.all([first, second]);

      expect(h.changes).toEqual(['rows']);
      expect(h.rowStates()).toEqual({[PHONE]: 'cached'});
    });
  });

  describe('the automatic download', () => {
    it('fetches what is missing for a signed-in visitor', async () => {
      const h = new Harness();
      h.token = 'token';
      h.required = [archive(PHONE), archive(TABLET)];
      await h.model.refresh();
      expect(h.rowStates()).toEqual({[PHONE]: 'queued', [TABLET]: 'queued'});

      await h.fireTimer();

      expect(h.downloads).toEqual([
        {url: PHONE, token: 'token'}, {url: TABLET, token: 'token'}
      ]);
      expect(h.probes).toEqual([]);
      expect(h.signInCount).toBe(0);
      expect(h.rowStates()).toEqual({[PHONE]: 'cached', [TABLET]: 'cached'});
      expect(h.model.getRows()[0].cachedSize).toBe(2 * 1024 * 1024);
      expect(h.model.getError()).toBe('');
      expect(h.logs).toEqual(
          [`Cached archive: ${PHONE}`, `Cached archive: ${TABLET}`]);
      expect(h.model.sectionPresentation().drawerTitle).toBe('WPR archives');
      // Nothing is left to fetch, so no further attempt is queued.
      expect(h.timerDelay).toBeNull();
    });

    it('shows how far each download got, then nothing', async () => {
      const h = new Harness();
      h.token = 'token';
      h.required = [archive(PHONE), archive(TABLET)];
      await h.model.refresh();
      await h.fireTimer();

      expect(h.progressSeen).toEqual([
        `Downloading (1/2): ${PHONE} 0%`,
        `Downloading (1/2): ${PHONE} 50%`,
        `Downloading (1/2): ${PHONE} 100%`,
        `Downloading (2/2): ${TABLET} 0%`,
        `Downloading (2/2): ${TABLET} 50%`,
        `Downloading (2/2): ${TABLET} 100%`,
        null,
      ]);
      expect(h.model.getProgress()).toBeNull();
    });

    it('shows the archive that is downloading as such', async () => {
      const h = new Harness();
      h.token = 'token';
      let openGate = () => {};
      h.downloadGate = new Promise((resolve) => {
        openGate = resolve;
      });
      await h.model.refresh();
      await h.fireTimer();

      expect(h.rowStates()).toEqual({[PHONE]: 'downloading'});
      expect(h.model.sectionPresentation().drawerTitle)
          .toBe('Downloading required WPR archives…');

      // A second request while one is running does nothing.
      await h.model.downloadMissing({interactive: true});
      expect(h.downloads).toHaveLength(1);

      openGate();
      await settle();
      expect(h.rowStates()).toEqual({[PHONE]: 'cached'});
    });

    it('fetches from a public bucket without a sign-in', async () => {
      const h = new Harness();
      h.required = [archive(PHONE), archive(TABLET)];
      await h.model.refresh();
      await h.fireTimer();

      // One probe stands for the whole bucket.
      expect(h.probes).toEqual([PHONE]);
      expect(h.downloads).toEqual([
        {url: PHONE, token: ''}, {url: TABLET, token: ''}
      ]);
      expect(h.signInCount).toBe(0);
      expect(h.model.needsSignInToDownload()).toBe(false);
    });

    it('leaves a bucket that needs a sign-in for the user', async () => {
      const h = new Harness();
      h.required = [archive(PARTNER)];
      h.restricted.add(PARTNER);
      await h.model.refresh();
      expect(h.model.needsSignInToDownload()).toBe(true);

      await h.fireTimer();

      expect(h.probes).toEqual([]);
      expect(h.downloads).toEqual([]);
      expect(h.signInCount).toBe(0);
      expect(h.model.getError()).toBe('');
      expect(h.rowStates()).toEqual({[PARTNER]: 'needs-sign-in'});
      const presentation = h.model.sectionPresentation();
      expect(presentation.needsSignIn).toBe(true);
      expect(presentation.ctaLabel).toBe('Sign in & Download');
      // It does not try again by itself.
      expect(h.timerDelay).toBeNull();
    });

    it('learns from the probe that a bucket needs a sign-in', async () => {
      const h = new Harness();
      h.restricted.add(PHONE);
      await h.model.refresh();
      expect(h.model.needsSignInToDownload()).toBe(false);

      await h.fireTimer();

      expect(h.probes).toEqual([PHONE]);
      expect(h.downloads).toEqual([]);
      expect(h.model.needsSignInToDownload()).toBe(true);
      expect(h.model.getError()).toBe('');
      expect(h.timerDelay).toBeNull();
    });

    it('marks an archive that turns out to need a sign-in', async () => {
      const h = new Harness();
      h.required = [archive(PHONE), archive(TABLET)];
      // The probe of the first archive passes; the second is restricted.
      h.restricted.add(TABLET);
      await h.model.refresh();
      await h.fireTimer();

      expect(h.rowStates()).toEqual({
        [PHONE]: 'cached',
        [TABLET]: 'needs-sign-in',
      });
      expect(h.model.getError()).toBe('');
      expect(h.model.needsSignInToDownload()).toBe(true);
    });

    it('does not start while a benchmark runs', async () => {
      const h = new Harness();
      h.token = 'token';
      await h.model.refresh();
      h.benchmarkRunning = true;
      await h.fireTimer();
      expect(h.downloads).toEqual([]);
    });

    it('is replaced by a newer one and stopped by dispose', async () => {
      const h = new Harness();
      h.token = 'token';
      await h.model.refresh();
      expect(h.timerDelay).toBe(ARCHIVE_AUTO_DOWNLOAD_DELAY_MS);

      h.model.onCredentialsChanged();
      expect(h.timerDelay).toBe(0);

      h.model.dispose();
      expect(h.timerDelay).toBeNull();
      h.model.onCredentialsChanged();
      await h.model.refresh(true);
      expect(h.timerDelay).toBeNull();
    });
  });

  describe('a download that the user asks for', () => {
    it('signs in at once, then downloads', async () => {
      const h = new Harness();
      h.required = [archive(PARTNER)];
      h.restricted.add(PARTNER);
      await h.model.refresh();

      const done = h.model.downloadMissing({interactive: true});
      // The sign-in window opens before anything is awaited.
      expect(h.signInCount).toBe(1);
      await done;

      expect(h.signedInNotices).toBe(1);
      expect(h.downloads).toEqual([{url: PARTNER, token: 'token'}]);
      expect(h.rowStates()).toEqual({[PARTNER]: 'cached'});
      expect(h.model.needsSignInToDownload()).toBe(false);
    });

    it('does not ask a signed-in visitor to sign in again', async () => {
      const h = new Harness();
      h.token = 'token';
      h.required = [archive(PARTNER)];
      await h.model.refresh();
      await h.model.downloadMissing({interactive: true});
      expect(h.signInCount).toBe(0);
      expect(h.rowStates()).toEqual({[PARTNER]: 'cached'});
    });

    it('signs in when a public-looking bucket refuses', async () => {
      const h = new Harness();
      h.restricted.add(PHONE);
      await h.model.refresh();
      await h.model.downloadMissing({interactive: true});

      expect(h.downloads).toEqual([
        {url: PHONE, token: ''}, {url: PHONE, token: 'token'}
      ]);
      expect(h.signInCount).toBe(1);
      expect(h.signedInNotices).toBe(1);
      expect(h.rowStates()).toEqual({[PHONE]: 'cached'});
    });

    it('reports a cancelled sign-in', async () => {
      const h = new Harness();
      h.required = [archive(PARTNER)];
      h.signInResult = new Error('Popup closed.');
      await h.model.refresh();
      await h.model.downloadMissing({interactive: true});

      expect(h.downloads).toEqual([]);
      expect(h.model.getError()).toBe('Popup closed.');
      expect(h.logs).toEqual(['Archive download failed: Popup closed.']);
      expect(h.model.getProgress()).toBeNull();
    });

    it('reports a failed download and retries it on request', async () => {
      const h = new Harness();
      h.token = 'token';
      h.required = [archive(PHONE), archive(TABLET)];
      h.failing.set(PHONE, new Error('GCS download failed (500)'));
      await h.model.refresh();
      await h.fireTimer();

      expect(h.rowStates()).toEqual({[PHONE]: 'failed', [TABLET]: 'cached'});
      expect(h.model.getError()).toBe('GCS download failed (500)');
      expect(h.logs).toContain(
          'Archive download failed: GCS download failed (500)');
      const failed = h.model.sectionPresentation();
      expect(failed.ctaLabel).toBe('Retry Download');
      expect(failed.autoExpandDrawer).toBe(true);
      // What failed is not retried behind the user's back.
      expect(h.timerDelay).toBeNull();

      h.failing.clear();
      const retry = h.model.downloadMissing({interactive: true});
      // The stale error goes as soon as the user tries again.
      expect(h.model.getError()).toBe('');
      await retry;

      expect(h.rowStates()).toEqual({[PHONE]: 'cached', [TABLET]: 'cached'});
      expect(h.model.getError()).toBe('');
      expect(h.model.sectionPresentation().ctaLabel).toBeNull();
    });

    it('reports every failure of a download of several', async () => {
      const h = new Harness();
      h.token = 'token';
      h.required = [archive(PHONE), archive(TABLET)];
      h.failing.set(PHONE, new Error('first'));
      h.failing.set(TABLET, new Error('second'));
      await h.model.refresh();
      await h.model.downloadMissing({interactive: true});
      expect(h.model.getError()).toBe('first\nsecond');
    });

    it('skips an archive that is no longer needed', async () => {
      const h = new Harness();
      h.token = 'token';
      h.required = [archive(PHONE), archive(TABLET)];
      let openGate = () => {};
      h.downloadGate = new Promise((resolve) => {
        openGate = resolve;
      });
      await h.model.refresh();
      const done = h.model.downloadMissing({interactive: true});
      await settle();

      // The choice changes while the first archive downloads.
      h.required = [archive(PHONE)];
      await h.model.refresh();
      openGate();
      await done;

      expect(h.downloads.map((download) => download.url)).toEqual([PHONE]);
    });
  });

  describe('evicting', () => {
    it('removes an archive and leaves it out of silent downloads', async () => {
      const h = new Harness();
      h.token = 'token';
      await h.model.refresh();
      await h.fireTimer();
      h.downloads.length = 0;

      await h.model.evict(PHONE);
      expect(h.cache.has(PHONE)).toBe(false);
      expect(h.rowStates()).toEqual({[PHONE]: 'evicted'});

      await h.model.downloadMissing({interactive: false});
      expect(h.downloads).toEqual([]);
      expect(h.rowStates()).toEqual({[PHONE]: 'evicted'});
      // Signing in again does not bring it back either.
      h.model.onCredentialsChanged();
      await h.fireTimer();
      expect(h.downloads).toEqual([]);
    });

    it('fetches one evicted archive again on request', async () => {
      const h = new Harness();
      h.token = 'token';
      h.required = [archive(PHONE), archive(TABLET)];
      await h.model.refresh();
      await h.fireTimer();
      await h.model.evict(PHONE);
      await h.model.evict(TABLET);
      h.downloads.length = 0;

      await h.model.downloadMissing({interactive: true, onlyUrl: TABLET});
      expect(h.downloads).toEqual([{url: TABLET, token: 'token'}]);
      expect(h.rowStates()).toEqual({[PHONE]: 'evicted', [TABLET]: 'cached'});

      // The download-all button fetches whatever was evicted.
      await h.model.downloadMissing({interactive: true});
      expect(h.rowStates()).toEqual({[PHONE]: 'cached', [TABLET]: 'cached'});
    });
  });

  describe('a changed sign-in', () => {
    it('retries what failed or needed a sign-in, right away', async () => {
      const h = new Harness();
      h.required = [archive(PARTNER), archive(PHONE)];
      h.restricted.add(PARTNER);
      h.failing.set(PHONE, new Error('offline'));
      await h.model.refresh();
      await h.fireTimer();
      expect(h.rowStates()).toEqual({
        [PARTNER]: 'needs-sign-in',
        [PHONE]: 'failed',
      });

      h.failing.clear();
      h.token = 'token';
      h.model.onCredentialsChanged();
      expect(h.timerDelay).toBe(0);
      await h.fireTimer();

      expect(h.rowStates()).toEqual({[PARTNER]: 'cached', [PHONE]: 'cached'});
    });
  });

  describe('bytes for the engine', () => {
    it('come from the cache when the archive is there', async () => {
      const h = new Harness();
      h.cache.set(PHONE, {size: 2, data: new Uint8Array([7, 8])});
      expect(await h.model.bytesForWorker(PHONE)).toEqual(new Uint8Array([
        7, 8
      ]));
      expect(h.downloads).toEqual([]);
      expect(h.logs).toEqual([]);
    });

    it('are downloaded otherwise, showing progress during a run', async () => {
      const h = new Harness();
      h.token = 'token';
      h.benchmarkRunning = true;
      await h.model.refresh();

      const bytes = await h.model.bytesForWorker(PHONE);
      await settle();

      expect(bytes).toEqual(new Uint8Array([1, 2, 3]));
      expect(h.downloads).toEqual([{url: PHONE, token: 'token'}]);
      expect(h.logs).toEqual([`Downloading WPR archive ${PHONE}...`]);
      expect(h.runProgress).toEqual([
        [10, 'Downloading WPR archive — 1.0/2.0 MB'],
        [20, 'Downloading WPR archive — 2.0/2.0 MB'],
      ]);
      // The list shows the archive as cached afterwards.
      expect(h.rowStates()).toEqual({[PHONE]: 'cached'});
    });

    it('name a browser package as such, quietly outside a run', async () => {
      const h = new Harness();
      const apk = 'gs://chrome-signed/android/chrome.apks#123';
      await h.model.bytesForWorker(apk);
      expect(h.logs).toEqual([`Downloading browser package ${apk}...`]);
      expect(h.runProgress).toEqual([]);
    });

    it('share one download between requests for the same URL', async () => {
      const h = new Harness();
      let openGate = () => {};
      h.downloadGate = new Promise((resolve) => {
        openGate = resolve;
      });
      const first = h.model.bytesForWorker(PHONE);
      const second = h.model.bytesForWorker(PHONE);
      await settle();
      openGate();

      expect(await first).toBe(await second);
      expect(h.downloads).toHaveLength(1);
    });

    it('ask to sign in when signed out and the archive requires auth',
       async () => {
         const h = new Harness();
         h.restricted.add(PARTNER);

         const bytes = await h.model.bytesForWorker(PARTNER);
         await settle();

         expect(bytes).toEqual(new Uint8Array([1, 2, 3]));
         expect(h.signInCount).toBe(1);
         expect(h.signedInNotices).toBe(1);
         expect(h.downloads).toEqual([
           {url: PARTNER, token: ''},
           {url: PARTNER, token: 'token'},
         ]);
       });
  });

  describe('before a run', () => {
    it('downloads nothing when everything is cached', async () => {
      const h = new Harness();
      h.cache.set(PHONE, {size: 1, data: new Uint8Array(1)});
      await h.model.ensureBeforeRun(null);
      expect(h.downloads).toEqual([]);
      expect(h.runProgress).toEqual([]);
    });

    it('waits for the sign-in that the run started', async () => {
      const h = new Harness();
      h.required = [archive(PARTNER)];
      h.restricted.add(PARTNER);
      let finishSignIn = () => {};
      const signIn = new Promise<void>((resolve) => {
        finishSignIn = () => {
          h.token = 'token';
          resolve();
        };
      });

      const ready = h.model.ensureBeforeRun(signIn);
      await settle();
      expect(h.runProgress).toEqual([[1, 'Waiting for Google Sign-In...']]);
      expect(h.downloads).toEqual([]);

      finishSignIn();
      await ready;
      expect(h.signedInNotices).toBe(1);
      expect(h.downloads).toEqual([{url: PARTNER, token: 'token'}]);
    });

    it('downloads what is missing, evicted archives included', async () => {
      const h = new Harness();
      h.token = 'token';
      h.required = [archive(PHONE), archive(TABLET)];
      await h.model.refresh();
      await h.fireTimer();
      await h.model.evict(TABLET);
      h.cache.delete(PHONE);
      h.downloads.length = 0;
      h.logs.length = 0;

      await h.model.ensureBeforeRun(null);

      expect(h.downloads.map((download) => download.url)).toEqual([
        PHONE, TABLET
      ]);
      expect(h.logs).toEqual([
        `Downloading WPR archive (1/2): ${PHONE}`,
        `Cached archive: ${PHONE}`,
        `Downloading WPR archive (2/2): ${TABLET}`,
        `Cached archive: ${TABLET}`,
      ]);
      expect(h.runProgress).toEqual([
        [1, `Downloading WPR archive (1/2): ${PHONE}`],
        [4, 'Downloading WPR archive (1/2) — 1.0/2.0 MB'],
        [8, 'Downloading WPR archive (1/2) — saving...'],
        [1, `Downloading WPR archive (2/2): ${TABLET}`],
        [11, 'Downloading WPR archive (2/2) — 1.0/2.0 MB'],
        [15, 'Downloading WPR archive (2/2) — saving...'],
      ]);
      expect(h.rowStates()).toEqual({[PHONE]: 'cached', [TABLET]: 'cached'});
    });

    it('asks to sign in when an archive turns out to need it', async () => {
      const h = new Harness();
      h.restricted.add(PHONE);
      await h.model.ensureBeforeRun(null);

      expect(h.signInCount).toBe(1);
      expect(h.runProgress).toContainEqual([
        1, 'Sign in with Google to download WPR archives...'
      ]);
      expect(h.downloads).toEqual([
        {url: PHONE, token: ''}, {url: PHONE, token: 'token'}
      ]);
    });

    it('fails the run when an archive cannot be fetched', async () => {
      const h = new Harness();
      h.token = 'token';
      h.failing.set(PHONE, new Error('GCS download failed (500)'));
      await expect(h.model.ensureBeforeRun(null))
          .rejects.toThrow('GCS download failed (500)');
    });
  });

  it('stops telling a listener that unsubscribed', async () => {
    const h = new Harness();
    const seen: RecordingsChange[] = [];
    const unsubscribe = h.model.subscribe((change) => seen.push(change));
    await h.model.refresh();
    unsubscribe();
    await h.model.refresh(true);
    expect(seen).toEqual(['rows']);
  });

  describe('authorization errors and account switching', () => {
    it('picks an uncached auth-requiring archive for probeArchiveUrl',
       async () => {
         const h = new Harness();
         h.required = [archive(PHONE), archive(PARTNER)];
         await h.model.refresh();
         expect(h.model.probeArchiveUrl()).toBe(PARTNER);
         expect(h.model.probeArchiveUrl(PHONE)).toBe(PHONE);

         h.required = [];
         await h.model.refresh();
         expect(h.model.probeArchiveUrl()).toBeNull();
       });

    it('reports a signed-in 403 during automatic download and clears it on ' +
           'switchAccount',
       async () => {
         const switchedUrls: Array<string|undefined> = [];
         let token = 'wrong-token';
         let switchShouldFail = false;
         let required = [archive(PARTNER)];
         const cache = new Map<string, CachedRecording>();
         const model = new RecordingsModel(
             {
               log: () => {},
               isBenchmarkRunning: () => false,
               setRunProgress: () => {},
               onSignedIn: () => {},
               requiredArchives: () => required,
             },
             {
               getCached: async (url) => cache.get(url) ?? null,
               deleteCached: async () => {},
               download: async (url, tok) => {
                 if (tok === 'wrong-token') {
                   throw new AccessDenied('403');
                 }
                 const rec = {size: 10, data: new Uint8Array(10)};
                 cache.set(url, rec);
                 return rec;
               },
               probeAnonymousAccess: async () => {},
               isAuthError: (err) => err instanceof AccessDenied,
               requiresSignIn: (url) => url === PARTNER,
               accessToken: () => token,
               signIn: async () => {},
               switchAccount: async (probeUrl) => {
                 switchedUrls.push(probeUrl);
                 token = '';
                 if (switchShouldFail) {
                   throw new Error('Sign-in window was closed.');
                 }
                 token = 'good-token';
               },
               describeAuthError: (err, url) => err instanceof AccessDenied ?
                   {
                     bucket: 'partner-bucket',
                     reason: 'forbidden',
                     email: 'wrong@example.com',
                     message: err.message,
                     probeUrl: url,
                   } :
                   null,
             },
             () => () => {});

         await model.refresh();
         await model.downloadMissing({interactive: false});

         // Signed-in 403 must surface authError instead of hiding as
         // needs-auth.
         expect(model.getAuthError()).toEqual({
           bucket: 'partner-bucket',
           reason: 'forbidden',
           email: 'wrong@example.com',
           message: '403',
           probeUrl: PARTNER,
         });
         expect(model.getRows()[0].state).toBe('failed');

         // Cancelling account switch leaves the user signed out and clears the
         // stale auth error.
         switchShouldFail = true;
         await model.switchAccount();
         expect(switchedUrls).toEqual([PARTNER]);
         expect(model.getAuthError()).toBeNull();
         expect(model.getRows()[0].state).toBe('needs-sign-in');

         // Succeeding account switch clears authError and downloads cleanly.
         token = 'wrong-token';
         await model.downloadMissing({interactive: false});
         expect(model.getAuthError()).not.toBeNull();

         switchShouldFail = false;
         await model.switchAccount();
         expect(model.getAuthError()).toBeNull();
         await model.downloadMissing({interactive: false});
         expect(cache.has(PARTNER)).toBe(true);

         // Benchmark changes also clear any lingering auth error.
         cache.clear();
         token = 'wrong-token';
         await model.downloadMissing({interactive: false});
         expect(model.getAuthError()).not.toBeNull();
         await model.resetForBenchmarkChange();
         expect(model.getAuthError()).toBeNull();

         // Dropping all required archives (e.g. --network=live) clears stale
         // auth and download errors too.
         await model.refresh(true);
         await model.downloadMissing({interactive: true});
         expect(model.getAuthError()).not.toBeNull();
         expect(model.getError()).not.toBe('');
         required = [];
         await model.refresh();
         expect(model.getAuthError()).toBeNull();
         expect(model.getError()).toBe('');
       });
  });
});
