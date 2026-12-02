// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Google Identity Services (GIS) OAuth 2.0 Web Authentication Manager.
 *
 * Security design:
 * - TODO(security): As a purely static Firebase Hosting SPA with no backend
 *   server, `HttpOnly` session cookies cannot be issued. Short-lived (1-hour)
 *   GIS OAuth 2.0 access tokens are stored in `localStorage` so sessions
 *   survive reloads and share across tabs, mitigated by strict CSP (`object-src
 *   'none'`, allowlisted `script-src`), zero `innerHTML` sinks, 60s expiry
 *   buffer, and immediate OAuth token revocation on `Sign Out`.
 * - Manually pasted `gcloud auth print-access-token` bearer tokens remain
 *   strictly in memory for the current tab lifetime.
 * - Tokens are never logged or placed in URL query strings (except Google's
 *   official `oauth2.googleapis.com/revoke` HTTPS POST endpoint on Sign Out).
 * - Separate `download` vs `upload` slots allow switching the GCS upload
 *   account/token without clobbering the WPR archive download session.
 */

export interface GisTokenResponse {
  access_token: string;
  expires_in: number|string;
  scope?: string;
  token_type?: string;
  error?: string;
  error_description?: string;
  details?: string;
}

export interface GisAuthSession {
  accessToken: string;
  tokenType: string;
  expiresAt: number;
  scope: string;
  email?: string;
  /** Opaque Google OAuth `sub` ID passed as `login_hint` on quiet `Renew`. */
  loginHint?: string;
}

export interface GisAuthStatus {
  type: 'none'|'gis'|'manual'|'expired';
  hasReadAccess: boolean;
  hasWriteAccess: boolean;
  email?: string;
  expiresInSeconds: number;
  displayText: string;
}

export type GisAuthTarget = 'download'|'upload';

export const GCS_READONLY_SCOPE =
    'https://www.googleapis.com/auth/devstorage.read_only';
export const GCS_READWRITE_SCOPE =
    'https://www.googleapis.com/auth/devstorage.read_write';
const GCS_FULL_CONTROL_SCOPE =
    'https://www.googleapis.com/auth/devstorage.full_control';

/**
 * True when `grantedScope` includes a Cloud Storage scope at least as broad
 * as what `requestedScope` asked for. Returns true when `grantedScope` is
 * omitted so downstream checks (such as the GCS probe) decide.
 */
export function hasGrantedStorageScope(
    requestedScope: string, grantedScope?: string): boolean {
  if (!grantedScope || !grantedScope.trim()) {
    return true;
  }
  const requested = new Set(requestedScope.split(/\s+/).filter(Boolean));
  const granted = new Set(grantedScope.split(/\s+/).filter(Boolean));
  if (requested.has(GCS_FULL_CONTROL_SCOPE)) {
    return granted.has(GCS_FULL_CONTROL_SCOPE);
  }
  if (requested.has(GCS_READWRITE_SCOPE)) {
    return granted.has(GCS_READWRITE_SCOPE) ||
        granted.has(GCS_FULL_CONTROL_SCOPE);
  }
  if (requested.has(GCS_READONLY_SCOPE)) {
    return granted.has(GCS_READONLY_SCOPE) ||
        granted.has(GCS_READWRITE_SCOPE) || granted.has(GCS_FULL_CONTROL_SCOPE);
  }
  return true;
}

const envClientId = typeof import.meta !== 'undefined' ?
    String(import.meta.env?.VITE_OAUTH_CLIENT_ID || '').trim() :
    '';
export const DEFAULT_OAUTH_CLIENT_ID = envClientId ||
    '686284205663-jn7e9p14qbonsutj7j9nbrdcv736cp43.apps.googleusercontent.com';

export const OAUTH_PROMPT = 'select_account';
export const GIS_BROADCAST_CHANNEL_NAME = 'crossbench_web_runner_gis_auth';
export const GIS_STORAGE_KEYS: Readonly<Record<GisAuthTarget, string>> = {
  download: 'crossbench_web_runner_gis_download_session',
  upload: 'crossbench_web_runner_gis_upload_session',
};

interface AuthSlot {
  fallbackSession: GisAuthSession|null;
  manualToken: string;
}

const slots: Record<GisAuthTarget, AuthSlot> = {
  download: {fallbackSession: null, manualToken: ''},
  upload: {fallbackSession: null, manualToken: ''},
};

function readSlotSession(target: GisAuthTarget): GisAuthSession|null {
  const key = GIS_STORAGE_KEYS[target];
  try {
    if (typeof localStorage === 'undefined') {
      return slots[target].fallbackSession;
    }
    const raw = localStorage.getItem(key);
    if (!raw) {
      slots[target].fallbackSession = null;
      return null;
    }
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed.accessToken === 'string' &&
        typeof parsed.expiresAt === 'number') {
      const session: GisAuthSession = {
        accessToken: parsed.accessToken,
        tokenType: typeof parsed.tokenType === 'string' ? parsed.tokenType :
                                                          'Bearer',
        expiresAt: parsed.expiresAt,
        scope: typeof parsed.scope === 'string' ? parsed.scope : '',
        ...(typeof parsed.email === 'string' && parsed.email ?
                {email: parsed.email} :
                {}),
        ...(typeof parsed.loginHint === 'string' && parsed.loginHint ?
                {loginHint: parsed.loginHint} :
                {}),
      };
      slots[target].fallbackSession = session;
      return session;
    }
    localStorage.removeItem(key);
    slots[target].fallbackSession = null;
    return null;
  } catch {
    return slots[target].fallbackSession;
  }
}

function writeSlotSession(
    target: GisAuthTarget, session: GisAuthSession|null): void {
  slots[target].fallbackSession = session;
  const key = GIS_STORAGE_KEYS[target];
  try {
    if (typeof localStorage === 'undefined') {
      return;
    }
    if (session) {
      localStorage.setItem(key, JSON.stringify(session));
    } else {
      localStorage.removeItem(key);
    }
  } catch {
    // Fall back to in-memory slot if storage is unavailable or quota-blocked.
  }
}

export function setStoredSession(
    session: GisAuthSession|null, target: GisAuthTarget = 'download'): void {
  writeSlotSession(target, session);
}

export function setManualAccessToken(
    token: string, target: GisAuthTarget = 'download'): void {
  const trimmed = token.trim();
  slots[target].manualToken = trimmed;
  if (target === 'upload' && trimmed) {
    writeSlotSession('upload', null);
  }
}

export function clearAllAuthTokens(): void {
  for (const target of ['download', 'upload'] as const) {
    slots[target].manualToken = '';
    writeSlotSession(target, null);
  }
}

function isSessionExpired(
    session: GisAuthSession|null, bufferSeconds = 60): boolean {
  return !session?.accessToken ||
      session.expiresAt - Date.now() <= bufferSeconds * 1000;
}

function scopeGrantsWrite(scopeStr: string): boolean {
  const parts = scopeStr.split(/\s+/);
  return parts.includes(GCS_READWRITE_SCOPE) ||
      parts.includes(GCS_FULL_CONTROL_SCOPE);
}

/**
 * OAuth bearer token for `target`. The `upload` slot falls back to the
 * `download` slot when `download` holds a write-capable token or manual token.
 */
export function getEffectiveAccessToken(target: GisAuthTarget = 'download'):
    string {
  const session = readSlotSession(target);
  if (session && !isSessionExpired(session)) {
    return session.accessToken;
  }
  if (slots[target].manualToken) {
    return slots[target].manualToken;
  }
  if (target === 'upload') {
    const dl = readSlotSession('download');
    if (dl && !isSessionExpired(dl) && scopeGrantsWrite(dl.scope)) {
      return dl.accessToken;
    }
    return slots.download.manualToken;
  }
  return '';
}

function formatSessionStatus(session: GisAuthSession): GisAuthStatus {
  const remainingSec =
      Math.max(0, Math.floor((session.expiresAt - Date.now()) / 1000));
  if (isSessionExpired(session)) {
    return {
      type: 'expired',
      hasReadAccess: false,
      hasWriteAccess: false,
      email: session.email,
      expiresInSeconds: 0,
      displayText: 'Session expired',
    };
  }
  const mins = Math.max(1, Math.round(remainingSec / 60));
  const label =
      session.email ? `${session.email} · ${mins}m` : `Signed in · ${mins}m`;
  return {
    type: 'gis',
    hasReadAccess: true,
    hasWriteAccess: scopeGrantsWrite(session.scope),
    email: session.email,
    expiresInSeconds: remainingSec,
    displayText: label,
  };
}

const MANUAL_TOKEN_STATUS: GisAuthStatus = {
  type: 'manual',
  hasReadAccess: true,
  hasWriteAccess: true,
  expiresInSeconds: 3600,
  displayText: 'Manual token',
};

export function getAuthStatus(target: GisAuthTarget = 'download'):
    GisAuthStatus {
  const session = readSlotSession(target);
  if (session && !isSessionExpired(session)) {
    return formatSessionStatus(session);
  }
  if (slots[target].manualToken) {
    return MANUAL_TOKEN_STATUS;
  }
  if (target === 'upload') {
    const dl = readSlotSession('download');
    if (dl && !isSessionExpired(dl) && scopeGrantsWrite(dl.scope)) {
      return formatSessionStatus(dl);
    }
    if (slots.download.manualToken) {
      return MANUAL_TOKEN_STATUS;
    }
  }
  if (session) {
    return formatSessionStatus(session);
  }
  return {
    type: 'none',
    hasReadAccess: false,
    hasWriteAccess: false,
    expiresInSeconds: 0,
    displayText: target === 'upload' ? 'Not signed in for upload' :
                                       'Not signed in',
  };
}

/** Why `/auth.html` was opened; controls its explanation copy. */
export type GisAuthPopupContext = 'wpr'|'upload';

/**
 * Opens `/auth.html` (configured with COOP: same-origin-allow-popups) and
 * receives the OAuth 2.0 session over BroadcastChannel, persisting it in
 * `localStorage` for the requested target slot.
 */
export function signInWithGooglePopup(options?: {
  scope?: string;
  clientId?: string;
  timeoutMs?: number;
  target?: GisAuthTarget;
  prompt?: string;
  loginHint?: string;
  context?: GisAuthPopupContext;
  /**
   * Optional `gs://` archive URL to verify read access against inside
   * `/auth.html` before persisting the session and closing the popup.
   */
  probeUrl?: string;
}): Promise<GisAuthSession> {
  const target: GisAuthTarget = options?.target || 'download';
  // Request only a single Cloud Storage scope (no `openid`/`email` sign-in
  // scopes) so Google shows a one-step consent screen without granular
  // unchecked permission checkboxes.
  const scope = options?.scope ||
      (target === 'upload' ? GCS_READWRITE_SCOPE : GCS_READONLY_SCOPE);
  const clientId = options?.clientId || DEFAULT_OAUTH_CLIENT_ID;
  const timeoutMs = options?.timeoutMs ?? 120_000;
  const prompt = options?.prompt ?? OAUTH_PROMPT;
  const existing = readSlotSession(target);
  const loginHint =
      options?.loginHint ?? (prompt === '' ? existing?.loginHint || '' : '');
  const email = prompt === '' ? existing?.email || '' : '';
  const context: GisAuthPopupContext|undefined =
      options?.context ?? (target === 'upload' ? 'upload' : undefined);
  const probeUrl = options?.probeUrl?.trim() || '';

  return new Promise((resolve, reject) => {
    if (typeof window === 'undefined' ||
        typeof BroadcastChannel === 'undefined') {
      reject(new Error(
          'Browser popup authentication requires Window and ' +
          'BroadcastChannel.'));
      return;
    }

    const params = new URLSearchParams({
      client_id: clientId,
      scope,
      prompt,
    });
    if (loginHint) {
      params.set('login_hint', loginHint);
    }
    if (email) {
      params.set('email', email);
    }
    if (context) {
      params.set('context', context);
    }
    if (probeUrl.startsWith('gs://')) {
      params.set('probe_url', probeUrl);
    }
    const width = 460;
    const height = 420;
    const left = Math.max(
        0,
        Math.round(
            (window.screenX || 0) +
            ((window.outerWidth || width) - width) / 2));
    const top = Math.max(
        0,
        Math.round(
            (window.screenY || 0) +
            ((window.outerHeight || height) - height) / 2));
    const popup = window.open(
        `/auth.html?${params.toString()}`,
        'crossbench_gis_auth_popup',
        `width=${width},height=${height},left=${left},top=${
            top},menubar=no,toolbar=no,status=no`,
    );
    if (!popup) {
      reject(new Error(
          'Sign-in popup was blocked by the browser. Please allow popups.'));
      return;
    }

    let settled = false;
    const channel = new BroadcastChannel(GIS_BROADCAST_CHANNEL_NAME);
    const cleanup = () => {
      clearTimeout(timer);
      try {
        channel.close();
      } catch {
        // Ignore close errors.
      }
    };

    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        cleanup();
        reject(new Error('Google sign-in timed out.'));
      }
    }, timeoutMs);

    channel.onmessage = (event) => {
      const msg = event.data;
      if (!msg || typeof msg !== 'object' || settled) {
        return;
      }
      if (msg.type === 'GIS_AUTH_SUCCESS' && msg.session) {
        settled = true;
        const session = msg.session as GisAuthSession;
        writeSlotSession(target, session);
        if (target === 'upload') {
          slots.upload.manualToken = '';
        }
        try {
          channel.postMessage({type: 'GIS_AUTH_CLOSE_POPUP'});
        } catch {
          // Ignore postMessage error before close.
        }
        cleanup();
        resolve(session);
      } else if (msg.type === 'GIS_AUTH_WINDOW_CLOSED') {
        settled = true;
        cleanup();
        reject(new Error('Sign-in window was closed before completing.'));
      }
    };
  });
}

export function signOutGoogleSession(target: GisAuthTarget = 'download'): void {
  const other: GisAuthTarget = target === 'download' ? 'upload' : 'download';
  const tokenToRevoke = readSlotSession(target)?.accessToken || '';
  const shared = Boolean(tokenToRevoke) &&
      readSlotSession(other)?.accessToken === tokenToRevoke;
  slots[target].manualToken = '';
  writeSlotSession(target, null);

  if (!shared && tokenToRevoke && typeof window !== 'undefined' &&
      window.location?.protocol === 'https:') {
    void fetch(
        'https://oauth2.googleapis.com/revoke?token=' +
            encodeURIComponent(tokenToRevoke),
        {
          method: 'POST',
          headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        })
        .catch(() => {});
  }
}
