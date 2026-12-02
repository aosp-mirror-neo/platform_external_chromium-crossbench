// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it, vi} from 'vitest';

import * as gisAuth from '../../../src/cloud/gis_auth';
import {GisAuthControlGroup} from '../../../src/ui/gis_auth_ui';
import {ResultsController} from '../../../src/ui/results_ui';
import {loadIndexHtmlBody} from '../../support/app_harness';
import {renameElementId} from '../../support/run_config_page';

const DOWNLOAD_IDS = {
  clusterId: 'download-auth-cluster',
  badgeId: 'auth-status-badge',
  renewBtnId: 'btn-gis-renew',
  signInBtnId: 'btn-gis-signin',
  signOutBtnId: 'btn-gis-signout',
  manualInputId: 'manual-token-input',
  saveManualBtnId: 'btn-save-manual-token',
};

/** The controls of the download sign-in, logging into `logged`. */
function downloadAuthGroup(logged: string[] = []): GisAuthControlGroup {
  const group: GisAuthControlGroup = new GisAuthControlGroup({
    target: 'download',
    scope: gisAuth.GCS_READONLY_SCOPE,
    ...DOWNLOAD_IDS,
    signInLabel: 'Sign in with Google',
    contextLabel: 'GCS download',
    onChanged: () => group.refresh(),
    onLog: (text) => logged.push(text),
  });
  group.bindDom();
  group.refresh();
  return group;
}

describe('GisAuthControlGroup', () => {
  beforeEach(() => {
    // Sign-in sessions are remembered between page loads.
    localStorage.clear();
    gisAuth.clearAllAuthTokens();
    loadIndexHtmlBody();
  });

  it('groups OAuth status pill and Renew/Switch/Sign Out side-by-side ' +
         'inside the recordings and upload summary headers',
     async () => {
       gisAuth.clearAllAuthTokens();
       const signInSpy =
           vi.spyOn(gisAuth, 'signInWithGooglePopup')
               .mockImplementation(async (opts) => {
                 const isUpload = opts?.target === 'upload';
                 const session: gisAuth.GisAuthSession = {
                   accessToken: isUpload ? 'renewed-upload-token' :
                                           'renewed-download-token',
                   tokenType: 'Bearer',
                   expiresAt: Date.now() + 3600_000,
                   scope: opts?.scope ?? gisAuth.GCS_READONLY_SCOPE,
                   email: 'e@google.com',
                 };
                 gisAuth.setStoredSession(
                     session, isUpload ? 'upload' : 'download');
                 return session;
               });

       const downloadAuthUi = downloadAuthGroup();

       const resultsCtrl = new ResultsController(() => null, () => {});
       resultsCtrl.bindDom();

       const archiveDrawer = document.getElementById('archive-details-drawer')!;
       const uploadDrawer = document.getElementById('current-upload-panel')!;
       const dlCluster = document.getElementById('download-auth-cluster')!;
       const upCluster = document.getElementById('upload-auth-cluster')!;
       const dlBadge = document.getElementById('auth-status-badge')!;
       const upBadge = document.getElementById('upload-auth-status-badge')!;
       const btnDlRenew =
           document.getElementById('btn-gis-renew') as HTMLButtonElement;
       const btnDlSignIn =
           document.getElementById('btn-gis-signin') as HTMLButtonElement;
       const btnUpRenew =
           document.getElementById('btn-upload-renew') as HTMLButtonElement;
       const btnUpSwitch =
           document.getElementById('btn-upload-switch-account') as
           HTMLButtonElement;
       const btnUpSignOut =
           document.getElementById('btn-upload-signout') as HTMLButtonElement;

       // Both clusters live directly inside their <summary> headers, with
       // Renew immediately adjacent to the status badge.
       expect(archiveDrawer.querySelector('summary')?.contains(dlCluster))
           .toBe(true);
       expect(uploadDrawer.querySelector('summary')?.contains(upCluster))
           .toBe(true);
       expect(dlBadge.nextElementSibling).toBe(btnDlRenew);
       expect(upBadge.nextElementSibling).toBe(btnUpRenew);

       // Signed out: redundant "Not signed in" badge is hidden; calm Sign-In
       // button stands alone.
       expect(dlBadge.hidden).toBe(true);
       expect(btnDlRenew.hidden).toBe(true);
       expect(btnDlSignIn.textContent).toBe('Sign in with Google');
       expect(dlCluster.classList.contains('has-session')).toBe(false);
       expect(upBadge.hidden).toBe(true);
       expect(btnUpRenew.hidden).toBe(true);
       expect(btnUpSignOut.hidden).toBe(true);
       expect(btnUpSwitch.textContent).toBe('Sign in for Upload');

       // Expired sessions: red status badge + primary blue Renew appear
       // side-by-side inside the .is-expired pill cluster.
       gisAuth.setStoredSession({
         accessToken: 'expired-dl',
         tokenType: 'Bearer',
         expiresAt: Date.now() - 5_000,
         scope: gisAuth.GCS_READONLY_SCOPE,
         email: 'e@google.com',
       });
       gisAuth.setStoredSession(
           {
             accessToken: 'expired-up',
             tokenType: 'Bearer',
             expiresAt: Date.now() - 5_000,
             scope: gisAuth.GCS_READWRITE_SCOPE,
             email: 'e@google.com',
           },
           'upload');
       downloadAuthUi.refresh();
       resultsCtrl.refreshUploadAuthUI();

       expect(dlCluster.classList.contains('is-expired')).toBe(true);
       expect(dlBadge.hidden).toBe(false);
       expect(dlBadge.textContent).toBe('Session expired');
       expect(btnDlRenew.hidden).toBe(false);
       expect(btnDlRenew.classList.contains('btn-google')).toBe(true);
       expect(upCluster.classList.contains('is-expired')).toBe(true);
       expect(upBadge.hidden).toBe(false);
       expect(btnUpRenew.hidden).toBe(false);
       expect(btnUpRenew.classList.contains('btn-google')).toBe(true);
       // Renew is the only way forward from an expired session: no separate
       // account-switch or sign-out buttons.
       const btnDlSignOut = document.getElementById('btn-gis-signout')!;
       expect(btnDlSignIn.hidden).toBe(true);
       expect(btnDlSignOut.hidden).toBe(true);
       expect(btnUpSwitch.hidden).toBe(true);
       expect(btnUpSignOut.hidden).toBe(true);

       // A neighbouring button that already signs in replaces Renew too.
       downloadAuthUi.setSignInCovered(true);
       expect(btnDlRenew.hidden).toBe(true);
       expect(dlBadge.hidden).toBe(false);
       downloadAuthUi.setSignInCovered(false);
       expect(btnDlRenew.hidden).toBe(false);

       // Clicking Renew inside <summary> refreshes with prompt: '' without
       // toggling the collapsed <details> drawer open, and displays compact
       // "e@google.com · 60m" text next to secondary Renew.
       expect(archiveDrawer.hasAttribute('open')).toBe(false);
       btnDlRenew.click();
       await new Promise((r) => setTimeout(r, 0));
       expect(archiveDrawer.hasAttribute('open')).toBe(false);
       expect(signInSpy).toHaveBeenCalledWith({
         scope: gisAuth.GCS_READONLY_SCOPE,
         target: 'download',
         prompt: '',
       });
       expect(dlCluster.classList.contains('is-expired')).toBe(false);
       expect(dlBadge.textContent).toBe('e@google.com · 60m');
       expect(btnDlRenew.classList.contains('btn-secondary')).toBe(true);
       // Signed in: Renew and Sign Out only.
       expect(btnDlSignIn.hidden).toBe(true);
       expect(btnDlSignOut.hidden).toBe(false);

       btnUpRenew.click();
       await new Promise((r) => setTimeout(r, 0));
       expect(signInSpy).toHaveBeenCalledWith({
         scope: gisAuth.GCS_READWRITE_SCOPE,
         target: 'upload',
         prompt: '',
       });
       expect(btnUpRenew.classList.contains('btn-secondary')).toBe(true);

       // Another account is chosen by signing out and in again; that
       // sign-in omits prompt (uses select_account).
       btnUpSignOut.click();
       expect(btnUpSwitch.hidden).toBe(false);
       expect(btnUpSwitch.textContent).toBe('Sign in for Upload');
       btnUpSwitch.click();
       await new Promise((r) => setTimeout(r, 0));
       expect(signInSpy).toHaveBeenLastCalledWith({
         scope: gisAuth.GCS_READWRITE_SCOPE,
         target: 'upload',
       });
       signInSpy.mockRestore();
     });

  it('applies a pasted token in memory without logging it', () => {
    const logged: string[] = [];
    downloadAuthGroup(logged);
    const input =
        document.getElementById('manual-token-input') as HTMLInputElement;
    const apply = document.getElementById('btn-save-manual-token')!;

    // Nothing typed: nothing happens.
    apply.click();
    expect(gisAuth.getEffectiveAccessToken()).toBe('');
    expect(logged).toEqual([]);

    input.value = 'pasted-secret-token';
    apply.click();
    expect(gisAuth.getEffectiveAccessToken()).toBe('pasted-secret-token');
    expect(input.value).toBe('');
    expect(localStorage.getItem(gisAuth.GIS_STORAGE_KEYS.download)).toBeNull();
    expect(logged).toEqual(['Applied manual GCS download token in memory.']);
    expect(document.getElementById('btn-gis-signout')!.textContent)
        .toBe('Clear');
  });

  it('fails loudly when an element it needs was renamed', () => {
    for (const id of Object.values(DOWNLOAD_IDS)) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => downloadAuthGroup(), id).toThrow(`"${id}"`);
    }
  });
});
