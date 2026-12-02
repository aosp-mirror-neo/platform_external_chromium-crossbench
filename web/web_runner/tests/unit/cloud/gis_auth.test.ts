// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {afterEach, describe, expect, it, vi} from 'vitest';

import {clearAllAuthTokens, GCS_READONLY_SCOPE, GCS_READWRITE_SCOPE, getAuthStatus, getEffectiveAccessToken, GIS_STORAGE_KEYS, hasGrantedStorageScope, setManualAccessToken, setStoredSession, signInWithGooglePopup, signOutGoogleSession} from '../../../src/cloud/gis_auth';

describe('GIS Persistent Auth', () => {
  afterEach(() => {
    clearAllAuthTokens();
    localStorage.clear();
  });

  it('checks whether Google granted the requested Cloud Storage scope', () => {
    expect(hasGrantedStorageScope(GCS_READONLY_SCOPE, 'openid email'))
        .toBe(false);
    expect(hasGrantedStorageScope(GCS_READONLY_SCOPE, GCS_READONLY_SCOPE))
        .toBe(true);
    expect(hasGrantedStorageScope(GCS_READONLY_SCOPE, GCS_READWRITE_SCOPE))
        .toBe(true);
    expect(hasGrantedStorageScope(GCS_READWRITE_SCOPE, GCS_READONLY_SCOPE))
        .toBe(false);
    expect(hasGrantedStorageScope(GCS_READWRITE_SCOPE, GCS_READWRITE_SCOPE))
        .toBe(true);
    expect(hasGrantedStorageScope(GCS_READONLY_SCOPE, undefined)).toBe(true);
  });

  it('persists GIS OAuth sessions in localStorage across reloads while ' +
         'keeping manual tokens in memory',
     () => {
       localStorage.clear();
       setStoredSession({
         accessToken: 'secret-token-123',
         tokenType: 'Bearer',
         expiresAt: Date.now() + 3600_000,
         scope: GCS_READONLY_SCOPE,
         email: 'a@google.com',
       });

       expect(getEffectiveAccessToken()).toBe('secret-token-123');
       expect(localStorage.getItem(GIS_STORAGE_KEYS.download)).toBeTruthy();
       expect(sessionStorage.length).toBe(0);

       const readStatus = getAuthStatus();
       expect(readStatus.hasReadAccess).toBe(true);
       expect(readStatus.hasWriteAccess).toBe(false);

       // Simulate a page reload / cross-tab update written to localStorage.
       localStorage.setItem(
           GIS_STORAGE_KEYS.download,
           JSON.stringify({
             accessToken: 'reloaded-write-token-456',
             tokenType: 'Bearer',
             expiresAt: Date.now() + 3600_000,
             scope: `${GCS_READONLY_SCOPE} ${GCS_READWRITE_SCOPE}`,
             email: 'r@google.com',
           }),
       );
       expect(getEffectiveAccessToken()).toBe('reloaded-write-token-456');
       expect(getAuthStatus().hasWriteAccess).toBe(true);
       expect(getAuthStatus().email).toBe('r@google.com');

       // Signing out removes the stored token from localStorage immediately.
       signOutGoogleSession();
       expect(localStorage.getItem(GIS_STORAGE_KEYS.download)).toBeNull();
       expect(getEffectiveAccessToken()).toBe('');

       // Manual pasted tokens remain strictly in memory (not localStorage).
       setManualAccessToken('gcloud-manual-token');
       expect(getEffectiveAccessToken()).toBe('gcloud-manual-token');
       expect(localStorage.getItem(GIS_STORAGE_KEYS.download)).toBeNull();
     });

  it('keeps WPR download OAuth intact when switching GCS upload OAuth', () => {
    setStoredSession({
      accessToken: 'wpr-download-token',
      tokenType: 'Bearer',
      expiresAt: Date.now() + 3600_000,
      scope: GCS_READONLY_SCOPE,
      email: 'p@partner.org',
    });

    expect(getEffectiveAccessToken()).toBe('wpr-download-token');
    expect(getAuthStatus('upload').hasWriteAccess).toBe(false);

    // Signing in with a different account for GCS upload does not overwrite
    // the WPR download token.
    setStoredSession(
        {
          accessToken: 'corp-upload-token',
          tokenType: 'Bearer',
          expiresAt: Date.now() + 3600_000,
          scope: GCS_READWRITE_SCOPE,
          email: 'e@google.com',
        },
        'upload');

    expect(getEffectiveAccessToken()).toBe('wpr-download-token');
    expect(getAuthStatus().email).toBe('p@partner.org');
    expect(getEffectiveAccessToken('upload')).toBe('corp-upload-token');
    expect(getAuthStatus('upload').email).toBe('e@google.com');
    expect(getAuthStatus('upload').hasWriteAccess).toBe(true);
    expect(localStorage.getItem(GIS_STORAGE_KEYS.download)).toBeTruthy();
    expect(localStorage.getItem(GIS_STORAGE_KEYS.upload)).toBeTruthy();

    // Manual upload token overrides and clears persisted upload GIS session
    // while keeping WPR download OAuth unchanged.
    setManualAccessToken('gcloud-upload-token', 'upload');
    expect(getEffectiveAccessToken('upload')).toBe('gcloud-upload-token');
    expect(localStorage.getItem(GIS_STORAGE_KEYS.upload)).toBeNull();
    expect(getEffectiveAccessToken()).toBe('wpr-download-token');

    // Clearing upload auth leaves WPR download OAuth active; clearing download
    // auth leaves upload auth active.
    signOutGoogleSession('upload');
    expect(getEffectiveAccessToken()).toBe('wpr-download-token');
    expect(getAuthStatus('upload').hasWriteAccess).toBe(false);

    setStoredSession(
        {
          accessToken: 'corp-upload-token-2',
          tokenType: 'Bearer',
          expiresAt: Date.now() + 3600_000,
          scope: GCS_READWRITE_SCOPE,
        },
        'upload');
    signOutGoogleSession();
    expect(getEffectiveAccessToken()).toBe('');
    expect(localStorage.getItem(GIS_STORAGE_KEYS.download)).toBeNull();
    expect(getEffectiveAccessToken('upload')).toBe('corp-upload-token-2');
    expect(localStorage.getItem(GIS_STORAGE_KEYS.upload)).toBeTruthy();
  });

  it('preserves empty prompt="" for Renew while defaulting to select_account',
     async () => {
       const peers =
           new Set<{onmessage: ((e: {data: unknown}) => void) | null}>();
       class FakeBroadcastChannel {
         onmessage: ((e: {data: unknown}) => void)|null = null;
         constructor(readonly name: string) {
           peers.add(this);
         }
         postMessage(data: unknown): void {
           for (const peer of peers) {
             if (peer !== this) {
               peer.onmessage?.({data});
             }
           }
         }
         close(): void {
           peers.delete(this);
         }
       }
       vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);

       const openedUrls: string[] = [];
       const sender = new FakeBroadcastChannel('crossbench_gis_auth_v1');
       const openSpy = vi.spyOn(window, 'open').mockImplementation((url) => {
         openedUrls.push(String(url));
         queueMicrotask(() => {
           sender.postMessage({
             type: 'GIS_AUTH_SUCCESS',
             session: {
               accessToken: 'fresh-token',
               tokenType: 'Bearer',
               expiresAt: Date.now() + 3600_000,
               scope: GCS_READONLY_SCOPE,
               email: 'w@gmail.com',
               loginHint: '107691503500061507151',
             },
           });
         });
         return {} as Window;
       });

       // Seed an expired session with loginHint (sub ID) from prior sign-in.
       setStoredSession({
         accessToken: 'expired-token',
         tokenType: 'Bearer',
         expiresAt: Date.now() - 5_000,
         scope: GCS_READONLY_SCOPE,
         email: 'w@gmail.com',
         loginHint: '107691503500061507151',
       });

       try {
         const renewed = await signInWithGooglePopup({prompt: ''});
         expect(renewed.accessToken).toBe('fresh-token');
         expect(renewed.loginHint).toBe('107691503500061507151');
         await signInWithGooglePopup();
       } finally {
         sender.close();
         openSpy.mockRestore();
         vi.unstubAllGlobals();
       }

       expect(openedUrls).toHaveLength(2);
       const renewParams =
           new URL(openedUrls[0], 'https://example.com').searchParams;
       const defaultParams =
           new URL(openedUrls[1], 'https://example.com').searchParams;
       // Renew passes prompt="" + login_hint=<sub ID> so multi-account browsers
       // skip Google's "Choose an account" chooser.
       expect(renewParams.get('prompt')).toBe('');
       expect(renewParams.get('login_hint')).toBe('107691503500061507151');
       // Only the single storage scope is requested (no openid/email), so
       // Google shows a one-step consent screen without granular checkboxes.
       expect(renewParams.get('scope')).toBe(GCS_READONLY_SCOPE);
       // Switch Account / initial Sign-In uses select_account without forcing a
       // login_hint.
       expect(defaultParams.get('prompt')).toBe('select_account');
       expect(defaultParams.get('login_hint')).toBeNull();
       expect(defaultParams.get('scope')).toBe(GCS_READONLY_SCOPE);
     });

  it('forwards context and gs:// probeUrl to /auth.html and defaults upload ' +
         'context',
     async () => {
       const peers =
           new Set<{onmessage: ((e: {data: unknown}) => void) | null}>();
       class FakeBroadcastChannel {
         onmessage: ((e: {data: unknown}) => void)|null = null;
         constructor(readonly name: string) {
           peers.add(this);
         }
         postMessage(data: unknown): void {
           for (const peer of peers) {
             if (peer !== this) {
               peer.onmessage?.({data});
             }
           }
         }
         close(): void {
           peers.delete(this);
         }
       }
       vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);

       const openedUrls: string[] = [];
       const openedFeatures: string[] = [];
       const sender = new FakeBroadcastChannel('crossbench_gis_auth_v1');
       const openSpy =
           vi.spyOn(window, 'open').mockImplementation((url, _name, feat) => {
             openedUrls.push(String(url));
             openedFeatures.push(String(feat ?? ''));
             queueMicrotask(() => {
               sender.postMessage({
                 type: 'GIS_AUTH_SUCCESS',
                 session: {
                   accessToken: 'tok',
                   tokenType: 'Bearer',
                   expiresAt: Date.now() + 3600_000,
                   scope: GCS_READONLY_SCOPE,
                   email: 'user@example.com',
                 },
               });
             });
             return {} as Window;
           });

       try {
         await signInWithGooglePopup({
           context: 'wpr',
           probeUrl: 'gs://chrome-partner-loadline/archive.wprgo',
         });
         await signInWithGooglePopup({
           target: 'upload',
           probeUrl: 'https://evil.example/not-gcs',
         });
       } finally {
         sender.close();
         openSpy.mockRestore();
         vi.unstubAllGlobals();
       }

       const wprParams =
           new URL(openedUrls[0], 'https://example.com').searchParams;
       expect(wprParams.get('context')).toBe('wpr');
       expect(wprParams.get('probe_url'))
           .toBe('gs://chrome-partner-loadline/archive.wprgo');
       expect(wprParams.get('scope')).toBe(GCS_READONLY_SCOPE);
       expect(openedFeatures[0]).toContain('width=560');
       expect(openedFeatures[0]).toContain('height=600');

       const uploadParams =
           new URL(openedUrls[1], 'https://example.com').searchParams;
       expect(uploadParams.get('context')).toBe('upload');
       expect(uploadParams.get('probe_url')).toBeNull();
       expect(uploadParams.get('scope')).toBe(GCS_READWRITE_SCOPE);
     });
});
