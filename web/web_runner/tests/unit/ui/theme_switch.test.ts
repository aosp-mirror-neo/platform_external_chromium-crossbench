// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it} from 'vitest';

import {el} from '../../../src/ui/dom';
import {bindThemeSwitch, loadStyleTheme, THEME_STORAGE_KEY} from '../../../src/ui/theme_switch';
import {loadIndexHtmlBody} from '../../support/app_harness';
import {renameElementId} from '../../support/run_config_page';

class FakeStorage {
  readonly items = new Map<string, string>();

  getItem(key: string): string|null {
    return this.items.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.items.set(key, value);
  }
}

function activeTheme(): string|null {
  return document.getElementById('app-container')!.getAttribute('data-theme');
}

function checked(): string[] {
  return Array
      .from(document.querySelectorAll<HTMLElement>(
          '#theme-switch [aria-checked="true"]'))
      .map((button) => button.dataset.theme ?? '');
}

function click(theme: string): void {
  document.querySelector<HTMLElement>(
              `#theme-switch [data-theme="${theme}"]`)!.click();
}

describe('Debug menu style theme switch', () => {
  beforeEach(() => {
    const themeBtn = (theme: string, text: string) =>
        el('button', {type: 'button', text, dataset: {theme}});
    document.body.replaceChildren(
        el('div', {id: 'app-container'},
           el('div', {id: 'theme-switch'}, themeBtn('classic', 'Classic'),
              themeBtn('crisp', 'Crisp'), themeBtn('tonal', 'Tonal'),
              themeBtn('workbench', 'Workbench'))));
  });

  it('starts in Classic by default', () => {
    bindThemeSwitch(document, new FakeStorage());
    expect(activeTheme()).toBe('classic');
    expect(document.documentElement.getAttribute('data-theme')).toBe('classic');
    expect(checked()).toEqual(['classic']);
  });

  it('switches across all four themes live and remembers the choice', () => {
    const storage = new FakeStorage();
    bindThemeSwitch(document, storage);

    for (const theme of ['crisp', 'tonal', 'workbench', 'classic'] as const) {
      click(theme);
      expect(activeTheme()).toBe(theme);
      expect(document.documentElement.getAttribute('data-theme')).toBe(theme);
      expect(checked()).toEqual([theme]);
      expect(loadStyleTheme(storage)).toBe(theme);
    }
  });

  it('restores the remembered theme on the next visit', () => {
    const storage = new FakeStorage();
    storage.setItem(THEME_STORAGE_KEY, 'workbench');
    bindThemeSwitch(document, storage);
    expect(activeTheme()).toBe('workbench');
    expect(checked()).toEqual(['workbench']);
  });

  it('falls back to Classic on unknown stored data or no storage', () => {
    const storage = new FakeStorage();
    storage.setItem(THEME_STORAGE_KEY, 'neon');
    expect(loadStyleTheme(storage)).toBe('classic');
    expect(loadStyleTheme(null)).toBe('classic');
  });

  it('switches the real index.html page from the Debug card pills', () => {
    const highlighted = () => Array
                                  .from(document.querySelectorAll<HTMLElement>(
                                      '#theme-switch .story-chip.active'))
                                  .map((button) => button.dataset.theme);
    loadIndexHtmlBody();
    bindThemeSwitch(document, new FakeStorage());
    expect(activeTheme()).toBe('classic');
    expect(highlighted()).toEqual(['classic']);
    click('tonal');
    expect(activeTheme()).toBe('tonal');
    expect(checked()).toEqual(['tonal']);
    expect(highlighted()).toEqual(['tonal']);
  });

  it('fails loudly when an element it needs was renamed', () => {
    for (const id of ['app-container', 'theme-switch']) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => bindThemeSwitch(document, new FakeStorage()), id)
          .toThrow(`#${id}`);
    }
  });
});
