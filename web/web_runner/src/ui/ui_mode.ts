// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The Basic / Advanced switch in the page header. Basic, the default, hides
 * everything marked `advanced-only`, which leaves just what is needed to pick
 * a benchmark and run it. The choice is remembered between visits.
 *
 * The page's markup hides the switch. It shows once the remembered choice is
 * applied, so that it never shows one mode and then jumps to the other.
 *
 * The mode changes only what is shown. Settings made in Advanced stay in
 * effect in Basic.
 */

import {requireChild} from './dom';

export type UiMode = 'basic'|'advanced';

type ModeStorage = Pick<Storage, 'getItem'|'setItem'>;

export const UI_MODE_STORAGE_KEY = 'crossbench_web_runner_ui_mode_v1';

/** On the app container once the mode has been switched by hand. */
const ANIMATED_CLASS = 'ui-mode-animated';

/** On the switch until the remembered mode has been applied. */
const PENDING_CLASS = 'pending';

function defaultStorage(): ModeStorage|null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    // Accessing localStorage can throw, e.g. when cookies are blocked.
    return null;
  }
}

/** Returns the remembered mode, or Basic if there is none. */
export function loadUiMode(storage: ModeStorage|null = defaultStorage()):
    UiMode {
  try {
    return storage?.getItem(UI_MODE_STORAGE_KEY) === 'advanced' ? 'advanced' :
                                                                  'basic';
  } catch {
    return 'basic';
  }
}

function saveUiMode(mode: UiMode, storage: ModeStorage|null): void {
  try {
    storage?.setItem(UI_MODE_STORAGE_KEY, mode);
  } catch {
    // Storage is full or unavailable: the choice lasts for this visit only.
  }
}

/** The elements of the switch and what it switches, resolved once. */
interface ModeSwitchElements {
  appContainer: HTMLElement;
  modeSwitch: HTMLElement;
  buttons: HTMLButtonElement[];
}

function modeSwitchElements(root: ParentNode): ModeSwitchElements {
  const modeSwitch = requireChild(root, '#ui-mode-switch', HTMLElement);
  return {
    appContainer: requireChild(root, '#app-container', HTMLElement),
    modeSwitch,
    buttons: Array.from(modeSwitch.querySelectorAll('button')),
  };
}

function applyUiMode(elements: ModeSwitchElements, mode: UiMode): void {
  // The stylesheet hides `.advanced-only` elements based on this attribute.
  elements.appContainer.setAttribute('data-ui-mode', mode);
  for (const button of elements.buttons) {
    button.setAttribute('aria-checked', String(button.dataset.uiMode === mode));
  }
}

/** Restores the remembered mode and applies the user's later choices. */
export function bindUiModeSwitch(
    root: ParentNode = document,
    storage: ModeStorage|null = defaultStorage()): void {
  const elements = modeSwitchElements(root);
  applyUiMode(elements, loadUiMode(storage));
  // Reading a layout property makes the browser take the mode in now, while
  // the hidden switch does not animate. Otherwise the fade would start as the
  // switch shows.
  void elements.modeSwitch.offsetWidth;
  elements.modeSwitch.classList.remove(PENDING_CLASS);
  for (const button of elements.buttons) {
    button.addEventListener('click', () => {
      const mode: UiMode =
          button.dataset.uiMode === 'advanced' ? 'advanced' : 'basic';
      // Only a switch made by hand is animated, not the remembered mode
      // taking effect as the page opens.
      elements.appContainer.classList.add(ANIMATED_CLASS);
      saveUiMode(mode, storage);
      applyUiMode(elements, mode);
    });
  }
}
