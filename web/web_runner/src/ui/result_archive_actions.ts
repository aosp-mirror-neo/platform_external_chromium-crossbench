// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * What can be done with the results of a batch or of one of its stories:
 * saving them as a local `.zip` or `.tar.gz`, and uploading the `.tar.gz` to
 * Cloud Storage, including signing in for that and retrying as someone else
 * when the bucket refuses.
 */

import {isGcsUploadAuthError, uploadGcsArchive} from '../cloud/gcs_client';
import {GCS_READWRITE_SCOPE, getAuthStatus, getEffectiveAccessToken, setManualAccessToken, signInWithGooglePopup} from '../cloud/gis_auth';
import {buildResultArchiveFilename} from '../model/results_format';
import {type ResultBatch, type ResultsHistory} from '../model/results_history';
import {type AsyncEngineApi, type LogHandler} from '../protocol/worker_protocol';
import {errorMessage} from '../util/errors';

import {btn, clearAndHide, copyWithFeedback, downloadBlob, el, setBanner, setVisible} from './dom';

/** The part of the engine that packs results into archives. */
export type ResultArchiveSource =
    Pick<AsyncEngineApi, 'exportResultsZip'|'createUploadArchive'>;

/** One press of an upload button: what to upload and where to report. */
export interface UploadRequest {
  button: HTMLButtonElement;
  batch: ResultBatch;
  /** The one story to upload, or undefined for the whole batch. */
  storyName?: string;
  resultBox: HTMLElement;
  errorBox: HTMLElement;
}

interface ResultArchiveActionsDeps {
  getEngine: () => ResultArchiveSource | null;
  history: ResultsHistory;
  log: LogHandler;
  /** Called when the upload sign-in or token changed. */
  onUploadAuthChanged: () => void;
  /** Everything under it that shows an upload error is cleared together. */
  resultsCard: HTMLElement;
  uploadPanel: HTMLDetailsElement;
  uploadTargetInput: HTMLInputElement;
}

/** Shows where an upload went, with a button that copies the URL. */
export function showUploadedUrl(box: HTMLElement, uploadedGsUrl: string): void {
  box.replaceChildren(
      el('span', {text: 'Uploaded: '}),
      el('code', {text: uploadedGsUrl}),
      btn('Copy URI', (_, copyBtn) => copyWithFeedback(copyBtn, uploadedGsUrl)),
  );
  setVisible(box, true);
}

export class ResultArchiveActions {
  constructor(private readonly deps: ResultArchiveActionsDeps) {}

  /** Clears the upload error of the current batch, past ones and stories. */
  clearUploadErrors(): void {
    const banners = this.deps.resultsCard.querySelectorAll<HTMLElement>(
        '.upload-error-banner');
    for (const banner of Array.from(banners)) {
      clearAndHide(banner);
    }
  }

  /** Saves `batch`, or only its story `storyName`, as a local file. */
  async download(
      button: HTMLButtonElement, batch: ResultBatch, ext: 'zip'|'tar.gz',
      storyName?: string): Promise<void> {
    const engine = this.deps.getEngine();
    if (!engine) {
      return;
    }
    button.disabled = true;
    try {
      const bytes = ext === 'zip' ?
          await engine.exportResultsZip(batch.summary.runDir, storyName) :
          (await engine.createUploadArchive(batch.summary.runDir, storyName))
              .bytes;
      const filename = buildResultArchiveFilename(batch, ext, storyName);
      const mime = ext === 'zip' ? 'application/zip' : 'application/gzip';
      downloadBlob(bytes, filename, mime);
      this.deps.log(`Exported ${filename}.`, 'success', 'system');
    } catch (err) {
      this.deps.log(
          `Failed to export .${ext}: ${errorMessage(err)}`, 'error', 'system');
    } finally {
      button.disabled = false;
    }
  }

  /**
   * Uploads what `request` names to the bucket in the upload target field,
   * signing in for upload first if needed, or anyway when
   * `forceAccountSwitch` is set.
   */
  async upload(request: UploadRequest, forceAccountSwitch = false):
      Promise<void> {
    const {button, resultBox, errorBox} = request;
    const engine = this.deps.getEngine();
    this.clearUploadErrors();
    clearAndHide(resultBox);
    if (!engine) {
      return;
    }
    const targetUrl = this.deps.uploadTargetInput.value.trim();
    if (!targetUrl.startsWith('gs://')) {
      this.askForUploadTarget(errorBox);
      return;
    }

    button.disabled = true;
    const origLabel = button.textContent;
    button.textContent = 'Uploading...';
    try {
      await this.ensureUploadSignIn(forceAccountSwitch);
      const uploadedGsUrl =
          await this.uploadArchive(engine, request, targetUrl);
      showUploadedUrl(resultBox, uploadedGsUrl);
    } catch (err) {
      this.showUploadFailure(request, err);
    } finally {
      button.disabled = false;
      button.textContent = origLabel;
    }
  }

  private askForUploadTarget(errorBox: HTMLElement): void {
    this.deps.uploadPanel.setAttribute('open', '');
    this.deps.uploadTargetInput.focus();
    setBanner(
        errorBox,
        'Please specify a valid gs:// bucket URL ' +
            '(e.g. gs://web-power-crossbench-export/).');
  }

  private async ensureUploadSignIn(forceAccountSwitch: boolean): Promise<void> {
    if (!forceAccountSwitch && getAuthStatus('upload').hasWriteAccess) {
      return;
    }
    this.deps.log(
        'Requesting Google Cloud Storage upload authorization ' +
            '(keeping WPR download sign-in unchanged)...',
        'info', 'system');
    await signInWithGooglePopup({
      scope: GCS_READWRITE_SCOPE,
      target: 'upload',
    });
    this.deps.onUploadAuthChanged();
  }

  /** Packs and uploads. Returns the `gs://` URL the archive now has. */
  private async uploadArchive(
      engine: ResultArchiveSource, request: UploadRequest,
      targetUrl: string): Promise<string> {
    const {batch, storyName} = request;
    const token = getEffectiveAccessToken('upload');
    const payload =
        await engine.createUploadArchive(batch.summary.runDir, storyName);
    const scopeLabel = storyName ? `story ${storyName}` : 'all results';
    this.deps.log(
        `Uploading ${scopeLabel} as ${payload.filename} (${
            (payload.bytes.byteLength / 1024).toFixed(1)} KB) to ${
            targetUrl}...`,
        'info', 'system');

    const uploadedGsUrl = await uploadGcsArchive(
        targetUrl, payload.filename, payload.bytes, token);
    this.deps.history.recordUpload(
        batch.summary.runDir, storyName, uploadedGsUrl);
    this.deps.log(
        `Uploaded ${scopeLabel} to ${uploadedGsUrl}`, 'success', 'system');
    return uploadedGsUrl;
  }

  private showUploadFailure(request: UploadRequest, err: unknown): void {
    const msg = errorMessage(err);
    const triedEmail = getAuthStatus('upload').email;
    this.deps.log(`GCS upload failed: ${msg}`, 'error', 'system');
    if (!isGcsUploadAuthError(err)) {
      setBanner(request.errorBox, msg);
      return;
    }
    this.showUploadAuthError(request, msg, triedEmail);
  }

  /**
   * Explains that the bucket refused the upload, and offers to retry as
   * another Google account or with a pasted token.
   */
  private showUploadAuthError(
      request: UploadRequest, rawMessage: string,
      activeEmail: string|undefined): void {
    const whoSuffix = activeEmail ? ` (tried as ${activeEmail})` : '';
    const tokenInput = el('input', {
      type: 'password',
      placeholder: 'Or paste gcloud print-access-token for upload',
      autocomplete: 'off',
      className: 'upload-retry-token-input',
    });
    request.errorBox.replaceChildren(
        el('div', {
          text: `${rawMessage}${whoSuffix} ` +
              'You can sign in with a different Google account or paste an ' +
              'upload token below; your WPR archive download sign-in stays ' +
              'unchanged.',
        }),
        el(
            'div',
            {className: 'flex-row u-mt-8'},
            btn('Use Different Google Account & Retry',
                () => this.upload(request, true),
                'btn btn-google btn-sm upload-switch-retry-btn'),
            tokenInput,
            btn('Apply Token & Retry',
                () => this.retryWithToken(request, tokenInput),
                'btn btn-secondary btn-sm upload-token-retry-btn'),
            ),
    );
    setVisible(request.errorBox, true);
  }

  // The token is kept in memory only, and never logged.
  private async retryWithToken(
      request: UploadRequest, tokenInput: HTMLInputElement): Promise<void> {
    if (!tokenInput.value.trim()) {
      tokenInput.focus();
      return;
    }
    setManualAccessToken(tokenInput.value, 'upload');
    tokenInput.value = '';
    this.clearUploadErrors();
    this.deps.onUploadAuthChanged();
    await this.upload(request);
  }
}
