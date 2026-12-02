// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Popup helper page logic for `/auth.html`.
 * Relays Google Identity Services OAuth sessions back to the main window via
 * BroadcastChannel.
 */

import {fetchGcsMetadata, GcsError, isGcsAuthError, parseGcsUrl, PARTNER_LOADLINE_ACCESS_FORM_URL, PARTNER_LOADLINE_BUCKET} from './cloud/gcs_client';
import {DEFAULT_OAUTH_CLIENT_ID, GCS_READONLY_SCOPE, GCS_READWRITE_SCOPE, GIS_BROADCAST_CHANNEL_NAME, type GisAuthPopupContext, type GisAuthSession, type GisTokenResponse, hasGrantedStorageScope, OAUTH_PROMPT,} from './cloud/gis_auth';
import {el, requireChild, requireElement, setBanner, setVisible} from './ui/dom';
import {errorMessage} from './util/errors';

interface GisTokenRequestOverrides {
  prompt?: string;
  login_hint?: string;
  hint?: string;
}

declare global {
  interface Window {
    google?: {
      accounts?: {
        oauth2?: {
          initTokenClient:
              (config: {
                client_id: string; scope: string;
                callback: (response: GisTokenResponse) => void;
                error_callback?: (error: unknown) => void;
                prompt?: string;
                login_hint?: string;
                hint?: string;
              }) => {
                requestAccessToken:
                    (overrideConfig?: GisTokenRequestOverrides) => void;
              };
        };
      };
    };
  }
}

/**
 * The text of an error reported by Google Identity Services, which passes an
 * object with a `type` and sometimes a `message`.
 */
function describeGisError(error: unknown): string {
  if (typeof error === 'string' && error) {
    return error;
  }
  if (typeof error === 'object' && error !== null) {
    const {message, type} = error as {message?: unknown, type?: unknown};
    for (const text of [message, type]) {
      if (typeof text === 'string' && text) {
        return text;
      }
    }
  }
  return 'Popup closed or blocked.';
}

/** True for the main window's message that tells this popup to close. */
function isClosePopupMessage(data: unknown): boolean {
  return typeof data === 'object' && data !== null && 'type' in data &&
      data.type === 'GIS_AUTH_CLOSE_POPUP';
}

/** Validates the `context` query param against the fixed allowlist. */
function parsePopupContext(raw: string|null): GisAuthPopupContext|null {
  if (raw === 'wpr' || raw === 'upload') {
    return raw;
  }
  return null;
}

/**
 * Validates `probe_url` as a well-formed `gs://bucket/object` URL with no
 * traversal segments. `fetchGcsMetadata` always sends requests strictly to
 * `https://storage.googleapis.com`.
 */
function parseSafeProbeUrl(raw: string|null): {url: string; bucket: string}|
    null {
  const trimmed = raw?.trim() ?? '';
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = parseGcsUrl(trimmed);
    if (parsed.bucket === '.' || parsed.bucket === '..' ||
        parsed.objectName.split('/').includes('..')) {
      return null;
    }
    return {url: trimmed, bucket: parsed.bucket};
  } catch {
    return null;
  }
}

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

function applyInitialCopy(
    elements: {
      heading: HTMLHeadingElement; statusText: HTMLDivElement;
      accessNote: HTMLDivElement;
      btnSignin: HTMLButtonElement;
    },
    options: {
      isRenew: boolean; email: string; context: GisAuthPopupContext | null;
      probeBucket: string;
    }): void {
  const {heading, statusText, accessNote, btnSignin} = elements;
  if (options.isRenew) {
    const who = options.email ? ` for ${options.email}` : '';
    heading.textContent = 'Renew Google Session';
    statusText.textContent =
        `Click below (or press Enter) to refresh your 60-minute session${who}.`;
    btnSignin.textContent = 'Renew Session';
    setVisible(accessNote, false);
    return;
  }
  if (options.context === 'wpr') {
    const bucket = options.probeBucket || PARTNER_LOADLINE_BUCKET;
    heading.textContent = 'Sign in for WPR Recordings';
    statusText.replaceChildren(
        'This benchmark replays recorded web pages from ',
        el('code', {text: `gs://${bucket}`}),
        '. Archives are cached locally in your browser so you only download ' +
            'them once.',
    );
    if (bucket === PARTNER_LOADLINE_BUCKET) {
      accessNote.replaceChildren(
          el('strong', {text: 'First time?'}),
          ' Submit the ',
          accessRequestFormLink('access request form'),
          ' once, then sign in below using that ',
          el('strong', {text: 'same Google account'}),
          '.',
      );
      setVisible(accessNote, true);
    } else {
      setVisible(accessNote, false);
    }
    return;
  }
  if (options.context === 'upload') {
    heading.textContent = 'Sign in to Upload Results';
    statusText.textContent =
        'Authorize Google Cloud Storage write access to upload benchmark ' +
        'results.';
    setVisible(accessNote, false);
    return;
  }
  setVisible(accessNote, false);
}

function buildProbeAuthErrorNodes(
    err: GcsError, email: string, fallbackBucket: string,
    requestsWrite: boolean): Node[] {
  if (err.authReason === 'missing-scope') {
    const boxLabel = requestsWrite ?
        'the Google Cloud Storage permission box' :
        'the box \u201cView your data in Google Cloud Storage\u201d';
    return [
      el('strong', {
        text: 'Your sign-in did not include Google Cloud Storage access.',
      }),
      el('div', {
        text: `Click Try again, and on Google\u2019s permission screen check ` +
            `${boxLabel} before clicking Continue.`,
      }),
    ];
  }
  const bucket = err.bucket || fallbackBucket;
  const who = email || 'This Google account';
  if (bucket === PARTNER_LOADLINE_BUCKET) {
    return [
      el('strong', {text: who}),
      document.createTextNode(' doesn\u2019t have access to '),
      el('code', {text: `gs://${PARTNER_LOADLINE_BUCKET}`}),
      document.createTextNode('.'),
      el(
          'ul',
          null,
          el('li', {
            text: 'Signed in with the wrong account? Pick another below.',
          }),
          el(
              'li',
              null,
              'Haven\u2019t requested access yet? Fill out the ',
              accessRequestFormLink('access request form'),
              ' once first.',
              ),
          ),
    ];
  }
  return [
    el('strong', {text: who}),
    document.createTextNode(
        bucket ? ' doesn\u2019t have read access to ' :
                 ' doesn\u2019t have access to this archive.'),
    ...(bucket ?
            [
              el('code', {text: `gs://${bucket}`}), document.createTextNode('.')
            ] :
            []),
    el('div', {text: 'Pick an authorized Google account below.'}),
  ];
}

/**
 * Grows the popup window when rendered content overflows the viewport (for
 * example under high browser zoom or when a 403 error card is shown), capped
 * to the available screen size.
 */
function fitPopupToContent(): void {
  if (typeof window.resizeBy !== 'function' || window.innerHeight <= 0 ||
      window.innerWidth <= 0) {
    return;
  }
  const docEl = document.documentElement;
  const extraHeight = Math.ceil(docEl.scrollHeight - window.innerHeight);
  const extraWidth = Math.ceil(docEl.scrollWidth - window.innerWidth);
  if (extraHeight <= 0 && extraWidth <= 0) {
    return;
  }
  // `scrollHeight` and `innerHeight` are in CSS pixels whereas `resizeBy`
  // takes screen pixels. `outerWidth / innerWidth` reflects browser zoom.
  const zoom = window.outerWidth > 0 ?
      Math.min(3, Math.max(1, window.outerWidth / window.innerWidth)) :
      1;
  const deltaW = extraWidth > 0 ? Math.ceil(extraWidth * zoom) + 16 : 0;
  const deltaH = extraHeight > 0 ? Math.ceil(extraHeight * zoom) + 16 : 0;
  const availW = window.screen?.availWidth || Infinity;
  const availH = window.screen?.availHeight || Infinity;
  const maxDeltaW = Number.isFinite(availW) ?
      Math.max(0, availW - window.outerWidth - 20) :
      deltaW;
  const maxDeltaH = Number.isFinite(availH) ?
      Math.max(0, availH - window.outerHeight - 20) :
      deltaH;
  try {
    window.resizeBy(Math.min(deltaW, maxDeltaW), Math.min(deltaH, maxDeltaH));
  } catch {
    // Ignore environments that disallow popup resizing.
  }
}

function initAuthPopupPage(): void {
  const params = new URLSearchParams(window.location.search);
  const clientId = params.get('client_id') || DEFAULT_OAUTH_CLIENT_ID;
  const scope = params.get('scope') || GCS_READONLY_SCOPE;
  const promptVal = params.get('prompt') ?? OAUTH_PROMPT;
  const loginHint = params.get('login_hint') || '';
  const email = params.get('email') || '';
  const context = parsePopupContext(params.get('context'));
  const probe = parseSafeProbeUrl(params.get('probe_url'));
  const isRenew = promptVal === '';
  const requestsWrite = scope.split(/\s+/).includes(GCS_READWRITE_SCOPE);

  const heading = requireChild(document, '.card h3', HTMLHeadingElement);
  const statusText = requireElement('status-text', HTMLDivElement);
  const accessNote = requireElement('access-note', HTMLDivElement);
  const errorText = requireElement('error-text', HTMLDivElement);
  const spinner = requireElement('loading-spinner', HTMLDivElement);
  const btnSignin = requireElement('btn-signin', HTMLButtonElement);

  applyInitialCopy(
      {heading, statusText, accessNote, btnSignin},
      {isRenew, email, context, probeBucket: probe?.bucket ?? ''});
  fitPopupToContent();
  window.addEventListener('load', fitPopupToContent);

  // Retries after a 403 probe switch to an account/consent prompt even if the
  // popup originally opened as a silent renewal for a hinted account.
  let activePrompt = promptVal;
  let activeLoginHint = loginHint;

  let authCompleted = false;
  const channel = typeof BroadcastChannel !== 'undefined' ?
      new BroadcastChannel(GIS_BROADCAST_CHANNEL_NAME) :
      null;

  if (channel) {
    channel.onmessage = (event) => {
      if (isClosePopupMessage(event.data)) {
        authCompleted = true;
        window.close();
      }
    };
    try {
      channel.postMessage({type: 'GIS_AUTH_POPUP_OPENED'});
    } catch {
      // Ignore BroadcastChannel error.
    }
  }

  const notifyWindowClosed = () => {
    if (authCompleted || !channel) {
      return;
    }
    try {
      channel.postMessage({type: 'GIS_AUTH_WINDOW_CLOSED'});
      channel.close();
    } catch {
      // Ignore close error.
    }
  };

  window.addEventListener('pagehide', notifyWindowClosed);
  window.addEventListener('beforeunload', notifyWindowClosed);

  const showError = (msg: string) => {
    setVisible(spinner, false);
    setVisible(btnSignin, true);
    btnSignin.disabled = false;
    setBanner(errorText, msg);
    setVisible(statusText, true);
    statusText.textContent =
        'Sign-in incomplete. Click the button below to try again.';
    fitPopupToContent();
  };

  const showProbeAuthError = (err: GcsError, accountEmail: string) => {
    setVisible(spinner, false);
    setVisible(accessNote, false);
    setVisible(statusText, false);
    errorText.replaceChildren(...buildProbeAuthErrorNodes(
        err, accountEmail, probe?.bucket ?? '', requestsWrite));
    setVisible(errorText, true);

    activeLoginHint = '';
    activePrompt =
        err.authReason === 'missing-scope' ? 'consent' : 'select_account';
    btnSignin.textContent = err.authReason === 'missing-scope' ?
        'Try again' :
        'Try another Google account';
    setVisible(btnSignin, true);
    btnSignin.disabled = false;
    fitPopupToContent();
    btnSignin.focus();
  };

  const notifySuccess = (session: GisAuthSession) => {
    authCompleted = true;
    if (channel) {
      try {
        channel.postMessage({type: 'GIS_AUTH_SUCCESS', session});
        channel.close();
      } catch {
        // Ignore postMessage error.
      }
    }

    setVisible(spinner, false);
    setVisible(accessNote, false);
    setVisible(btnSignin, false);
    setVisible(errorText, false);
    setVisible(statusText, true);
    const who = session.email ? ` (${session.email})` : '';
    statusText.replaceChildren(el('div', {
      className: 'success',
      text: `Authorization successful${who}. Closing window...`,
    }));

    setTimeout(() => window.close(), 450);
  };

  const setupTokenClient = () => {
    if (!window.google?.accounts?.oauth2) {
      setTimeout(setupTokenClient, 100);
      return;
    }

    try {
      // Pass `login_hint` only via `requestAccessToken` overrides so a retry
      // after a 403 probe is never pinned to the initial hinted account.
      const tokenClient = window.google.accounts.oauth2.initTokenClient({
        client_id: clientId,
        scope,
        callback: async (response: GisTokenResponse) => {
          if (response.error) {
            showError(
                response.error_description || response.details ||
                response.error || 'Authorization failed.');
            return;
          }
          if (!hasGrantedStorageScope(scope, response.scope)) {
            showProbeAuthError(
                new GcsError(
                    'The sign-in did not include Cloud Storage access.',
                    'metadata', 'unauthorized', {
                      bucket: probe?.bucket ?? '',
                      status: 403,
                      authReason: 'missing-scope',
                    }),
                '');
            return;
          }
          setVisible(spinner, true);
          setVisible(statusText, true);
          statusText.textContent = 'Completing authorization...';

          const rawExpires =
              parseInt(String(response.expires_in || '3599'), 10);
          const expiresIn =
              isNaN(rawExpires) || rawExpires <= 0 ? 3599 : rawExpires;
          const session: GisAuthSession = {
            accessToken: response.access_token,
            tokenType: response.token_type || 'Bearer',
            expiresAt: Date.now() + expiresIn * 1000,
            scope: response.scope || scope,
          };
          if (activeLoginHint) {
            session.loginHint = activeLoginHint;
          }

          if (probe) {
            statusText.textContent = 'Checking archive access...';
            try {
              await fetchGcsMetadata(probe.url, session.accessToken);
            } catch (err) {
              if (isGcsAuthError(err) && err instanceof GcsError) {
                showProbeAuthError(
                    err, err.accountEmail || session.email || '');
                return;
              }
              // Non-auth errors (e.g. 404 or transient network errors) do not
              // prove the account is unauthorized; let the page report them.
            }
          }

          notifySuccess(session);
        },
        error_callback: (err: unknown) => {
          showError(describeGisError(err));
        },
      });

      btnSignin.addEventListener('click', () => {
        setVisible(errorText, false);
        setVisible(spinner, true);
        setVisible(statusText, true);
        statusText.textContent = 'Connecting to Google Accounts...';
        btnSignin.disabled = true;
        try {
          const requestOverrides: GisTokenRequestOverrides = {
            prompt: activePrompt,
          };
          if (activeLoginHint) {
            requestOverrides.login_hint = activeLoginHint;
            requestOverrides.hint = activeLoginHint;
          }
          tokenClient.requestAccessToken(requestOverrides);
        } catch (err) {
          showError(errorMessage(err));
        }
      });
      btnSignin.focus();
    } catch (err) {
      showError(errorMessage(err));
    }
  };

  setupTokenClient();
}

if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  if (document.readyState === 'complete' ||
      document.readyState === 'interactive') {
    initAuthPopupPage();
  } else {
    window.addEventListener('DOMContentLoaded', initAuthPopupPage);
  }
}
