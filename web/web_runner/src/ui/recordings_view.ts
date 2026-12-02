// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The recordings part of Story Configuration: the section header that sums
 * up what is cached, the list of archives with their Evict and Download
 * buttons, the field that adds an archive, and the progress and error of a
 * download. It draws what `RecordingsModel` holds.
 */

import {type ArchiveHighlightTone, archiveRowBadgeClass, archiveRowLabel, SIGN_IN_AND_DOWNLOAD_LABEL} from '../model/archive_selection';
import {type RecordingRow, type RecordingsChange, type RecordingsModel} from '../model/recordings';

import {btn, el, requireChild, requireElement, setBanner, setStatusBadge, setVisible} from './dom';

/** What the view needs from the page around it. */
export interface RecordingsViewHost {
  isBenchmarkRunning(): boolean;
  /**
   * Told whether the section's own button already starts the sign-in, which
   * makes a second sign-in or Renew button next to it redundant.
   */
  setSignInCovered(isCovered: boolean): void;
}

const TONE_CLASSES = ['tone-ready', 'tone-info', 'tone-warning', 'tone-error'];

export class RecordingsView {
  // The drawer follows the state of the downloads until the user toggles it.
  private drawerUserToggled = false;
  private drawerAutoOpened = false;

  private readonly drawer: HTMLDetailsElement;
  private readonly drawerSummary: HTMLElement;
  private readonly drawerTitle: HTMLSpanElement;
  private readonly summaryBadge: HTMLSpanElement;
  private readonly cacheAllButton: HTMLButtonElement;
  private readonly checklist: HTMLDivElement;
  private readonly customArchiveInput: HTMLInputElement;
  private readonly addCustomArchiveButton: HTMLButtonElement;
  private readonly progressWrap: HTMLDivElement;
  private readonly progressBar: HTMLDivElement;
  private readonly progressText: HTMLDivElement;
  private readonly errorBox: HTMLDivElement;

  constructor(
      private readonly model: RecordingsModel,
      private readonly host: RecordingsViewHost) {
    this.drawer = requireElement('archive-details-drawer', HTMLDetailsElement);
    this.drawerSummary = requireChild(this.drawer, 'summary', HTMLElement);
    this.drawerTitle = requireElement('archive-drawer-title', HTMLSpanElement);
    this.summaryBadge =
        requireElement('archive-summary-badge', HTMLSpanElement);
    this.cacheAllButton =
        requireElement('btn-cache-all-archives', HTMLButtonElement);
    this.checklist = requireElement('archive-checklist', HTMLDivElement);
    this.customArchiveInput =
        requireElement('custom-archive-input', HTMLInputElement);
    this.addCustomArchiveButton =
        requireElement('btn-add-custom-archive', HTMLButtonElement);
    this.progressWrap = requireElement('archive-progress-wrap', HTMLDivElement);
    this.progressBar = requireElement('archive-progress-bar', HTMLDivElement);
    this.progressText = requireElement('archive-progress-text', HTMLDivElement);
    this.errorBox = requireElement('archive-error-box', HTMLDivElement);

    this.model.subscribe((change) => this.handleModelChanged(change));
  }

  /** Starts acting on the user's clicks. */
  bindEvents(): void {
    this.addCustomArchiveButton.addEventListener('click', () => {
      if (this.model.addCustomArchive(this.customArchiveInput.value.trim())) {
        this.customArchiveInput.value = '';
      }
    });

    this.cacheAllButton.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      void this.model.downloadMissing({interactive: true});
    });

    this.drawerSummary.addEventListener('click', (e) => {
      if (e.target instanceof Element && e.target.closest('button')) {
        return;
      }
      this.drawerUserToggled = true;
      this.drawerAutoOpened = false;
    });
  }

  /** Lets the drawer follow the state of the downloads again. */
  forgetDrawerToggle(): void {
    this.drawerUserToggled = false;
  }

  /**
   * Updates the section's header, badges and buttons from the current
   * state, without re-reading the cache.
   */
  renderHeader(): void {
    const pres = this.model.sectionPresentation();
    this.drawerTitle.textContent = pres.drawerTitle;
    this.setDrawerTone(pres.drawerTone);

    setVisible(this.summaryBadge, pres.badgeText !== null);
    if (pres.badgeText !== null) {
      setStatusBadge(this.summaryBadge, pres.badgeText, pres.badgeVariant);
    }

    setVisible(this.cacheAllButton, pres.ctaLabel !== null);
    this.cacheAllButton.textContent = pres.ctaLabel ?? '';
    // A pending sign-in is the one thing that stands out, in orange.
    let ctaClass = 'btn btn-secondary btn-sm';
    if (pres.needsSignIn) {
      ctaClass = 'btn btn-attention btn-sm';
    } else if (pres.ctaPrimary) {
      ctaClass = 'btn btn-sm';
    }
    this.cacheAllButton.className = ctaClass;
    this.cacheAllButton.disabled = this.host.isBenchmarkRunning();

    // The CTA already signs in, so a second sign-in or Renew button next to it
    // would be redundant.
    this.host.setSignInCovered(pres.ctaLabel === SIGN_IN_AND_DOWNLOAD_LABEL);
    this.followDownloadState(pres.autoExpandDrawer);
  }

  private handleModelChanged(change: RecordingsChange): void {
    switch (change) {
      case 'rows':
        this.renderList();
        this.renderHeader();
        return;
      case 'status':
        this.renderHeader();
        return;
      case 'progress':
        this.renderProgress();
        return;
      case 'error':
        setBanner(this.errorBox, this.model.getError());
        return;
    }
  }

  private setDrawerTone(tone: ArchiveHighlightTone): void {
    this.drawer.classList.remove(...TONE_CLASSES);
    if (tone !== 'none') {
      this.drawer.classList.add(`tone-${tone}`);
    }
  }

  /** Opens the drawer for what needs attention, and closes it afterwards. */
  private followDownloadState(autoExpand: boolean): void {
    if (this.drawerUserToggled) {
      return;
    }
    if (autoExpand && !this.drawer.hasAttribute('open')) {
      this.drawer.setAttribute('open', '');
      this.drawerAutoOpened = true;
    } else if (!autoExpand && this.drawerAutoOpened) {
      this.drawer.removeAttribute('open');
      this.drawerAutoOpened = false;
    }
  }

  private renderList(): void {
    const rows = this.model.getRows();
    if (rows.length === 0) {
      this.checklist.replaceChildren(el('div', {
        className: 'muted-note',
        text: 'This benchmark runs directly without pre-recorded GCS WPR ' +
            'archives. You can still add a custom gs:// archive below if ' +
            'needed.',
      }));
      return;
    }
    this.checklist.replaceChildren(...rows.map((row) => this.buildRow(row)));
  }

  private buildRow(row: RecordingRow): HTMLElement {
    return el(
        'div',
        {className: 'archive-row'},
        el('span', {
          className: 'status-badge ' + archiveRowBadgeClass(row.state),
          text: archiveRowLabel(row.state, row.cachedSize),
        }),
        el(
            'div',
            {className: 'archive-info-col'},
            el('code', {text: row.url}),
            row.label ? el('span', {
              className: 'archive-story-tag',
              text: ` (${row.label})`,
            }) :
                        null,
            ),
        this.buildRowAction(row),
    );
  }

  // An evicted archive is not fetched again behind the user's back, so its
  // row offers the download where Evict was.
  private buildRowAction(row: RecordingRow): HTMLElement|null {
    if (row.isCached) {
      return btn('Evict', () => this.model.evict(row.url));
    }
    if (row.state !== 'evicted') {
      return null;
    }
    return btn('Download', () => {
      if (!this.host.isBenchmarkRunning()) {
        void this.model.downloadMissing({interactive: true, onlyUrl: row.url});
      }
    });
  }

  private renderProgress(): void {
    const progress = this.model.getProgress();
    setVisible(this.progressWrap, progress !== null);
    if (!progress) {
      return;
    }
    this.progressText.textContent = progress.label;
    this.progressBar.style.width = `${progress.percent}%`;
  }
}
