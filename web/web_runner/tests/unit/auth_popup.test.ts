// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import * as fs from 'node:fs';
import * as path from 'node:path';
import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';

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
const signInButton = () => requireElement('btn-signin', HTMLButtonElement);

describe('auth popup page', () => {
  beforeEach(() => {
    // The script polls for the Google sign-in library, which never loads.
    vi.useFakeTimers();
    loadAuthHtmlBody();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('asks to sign in by default', async () => {
    await openPopup('');
    expect(heading().textContent).toBe('Google Cloud Storage Authorization');
    expect(statusText().textContent)
        .toBe('Click below to authorize Crossbench Web Runner.');
    expect(signInButton().textContent?.trim()).toBe('Continue with Google');
  });

  it('words itself as a renewal when opened with an empty prompt', async () => {
    await openPopup('?prompt=&email=user%40example.com');
    expect(heading().textContent).toBe('Renew Google Session');
    expect(statusText().textContent)
        .toBe(
            'Click below (or press Enter) to refresh your 60-minute session ' +
            'for user@example.com.');
    expect(signInButton().textContent).toBe('Renew Session');
  });

  it('fails loudly when an element it needs was renamed', async () => {
    for (const id
             of ['status-text', 'error-text', 'loading-spinner',
                 'btn-signin']) {
      loadAuthHtmlBody();
      renameElementId(id);
      await expect(openPopup(''), id).rejects.toThrow(`"${id}"`);
    }
  });
});
