// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The Results card: the batch of the latest run with its score tables and
 * stories, the collapsible batches of earlier runs, and the buttons that
 * save or upload each of them. It draws what `ResultsHistory` holds.
 */

import {GCS_READWRITE_SCOPE} from '../cloud/gis_auth';
import {formatBatchHeader} from '../model/results_format';
import {type ResultBatch, type ResultBatchOptions, ResultsHistory, type ResultsHistoryChange} from '../model/results_history';
import {type BenchmarkResultsSummary, type LogHandler, type StoryResultSummary} from '../protocol/worker_protocol';

import {btn, clearAndHide, el, requireElement, setVisible} from './dom';
import {GisAuthControlGroup} from './gis_auth_ui';
import {ResultArchiveActions, type ResultArchiveSource, showUploadedUrl} from './result_archive_actions';
import {buildBatchStatusBadge, buildResultTableBlock} from './results_tables';

/** The buttons of a batch or story and where its uploads are reported. */
interface ArchiveActionSet {
  buttons: HTMLButtonElement[];
  uploadOk: HTMLElement;
  uploadErr: HTMLElement;
}

export class ResultsController {
  private readonly history = new ResultsHistory();
  private readonly expandedPastRunDirs = new Set<string>();
  private userEditedUploadTarget = false;
  private readonly uploadAuthUi: GisAuthControlGroup;
  private readonly archives: ResultArchiveActions;

  private readonly card: HTMLElement;
  private readonly currentActions: HTMLDivElement;
  private readonly downloadZipButton: HTMLButtonElement;
  private readonly downloadTarButton: HTMLButtonElement;
  private readonly tablesHost: HTMLDivElement;
  private readonly uploadPanel: HTMLDetailsElement;
  private readonly uploadTargetInput: HTMLInputElement;
  private readonly uploadButton: HTMLButtonElement;
  private readonly uploadResultBox: HTMLDivElement;
  private readonly uploadErrorBox: HTMLDivElement;
  private readonly pastHost: HTMLDivElement;

  constructor(
      getEngine: () => ResultArchiveSource | null,
      private readonly onLog: LogHandler,
      private readonly onAuthChanged?: () => void,
  ) {
    this.card = requireElement('results-card', HTMLElement);
    this.currentActions =
        requireElement('current-batch-actions', HTMLDivElement);
    this.downloadZipButton =
        requireElement('btn-download-zip', HTMLButtonElement);
    this.downloadTarButton =
        requireElement('btn-download-targz', HTMLButtonElement);
    this.tablesHost = requireElement('results-tables-host', HTMLDivElement);
    this.uploadPanel =
        requireElement('current-upload-panel', HTMLDetailsElement);
    this.uploadTargetInput =
        requireElement('upload-target-input', HTMLInputElement);
    this.uploadButton = requireElement('btn-upload-gcs', HTMLButtonElement);
    this.uploadResultBox = requireElement('upload-result-box', HTMLDivElement);
    this.uploadErrorBox = requireElement('upload-error-box', HTMLDivElement);
    this.pastHost = requireElement('past-results-host', HTMLDivElement);

    this.archives = new ResultArchiveActions({
      getEngine,
      history: this.history,
      log: this.onLog,
      onUploadAuthChanged: () => this.handleUploadSignIn(),
      resultsCard: this.card,
      uploadPanel: this.uploadPanel,
      uploadTargetInput: this.uploadTargetInput,
    });
    this.uploadAuthUi = new GisAuthControlGroup({
      target: 'upload',
      scope: GCS_READWRITE_SCOPE,
      clusterId: 'upload-auth-cluster',
      badgeId: 'upload-auth-status-badge',
      renewBtnId: 'btn-upload-renew',
      signInBtnId: 'btn-upload-switch-account',
      signOutBtnId: 'btn-upload-signout',
      manualInputId: 'upload-manual-token-input',
      saveManualBtnId: 'btn-save-upload-manual-token',
      signInLabel: 'Sign in for Upload',
      contextLabel: 'GCS upload',
      onChanged: () => this.handleUploadAuthControlsChanged(),
      onLog: (text, level, stream) => this.onLog(text, level, stream),
    });
    this.history.subscribe((change) => this.handleHistoryChanged(change));
  }

  bindDom(): void {
    this.uploadTargetInput.addEventListener('input', () => {
      this.userEditedUploadTarget =
          this.uploadTargetInput.value.trim().length > 0;
      this.archives.clearUploadErrors();
    });
    this.bindCurrentDownloadButton(this.downloadZipButton, 'zip');
    this.bindCurrentDownloadButton(this.downloadTarButton, 'tar.gz');
    this.uploadButton.addEventListener('click', () => {
      const batch = this.history.getCurrentBatch();
      if (batch) {
        void this.archives.upload({
          button: this.uploadButton,
          batch,
          resultBox: this.uploadResultBox,
          errorBox: this.uploadErrorBox,
        });
      }
    });

    this.uploadAuthUi.bindDom();
    this.refreshUploadAuthUI();
  }

  private bindCurrentDownloadButton(
      button: HTMLButtonElement, ext: 'zip'|'tar.gz'): void {
    button.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      const batch = this.history.getCurrentBatch();
      if (batch) {
        void this.archives.download(button, batch, ext);
      }
    });
  }

  /** The upload flow signed in: the errors on show are still about it. */
  private handleUploadSignIn(): void {
    this.refreshUploadAuthUI();
    this.onAuthChanged?.();
  }

  /** The user changed the upload sign-in, which makes old errors stale. */
  private handleUploadAuthControlsChanged(): void {
    this.archives.clearUploadErrors();
    this.handleUploadSignIn();
  }

  refreshUploadAuthUI(): void {
    this.uploadAuthUi.refresh();
  }

  applySuggestedUploadBucket(defaultBucket: string): void {
    if (this.userEditedUploadTarget) {
      return;
    }
    if (!defaultBucket && this.history.getCurrentBatch() &&
        this.uploadTargetInput.value.trim()) {
      return;
    }
    this.uploadTargetInput.value = defaultBucket;
    if (defaultBucket.trim().startsWith('gs://')) {
      this.archives.clearUploadErrors();
    }
  }

  /**
   * Moves any active result batch into `Previous Batches` as soon as a new
   * benchmark run starts so stale scores do not stay in the current slot.
   */
  beginNewRun(): void {
    this.history.beginNewRun();
  }

  /**
   * Clears the in-progress state if a run finishes or is interrupted without
   * calling `renderSummary` for a new results directory.
   */
  finishRun(): void {
    this.history.finishRun();
  }

  renderSummary(
      summary: BenchmarkResultsSummary,
      options: ResultBatchOptions = {},
      ): void {
    this.history.recordSummary(summary, options);
  }

  private handleHistoryChanged(change: ResultsHistoryChange): void {
    if (change.kind === 'upload') {
      // The upload flow reports next to the button that started it.
      return;
    }
    if (change.currentBatchChanged) {
      clearAndHide(this.uploadResultBox);
      this.archives.clearUploadErrors();
    }
    this.render();
  }

  private render(): void {
    const currentBatch = this.history.getCurrentBatch();
    setVisible(this.card, this.history.hasBatches());
    setVisible(this.currentActions, currentBatch !== null);
    setVisible(this.uploadPanel, currentBatch !== null);
    if (!this.history.hasBatches()) {
      return;
    }
    this.renderCurrentBatch(currentBatch);
    this.renderPastBatches();
  }

  private renderCurrentBatch(batch: ResultBatch|null): void {
    if (batch) {
      this.tablesHost.replaceChildren(this.buildBatchContent(batch, true));
    } else if (this.history.isRunInProgress()) {
      this.tablesHost.replaceChildren(el('p', {
        className: 'muted-note',
        text: 'Run in progress — results for the active run will appear here ' +
            'when finished.',
      }));
    } else {
      this.tablesHost.replaceChildren();
    }

    if (batch?.uploadedGsUrl) {
      showUploadedUrl(this.uploadResultBox, batch.uploadedGsUrl);
    } else {
      clearAndHide(this.uploadResultBox);
    }
  }

  private renderPastBatches(): void {
    const pastBatches = this.history.getPastBatches();
    if (pastBatches.length === 0) {
      this.pastHost.replaceChildren();
      return;
    }
    const hasTopContent = this.history.getCurrentBatch() !== null ||
        this.history.isRunInProgress();
    this.pastHost.replaceChildren(el(
        'div',
        {
          className: hasTopContent ? 'past-batches-section' :
                                     'past-batches-section no-current-batch',
        },
        el('h4', {
          className: 'past-batches-heading',
          text: `Previous Batches (${pastBatches.length})`,
        }),
        pastBatches.map((batch) => this.buildPastBatch(batch)),
        ));
  }

  /**
   * Builds the `[Download .zip, Download .tar.gz, Upload .tar.gz to GCS]`
   * button set and paired upload status/error banners for a batch or story.
   */
  private buildArchiveActionSet(
      batch: ResultBatch, storyName?: string,
      fullWidthBanners = false): ArchiveActionSet {
    const zipLabel = storyName ? 'Download .zip' : 'Download all (.zip)';
    const tarLabel = storyName ? 'Download .tar.gz' : 'Download all (.tar.gz)';
    const gcsLabel =
        storyName ? 'Upload .tar.gz to GCS' : 'Upload all (.tar.gz) to GCS';

    const widthClass = fullWidthBanners ? ' u-full-width' : '';
    const uploadOk =
        el('div', {className: 'upload-result-box' + widthClass, hidden: true});
    const existingUrl = storyName ? batch.storyUploadedGsUrls.get(storyName) :
                                    batch.uploadedGsUrl;
    if (existingUrl) {
      showUploadedUrl(uploadOk, existingUrl);
    }
    const uploadErr = el('div', {
      className: 'error-banner upload-error-banner' + widthClass,
      hidden: true,
    });

    const btnZip = btn(zipLabel, (_, button) => {
      void this.archives.download(button, batch, 'zip', storyName);
    });
    const btnTar = btn(tarLabel, (_, button) => {
      void this.archives.download(button, batch, 'tar.gz', storyName);
    });
    const btnUpload = btn(gcsLabel, (_, button) => {
      void this.archives.upload({
        button,
        batch,
        storyName,
        resultBox: uploadOk,
        errorBox: uploadErr,
      });
    }, 'btn btn-google btn-sm');

    return {buttons: [btnZip, btnTar, btnUpload], uploadOk, uploadErr};
  }

  private buildPastBatch(batch: ResultBatch): HTMLElement {
    const runDir = batch.summary.runDir;
    const {buttons, uploadOk, uploadErr} = this.buildArchiveActionSet(batch);
    const details = el(
        'details',
        {
          className: 'past-batch-details',
          dataset: {runDir},
          attrs: {open: this.expandedPastRunDirs.has(runDir)},
        },
        el(
            'summary',
            {className: 'past-batch-summary'},
            el('span', {text: formatBatchHeader(batch)}),
            buildBatchStatusBadge(batch),
            ),
        el(
            'div',
            {className: 'past-batch-body'},
            el('div', {className: 'past-batch-toolbar'}, buttons),
            uploadOk,
            uploadErr,
            this.buildBatchContent(batch, false),
            ),
    );
    // A batch that the user opened stays open when the list is redrawn.
    details.addEventListener('toggle', () => {
      if (details.hasAttribute('open')) {
        this.expandedPastRunDirs.add(runDir);
      } else {
        this.expandedPastRunDirs.delete(runDir);
      }
    });
    return details;
  }

  private buildBatchContent(batch: ResultBatch, includeMetaBanner: boolean):
      DocumentFragment {
    const frag = document.createDocumentFragment();
    const {summary} = batch;

    if (includeMetaBanner) {
      frag.appendChild(el(
          'div',
          {className: 'result-batch-meta'},
          el('span', {
            className: 'result-batch-title',
            text: formatBatchHeader(batch),
          }),
          buildBatchStatusBadge(batch),
          ));
    }

    if (batch.failed) {
      frag.appendChild(el('p', {
        className: 'muted-note',
        text: 'The run failed. Download the archive for its logs and any ' +
            'partial results.',
      }));
    }

    if (summary.tables.length === 0) {
      if (!batch.failed) {
        frag.appendChild(el('p', {
          className: 'muted-note',
          text: 'Run completed. Download the archive or upload to GCS below ' +
              'to inspect full probe outputs and Perfetto traces.',
        }));
      }
    } else {
      for (const table of summary.tables) {
        frag.appendChild(buildResultTableBlock(table));
      }
    }

    if (summary.stories && summary.stories.length > 0) {
      frag.appendChild(this.buildStoriesSection(batch, summary.stories));
    }
    return frag;
  }

  private buildStoriesSection(
      batch: ResultBatch, stories: StoryResultSummary[]): HTMLElement {
    return el(
        'div',
        {className: 'story-results-section'},
        el('h4', {
          className: 'result-table-heading',
          text: `Individual Story Results (${stories.length})`,
        }),
        el(
            'div',
            {className: 'story-results-list'},
            stories.map((story) => {
              const {buttons, uploadOk, uploadErr} =
                  this.buildArchiveActionSet(batch, story.storyName, true);
              return el(
                  'div',
                  {className: 'story-result-row'},
                  el('code', {text: story.storyName}),
                  el('div', {className: 'story-result-actions'}, buttons),
                  uploadOk,
                  uploadErr,
              );
            }),
            ),
    );
  }
}
