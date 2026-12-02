// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The recordings part of Story Configuration: the section header that sums
 * up what is cached, the list of archives with their Evict and Download
 * buttons, the field that adds an archive, and the progress and error of a
 * download. It draws what `RecordingsModel` holds.
 */

import {parseGcsUrl, PARTNER_LOADLINE_ACCESS_FORM_URL, PARTNER_LOADLINE_BUCKET} from '../cloud/gcs_client';
import {type ArchiveHighlightTone, archiveRowBadgeClass, archiveRowLabel, SIGN_IN_AND_DOWNLOAD_LABEL} from '../model/archive_selection';
import {type RecordingRow, type RecordingsAuthError, type RecordingsChange, type RecordingsModel} from '../model/recordings';

import {btn, clearAndHide, el, requireChild, requireElement, setBanner, setStatusBadge, setVisible} from './dom';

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

function accessRequestFormLink(label: string): HTMLAnchorElement {
  return el('a', {
    text: label,
    attrs: {
      href: PARTNER_LOADLINE_ACCESS_FORM_URL,
      target: '_blank',
      rel: 'noopener noreferrer',
    },
  });
}

function bucketOf(url: string|null): string {
  if (!url) {
    return '';
  }
  try {
    return parseGcsUrl(url).bucket;
  } catch {
    return '';
  }
}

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

  // Basic-mode WPR guidance and Device & Run authorization error recovery.
  private readonly basicNotice: HTMLDivElement;
  private readonly basicNoticeText: HTMLSpanElement;
  private readonly basicSignInButton: HTMLButtonElement;
  private readonly basicProgressWrap: HTMLDivElement;
  private readonly basicProgressBar: HTMLDivElement;
  private readonly basicProgressText: HTMLDivElement;
  private readonly authErrorBox: HTMLDivElement;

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

    this.basicNotice = requireElement('wpr-access-notice', HTMLDivElement);
    this.basicNoticeText =
        requireElement('wpr-access-notice-text', HTMLSpanElement);
    this.basicSignInButton =
        requireElement('btn-basic-signin-download', HTMLButtonElement);
    this.basicProgressWrap =
        requireElement('wpr-basic-progress-wrap', HTMLDivElement);
    this.basicProgressBar =
        requireElement('wpr-basic-progress-bar', HTMLDivElement);
    this.basicProgressText =
        requireElement('wpr-basic-progress-text', HTMLDivElement);
    this.authErrorBox = requireElement('wpr-auth-error', HTMLDivElement);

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

    this.basicSignInButton.addEventListener('click', () => {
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

    this.renderBasicNotice(pres.needsSignIn);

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
        if (this.model.getError() && !this.model.getAuthError()) {
          this.renderError();
        }
        return;
      case 'status':
        this.renderHeader();
        return;
      case 'progress':
        this.renderProgress();
        return;
      case 'error':
        this.renderError();
        this.renderHeader();
        return;
    }
  }

  private renderBasicNotice(needsSignIn: boolean): void {
    const showNotice = needsSignIn && !this.model.getAuthError();
    setVisible(this.basicNotice, showNotice);
    this.basicSignInButton.disabled = this.host.isBenchmarkRunning();
    if (!showNotice) {
      return;
    }
    const bucket =
        bucketOf(this.model.probeArchiveUrl()) || PARTNER_LOADLINE_BUCKET;
    if (bucket === PARTNER_LOADLINE_BUCKET) {
      this.basicNoticeText.replaceChildren(
          'Downloads recorded WPR pages from ',
          el('code', {text: `gs://${PARTNER_LOADLINE_BUCKET}`}),
          ' (cached once in your browser). First time? ',
          accessRequestFormLink('Request access (once)'),
          ', then sign in with that Google account.',
      );
      return;
    }
    this.basicNoticeText.replaceChildren(
        'Downloads recorded WPR pages from ',
        el('code', {text: `gs://${bucket}`}),
        ' (cached once in your browser). Sign in with an authorized Google ' +
            'account.',
    );
  }

  private renderError(): void {
    const plainError = this.model.getError();
    setBanner(this.errorBox, plainError);

    const authError = this.model.getAuthError();
    if (authError) {
      this.authErrorBox.classList.remove('basic-only');
      this.authErrorBox.replaceChildren(this.buildAuthErrorRow(authError));
      setVisible(this.authErrorBox, true);
      return;
    }
    if (plainError) {
      // Advanced mode already shows `#archive-error-box` right above Device &
      // Run, so non-auth download errors only mirror here in Basic mode.
      this.authErrorBox.classList.add('basic-only');
      const retryable =
          this.model.sectionPresentation().ctaLabel === 'Retry Download';
      this.authErrorBox.replaceChildren(el(
          'div',
          {className: 'wpr-auth-error-row'},
          el('div', {className: 'wpr-auth-error-text', text: plainError}),
          retryable ?
              btn('Retry Download',
                  () => {
                    if (!this.host.isBenchmarkRunning()) {
                      void this.model.downloadMissing({interactive: true});
                    }
                  },
                  'btn btn-sm') :
              null,
          ));
      setVisible(this.authErrorBox, true);
      return;
    }
    this.authErrorBox.classList.remove('basic-only');
    clearAndHide(this.authErrorBox);
  }

  private buildAuthErrorRow(authError: RecordingsAuthError): HTMLElement {
    const isMissingScope = authError.reason === 'missing-scope';
    const buttonLabel =
        isMissingScope ? 'Sign in again' : 'Switch Google account';
    return el(
        'div',
        {className: 'wpr-auth-error-row'},
        el('div', {className: 'wpr-auth-error-text'},
           ...this.buildAuthErrorMessage(authError)),
        btn(buttonLabel,
            () => {
              void this.model.switchAccount();
            },
            'btn btn-sm'),
    );
  }

  private buildAuthErrorMessage(authError: RecordingsAuthError): Node[] {
    if (authError.reason === 'missing-scope') {
      return [
        el('strong', {
          text: 'The Google sign-in did not include Cloud Storage access.',
        }),
        document.createTextNode(
            ' Click Sign in again, and on Google\u2019s permission screen ' +
            'check \u201cView your data in Google Cloud Storage\u201d before ' +
            'clicking Continue.'),
      ];
    }
    const who = authError.email || 'This Google account';
    if (authError.bucket === PARTNER_LOADLINE_BUCKET) {
      return [
        el('strong', {text: who}),
        document.createTextNode(
            ' doesn\u2019t have access to the WPR ' +
            'recordings ('),
        el('code', {text: `gs://${PARTNER_LOADLINE_BUCKET}`}),
        document.createTextNode(
            '). If you have access under a different Google account, switch ' +
            'accounts; otherwise submit the '),
        accessRequestFormLink('access request form'),
        document.createTextNode(' once first.'),
      ];
    }
    if (authError.bucket) {
      return [
        el('strong', {text: who}),
        document.createTextNode(' doesn\u2019t have read access to '),
        el('code', {text: `gs://${authError.bucket}`}),
        document.createTextNode(
            '. Switch to an authorized Google account and try again.'),
      ];
    }
    return [
      el('strong', {text: who}),
      document.createTextNode(
          ' does not have access to download the required archive. Switch to ' +
          'an authorized Google account and try again.'),
    ];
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
    setVisible(this.basicProgressWrap, progress !== null);
    if (!progress) {
      return;
    }
    this.progressText.textContent = progress.label;
    this.progressBar.style.width = `${progress.percent}%`;
    this.basicProgressText.textContent = progress.label;
    this.basicProgressBar.style.width = `${progress.percent}%`;
  }
}
