// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it} from 'vitest';

import {PARTNER_LOADLINE_ACCESS_FORM_URL, PARTNER_LOADLINE_BUCKET} from '../../../src/cloud/gcs_client';
import {type BenchmarkArchiveRef} from '../../../src/model/catalog';
import {type CachedRecording, type RecordingsAuthError, RecordingsModel} from '../../../src/model/recordings';
import {requireElement} from '../../../src/ui/dom';
import {RecordingsView} from '../../../src/ui/recordings_view';
import {loadIndexHtmlBody, settle} from '../../support/app_harness';
import {renameElementId} from '../../support/run_config_page';

const PHONE = 'gs://public-bucket/phone.wprgo';
const PARTNER = 'gs://partner-bucket/partner.wprgo';
const LOADLINE_PARTNER =
    `gs://${PARTNER_LOADLINE_BUCKET}/archive_loadline.wprgo`;

class AuthError extends Error {}

/** The recordings section of the real page on a model without a network. */
class Section {
  required: BenchmarkArchiveRef[] = [{url: PHONE, label: 'loadline'}];
  token = 'token';
  benchmarkRunning = false;
  failDownloads = false;
  authFailure: RecordingsAuthError|null = null;
  switchAccountCount = 0;
  readonly cache = new Map<string, CachedRecording>();
  /** What the view last said about its button covering the sign-in. */
  signInCovered: boolean|null = null;

  readonly model = new RecordingsModel(
      {
        log: () => {},
        isBenchmarkRunning: () => this.benchmarkRunning,
        setRunProgress: () => {},
        onSignedIn: () => {},
        requiredArchives: () => this.required,
      },
      {
        getCached: async (url) => this.cache.get(url) ?? null,
        deleteCached:
            async (url) => {
              this.cache.delete(url);
            },
        download:
            async (url, _token, onProgress) => {
              if (this.authFailure) {
                throw new AuthError(this.authFailure.message);
              }
              if (this.failDownloads) {
                throw new Error(`GCS download failed (500) for ${url}`);
              }
              onProgress?.(1, 4);
              this.progressWidths.push(progressBar().style.width);
              const cached = {size: 3 * 1024 * 1024, data: new Uint8Array(3)};
              this.cache.set(url, cached);
              return cached;
            },
        probeAnonymousAccess: async () => {},
        isAuthError: (err) => err instanceof AuthError,
        requiresSignIn: (url) => url.startsWith('gs://partner-bucket/') ||
            url.startsWith(`gs://${PARTNER_LOADLINE_BUCKET}/`),
        accessToken: () => this.token,
        signIn:
            async () => {
              this.token = 'token';
            },
        switchAccount:
            async () => {
              this.switchAccountCount++;
              this.authFailure = null;
              this.token = 'switched-token';
            },
        describeAuthError: (err) =>
            err instanceof AuthError ? this.authFailure : null,
      },
      // The automatic download never fires by itself in these tests.
      () => () => {});

  /** The width of the progress bar while each download was under way. */
  readonly progressWidths: string[] = [];

  readonly view = new RecordingsView(this.model, {
    isBenchmarkRunning: () => this.benchmarkRunning,
    setSignInCovered:
        (isCovered) => {
          this.signInCovered = isCovered;
        },
  });

  constructor() {
    this.view.bindEvents();
  }
}

const drawer = () => requireElement('archive-details-drawer', HTMLElement);
const title = () => requireElement('archive-drawer-title', HTMLElement);
const badge = () => requireElement('archive-summary-badge', HTMLElement);
const cta = () => requireElement('btn-cache-all-archives', HTMLButtonElement);
const checklist = () => requireElement('archive-checklist', HTMLElement);
const errorBox = () => requireElement('archive-error-box', HTMLElement);
const progressWrap = () => requireElement('archive-progress-wrap', HTMLElement);
const progressBar = () => requireElement('archive-progress-bar', HTMLElement);
const customInput = () =>
    requireElement('custom-archive-input', HTMLInputElement);
const basicNotice = () => requireElement('wpr-access-notice', HTMLElement);
const basicNoticeText = () =>
    requireElement('wpr-access-notice-text', HTMLElement);
const basicSignInBtn = () =>
    requireElement('btn-basic-signin-download', HTMLButtonElement);
const basicProgressWrap = () =>
    requireElement('wpr-basic-progress-wrap', HTMLElement);
const authErrorBox = () => requireElement('wpr-auth-error', HTMLElement);

function rowButton(text: string): HTMLButtonElement {
  const button = Array.from(checklist().querySelectorAll('button'))
                     .find((candidate) => candidate.textContent === text);
  if (!button) {
    throw new Error(`The list has no "${text}" button.`);
  }
  return button;
}

describe('RecordingsView', () => {
  beforeEach(() => {
    loadIndexHtmlBody();
  });

  it('leaves the page alone until the model has something to show', () => {
    const before = drawer().textContent;
    new Section();
    expect(drawer().textContent).toBe(before);
  });

  it('lists the archives with their state, label and action', async () => {
    const section = new Section();
    section.required.push({url: PARTNER, label: ''});
    section.cache.set(PHONE, {size: 3 * 1024 * 1024, data: new Uint8Array(3)});
    await section.model.refresh();

    const rows = Array.from(checklist().querySelectorAll('.archive-row'));
    expect(rows.map((row) => row.querySelector('code')?.textContent)).toEqual([
      PHONE, PARTNER
    ]);
    const [cached, queued] = rows;
    expect(cached.querySelector('.status-badge')?.textContent)
        .toBe('Cached (3.0 MB)');
    expect(
        cached.querySelector('.status-badge')?.classList.contains('connected'))
        .toBe(true);
    expect(cached.querySelector('.archive-story-tag')?.textContent)
        .toBe(' (loadline)');
    expect(cached.querySelector('button')?.textContent).toBe('Evict');

    expect(queued.querySelector('.status-badge')?.textContent)
        .toBe('Downloading automatically…');
    expect(queued.querySelector('.status-badge')?.classList.contains('warning'))
        .toBe(true);
    expect(queued.querySelector('.archive-story-tag')).toBeNull();
    expect(queued.querySelector('button')).toBeNull();
  });

  it('says so when the benchmark replays no recordings', async () => {
    const section = new Section();
    section.required = [];
    await section.model.refresh(true);

    expect(checklist().querySelector('.archive-row')).toBeNull();
    expect(checklist().textContent)
        .toContain('runs directly without pre-recorded GCS WPR archives');
    expect(title().textContent)
        .toBe('Cloud Storage Auth & Custom WPR Archives');
    expect(badge().hidden).toBe(true);
    expect(cta().hidden).toBe(true);
  });

  it('sums the section up in its header', async () => {
    const section = new Section();
    await section.model.refresh();
    expect(title().textContent)
        .toBe('Recordings: 1 archive to download (downloads on Run)');
    expect(drawer().classList.contains('tone-info')).toBe(true);
    expect(badge().hidden).toBe(false);
    expect(badge().textContent).toBe('0/1 cached');
    expect(cta().hidden).toBe(true);
    expect(section.signInCovered).toBe(false);

    await section.model.downloadMissing({interactive: true});
    expect(title().textContent).toBe('WPR archives');
    expect(drawer().classList.contains('tone-ready')).toBe(true);
    expect(drawer().classList.contains('tone-info')).toBe(false);
    expect(badge().textContent).toBe('1/1 cached');
  });

  it('offers to sign in and download, in orange, when that is missing',
     async () => {
       const section = new Section();
       section.token = '';
       section.required = [{url: PARTNER, label: 'partner'}];
       await section.model.refresh();

       expect(cta().hidden).toBe(false);
       expect(cta().textContent).toBe('Sign in & Download');
       expect(cta().className).toBe('btn btn-attention btn-sm');
       expect(badge().textContent).toBe('Sign-in needed');
       expect(section.signInCovered).toBe(true);

       cta().click();
       await settle();
       expect(section.cache.has(PARTNER)).toBe(true);
       expect(cta().hidden).toBe(true);
       expect(section.signInCovered).toBe(false);
       // A click on the button does not count as toggling the section.
       expect(drawer().hasAttribute('open')).toBe(false);
     });

  it('disables its button while a benchmark runs, once told', async () => {
    const section = new Section();
    section.failDownloads = true;
    await section.model.refresh();
    await section.model.downloadMissing({interactive: true});
    expect(cta().textContent).toBe('Retry Download');
    expect(cta().className).toBe('btn btn-sm');
    expect(cta().disabled).toBe(false);

    section.benchmarkRunning = true;
    section.view.renderHeader();
    expect(cta().disabled).toBe(true);
  });

  it('shows a failure in red, opens for it, and closes afterwards',
     async () => {
       const section = new Section();
       section.failDownloads = true;
       await section.model.refresh();
       expect(errorBox().hidden).toBe(true);

       await section.model.downloadMissing({interactive: true});
       expect(errorBox().hidden).toBe(false);
       expect(errorBox().textContent)
           .toBe(`GCS download failed (500) for ${PHONE}`);
       expect(drawer().classList.contains('tone-error')).toBe(true);
       expect(drawer().hasAttribute('open')).toBe(true);
       expect(checklist().querySelector('.status-badge')?.textContent)
           .toBe('Download failed');

       section.failDownloads = false;
       cta().click();
       await settle();
       expect(errorBox().hidden).toBe(true);
       expect(errorBox().textContent).toBe('');
       expect(drawer().classList.contains('tone-error')).toBe(false);
       expect(drawer().hasAttribute('open')).toBe(false);
     });

  it('leaves the drawer as the user set it, until told to forget', async () => {
    const section = new Section();
    const summary = drawer().querySelector('summary')!;
    await section.model.refresh();

    // The user closes the section themselves; a failure does not reopen it.
    summary.click();
    drawer().removeAttribute('open');
    section.failDownloads = true;
    await section.model.downloadMissing({interactive: true});
    expect(drawer().hasAttribute('open')).toBe(false);

    section.view.forgetDrawerToggle();
    section.view.renderHeader();
    expect(drawer().hasAttribute('open')).toBe(true);
  });

  it('shows the progress of a download only while it runs', async () => {
    const section = new Section();
    await section.model.refresh();
    expect(progressWrap().hidden).toBe(true);

    await section.model.downloadMissing({interactive: true});
    expect(section.progressWidths).toEqual(['25%']);
    expect(requireElement('archive-progress-text', HTMLElement).textContent)
        .toBe(`Downloading (1/1): ${PHONE}`);
    expect(progressWrap().hidden).toBe(true);
  });

  it('evicts a cached archive and offers to download it again', async () => {
    const section = new Section();
    await section.model.refresh();
    await section.model.downloadMissing({interactive: true});

    rowButton('Evict').click();
    await settle();
    expect(section.cache.has(PHONE)).toBe(false);
    expect(checklist().querySelector('.status-badge')?.textContent)
        .toBe('Not cached (downloads on Run)');

    // Not while a benchmark runs.
    section.benchmarkRunning = true;
    rowButton('Download').click();
    await settle();
    expect(section.cache.has(PHONE)).toBe(false);

    section.benchmarkRunning = false;
    rowButton('Download').click();
    await settle();
    expect(section.cache.has(PHONE)).toBe(true);
    expect(rowButton('Evict')).toBeDefined();
  });

  it('adds a custom archive and empties the field', async () => {
    const section = new Section();
    await section.model.refresh();
    const add = requireElement('btn-add-custom-archive', HTMLButtonElement);

    customInput().value = 'not a gs url';
    add.click();
    await settle();
    expect(customInput().value).toBe('not a gs url');
    expect(checklist().querySelectorAll('.archive-row')).toHaveLength(1);

    customInput().value = `  ${PARTNER} `;
    add.click();
    await settle();
    expect(customInput().value).toBe('');
    const rows = Array.from(checklist().querySelectorAll('.archive-row'));
    expect(rows).toHaveLength(2);
    expect(rows[1].textContent).toContain(`${PARTNER} (custom)`);
  });

  it('shows the Basic-mode WPR access notice with the form link and hides ' +
         'it once cached',
     async () => {
       const section = new Section();
       section.required = [{url: LOADLINE_PARTNER, label: 'loadline'}];
       section.token = '';
       await section.model.refresh();

       expect(basicNotice().hidden).toBe(false);
       expect(basicNotice().classList.contains('basic-only')).toBe(true);
       expect(basicNoticeText().textContent)
           .toContain(`gs://${PARTNER_LOADLINE_BUCKET}`);
       const link = basicNoticeText().querySelector('a');
       expect(link?.getAttribute('href'))
           .toBe(PARTNER_LOADLINE_ACCESS_FORM_URL);
       expect(link?.getAttribute('target')).toBe('_blank');
       expect(link?.getAttribute('rel')).toBe('noopener noreferrer');

       // Clicking Sign in & Download in Basic mode downloads and hides the
       // notice and progress bar once cached.
       basicSignInBtn().click();
       await settle();
       expect(section.cache.has(LOADLINE_PARTNER)).toBe(true);
       expect(basicNotice().hidden).toBe(true);
       expect(basicProgressWrap().hidden).toBe(true);
     });

  it('omits the partner access form link for non-partner restricted buckets',
     async () => {
       const section = new Section();
       section.required = [{url: PARTNER, label: 'custom'}];
       section.token = '';
       await section.model.refresh();

       expect(basicNotice().hidden).toBe(false);
       expect(basicNoticeText().textContent).toContain('gs://partner-bucket');
       expect(basicNoticeText().querySelector('a')).toBeNull();
     });

  it('renders a Device & Run 403 recovery banner with Switch Google account ' +
         'and missing-scope guidance',
     async () => {
       const section = new Section();
       section.required = [{url: LOADLINE_PARTNER, label: 'loadline'}];
       section.authFailure = {
         bucket: PARTNER_LOADLINE_BUCKET,
         reason: 'forbidden',
         email: 'wrong@personal.com',
         message: 'GCS authorization failed (403).',
         probeUrl: LOADLINE_PARTNER,
       };
       await section.model.refresh();
       await section.model.downloadMissing({interactive: true});

       expect(authErrorBox().hidden).toBe(false);
       expect(authErrorBox().classList.contains('basic-only')).toBe(false);
       expect(authErrorBox().textContent).toContain('wrong@personal.com');
       expect(authErrorBox().textContent)
           .toContain(`gs://${PARTNER_LOADLINE_BUCKET}`);
       expect(authErrorBox().querySelector('a')?.getAttribute('href'))
           .toBe(PARTNER_LOADLINE_ACCESS_FORM_URL);
       const switchBtn = authErrorBox().querySelector('button')!;
       expect(switchBtn.textContent).toBe('Switch Google account');

       switchBtn.click();
       await settle();
       expect(section.switchAccountCount).toBe(1);
       expect(authErrorBox().hidden).toBe(true);

       // Missing-scope errors explain the Cloud Storage permission checkbox.
       section.authFailure = {
         bucket: PARTNER_LOADLINE_BUCKET,
         reason: 'missing-scope',
         email: 'user@oem.com',
         message: 'Missing scope',
         probeUrl: LOADLINE_PARTNER,
       };
       await section.model.downloadMissing({interactive: true});
       expect(authErrorBox().hidden).toBe(false);
       expect(authErrorBox().textContent)
           .toContain('did not include Cloud Storage access');
       expect(authErrorBox().querySelector('button')?.textContent)
           .toBe('Sign in again');
     });

  it('mirrors non-auth download failures in Basic mode with Retry Download',
     async () => {
       const section = new Section();
       section.failDownloads = true;
       await section.model.refresh();
       await section.model.downloadMissing({interactive: true});

       expect(authErrorBox().hidden).toBe(false);
       expect(authErrorBox().classList.contains('basic-only')).toBe(true);
       const retryBtn = authErrorBox().querySelector('button')!;
       expect(retryBtn.textContent).toBe('Retry Download');

       section.failDownloads = false;
       retryBtn.click();
       await settle();
       expect(section.cache.has(PHONE)).toBe(true);
       expect(authErrorBox().hidden).toBe(true);
     });

  it('fails loudly when an element it needs was renamed', () => {
    const ids = [
      'archive-details-drawer',
      'archive-drawer-title',
      'archive-summary-badge',
      'btn-cache-all-archives',
      'archive-checklist',
      'custom-archive-input',
      'btn-add-custom-archive',
      'archive-progress-wrap',
      'archive-progress-bar',
      'archive-progress-text',
      'archive-error-box',
      'wpr-access-notice',
      'wpr-access-notice-text',
      'btn-basic-signin-download',
      'wpr-basic-progress-wrap',
      'wpr-basic-progress-bar',
      'wpr-basic-progress-text',
      'wpr-auth-error',
    ];
    for (const id of ids) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => new Section(), id).toThrow(`"${id}"`);
    }
  });
});
