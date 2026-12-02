// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it} from 'vitest';

import {el} from '../../../src/ui/dom';
import {bindRememberedSections, loadOpenSections, SECTIONS_STORAGE_KEY} from '../../../src/ui/section_memory';

class FakeStorage {
  readonly items = new Map<string, string>();

  getItem(key: string): string|null {
    return this.items.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.items.set(key, value);
  }
}

function section(id: string): HTMLElement {
  return document.getElementById(id)!;
}

function isOpen(id: string): boolean {
  return section(id).hasAttribute('open');
}

describe('remembered sections', () => {
  beforeEach(() => {
    const remember = {'data-remember-open': true};
    document.body.replaceChildren(
        el('details', {id: 'bench', attrs: {...remember, open: true}},
           el('summary', null, 'Benchmark ',
              el('button', {id: 'act', type: 'button', text: 'Act'}))),
        el('details', {id: 'stories', attrs: remember},
           el('summary', {text: 'Stories'})),
        el('details', {id: 'flags', attrs: remember},
           el('summary', {text: 'Flags'})),
        el('details', {id: 'archives'}, el('summary', {text: 'Archives'})),
    );
  });

  it('restores remembered open and collapsed states', () => {
    const storage = new FakeStorage();
    storage.setItem(
        SECTIONS_STORAGE_KEY, JSON.stringify({bench: false, flags: true}));
    bindRememberedSections(document, storage);
    expect(isOpen('bench')).toBe(false);
    expect(isOpen('flags')).toBe(true);
    expect(isOpen('stories')).toBe(false);
  });

  it('records summary clicks, ignoring buttons and programmatic opens', () => {
    const storage = new FakeStorage();
    bindRememberedSections(document, storage);

    // Clicking an action button inside a summary does not record a toggle.
    document.getElementById('act')!.click();
    expect(loadOpenSections(storage)).toEqual({});

    // The page opening a section itself is not the user's choice.
    section('stories').setAttribute('open', '');
    expect(loadOpenSections(storage)).toEqual({});

    // The click handler runs before the browser toggles the section.
    section('stories').removeAttribute('open');
    section('stories').querySelector('summary')!.click();
    section('bench').querySelector('summary')!.click();
    expect(loadOpenSections(storage)).toEqual({stories: true, bench: false});
  });

  it('ignores sections that did not opt in', () => {
    const storage = new FakeStorage();
    storage.setItem(SECTIONS_STORAGE_KEY, JSON.stringify({archives: true}));
    bindRememberedSections(document, storage);
    expect(isOpen('archives')).toBe(false);
    section('archives').querySelector('summary')!.click();
    expect(loadOpenSections(storage)).toEqual({archives: true});
  });

  it('fails loudly for a remembered section without a summary or an id', () => {
    const remember = {'data-remember-open': true};
    document.body.replaceChildren(
        el('details', {id: 'headless', attrs: remember}));
    expect(() => bindRememberedSections(document, new FakeStorage()))
        .toThrow('Section #headless has no <summary>.');

    document.body.replaceChildren(
        el('details', {attrs: remember}, el('summary', {text: 'Nameless'})));
    expect(() => bindRememberedSections(document, new FakeStorage()))
        .toThrow('needs an id');
  });

  it('survives malformed stored data', () => {
    const storage = new FakeStorage();
    for (const bad of ['not json', '[1]', '{"flags": "yes"}', 'null']) {
      storage.setItem(SECTIONS_STORAGE_KEY, bad);
      expect(loadOpenSections(storage)).toEqual({});
    }
  });
});
