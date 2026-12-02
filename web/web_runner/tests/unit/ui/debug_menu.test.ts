// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it} from 'vitest';

import {bindDebugMenu} from '../../../src/ui/debug_menu';
import {loadIndexHtmlBody} from '../../support/app_harness';
import {renameElementId} from '../../support/run_config_page';

describe('Debug card toggle', () => {
  const toggle = () => document.getElementById('btn-debug-toggle')!;
  const card = () => document.getElementById('debug-card')!;

  beforeEach(() => {
    loadIndexHtmlBody();
  });

  it('starts closed', () => {
    // Even if the page were to ship with the card shown.
    card().removeAttribute('hidden');
    bindDebugMenu();
    expect(card().hasAttribute('hidden')).toBe(true);
    expect(toggle().getAttribute('aria-expanded')).toBe('false');
    expect(toggle().classList.contains('active')).toBe(false);
  });

  it('opens and closes the card from the footer button', () => {
    bindDebugMenu();

    toggle().click();
    expect(card().hasAttribute('hidden')).toBe(false);
    expect(toggle().getAttribute('aria-expanded')).toBe('true');
    expect(toggle().classList.contains('active')).toBe(true);

    toggle().click();
    expect(card().hasAttribute('hidden')).toBe(true);
    expect(toggle().getAttribute('aria-expanded')).toBe('false');
    expect(toggle().classList.contains('active')).toBe(false);
  });

  it('does not scroll the page when the card opens', () => {
    bindDebugMenu();
    const scrolled: string[] = [];
    card().scrollIntoView = () => scrolled.push('card');
    toggle().scrollIntoView = () => scrolled.push('button');

    toggle().click();
    expect(card().hasAttribute('hidden')).toBe(false);
    expect(scrolled).toEqual([]);
  });

  it('fails loudly when an element it needs was renamed', () => {
    for (const id of ['btn-debug-toggle', 'debug-card']) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => bindDebugMenu(), id).toThrow(`#${id}`);
    }
  });
});
