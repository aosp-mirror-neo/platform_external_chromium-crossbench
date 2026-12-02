// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Remembers which optional page sections the user has opened. Everything
 * beyond the basics starts collapsed, so that a first-time user only sees
 * what is needed to run a benchmark; sections a user opens stay open on the
 * next visit.
 */

type SectionStorage = Pick<Storage, 'getItem'|'setItem'>;

export const SECTIONS_STORAGE_KEY = 'crossbench_web_runner_open_sections_v1';

function defaultStorage(): SectionStorage|null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    // Accessing localStorage can throw, e.g. when cookies are blocked.
    return null;
  }
}

/** Returns the remembered open state per section ID, dropping bad data. */
export function loadOpenSections(
    storage: SectionStorage|null = defaultStorage()): Record<string, boolean> {
  const sections: Record<string, boolean> = {};
  try {
    const raw: unknown =
        JSON.parse(storage?.getItem(SECTIONS_STORAGE_KEY) ?? '{}');
    if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
      return sections;
    }
    for (const [id, open] of Object.entries(raw)) {
      if (typeof open === 'boolean') {
        sections[id] = open;
      }
    }
  } catch {
    // Unreadable or malformed data: start with everything collapsed.
  }
  return sections;
}

function saveSectionOpen(
    id: string, open: boolean, storage: SectionStorage|null): void {
  try {
    const sections = loadOpenSections(storage);
    sections[id] = open;
    storage?.setItem(SECTIONS_STORAGE_KEY, JSON.stringify(sections));
  } catch {
    // Storage is full or unavailable: the choice lasts for this visit only.
  }
}

/** The summary that heads `section`, which every section must have. */
function summaryOf(section: HTMLDetailsElement): Element {
  const summary =
      Array.from(section.children).find((child) => child.tagName === 'SUMMARY');
  if (!summary) {
    throw new Error(`Section #${section.id} has no <summary>.`);
  }
  return summary;
}

/**
 * Restores every `<details data-remember-open>` under `root` and records the
 * user's later clicks on its summary. Sections opened by the page itself (for
 * example the console after a failed run) are not recorded.
 */
export function bindRememberedSections(
    root: ParentNode = document,
    storage: SectionStorage|null = defaultStorage()): void {
  const remembered = loadOpenSections(storage);
  const sections =
      root.querySelectorAll<HTMLDetailsElement>('details[data-remember-open]');
  for (const section of sections) {
    if (!section.id) {
      throw new Error('A section that remembers being open needs an id.');
    }
    if (Object.hasOwn(remembered, section.id)) {
      section.toggleAttribute('open', remembered[section.id]);
    }
    summaryOf(section).addEventListener('click', (e) => {
      if (e.target instanceof Element && e.target.closest('button')) {
        return;
      }
      // The click toggles the section after this handler runs.
      saveSectionOpen(section.id, !section.hasAttribute('open'), storage);
    });
  }
}
