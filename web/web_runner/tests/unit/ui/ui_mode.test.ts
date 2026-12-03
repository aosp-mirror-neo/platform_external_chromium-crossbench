// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it} from 'vitest';

import {el} from '../../../src/ui/dom';
import {bindUiModeSwitch, loadUiMode, UI_MODE_STORAGE_KEY} from '../../../src/ui/ui_mode';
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

function mode(): string|null {
  return document.getElementById('app-container')!.getAttribute('data-ui-mode');
}

function checked(): string[] {
  return Array
      .from(document.querySelectorAll<HTMLElement>(
          '#ui-mode-switch [aria-checked="true"]'))
      .map((button) => button.dataset.uiMode ?? '');
}

function click(uiMode: string): void {
  document
      .querySelector<HTMLElement>(
          `#ui-mode-switch [data-ui-mode="${uiMode}"]`)!.click();
}

describe('Basic / Advanced switch', () => {
  beforeEach(() => {
    const modeButton = (uiMode: string, text: string) =>
        el('button', {type: 'button', text, dataset: {uiMode}});
    document.body.replaceChildren(
        el('div', {id: 'app-container'},
           el('div', {id: 'ui-mode-switch'}, modeButton('basic', 'Basic'),
              modeButton('advanced', 'Advanced'))));
  });

  it('starts in Basic', () => {
    bindUiModeSwitch(document, new FakeStorage());
    expect(mode()).toBe('basic');
    expect(checked()).toEqual(['basic']);
  });

  it('switches mode and remembers the choice', () => {
    const storage = new FakeStorage();
    bindUiModeSwitch(document, storage);

    click('advanced');
    expect(mode()).toBe('advanced');
    expect(checked()).toEqual(['advanced']);
    expect(loadUiMode(storage)).toBe('advanced');

    click('basic');
    expect(mode()).toBe('basic');
    expect(loadUiMode(storage)).toBe('basic');
  });

  it('animates a switch made by hand, not the remembered mode', () => {
    const storage = new FakeStorage();
    storage.setItem(UI_MODE_STORAGE_KEY, 'advanced');
    bindUiModeSwitch(document, storage);
    const container = document.getElementById('app-container')!;
    expect(container.classList.contains('ui-mode-animated')).toBe(false);

    click('basic');
    expect(container.classList.contains('ui-mode-animated')).toBe(true);
  });

  it('restores the remembered mode on the next visit', () => {
    const storage = new FakeStorage();
    storage.setItem(UI_MODE_STORAGE_KEY, 'advanced');
    bindUiModeSwitch(document, storage);
    expect(mode()).toBe('advanced');
    expect(checked()).toEqual(['advanced']);
  });

  it('keeps the real page\'s switch hidden until the mode is applied', () => {
    loadIndexHtmlBody();
    const modeSwitch = document.getElementById('ui-mode-switch')!;
    // The stylesheet hides a pending switch, while keeping its space. No
    // mode is selected yet, so there is none to move away from.
    expect(modeSwitch.classList.contains('pending')).toBe(true);
    expect(checked()).toEqual([]);

    const storage = new FakeStorage();
    storage.setItem(UI_MODE_STORAGE_KEY, 'advanced');
    bindUiModeSwitch(document, storage);
    expect(modeSwitch.classList.contains('pending')).toBe(false);
    expect(checked()).toEqual(['advanced']);
  });

  it('falls back to Basic on unknown stored data or no storage', () => {
    const storage = new FakeStorage();
    storage.setItem(UI_MODE_STORAGE_KEY, 'expert');
    expect(loadUiMode(storage)).toBe('basic');
    expect(loadUiMode(null)).toBe('basic');
  });

  it('switches the real page', () => {
    loadIndexHtmlBody();
    bindUiModeSwitch(document, new FakeStorage());
    expect(mode()).toBe('basic');
    click('advanced');
    expect(mode()).toBe('advanced');
    expect(checked()).toEqual(['advanced']);
  });

  it('fails loudly when an element it needs was renamed', () => {
    for (const id of ['app-container', 'ui-mode-switch']) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => bindUiModeSwitch(document, new FakeStorage()), id)
          .toThrow(`#${id}`);
    }
  });
});
