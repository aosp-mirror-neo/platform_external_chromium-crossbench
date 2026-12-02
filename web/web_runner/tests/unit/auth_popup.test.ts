// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import * as fs from 'node:fs';
import * as path from 'node:path';
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';

import {PARTNER_LOADLINE_ACCESS_FORM_URL, PARTNER_LOADLINE_BUCKET} from '../../src/cloud/gcs_client';
import {type GisTokenResponse} from '../../src/cloud/gis_auth';
import {requireChild, requireElement} from '../../src/ui/dom';
import {renameElementId} from '../support/run_config_page';

/** Replaces the document body with the one in `auth.html`. */
function loadAuthHtmlBody(): void {
  const html =
      fs.readFileSync(path.resolve(__dirname, '../../auth.html'), 'utf-8');
  const body = html.match(/<body[^>]*>([\s\S]*?)<\/body>/i)?.[0] ?? '';
  const withoutScripts =
      body.replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '');
  const parsed = new DOMParser().parseFromString(withoutScripts, 'text/html');
  document.body.replaceChildren(...Array.from(parsed.body.childNodes));
}

/** Runs the popup's script on the current page, opened with `query`. */
async function openPopup(query: string): Promise<void> {
  const url = new URL(`/auth.html${query}`, window.location.origin);
  vi.spyOn(window, 'location', 'get')
      .mockReturnValue(url as unknown as Location);
  vi.resetModules();
  await import('../../src/auth_popup');
}

const heading = () => requireChild(document, '.card h3', HTMLElement);
const statusText = () => requireElement('status-text', HTMLElement);
const accessNote = () => requireElement('access-note', HTMLElement);
const errorText = () => requireElement('error-text', HTMLElement);
const signInButton = () => requireElement('btn-signin', HTMLButtonElement);

interface FakePopupHarness {
  posted: unknown[];
  initConfigs: Array<Record<string, unknown>>;
  requestOverrides: Array<Record<string, unknown>>;
  triggerToken(response: GisTokenResponse): Promise<void>;
}

/** Installs fake GIS OAuth client and BroadcastChannel for popup flow tests. */
function installPopupOAuthHarness(): FakePopupHarness {
  const posted: unknown[] = [];
  const initConfigs: Array<Record<string, unknown>> = [];
  const requestOverrides: Array<Record<string, unknown>> = [];
  let tokenCallback: ((response: GisTokenResponse) => void)|null = null;

  class FakeBroadcastChannel {
    onmessage: ((event: {data: unknown}) => void)|null = null;
    constructor(readonly name: string) {}
    postMessage(data: unknown): void {
      posted.push(data);
    }
    close(): void {}
  }
  vi.stubGlobal('BroadcastChannel', FakeBroadcastChannel);

  (window as unknown as {google: unknown}).google = {
    accounts: {
      oauth2: {
        initTokenClient: (config: {
          callback: (response: GisTokenResponse) => void;
          [key: string]: unknown;
        }) => {
          initConfigs.push(config);
          tokenCallback = config.callback;
          return {
            requestAccessToken: (overrides?: Record<string, unknown>) => {
              requestOverrides.push(overrides ?? {});
            },
          };
        },
      },
    },
  };

  return {
    posted,
    initConfigs,
    requestOverrides,
    async triggerToken(response: GisTokenResponse): Promise<void> {
      if (!tokenCallback) {
        throw new Error('Token client was not initialized.');
      }
      tokenCallback(response);
      // Flush async metadata probe microtasks.
      for (let i = 0; i < 15; i++) {
        await Promise.resolve();
      }
    },
  };
}

describe('auth popup page', () => {
  beforeEach(() => {
    // The script polls for the Google sign-in library, which never loads in
    // tests that do not install a fake one.
    vi.useFakeTimers();
    loadAuthHtmlBody();
  });

  afterEach(() => {
    delete (window as unknown as {google?: unknown}).google;
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('asks to sign in by default', async () => {
    await openPopup('');
    expect(heading().textContent).toBe('Google Cloud Storage Authorization');
    expect(statusText().textContent)
        .toBe('Click below to authorize Crossbench Web Runner.');
    expect(accessNote().hidden).toBe(true);
    expect(signInButton().textContent?.trim()).toBe('Continue with Google');
  });

  it('words itself as a renewal when opened with an empty prompt', async () => {
    await openPopup('?prompt=&email=user%40example.com');
    expect(heading().textContent).toBe('Renew Google Session');
    expect(statusText().textContent)
        .toBe(
            'Click below (or press Enter) to refresh your 60-minute session ' +
            'for user@example.com.');
    expect(accessNote().hidden).toBe(true);
    expect(signInButton().textContent).toBe('Renew Session');
  });

  it('explains WPR recordings and links to the access form for partner ' +
         'archives',
     async () => {
       await openPopup(`?context=wpr&probe_url=${
           encodeURIComponent(
               `gs://${PARTNER_LOADLINE_BUCKET}/archive.wprgo`)}`);
       expect(heading().textContent).toBe('Sign in for WPR Recordings');
       expect(statusText().textContent)
           .toContain(`gs://${PARTNER_LOADLINE_BUCKET}`);
       expect(accessNote().hidden).toBe(false);
       const formLink = accessNote().querySelector('a');
       expect(formLink?.getAttribute('href'))
           .toBe(PARTNER_LOADLINE_ACCESS_FORM_URL);
       expect(formLink?.getAttribute('target')).toBe('_blank');
       expect(formLink?.getAttribute('rel')).toBe('noopener noreferrer');
     });

  it('omits the partner access form for custom WPR buckets and upload ' +
         'sign-ins',
     async () => {
       await openPopup(
           '?context=wpr&probe_url=gs%3A%2F%2Fteam-bucket%2Fcustom.wprgo');
       expect(heading().textContent).toBe('Sign in for WPR Recordings');
       expect(statusText().textContent).toContain('gs://team-bucket');
       expect(accessNote().hidden).toBe(true);

       loadAuthHtmlBody();
       await openPopup('?context=upload');
       expect(heading().textContent).toBe('Sign in to Upload Results');
       expect(accessNote().hidden).toBe(true);

       // Unknown contexts fall back to the generic authorization copy.
       loadAuthHtmlBody();
       await openPopup('?context=javascript:alert(1)');
       expect(heading().textContent).toBe('Google Cloud Storage Authorization');
       expect(accessNote().hidden).toBe(true);
     });

  it('catches a 403 wrong account inside the popup and lets the user switch ' +
         'without saving the bad token',
     async () => {
       const harness = installPopupOAuthHarness();
       const fetchSpy =
           vi.spyOn(globalThis, 'fetch')
               // First sign-in: 403 forbidden metadata probe naming the
               // account.
               .mockResolvedValueOnce(new Response(
                   JSON.stringify({
                     error: {
                       code: 403,
                       message: 'wrong@personal.com does not have ' +
                           'storage.objects.get access.',
                     },
                   }),
                   {status: 403}))
               // Second sign-in: 200 OK metadata probe.
               .mockResolvedValueOnce(new Response(
                   JSON.stringify({
                     name: 'archive.wprgo',
                     bucket: PARTNER_LOADLINE_BUCKET,
                     size: '1234',
                     md5Hash: 'abc',
                   }),
                   {status: 200}));

       const probeUrl = `gs://${PARTNER_LOADLINE_BUCKET}/archive.wprgo`;
       await openPopup(`?context=wpr&prompt=&login_hint=111&probe_url=${
           encodeURIComponent(probeUrl)}`);

       // login_hint must only go in requestAccessToken overrides, never on
       // initTokenClient, so retrying after a 403 is not stuck on the old hint.
       expect(harness.initConfigs).toHaveLength(1);
       expect(harness.initConfigs[0].login_hint).toBeUndefined();
       expect(harness.initConfigs[0].hint).toBeUndefined();

       signInButton().click();
       expect(harness.requestOverrides[0])
           .toEqual({prompt: '', login_hint: '111', hint: '111'});

       await harness.triggerToken(
           {access_token: 'bad-token', expires_in: 3600});

       // The unauthorized token must NOT be relayed to the opener.
       expect(
           harness.posted.some(
               (msg) => (msg as {type?: string}).type === 'GIS_AUTH_SUCCESS'))
           .toBe(false);
       expect(errorText().hidden).toBe(false);
       expect(errorText().textContent).toContain('wrong@personal.com');
       expect(errorText().textContent)
           .toContain(`gs://${PARTNER_LOADLINE_BUCKET}`);
       expect(errorText().querySelector('a')?.getAttribute('href'))
           .toBe(PARTNER_LOADLINE_ACCESS_FORM_URL);
       expect(accessNote().hidden).toBe(true);
       expect(signInButton().hidden).toBe(false);
       expect(signInButton().disabled).toBe(false);
       expect(signInButton().textContent).toBe('Try another Google account');

       // Retrying forces select_account and clears the failing login_hint.
       signInButton().click();
       expect(harness.requestOverrides[1]).toEqual({prompt: 'select_account'});

       await harness.triggerToken(
           {access_token: 'good-token', expires_in: 3600});

       const success = harness.posted.find(
                           (msg) => (msg as {type?: string}).type ===
                               'GIS_AUTH_SUCCESS') as {
         type: string;
         session: {accessToken: string; email?: string}
       }
       |undefined;
       expect(success?.session.accessToken).toBe('good-token');
       expect(fetchSpy).toHaveBeenCalledTimes(2);
     });

  it('explains a missing Cloud Storage OAuth scope and retries with consent',
     async () => {
       const harness = installPopupOAuthHarness();
       vi.spyOn(globalThis, 'fetch')
           .mockResolvedValueOnce(new Response(
               JSON.stringify({
                 error: {
                   code: 403,
                   message: 'Request had insufficient authentication scopes.',
                 },
               }),
               {status: 403}));

       await openPopup(`?context=wpr&probe_url=${
           encodeURIComponent(
               `gs://${PARTNER_LOADLINE_BUCKET}/archive.wprgo`)}`);
       await harness.triggerToken(
           {access_token: 'noscope-token', expires_in: 3600});

       expect(
           harness.posted.some(
               (msg) => (msg as {type?: string}).type === 'GIS_AUTH_SUCCESS'))
           .toBe(false);
       expect(errorText().hidden).toBe(false);
       expect(errorText().textContent)
           .toContain('did not include Google Cloud Storage access');
       expect(errorText().textContent)
           .toContain('View your data in Google Cloud Storage');
       expect(signInButton().textContent).toBe('Try again');

       signInButton().click();
       expect(harness.requestOverrides[0]).toEqual({prompt: 'consent'});
     });

  it('catches an unchecked Cloud Storage box directly from response.scope ' +
         'for both download and upload sign-ins',
     async () => {
       const harness = installPopupOAuthHarness();
       const fetchSpy = vi.spyOn(globalThis, 'fetch');

       await openPopup(`?context=wpr&probe_url=${
           encodeURIComponent(
               `gs://${PARTNER_LOADLINE_BUCKET}/archive.wprgo`)}`);
       await harness.triggerToken({
         access_token: 'identity-only-token',
         expires_in: 3600,
         scope: 'openid email https://www.googleapis.com/auth/userinfo.email',
       });

       // Rejected immediately without persisting or hitting GCS.
       expect(fetchSpy).not.toHaveBeenCalled();
       expect(
           harness.posted.some(
               (msg) => (msg as {type?: string}).type === 'GIS_AUTH_SUCCESS'))
           .toBe(false);
       expect(errorText().hidden).toBe(false);
       expect(errorText().textContent)
           .toContain('View your data in Google Cloud Storage');
       expect(signInButton().textContent).toBe('Try again');

       // Upload sign-ins have no probe_url yet still reject unchecked scopes.
       loadAuthHtmlBody();
       const uploadHarness = installPopupOAuthHarness();
       await openPopup(
           '?context=upload&scope=' +
           encodeURIComponent(
               'https://www.googleapis.com/auth/devstorage.read_write'));
       await uploadHarness.triggerToken({
         access_token: 'upload-identity-only-token',
         expires_in: 3600,
         scope: 'openid email',
       });
       expect(
           uploadHarness.posted.some(
               (msg) => (msg as {type?: string}).type === 'GIS_AUTH_SUCCESS'))
           .toBe(false);
       expect(errorText().hidden).toBe(false);
       expect(errorText().textContent)
           .toContain('Google Cloud Storage permission box');
     });

  it('permits every origin fetched by /auth.html in firebase.json CSP',
     async () => {
       const firebase =
           JSON.parse(fs.readFileSync(
               path.resolve(__dirname, '../../firebase.json'), 'utf-8')) as {
         hosting: {
           headers: Array<
               {source: string; headers: Array<{key: string; value: string}>}>;
         };
       };
       const authRule =
           firebase.hosting.headers.find((h) => h.source === '/auth.html');
       const headerValue = (key: string) =>
           authRule?.headers.find((h) => h.key === key)?.value ?? '';
       expect(headerValue('Cross-Origin-Opener-Policy'))
           .toBe('same-origin-allow-popups');

       const directives = new Map<string, string[]>();
       for (const raw of headerValue('Content-Security-Policy').split(';')) {
         const tokens = raw.trim().split(/\s+/).filter(Boolean);
         if (tokens.length > 0) {
           directives.set(tokens[0], tokens.slice(1));
         }
       }
       const connectSrc = directives.get('connect-src') ?? [];
       expect(directives.get('script-src'))
           .toContain('https://accounts.google.com');
       expect(directives.get('frame-src'))
           .toContain('https://accounts.google.com');
       expect(connectSrc).toContain('https://accounts.google.com');
       expect(connectSrc).toContain('https://oauth2.googleapis.com');

       // Run a real popup probe and verify every fetch origin is allowed.
       const harness = installPopupOAuthHarness();
       const fetchedOrigins: string[] = [];
       vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
         const url = typeof input === 'string' ? input :
             input instanceof URL              ? input.href :
                                                 input.url;
         fetchedOrigins.push(new URL(url).origin);
         return new Response(
             JSON.stringify({
               name: 'archive.wprgo',
               bucket: PARTNER_LOADLINE_BUCKET,
               size: '1',
               md5Hash: 'abc',
             }),
             {status: 200});
       });
       await openPopup(`?context=wpr&probe_url=${
           encodeURIComponent(
               `gs://${PARTNER_LOADLINE_BUCKET}/archive.wprgo`)}`);
       await harness.triggerToken({access_token: 'tok', expires_in: 3600});

       expect(fetchedOrigins).toContain('https://storage.googleapis.com');
       for (const origin of fetchedOrigins) {
         expect(connectSrc).toContain(origin);
       }
     });

  it('ignores unsafe probe URLs and still completes sign-in on non-auth ' +
         'probe failures',
     async () => {
       const harness = installPopupOAuthHarness();
       const fetchSpy = vi.spyOn(globalThis, 'fetch');

       await openPopup(
           '?context=wpr&probe_url=' +
           'gs%3A%2F%2Fchrome-partner-loadline%2F..%2Fx');
       await harness.triggerToken({access_token: 'tok-1', expires_in: 3600});
       expect(fetchSpy).not.toHaveBeenCalled();
       expect(
           harness.posted.some(
               (msg) => (msg as {type?: string}).type === 'GIS_AUTH_SUCCESS'))
           .toBe(true);

       // Valid probe_url returning 500 still relays the session.
       loadAuthHtmlBody();
       const harness2 = installPopupOAuthHarness();
       fetchSpy.mockResolvedValueOnce(
           new Response('Server error', {status: 500}));

       await openPopup(`?context=wpr&probe_url=${
           encodeURIComponent(
               `gs://${PARTNER_LOADLINE_BUCKET}/archive.wprgo`)}`);
       await harness2.triggerToken({access_token: 'tok-2', expires_in: 3600});
       expect(
           harness2.posted.some(
               (msg) => (msg as {type?: string}).type === 'GIS_AUTH_SUCCESS'))
           .toBe(true);
     });

  it('grows the popup window on zoom overflow, caps to screen bounds, and ' +
         're-fits on a 403 error card',
     async () => {
       const stubGeometry = (dims: {
         innerWidth: number; outerWidth: number; innerHeight: number;
         outerHeight: number;
         scrollWidth: number;
         scrollHeight: number;
         availWidth: number;
         availHeight: number;
       }) => {
         const resizeBy = vi.fn();
         Object.defineProperty(window, 'resizeBy', {
           value: resizeBy,
           configurable: true,
           writable: true,
         });
         for (const key
                  of ['innerWidth', 'outerWidth', 'innerHeight',
                      'outerHeight'] as const) {
           Object.defineProperty(window, key, {
             value: dims[key],
             configurable: true,
           });
         }
         Object.defineProperty(document.documentElement, 'scrollWidth', {
           value: dims.scrollWidth,
           configurable: true,
         });
         Object.defineProperty(document.documentElement, 'scrollHeight', {
           value: dims.scrollHeight,
           configurable: true,
         });
         Object.defineProperty(window, 'screen', {
           value: {
             availWidth: dims.availWidth,
             availHeight: dims.availHeight,
           },
           configurable: true,
         });
         return resizeBy;
       };

       // Initial load under 1.25x zoom: 80 CSS px * 1.25 + 16px = 116px.
       const resizeZoom = stubGeometry({
         innerWidth: 448,
         outerWidth: 560,
         innerHeight: 400,
         outerHeight: 500,
         scrollWidth: 448,
         scrollHeight: 480,
         availWidth: 1440,
         availHeight: 900,
       });
       await openPopup('?context=wpr');
       expect(resizeZoom).toHaveBeenCalledWith(0, 116);

       // Small screen clamps height growth to availHeight - outerHeight - 20.
       loadAuthHtmlBody();
       const resizeClamped = stubGeometry({
         innerWidth: 560,
         outerWidth: 560,
         innerHeight: 400,
         outerHeight: 560,
         scrollWidth: 560,
         scrollHeight: 700,
         availWidth: 1024,
         availHeight: 620,
       });
       await openPopup('?context=wpr');
       expect(resizeClamped).toHaveBeenCalledWith(0, 40);

       // No initial overflow, then a 403 error card overflows and triggers
       // resizeBy.
       loadAuthHtmlBody();
       const harness = installPopupOAuthHarness();
       vi.spyOn(globalThis, 'fetch')
           .mockResolvedValueOnce(new Response(
               JSON.stringify({
                 error: {
                   code: 403,
                   message: 'wrong@personal.com does not have access.',
                 },
               }),
               {status: 403}));
       const resize403 = stubGeometry({
         innerWidth: 560,
         outerWidth: 560,
         innerHeight: 533,
         outerHeight: 600,
         scrollWidth: 560,
         scrollHeight: 533,
         availWidth: 1440,
         availHeight: 900,
       });
       await openPopup(`?context=wpr&probe_url=${
           encodeURIComponent(
               `gs://${PARTNER_LOADLINE_BUCKET}/archive.wprgo`)}`);
       expect(resize403).not.toHaveBeenCalled();

       Object.defineProperty(document.documentElement, 'scrollHeight', {
         value: 593,
         configurable: true,
       });
       await harness.triggerToken({access_token: 'bad-tok', expires_in: 3600});
       // 60 CSS px overflow * 1.0 zoom + 16px buffer = 76px.
       expect(resize403).toHaveBeenCalledWith(0, 76);
     });

  it('fails loudly when an element it needs was renamed', async () => {
    for (const id
             of ['status-text', 'access-note', 'error-text', 'loading-spinner',
                 'btn-signin']) {
      loadAuthHtmlBody();
      renameElementId(id);
      await expect(openPopup(''), id).rejects.toThrow(`"${id}"`);
    }
  });
});
