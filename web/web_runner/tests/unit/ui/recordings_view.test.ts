// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it} from 'vitest';

import {type BenchmarkArchiveRef} from '../../../src/model/catalog';
import {type CachedRecording, RecordingsModel} from '../../../src/model/recordings';
import {requireElement} from '../../../src/ui/dom';
import {RecordingsView} from '../../../src/ui/recordings_view';
import {loadIndexHtmlBody, settle} from '../../support/app_harness';
import {renameElementId} from '../../support/run_config_page';

const PHONE = 'gs://public-bucket/phone.wprgo';
const PARTNER = 'gs://partner-bucket/partner.wprgo';

/** The recordings section of the real page on a model without a network. */
class Section {
  required: BenchmarkArchiveRef[] = [{url: PHONE, label: 'loadline'}];
  token = 'token';
  benchmarkRunning = false;
  failDownloads = false;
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
        isAuthError: () => false,
        requiresSignIn: (url) => url.startsWith('gs://partner-bucket/'),
        accessToken: () => this.token,
        signIn:
            async () => {
              this.token = 'token';
            },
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
    ];
    for (const id of ids) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => new Section(), id).toThrow(`"${id}"`);
    }
  });
});
