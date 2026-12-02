// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The recordings a benchmark replays, as the rest of the page uses them:
 * `RecordingsModel` wired to the browser's archive cache, Cloud Storage and
 * the Google sign-in, with `RecordingsView` drawing it.
 */

import {bucketRequiresOAuth, deleteCachedGcsArchive, downloadGcsArchive, fetchGcsMetadata, GcsError, getCachedGcsArchive, isGcsAuthError, parseGcsUrl} from '../cloud/gcs_client';
import {GCS_READONLY_SCOPE, getAuthStatus, getEffectiveAccessToken, signInWithGooglePopup, signOutGoogleSession} from '../cloud/gis_auth';
import {type BenchmarkArchiveRef} from '../model/catalog';
import {type RecordingsAuthError, RecordingsModel} from '../model/recordings';
import {type LogHandler} from '../protocol/worker_protocol';
import {errorMessage} from '../util/errors';

import {RecordingsView} from './recordings_view';

interface RecordingsHost {
  log: LogHandler;
  isBenchmarkRunning(): boolean;
  setRunProgress(percent: number, label: string): void;
  refreshAuthUi(): void;
  setSignInCovered(isCovered: boolean): void;
  requiredArchives(): BenchmarkArchiveRef[];
}

function bucketFromUrl(url: string): string {
  try {
    return parseGcsUrl(url).bucket;
  } catch {
    return '';
  }
}

function describeGcsAuthError(error: unknown, url: string): RecordingsAuthError|
    null {
  if (!isGcsAuthError(error) || !(error instanceof GcsError)) {
    return null;
  }
  return {
    bucket: error.bucket || bucketFromUrl(url),
    reason: error.authReason ?? 'forbidden',
    email: error.accountEmail || getAuthStatus('download').email || '',
    message: errorMessage(error),
    probeUrl: url,
  };
}

export class RecordingsController {
  private readonly model: RecordingsModel;
  private readonly view: RecordingsView;

  constructor(host: RecordingsHost) {
    this.model = new RecordingsModel(
        {
          log: (text, level, stream) => host.log(text, level, stream),
          isBenchmarkRunning: () => host.isBenchmarkRunning(),
          setRunProgress: (percent, label) =>
              host.setRunProgress(percent, label),
          onSignedIn: () => host.refreshAuthUi(),
          requiredArchives: () => host.requiredArchives(),
        },
        {
          getCached: (url) => getCachedGcsArchive(url),
          deleteCached: (url) => deleteCachedGcsArchive(url),
          download: (url, token, onProgress) =>
              downloadGcsArchive(url, token, onProgress),
          probeAnonymousAccess: (url) => fetchGcsMetadata(url, ''),
          isAuthError: (error) => isGcsAuthError(error),
          requiresSignIn: (url) => bucketRequiresOAuth(url),
          accessToken: () => getEffectiveAccessToken(),
          signIn: (probeUrl) => signInWithGooglePopup({
            scope: GCS_READONLY_SCOPE,
            context: 'wpr',
            probeUrl,
          }),
          switchAccount: (probeUrl) => {
            signOutGoogleSession('download');
            return signInWithGooglePopup({
              scope: GCS_READONLY_SCOPE,
              context: 'wpr',
              probeUrl,
            });
          },
          describeAuthError: (error, url) => describeGcsAuthError(error, url),
        });
    this.view = new RecordingsView(this.model, host);
  }

  bindDom(): void {
    this.view.bindEvents();
  }

  /** Resets custom archive additions when the active benchmark changes. */
  async resetForBenchmarkChange(): Promise<void> {
    this.view.forgetDrawerToggle();
    await this.model.resetForBenchmarkChange();
  }

  /** True when the next run must sign in before it can fetch an archive. */
  needsSignInToDownload(): boolean {
    return this.model.needsSignInToDownload();
  }

  /** A representative archive URL to probe during sign-in, or null. */
  probeArchiveUrl(): string|null {
    return this.model.probeArchiveUrl();
  }

  /** Clears any displayed authorization error before starting a new run. */
  clearAuthError(): void {
    this.model.clearAuthError();
  }

  /** Retries what a missing or changed sign-in had blocked. */
  onCredentialsChanged(): void {
    this.model.onCredentialsChanged();
  }

  /** Stops the pending automatic download, and any later one. */
  dispose(): void {
    this.model.dispose();
  }

  /**
   * Works out the archives the current benchmark, stories and command line
   * need. When the set changed, or `force` is true, re-renders the list and
   * queues an automatic download.
   */
  refresh(force = false): Promise<void> {
    return this.model.refresh(force);
  }

  /** Returns the bytes of `url` for the engine, downloading if uncached. */
  bytesForWorker(url: string): Promise<Uint8Array> {
    return this.model.bytesForWorker(url);
  }

  /**
   * Updates the section's header, badges and buttons from the current
   * state, without re-reading the cache.
   */
  syncUi(): void {
    this.view.renderHeader();
  }

  /** Re-reads the cache and redraws the list of archives. */
  render(): Promise<void> {
    return this.model.rescan();
  }

  /**
   * Downloads every archive the run needs and does not have, after
   * `initialSignIn` if given. Throws if one cannot be fetched.
   */
  ensureBeforeRun(initialSignIn: Promise<unknown>|null): Promise<void> {
    return this.model.ensureBeforeRun(initialSignIn);
  }
}
