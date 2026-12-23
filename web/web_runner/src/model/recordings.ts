// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The recordings a benchmark replays: which WPR archives the current choice
 * needs, which of them are in the browser's cache, and fetching the rest
 * from Cloud Storage, by itself shortly after the choice changes, when the
 * user asks, and before a run. Nothing here touches the page or the network
 * directly: the cache, the downloads and the sign-in are handed in, and the
 * recordings view subscribes and draws what this holds.
 */

import {type LogHandler} from '../protocol/worker_protocol';
import {errorMessage} from '../util/errors';

import {archiveRowState, archiveSectionPresentation, archiveSetKey, type ArchiveSkipReason} from './archive_selection';
import {type BenchmarkArchiveRef} from './catalog';

/** How long a new choice of archives rests before it is downloaded. */
export const ARCHIVE_AUTO_DOWNLOAD_DELAY_MS = 1500;

type ArchiveRowState = ReturnType<typeof archiveRowState>;
type ArchiveSectionPresentation = ReturnType<typeof archiveSectionPresentation>;
type DownloadProgressHandler = (loaded: number, total: number) => void;

/** An archive as the cache holds it. */
export interface CachedRecording {
  size: number;
  data: Uint8Array;
}

/** The page around the recordings. */
export interface RecordingsEnvironment {
  log: LogHandler;
  isBenchmarkRunning(): boolean;
  /** Shows how far the run's preparation got. */
  setRunProgress(percent: number, label: string): void;
  /** Called after a sign-in that the recordings started has completed. */
  onSignedIn(): void;
  /** The archives that the benchmark, stories and command line need. */
  requiredArchives(): BenchmarkArchiveRef[];
}

/** Why Cloud Storage refused the active download credentials. */
export type AuthErrorReason = 'unauthenticated'|'forbidden'|'missing-scope';

/** Structured authorization failure surfaced to the user in Device & Run. */
export interface RecordingsAuthError {
  bucket: string;
  reason: AuthErrorReason;
  email: string;
  message: string;
  probeUrl: string;
}

/** The cache, Cloud Storage and the Google sign-in. */
export interface RecordingsServices {
  getCached(url: string): Promise<CachedRecording|null>;
  deleteCached(url: string): Promise<void>;
  /** Downloads `url` into the cache. `token` is '' when signed out. */
  download(url: string, token: string, onProgress?: DownloadProgressHandler):
      Promise<CachedRecording>;
  /** Rejects when `url` cannot be read without signing in. */
  probeAnonymousAccess(url: string): Promise<unknown>;
  /** True when `error` says that access was denied. */
  isAuthError(error: unknown): boolean;
  /** True when the bucket of `url` is known to need a sign-in. */
  requiresSignIn(url: string): boolean;
  /** The access token for downloads, or '' when signed out. */
  accessToken(): string;
  /** Asks the user to sign in for downloads. */
  signIn(probeUrl?: string): Promise<unknown>;
  /** Clears the current download session and opens Google sign-in. */
  switchAccount?(probeUrl?: string): Promise<unknown>;
  /** Structured details for an auth failure, if `error` is one. */
  describeAuthError?(error: unknown, url: string): RecordingsAuthError|null;
}

/** Calls `callback` after `delayMs`. Returns a function that cancels it. */
export type StartTimer = (callback: () => void, delayMs: number) => () => void;

const startTimeout: StartTimer = (callback, delayMs) => {
  const handle = setTimeout(callback, delayMs);
  return () => clearTimeout(handle);
};

/** One archive of the list, as of the last look at the cache. */
export interface RecordingRow {
  url: string;
  label: string;
  state: ArchiveRowState;
  isCached: boolean;
  /** The size in bytes of the cached archive, or 0. */
  cachedSize: number;
}

/** The download that the user watches. */
export interface RecordingsProgress {
  label: string;
  percent: number;
}

/**
 * What changed:
 * - `rows`: the cache was read again, so the list and its summary changed.
 * - `status`: the summary may have changed, the list did not.
 * - `progress`: the watched download advanced, started or ended.
 * - `error`: the error message or auth error changed.
 */
export type RecordingsChange = 'rows'|'status'|'progress'|'error';

export type RecordingsListener = (change: RecordingsChange) => void;

function formatMegabytes(bytes: number): string {
  return (bytes / (1024 * 1024)).toFixed(1);
}

export class RecordingsModel {
  private activeArchives: BenchmarkArchiveRef[] = [];
  private customArchives: BenchmarkArchiveRef[] = [];
  private readonly downloads = new Map<string, Promise<CachedRecording>>();
  private readonly skipReasons = new Map<string, ArchiveSkipReason>();
  private isDownloading = false;
  private downloadingUrl = '';

  // As of the last completed look at the cache.
  private rows: RecordingRow[] = [];
  private uncachedCount = 0;
  private hasFailures = false;
  private scanSeq = 0;

  private progress: RecordingsProgress|null = null;
  private error = '';
  private authError: RecordingsAuthError|null = null;

  private cancelAutoDownloadTimer: (() => void)|null = null;
  private isDisposed = false;
  private readonly listeners = new Set<RecordingsListener>();

  constructor(
      private readonly env: RecordingsEnvironment,
      private readonly services: RecordingsServices,
      private readonly startTimer: StartTimer = startTimeout) {}

  /**
   * Calls `listener` after every change. Returns a function that stops
   * that.
   */
  subscribe(listener: RecordingsListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  // What the view draws.

  /** The archives, as of the last look at the cache. */
  getRows(): readonly RecordingRow[] {
    return this.rows;
  }

  /** The watched download, or null when there is none. */
  getProgress(): RecordingsProgress|null {
    return this.progress;
  }

  /** Why the last download failed, or '' if it did not. */
  getError(): string {
    return this.error;
  }

  /** Structured Cloud Storage auth error from the last failure, or null. */
  getAuthError(): RecordingsAuthError|null {
    return this.authError;
  }

  /** Clears the current structured auth error. */
  clearAuthError(): void {
    this.setAuthError(null);
  }

  /** How the section is titled, badged and highlighted right now. */
  sectionPresentation(): ArchiveSectionPresentation {
    const totalCount = this.activeArchives.length;
    return archiveSectionPresentation({
      totalCount,
      cachedCount: Math.max(0, totalCount - this.uncachedCount),
      isDownloading: this.isDownloading,
      isSignedIn: Boolean(this.services.accessToken()),
      anyArchiveNeedsAuth: this.anyActiveArchiveNeedsAuth(),
      hasFailures: this.hasFailures,
    });
  }

  /** True when the next run must sign in before it can fetch an archive. */
  needsSignInToDownload(): boolean {
    return this.uncachedCount > 0 && this.anyActiveArchiveNeedsAuth();
  }

  /**
   * A representative archive URL to probe inside the sign-in popup before
   * persisting credentials, or null when the benchmark uses no archives.
   */
  probeArchiveUrl(onlyUrl?: string): string|null {
    if (onlyUrl) {
      return onlyUrl;
    }
    const uncachedAuthRow = this.rows.find(
        (row) => !row.isCached && this.archiveNeedsAuth(row.url));
    if (uncachedAuthRow) {
      return uncachedAuthRow.url;
    }
    const activeAuth =
        this.activeArchives.find((a) => this.archiveNeedsAuth(a.url));
    if (activeAuth) {
      return activeAuth.url;
    }
    const uncachedRow = this.rows.find((row) => !row.isCached);
    return uncachedRow?.url ?? this.activeArchives[0]?.url ?? null;
  }

  // Which archives are needed.

  /**
   * Adds an archive of the user's to the list. Returns false, and does
   * nothing, when `url` is not a `gs://` URL or is listed already.
   */
  addCustomArchive(url: string): boolean {
    if (!url.startsWith('gs://') ||
        this.activeArchives.some((a) => a.url === url)) {
      return false;
    }
    this.customArchives.push({url, label: 'custom'});
    void this.refresh();
    return true;
  }

  /** Resets custom archive additions when the active benchmark changes. */
  async resetForBenchmarkChange(): Promise<void> {
    this.customArchives = [];
    this.setAuthError(null);
    await this.refresh(true);
  }

  /**
   * Works out the archives the current benchmark, stories and command line
   * need. When the set changed, or `force` is true, looks at the cache again
   * and queues an automatic download.
   */
  async refresh(force = false): Promise<void> {
    const merged: BenchmarkArchiveRef[] = [];
    for (const candidate
             of [...this.env.requiredArchives(), ...this.customArchives]) {
      if (!merged.some((other) => other.url === candidate.url)) {
        merged.push(candidate);
      }
    }
    if (!force &&
        archiveSetKey(merged) === archiveSetKey(this.activeArchives)) {
      this.notify('status');
      return;
    }
    this.activeArchives = merged;
    if (merged.length === 0) {
      this.setAuthError(null);
      this.setError('');
    }
    await this.rescan();
    if (merged.length === 0) {
      this.cancelAutoDownload();
    } else {
      this.scheduleAutoDownload();
    }
  }

  /** Reads the cache again and works out the state of every archive. */
  async rescan(): Promise<void> {
    const scanSeq = ++this.scanSeq;
    const archives = [...this.activeArchives];
    if (archives.length === 0) {
      this.rows = [];
      this.uncachedCount = 0;
      this.hasFailures = false;
      this.notify('rows');
      return;
    }

    const isSignedIn = Boolean(this.services.accessToken());
    const rows: RecordingRow[] = [];
    for (const archive of archives) {
      const cached = await this.services.getCached(archive.url);
      const state = archiveRowState({
        isCached: Boolean(cached),
        isDownloading: this.downloadingUrl === archive.url,
        skipReason: this.skipReasons.get(archive.url),
        isSignedIn,
      });
      rows.push({
        url: archive.url,
        label: archive.label,
        state,
        isCached: Boolean(cached),
        cachedSize: cached?.size ?? 0,
      });
    }

    // A later look at the cache has started, and its result will be newer.
    if (scanSeq !== this.scanSeq) {
      return;
    }
    this.rows = rows;
    this.uncachedCount = rows.filter((row) => !row.isCached).length;
    this.hasFailures = rows.some((row) => row.state === 'failed');
    this.notify('rows');
  }

  // Changes from outside.

  /** Retries what a missing or changed sign-in had blocked. */
  onCredentialsChanged(): void {
    this.setAuthError(null);
    for (const [url, reason] of this.skipReasons) {
      if (reason === 'failed' || reason === 'needs-auth') {
        this.skipReasons.delete(url);
      }
    }
    void this.rescan();
    this.scheduleAutoDownload(0);
  }

  /**
   * Clears the failing download account and prompts the user to sign in with
   * another Google account, retrying missing downloads once completed.
   */
  async switchAccount(): Promise<void> {
    const probeUrl =
        this.authError?.probeUrl || this.probeArchiveUrl() || undefined;
    // Open the sign-in popup synchronously inside the user's click gesture.
    const switchFn = this.services.switchAccount ??
        ((url?: string) => this.services.signIn(url));
    const signInPromise = switchFn(probeUrl);
    this.setAuthError(null);
    this.setError('');
    try {
      await signInPromise;
      this.env.onSignedIn();
      this.onCredentialsChanged();
    } catch (err) {
      const msg = errorMessage(err);
      this.env.log(
          `Google sign-in cancelled or failed: ${msg}`, 'warn', 'system');
      // Refresh UI so the signed-out state (and inline notice) reflects the
      // cleared session if the user closed the popup.
      this.env.onSignedIn();
      for (const [url, reason] of this.skipReasons) {
        if (reason === 'failed') {
          this.skipReasons.delete(url);
        }
      }
      await this.rescan();
    }
  }

  /** Stops the pending automatic download, and any later one. */
  dispose(): void {
    this.isDisposed = true;
    this.cancelAutoDownload();
  }

  // Cache operations.

  /**
   * Removes `url` from the cache. It is not fetched again behind the user's
   * back, only on request or for a run.
   */
  async evict(url: string): Promise<void> {
    await this.services.deleteCached(url);
    this.skipReasons.set(url, 'evicted');
    await this.rescan();
  }

  /** Returns the bytes of `url` for the engine, downloading if uncached. */
  async bytesForWorker(url: string): Promise<Uint8Array> {
    let cached = await this.services.getCached(url);
    if (!cached) {
      const kind =
          /\.apks?(?:#\d+)?$/i.test(url) ? 'browser package' : 'WPR archive';
      this.env.log(`Downloading ${kind} ${url}...`, 'info', 'system');
      const onProgress: DownloadProgressHandler = (loaded, total) => {
        if (this.env.isBenchmarkRunning() && total > 0) {
          const pct =
              Math.max(2, Math.min(20, Math.round((loaded / total) * 20)));
          this.env.setRunProgress(
              pct,
              `Downloading ${kind} — ${formatMegabytes(loaded)}/${
                  formatMegabytes(total)} MB`);
        }
      };
      const token = this.services.accessToken();
      try {
        cached = await this.fetchArchive(url, token, onProgress);
      } catch (err) {
        if (!token && this.services.isAuthError(err)) {
          await this.services.signIn(url);
          this.env.onSignedIn();
          try {
            cached = await this.fetchArchive(
                url, this.services.accessToken(), onProgress);
          } catch (retryErr) {
            this.recordAuthError(retryErr, url);
            throw retryErr;
          }
        } else {
          this.recordAuthError(err, url);
          throw err;
        }
      }
      this.setAuthError(null);
      void this.rescan();
    }
    return cached.data;
  }

  /**
   * Downloads the archives that are needed and not cached. An `interactive`
   * download is one the user asked for: it may ask to sign in, retries what
   * failed or was evicted, and reports errors; `onlyUrl` limits it to that
   * one archive. Any other download is silent: it leaves out what the user
   * evicted, what failed and what needs a sign-in, and does not start while
   * a benchmark runs.
   */
  async downloadMissing(options: {interactive: boolean, onlyUrl?: string}):
      Promise<void> {
    const {interactive, onlyUrl} = options;
    if (this.isDownloading || (!interactive && this.env.isBenchmarkRunning())) {
      return;
    }

    // The sign-in opens a popup, which a browser only allows straight
    // from the user's click: before anything is awaited.
    const probeUrl = this.probeArchiveUrl(onlyUrl) ?? undefined;
    const signInPromise = interactive && !this.services.accessToken() &&
            this.anyActiveArchiveNeedsAuth() ?
        this.services.signIn(probeUrl) :
        null;

    const errors: string[] = [];
    if (interactive) {
      // The user is trying again, so the last attempt's error is stale.
      this.setError('');
      this.setAuthError(null);
    }

    this.isDownloading = true;
    try {
      if (signInPromise) {
        await signInPromise;
        this.env.onSignedIn();
      }
      if (interactive && onlyUrl) {
        this.skipReasons.delete(onlyUrl);
      } else if (interactive) {
        this.skipReasons.clear();
      }

      let missing = await this.missingArchives(false);
      if (onlyUrl) {
        missing = missing.filter((archive) => archive.url === onlyUrl);
      }
      if (missing.length === 0) {
        return;
      }
      if (!this.services.accessToken() && !interactive) {
        missing = await this.anonymouslyReadable(missing);
        if (missing.length === 0) {
          return;
        }
      }

      this.setError('');
      await this.downloadWatched(missing, interactive, errors);
    } catch (err) {
      const msg = errorMessage(err);
      errors.push(msg);
      this.env.log(`Archive download failed: ${msg}`, 'error', 'system');
    } finally {
      this.isDownloading = false;
      this.setProgress(null);
      if (errors.length > 0) {
        this.setError(errors.join('\n'));
      }
      await this.rescan();
    }
    if ((await this.missingArchives(false)).length > 0) {
      this.scheduleAutoDownload(0);
    }
  }

  /**
   * Downloads every archive the run needs and does not have, after
   * `initialSignIn` if given. Throws if one cannot be fetched.
   */
  async ensureBeforeRun(initialSignIn: Promise<unknown>|null): Promise<void> {
    this.setAuthError(null);
    if (initialSignIn) {
      this.env.setRunProgress(1, 'Waiting for Google Sign-In...');
      await initialSignIn;
      this.env.onSignedIn();
    }
    await this.refresh();
    const missing = await this.missingArchives(true);
    if (missing.length === 0) {
      return;
    }

    for (let i = 0; i < missing.length; i++) {
      const target = missing[i];
      const prefix = `Downloading WPR archive (${i + 1}/${missing.length})`;
      this.env.setRunProgress(1, `${prefix}: ${target.url}`);
      this.env.log(`${prefix}: ${target.url}`, 'info', 'system');
      await this.downloadTrackedArchive(
          target.url,
          true,
          (loaded, total) => {
            if (total > 0) {
              const itemFrac = Math.min(1, loaded / total);
              const overallPct = Math.max(
                  1, Math.round(((i + itemFrac) / missing.length) * 15));
              // Storing a large archive takes a while after the last byte.
              const detail = loaded >= total ?
                  'saving...' :
                  `${formatMegabytes(loaded)}/${formatMegabytes(total)} MB`;
              this.env.setRunProgress(overallPct, `${prefix} — ${detail}`);
            }
          },
          () => {
            this.env.setRunProgress(
                1, 'Sign in with Google to download WPR archives...');
          },
      );
    }
    await this.rescan();
  }

  /**
   * Of `missing`, the archives that a signed-out visitor can read. The rest
   * are marked as needing a sign-in. Public buckets are probed with the
   * first archive only.
   */
  private async anonymouslyReadable(missing: BenchmarkArchiveRef[]):
      Promise<BenchmarkArchiveRef[]> {
    const candidates: BenchmarkArchiveRef[] = [];
    for (const archive of missing) {
      if (this.services.requiresSignIn(archive.url)) {
        this.skipReasons.set(archive.url, 'needs-auth');
      } else {
        candidates.push(archive);
      }
    }
    if (candidates.length === 0) {
      return [];
    }
    try {
      await this.services.probeAnonymousAccess(candidates[0].url);
    } catch (probeErr) {
      if (this.services.isAuthError(probeErr)) {
        for (const archive of candidates) {
          this.skipReasons.set(archive.url, 'needs-auth');
        }
      }
      return [];
    }
    return candidates;
  }

  /**
   * Downloads `targets` one by one while showing how far each got. What
   * fails is marked, and reported in `errors` unless it is a silent
   * unauthenticated download that only lacked a sign-in.
   */
  private async downloadWatched(
      targets: BenchmarkArchiveRef[], interactive: boolean,
      errors: string[]): Promise<void> {
    for (let i = 0; i < targets.length; i++) {
      const target = targets[i];
      // The choice of archives may have changed while downloading.
      if (!this.activeArchives.some((a) => a.url === target.url)) {
        continue;
      }
      const label = `Downloading (${i + 1}/${targets.length}): ${target.url}`;
      this.setProgress({label, percent: 0});
      try {
        await this.downloadTrackedArchive(
            target.url, interactive, (loaded, total) => {
              if (total > 0) {
                const percent =
                    Math.min(100, Math.round((loaded / total) * 100));
                this.setProgress({label, percent});
              }
            });
      } catch (err) {
        if (!interactive && !this.services.accessToken() &&
            this.services.isAuthError(err)) {
          this.skipReasons.set(target.url, 'needs-auth');
          continue;
        }
        const msg = errorMessage(err);
        this.skipReasons.set(target.url, 'failed');
        errors.push(msg);
        this.env.log(`Archive download failed: ${msg}`, 'error', 'system');
      }
    }
  }

  private async downloadTrackedArchive(
      url: string,
      allowAuthPrompt: boolean,
      onProgress: DownloadProgressHandler,
      onBeforeAuthPrompt?: () => void,
      ): Promise<void> {
    this.downloadingUrl = url;
    void this.rescan();
    try {
      const token = this.services.accessToken();
      try {
        await this.fetchArchive(url, token, onProgress);
      } catch (err) {
        if (allowAuthPrompt && !token && this.services.isAuthError(err)) {
          onBeforeAuthPrompt?.();
          await this.services.signIn(url);
          this.env.onSignedIn();
          try {
            await this.fetchArchive(
                url, this.services.accessToken(), onProgress);
          } catch (retryErr) {
            this.recordAuthError(retryErr, url);
            throw retryErr;
          }
        } else {
          if (token || allowAuthPrompt) {
            this.recordAuthError(err, url);
          }
          throw err;
        }
      }
      this.setAuthError(null);
      this.skipReasons.delete(url);
      this.env.log(`Cached archive: ${url}`, 'success', 'system');
    } finally {
      this.downloadingUrl = '';
    }
  }

  /** Downloads `url`, joining a download of it that is under way. */
  private fetchArchive(
      url: string, token: string,
      onProgress?: DownloadProgressHandler): Promise<CachedRecording> {
    let pending = this.downloads.get(url);
    if (!pending) {
      pending = this.services.download(url, token, onProgress).finally(() => {
        this.downloads.delete(url);
      });
      this.downloads.set(url, pending);
    }
    return pending;
  }

  private archiveNeedsAuth(url: string): boolean {
    return this.services.requiresSignIn(url) ||
        this.skipReasons.get(url) === 'needs-auth';
  }

  private anyActiveArchiveNeedsAuth(): boolean {
    return this.activeArchives.some((a) => this.archiveNeedsAuth(a.url));
  }

  private async missingArchives(includeSkipped: boolean):
      Promise<BenchmarkArchiveRef[]> {
    const missing: BenchmarkArchiveRef[] = [];
    for (const archive of this.activeArchives) {
      if (!includeSkipped && this.skipReasons.has(archive.url)) {
        continue;
      }
      if (!await this.services.getCached(archive.url)) {
        missing.push(archive);
      }
    }
    return missing;
  }

  private scheduleAutoDownload(
      delayMs: number = ARCHIVE_AUTO_DOWNLOAD_DELAY_MS): void {
    this.cancelAutoDownload();
    if (this.isDisposed) {
      return;
    }
    this.cancelAutoDownloadTimer = this.startTimer(() => {
      this.cancelAutoDownloadTimer = null;
      void this.downloadMissing({interactive: false});
    }, delayMs);
  }

  private cancelAutoDownload(): void {
    this.cancelAutoDownloadTimer?.();
    this.cancelAutoDownloadTimer = null;
  }

  private setProgress(progress: RecordingsProgress|null): void {
    this.progress = progress;
    this.notify('progress');
  }

  private setError(error: string): void {
    this.error = error;
    this.notify('error');
  }

  private setAuthError(authError: RecordingsAuthError|null): void {
    if (this.authError === null && authError === null) {
      return;
    }
    this.authError = authError;
    this.notify('error');
  }

  private recordAuthError(err: unknown, url: string): void {
    if (!this.services.isAuthError(err)) {
      return;
    }
    const info = this.services.describeAuthError?.(err, url) ?? null;
    if (info) {
      this.setAuthError(info);
    }
  }

  private notify(change: RecordingsChange): void {
    for (const listener of this.listeners) {
      listener(change);
    }
  }
}
