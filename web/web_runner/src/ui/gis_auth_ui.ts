// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Shared inline Google OAuth controls (status pill, `Renew`, `Sign In`,
 * `Sign Out`, plus applying a manual bearer token) placed in the `<summary>`
 * header of both the recordings drawer and the results upload drawer, so
 * status and actions sit side by side.
 */

import {getAuthStatus, type GisAuthPopupContext, type GisAuthStatus, type GisAuthTarget, setManualAccessToken, signInWithGooglePopup, signOutGoogleSession} from '../cloud/gis_auth';
import {type LogHandler} from '../protocol/worker_protocol';
import {errorMessage} from '../util/errors';

import {requireElement, setStatusBadge, setVisible} from './dom';

/**
 * Which session a group of controls is for, and the ids of its elements:
 * the page has one group per session.
 */
interface GisAuthControlSpec {
  target: GisAuthTarget;
  scope: string;
  clusterId: string;
  badgeId: string;
  renewBtnId: string;
  signInBtnId: string;
  signOutBtnId: string;
  manualInputId: string;
  saveManualBtnId: string;
  signInLabel: string;
  contextLabel: string;
  popupContext?: GisAuthPopupContext;
  probeUrl?: () => string | null;
  onChanged: () => void;
  onSignOut?: () => void;
  onLog: LogHandler;
}

function badgeTooltip(status: GisAuthStatus): string {
  if (status.type === 'expired') {
    return status.email ? `Google OAuth session expired (${status.email})` :
                          'Google OAuth session expired';
  }
  if (status.type === 'gis') {
    const mode = status.hasWriteAccess ? 'read/write' : 'read-only';
    const mins = Math.max(1, Math.round(status.expiresInSeconds / 60));
    const who = status.email ? ` as ${status.email}` : '';
    return `Signed in${who} (${mode}, ~${mins}m remaining)`;
  }
  if (status.type === 'manual') {
    return 'In-memory manual access token active';
  }
  return '';
}

/** Keeps a click on a button in a `<summary>` from toggling its section. */
function consumeClick(event: Event): void {
  event.preventDefault();
  event.stopPropagation();
}

export class GisAuthControlGroup {
  private isSignInCovered = false;

  private readonly cluster: HTMLSpanElement;
  private readonly badge: HTMLSpanElement;
  private readonly renewButton: HTMLButtonElement;
  private readonly signInButton: HTMLButtonElement;
  private readonly signOutButton: HTMLButtonElement;
  private readonly manualInput: HTMLInputElement;
  private readonly saveManualButton: HTMLButtonElement;

  constructor(private readonly spec: GisAuthControlSpec) {
    this.cluster = requireElement(spec.clusterId, HTMLSpanElement);
    this.badge = requireElement(spec.badgeId, HTMLSpanElement);
    this.renewButton = requireElement(spec.renewBtnId, HTMLButtonElement);
    this.signInButton = requireElement(spec.signInBtnId, HTMLButtonElement);
    this.signOutButton = requireElement(spec.signOutBtnId, HTMLButtonElement);
    this.manualInput = requireElement(spec.manualInputId, HTMLInputElement);
    this.saveManualButton =
        requireElement(spec.saveManualBtnId, HTMLButtonElement);
  }

  bindDom(): void {
    this.renewButton.addEventListener('click', (e) => {
      consumeClick(e);
      void this.renew();
    });
    this.signInButton.addEventListener('click', (e) => {
      consumeClick(e);
      void this.signIn();
    });
    this.signOutButton.addEventListener('click', (e) => {
      consumeClick(e);
      this.signOut();
    });
    this.saveManualButton.addEventListener(
        'click', () => this.applyManualToken());
  }

  private popupExtraOptions():
      {context?: GisAuthPopupContext; probeUrl?: string;} {
    const extra: {context?: GisAuthPopupContext; probeUrl?: string} = {};
    if (this.spec.popupContext) {
      extra.context = this.spec.popupContext;
    }
    const probeUrl = this.spec.probeUrl?.();
    if (probeUrl) {
      extra.probeUrl = probeUrl;
    }
    return extra;
  }

  private async renew(): Promise<void> {
    const {target, scope, contextLabel, onChanged, onLog} = this.spec;
    try {
      const session = await signInWithGooglePopup(
          {scope, target, prompt: '', ...this.popupExtraOptions()});
      onChanged();
      const who = session.email ? ` as ${session.email}` : '';
      onLog(
          `Renewed ${contextLabel} OAuth session${who}.`, 'success', 'system');
    } catch (err) {
      onLog(
          `${contextLabel} session renewal cancelled or failed: ${
              errorMessage(err)}`,
          'warn', 'system');
    }
  }

  private async signIn(): Promise<void> {
    const {target, scope, contextLabel, onChanged, onLog} = this.spec;
    try {
      const session = await signInWithGooglePopup(
          {scope, target, ...this.popupExtraOptions()});
      onChanged();
      const who = session.email ? ` as ${session.email}` : '';
      onLog(`Signed in for ${contextLabel}${who}.`, 'success', 'system');
    } catch (err) {
      onLog(
          `${contextLabel} sign-in cancelled or failed: ${errorMessage(err)}`,
          'warn', 'system');
    }
  }

  private signOut(): void {
    const {target, contextLabel, onChanged, onSignOut, onLog} = this.spec;
    signOutGoogleSession(target);
    (onSignOut ?? onChanged)();
    onLog(`Cleared ${contextLabel} auth.`, 'info', 'system');
  }

  // The token is kept in memory only, and never logged.
  private applyManualToken(): void {
    const {target, contextLabel, onChanged, onLog} = this.spec;
    if (!this.manualInput.value.trim()) {
      return;
    }
    setManualAccessToken(this.manualInput.value, target);
    this.manualInput.value = '';
    onChanged();
    onLog(
        `Applied manual ${contextLabel} token in memory.`, 'success', 'system');
  }

  /**
   * Tells the group that a neighbouring button already starts sign-in, so the
   * group's own sign-in and expired-session Renew buttons would be redundant.
   */
  setSignInCovered(isCovered: boolean): void {
    if (this.isSignInCovered === isCovered) {
      return;
    }
    this.isSignInCovered = isCovered;
    this.refresh();
  }

  refresh(): GisAuthStatus {
    const status = getAuthStatus(this.spec.target);
    const hasSession = status.type !== 'none';
    const isExpired = status.type === 'expired';

    this.cluster.classList.toggle('has-session', hasSession);
    this.cluster.classList.toggle('is-expired', isExpired);

    // A working sign-in is not news; only an expired one is coloured.
    setStatusBadge(this.badge, status.displayText, isExpired ? 'expired' : '');
    this.badge.title = badgeTooltip(status);
    setVisible(this.badge, hasSession);

    // One way forward per state: sign in when signed out, Renew when expired,
    // Renew or Sign Out while signed in. Another account is chosen by signing
    // out first.
    const canRenew =
        status.type === 'gis' || (isExpired && !this.isSignInCovered);
    setVisible(this.renewButton, canRenew);
    this.renewButton.className =
        isExpired ? 'btn btn-google btn-sm' : 'btn btn-secondary btn-sm';
    this.renewButton.title = 'Refresh 60-minute Google OAuth token';

    this.signInButton.textContent = this.spec.signInLabel;
    this.signInButton.className = 'btn btn-secondary btn-sm';
    setVisible(this.signInButton, !hasSession && !this.isSignInCovered);

    this.signOutButton.textContent =
        status.type === 'manual' ? 'Clear' : 'Sign Out';
    setVisible(this.signOutButton, hasSession && !isExpired);
    return status;
  }
}
