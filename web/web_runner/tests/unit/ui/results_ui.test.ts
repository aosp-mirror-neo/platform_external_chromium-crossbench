// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it, vi} from 'vitest';

import * as gisAuth from '../../../src/cloud/gis_auth';
import {type ResultArchiveSource} from '../../../src/ui/result_archive_actions';
import {ResultsController} from '../../../src/ui/results_ui';
import {loadIndexHtmlBody} from '../../support/app_harness';
import {renameElementId} from '../../support/run_config_page';

/** An engine whose upload archive is a tiny gzip named `filename`. */
function archiveSource(filename: string): ResultArchiveSource {
  return {
    exportResultsZip: async () => new Uint8Array([0x50, 0x4b]),
    createUploadArchive: async () => ({
      filename,
      bytes: new Uint8Array([0x1f, 0x8b, 0x08, 0x00]),
    }),
  };
}

describe('ResultsController', () => {
  beforeEach(() => {
    // Sign-in sessions are remembered between page loads.
    localStorage.clear();
    loadIndexHtmlBody();
  });

  it('renders result tables from CSV text and suggests the upload bucket',
     () => {
       const csv = 'cb_browser,cb_story,odpm_total_mw\n' +
           '"chrome,canary",idle-cnn,245.5\n' +
           'total,geomean,210.0\n';

       const resultsCtrl = new ResultsController(
           () => null,
           () => {},
       );
       resultsCtrl.bindDom();
       resultsCtrl.applySuggestedUploadBucket(
           'gs://web-power-crossbench-export/');

       const uploadInput =
           document.getElementById('upload-target-input') as HTMLInputElement;
       expect(uploadInput.value).toBe('gs://web-power-crossbench-export/');

       resultsCtrl.renderSummary({
         runDir: '/results/2026',
         tables: [{
           title: 'Web Power Scores',
           filename: 'power_scores.csv',
           csvText: csv,
         }],
       });

       const card = document.getElementById('results-card')!;
       expect(card.hidden).toBe(false);
       expect(card.textContent).toContain('chrome,canary');
       expect(card.textContent).toContain('245.5');
     });

  it('uses unified button colours, labels all-results exports, renders ' +
         'missing-value placeholders and notes, exports individual stories, ' +
         'and retains past batches in collapsible entries',
     async () => {
       const btnZip =
           document.getElementById('btn-download-zip') as HTMLButtonElement;
       const btnTar =
           document.getElementById('btn-download-targz') as HTMLButtonElement;
       const btnUpload =
           document.getElementById('btn-upload-gcs') as HTMLButtonElement;

       // Peer download buttons share btn-secondary styling and clear "all"
       // labels.
       expect(btnZip.classList.contains('btn-secondary')).toBe(true);
       expect(btnTar.classList.contains('btn-secondary')).toBe(true);
       expect(btnZip.textContent).toBe('Download all (.zip)');
       expect(btnTar.textContent).toBe('Download all (.tar.gz)');
       expect(btnUpload.textContent).toBe('Upload all (.tar.gz) to GCS');

       const exportCalls: Array<[string | undefined, string | undefined]> = [];
       const fakeWorker: ResultArchiveSource = {
         exportResultsZip:
             vi.fn(async (runDir?: string, storyName?: string) => {
               exportCalls.push([runDir, storyName]);
               return new Uint8Array([0x50, 0x4b]);
             }),
         createUploadArchive:
             vi.fn(async (runDir?: string, storyName?: string) => {
               exportCalls.push([runDir, storyName]);
               return {
                 filename: 'uuid.tar.gz',
                 bytes: new Uint8Array([0x1f, 0x8b]),
               };
             }),
       };
       if (!URL.createObjectURL) {
         URL.createObjectURL = () => 'blob:mock';
       }
       if (!URL.revokeObjectURL) {
         URL.revokeObjectURL = () => {};
       }

       const resultsCtrl = new ResultsController(() => fakeWorker, () => {});
       resultsCtrl.bindDom();

       const batch1Date = new Date(2026, 10, 20, 22, 38, 8);
       resultsCtrl.renderSummary(
           {
             runDir: '/results/batch_1',
             tables: [{
               title: 'Web Power Scores',
               filename: 'power_scores.csv',
               csvText: 'cb_browser,cb_story,odpm_total_mw,bits_cpu_mw\n' +
                   'cdp-android,web-power-idle-ajnews,,nan\n' +
                   'TOTAL_SCORE,all,190.0,\n',
               notes: [
                 'odpm_total_mw has no values because public Crossbench has ' +
                     'no ODPM power-rail SQL mapping for \'Pixel 11 Pro\'.',
               ],
             }],
             stories: [
               {
                 storyName: 'web-power-idle-ajnews',
                 browserName: 'cdp-android',
                 storyDir: '/results/batch_1/cdp-android/stories/ajnews',
               },
               {
                 storyName: 'web-power-idle-cnn',
                 browserName: 'cdp-android',
                 storyDir: '/results/batch_1/cdp-android/stories/cnn',
               },
             ],
           },
           {
             benchmarkName: 'web-power',
             startedAt: batch1Date,
             deviceName: 'Pixel 11 Pro',
             deviceSerial: '67311FDDV000X4',
           });

       const tablesHost = document.getElementById('results-tables-host')!;
       expect(tablesHost.textContent)
           .toContain('2026-11-20 22:38:08 • Pixel 11 Pro (67311FDDV000X4)');
       expect(tablesHost.querySelectorAll('.cell-missing').length).toBe(3);
       expect(tablesHost.querySelector('.result-table-notes')?.textContent)
           .toContain('Pixel 11 Pro');
       expect(tablesHost.querySelectorAll('tr.score-total-row').length).toBe(1);

       // Per-story download passes both runDir and storyName.
       const storyZipButtons =
           Array.from(tablesHost.querySelectorAll<HTMLButtonElement>(
               '.story-result-row button'));
       expect(storyZipButtons[0].textContent).toBe('Download .zip');
       storyZipButtons[0].click();
       await new Promise((r) => setTimeout(r, 0));
       expect(exportCalls[0]).toEqual([
         '/results/batch_1', 'web-power-idle-ajnews'
       ]);

       // Starting a second run immediately moves batch_1 into Previous Batches
       // and hides the current-batch actions until batch_2 completes.
       const pastHost = document.getElementById('past-results-host')!;
       const currentActions = document.getElementById('current-batch-actions')!;
       const currentUpload = document.getElementById('current-upload-panel')!;

       resultsCtrl.beginNewRun();
       expect(currentActions.hidden).toBe(true);
       expect(currentUpload.hidden).toBe(true);
       expect(tablesHost.textContent).toContain('Run in progress');
       expect(pastHost.textContent).toContain('Previous Batches (1)');
       expect(pastHost.textContent).toContain('web-power');

       // Finishing the second batch renders batch_2 in the current slot while
       // keeping batch_1 in Previous Batches.
       const batch2Date = new Date(2026, 10, 20, 22, 45, 0);
       resultsCtrl.renderSummary(
           {
             runDir: '/results/batch_2',
             tables: [{
               title: 'Speedometer',
               filename: 'speedometer_3.1.json',
               csvText: 'Metric,chrome\nScore,24.5 ± 0.3\n',
             }],
             stories: [{
               storyName: 'speedometer_3.1',
               browserName: 'chrome',
               storyDir: '/results/batch_2/chrome/stories/speedometer_3.1',
             }],
           },
           {
             benchmarkName: 'speedometer_3.1',
             startedAt: batch2Date,
             deviceName: 'Pixel 11 Pro',
             deviceSerial: '67311FDDV000X4',
           });

       expect(currentActions.hidden).toBe(false);
       expect(currentUpload.hidden).toBe(false);
       expect(tablesHost.textContent).toContain('speedometer_3.1');
       expect(tablesHost.querySelectorAll('tr.score-total-row').length).toBe(1);

       expect(pastHost.textContent).toContain('Previous Batches (1)');
       const pastDetails =
           pastHost.querySelector('details.past-batch-details') as
           HTMLDetailsElement;
       expect(pastDetails).not.toBeNull();
       expect(pastDetails.hasAttribute('open')).toBe(false);
       expect(pastDetails.textContent).toContain('web-power');

       // Clicking Download all (.zip) inside the past batch exports batch_1,
       // not batch_2!
       const pastZipBtn =
           pastDetails.querySelector('.past-batch-toolbar button') as
           HTMLButtonElement;
       pastZipBtn.click();
       await new Promise((r) => setTimeout(r, 0));
       expect(exportCalls[1]).toEqual(['/results/batch_1', undefined]);

       // Starting a third run that aborts without results leaves both previous
       // batches in Previous Batches (2) and clears the in-progress note.
       resultsCtrl.beginNewRun();
       expect(pastHost.textContent).toContain('Previous Batches (2)');
       resultsCtrl.finishRun();
       expect(tablesHost.textContent).toBe('');
       expect(pastHost.textContent).toContain('Previous Batches (2)');
     });

  it('shows ODPM and BITS power cells with 1 decimal place', () => {
    const resultsCtrl = new ResultsController(() => null, () => {});
    resultsCtrl.bindDom();
    resultsCtrl.renderSummary({
      runDir: '/results/power_fmt',
      tables: [{
        title: 'Web Power Scores',
        filename: 'power_scores.csv',
        csvText: 'cb_browser,cb_story,odpm_total_mw,' +
            'bits_cpu_mw,bits_soc_total_mw\n' +
            'cdp-android,idle-cnn,1141.6241239395056,82,1149.96\n',
      }],
    });

    const cells = Array
                      .from(document.querySelectorAll(
                          '#results-tables-host table.score-table tbody td'))
                      .map((td) => td.textContent);
    expect(cells).toEqual([
      'cdp-android',
      'idle-cnn',
      '1141.6',
      '82.0',
      '1150.0',
    ]);
  });

  it('switches GCS upload OAuth on 403 while keeping WPR download OAuth',
     async () => {
       gisAuth.clearAllAuthTokens();
       // Simulate an active WPR download OAuth session.
       gisAuth.setStoredSession({
         accessToken: 'wpr-download-oauth-token',
         tokenType: 'Bearer',
         expiresAt: Date.now() + 3600_000,
         scope: gisAuth.GCS_READONLY_SCOPE,
         email: 'w@partner.org',
       });

       let signInAttempt = 0;
       const signInSpy =
           vi.spyOn(gisAuth, 'signInWithGooglePopup')
               .mockImplementation(async (opts) => {
                 signInAttempt++;
                 const session: gisAuth.GisAuthSession = signInAttempt === 1 ?
                     {
                       accessToken: 'wrong-upload-account-token',
                       tokenType: 'Bearer',
                       expiresAt: Date.now() + 3600_000,
                       scope: gisAuth.GCS_READWRITE_SCOPE,
                       email: 'w@partner.org',
                     } :
                     {
                       accessToken: 'authorized-upload-account-token',
                       tokenType: 'Bearer',
                       expiresAt: Date.now() + 3600_000,
                       scope: gisAuth.GCS_READWRITE_SCOPE,
                       email: 'a@google.com',
                     };
                 gisAuth.setStoredSession(session, opts?.target ?? 'download');
                 return session;
               });

       const fetchSpy =
           vi.spyOn(globalThis, 'fetch')
               .mockResolvedValueOnce(new Response('Forbidden', {status: 403}))
               .mockResolvedValueOnce(new Response(
                   JSON.stringify({name: 'batch1.tar.gz'}), {status: 200}));

       const mockWorker = archiveSource('batch1.tar.gz');

       const resultsCtrl = new ResultsController(() => mockWorker, () => {});
       resultsCtrl.bindDom();
       resultsCtrl.renderSummary({
         runDir: '/results/batch_1',
         tables: [],
         stories: [],
       });

       const uploadInput =
           document.getElementById('upload-target-input') as HTMLInputElement;
       const btnUpload =
           document.getElementById('btn-upload-gcs') as HTMLButtonElement;
       const uploadErr = document.getElementById('upload-error-box')!;
       const uploadOk = document.getElementById('upload-result-box')!;
       uploadInput.value = 'gs://web-power-crossbench-export/';

       // First upload click: signs in for upload (wrong account) -> 403.
       btnUpload.click();
       await new Promise((r) => setTimeout(r, 20));

       expect(signInSpy).toHaveBeenCalledTimes(1);
       expect(signInSpy.mock.calls[0][0]?.target).toBe('upload');
       // WPR download OAuth is still preserved!
       expect(gisAuth.getEffectiveAccessToken())
           .toBe('wpr-download-oauth-token');
       expect(uploadErr.hidden).toBe(false);
       expect(uploadErr.textContent).toContain('403');
       expect(uploadErr.textContent).toContain('w@partner.org');

       const switchRetryBtn =
           uploadErr.querySelector('.upload-switch-retry-btn') as
           HTMLButtonElement;
       expect(switchRetryBtn).not.toBeNull();

       // Clicking "Use Different Google Account & Retry" signs in with second
       // account for upload, retries, and succeeds while keeping WPR OAuth.
       switchRetryBtn.click();
       await new Promise((r) => setTimeout(r, 20));

       expect(signInSpy).toHaveBeenCalledTimes(2);
       expect(signInSpy.mock.calls[1][0]?.target).toBe('upload');
       expect(gisAuth.getEffectiveAccessToken())
           .toBe('wpr-download-oauth-token');
       expect(gisAuth.getEffectiveAccessToken('upload'))
           .toBe('authorized-upload-account-token');
       expect(fetchSpy).toHaveBeenCalledTimes(2);
       expect(uploadErr.hidden).toBe(true);
       expect(uploadOk.hidden).toBe(false);
       expect(uploadOk.textContent)
           .toContain('gs://web-power-crossbench-export/batch1.tar.gz');

       gisAuth.clearAllAuthTokens();
       vi.restoreAllMocks();
     });

  it('clears per-story upload error banner when bucket URI is entered',
     async () => {
       const mockWorker = archiveSource('story1.tar.gz');

       const resultsCtrl = new ResultsController(() => mockWorker, () => {});
       resultsCtrl.bindDom();
       resultsCtrl.renderSummary({
         runDir: '/results/batch_story',
         tables: [],
         stories: [{
           storyName: 'web-power-idle-cnn',
           browserName: 'chrome',
           storyDir: '/results/batch_story/chrome/stories/web-power-idle-cnn',
         }],
       });

       const uploadInput =
           document.getElementById('upload-target-input') as HTMLInputElement;
       uploadInput.value = '';

       const storyRow = document.querySelector('.story-result-row')!;
       const storyButtons =
           Array.from(storyRow.querySelectorAll<HTMLButtonElement>('button'));
       const storyUploadBtn =
           storyButtons.find((b) => b.textContent?.includes('Upload'))!;
       const storyErr =
           storyRow.querySelector('.upload-error-banner') as HTMLElement;

       // Clicking per-story Upload with empty bucket URI shows the red bar.
       storyUploadBtn.click();
       await new Promise((r) => setTimeout(r, 10));
       expect(storyErr.hidden).toBe(false);
       expect(storyErr.textContent).toContain('Please specify a valid gs://');

       // Typing/pasting a bucket URI immediately dismisses the stale red bar.
       uploadInput.value = 'gs://web-power-crossbench-export/';
       uploadInput.dispatchEvent(new Event('input'));
       expect(storyErr.hidden).toBe(true);
       expect(storyErr.textContent).toBe('');
     });

  it('fails loudly when an element it needs was renamed', () => {
    const ids = [
      'results-card',
      'current-batch-actions',
      'btn-download-zip',
      'btn-download-targz',
      'results-tables-host',
      'current-upload-panel',
      'upload-target-input',
      'btn-upload-gcs',
      'upload-result-box',
      'upload-error-box',
      'past-results-host',
      'upload-auth-cluster',
    ];
    for (const id of ids) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => new ResultsController(() => null, () => {}), id)
          .toThrow(`"${id}"`);
    }
  });
});
