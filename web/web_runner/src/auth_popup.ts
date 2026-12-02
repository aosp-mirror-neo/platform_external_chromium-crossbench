// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Popup helper page logic for `/auth.html`.
 * Relays Google Identity Services OAuth sessions back to the main window via
 * BroadcastChannel.
 */

import {DEFAULT_OAUTH_CLIENT_ID, fetchTokenIdentity, GCS_READONLY_SCOPE, GIS_BROADCAST_CHANNEL_NAME, type GisAuthSession, type GisTokenResponse, OAUTH_PROMPT,} from './cloud/gis_auth';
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

function initAuthPopupPage(): void {
  const params = new URLSearchParams(window.location.search);
  const clientId = params.get('client_id') || DEFAULT_OAUTH_CLIENT_ID;
  const scope = params.get('scope') || GCS_READONLY_SCOPE;
  const promptVal = params.get('prompt') ?? OAUTH_PROMPT;
  const loginHint = params.get('login_hint') || '';
  const email = params.get('email') || '';
  const isRenew = promptVal === '';

  const heading = requireChild(document, '.card h3', HTMLHeadingElement);
  const statusText = requireElement('status-text', HTMLDivElement);
  const errorText = requireElement('error-text', HTMLDivElement);
  const spinner = requireElement('loading-spinner', HTMLDivElement);
  const btnSignin = requireElement('btn-signin', HTMLButtonElement);

  if (isRenew) {
    const who = email ? ` for ${email}` : '';
    heading.textContent = 'Renew Google Session';
    statusText.textContent =
        `Click below (or press Enter) to refresh your 60-minute session${who}.`;
    btnSignin.textContent = 'Renew Session';
  }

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
    statusText.textContent =
        'Sign-in incomplete. Click the button below to try again.';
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
    setVisible(btnSignin, false);
    setVisible(errorText, false);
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
      const hintFields =
          loginHint ? {login_hint: loginHint, hint: loginHint} : {};
      const tokenClient = window.google.accounts.oauth2.initTokenClient({
        client_id: clientId,
        scope,
        ...hintFields,
        callback: async (response: GisTokenResponse) => {
          if (response.error) {
            showError(
                response.error_description || response.details ||
                response.error || 'Authorization failed.');
            return;
          }
          setVisible(spinner, true);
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
          const identity = await fetchTokenIdentity(session.accessToken);
          if (identity.email) {
            session.email = identity.email;
          }
          const resolvedHint = identity.loginHint || loginHint;
          if (resolvedHint) {
            session.loginHint = resolvedHint;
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
        statusText.textContent = 'Connecting to Google Accounts...';
        btnSignin.disabled = true;
        try {
          tokenClient.requestAccessToken({
            prompt: promptVal,
            ...hintFields,
          });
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
