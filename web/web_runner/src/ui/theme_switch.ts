// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The style theme pills in the Debug card. Updates the
 * `data-theme` attribute so CSS custom properties and theme rules restyle the
 * page live without touching component DOM, and remembers the choice.
 */

import {requireChild} from './dom';

export type StyleTheme = 'classic'|'crisp'|'tonal'|'workbench';

const DEFAULT_STYLE_THEME: StyleTheme = 'classic';

const KNOWN_THEMES: readonly StyleTheme[] =
    ['classic', 'crisp', 'tonal', 'workbench'];

type ThemeStorage = Pick<Storage, 'getItem'|'setItem'>;

export const THEME_STORAGE_KEY = 'crossbench_web_runner_theme_v2';

function defaultStorage(): ThemeStorage|null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null;
  }
}

function parseTheme(raw: string|null|undefined): StyleTheme {
  const found = KNOWN_THEMES.find((theme) => theme === raw);
  return found ?? DEFAULT_STYLE_THEME;
}

/** Returns the remembered style theme, or `classic` if there is none. */
export function loadStyleTheme(storage: ThemeStorage|null = defaultStorage()):
    StyleTheme {
  try {
    return parseTheme(storage?.getItem(THEME_STORAGE_KEY));
  } catch {
    return DEFAULT_STYLE_THEME;
  }
}

function saveStyleTheme(theme: StyleTheme, storage: ThemeStorage|null): void {
  try {
    storage?.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Storage unavailable; theme applies for this visit only.
  }
}

interface ThemeSwitchElements {
  appContainer: HTMLElement;
  buttons: HTMLButtonElement[];
}

function themeSwitchElements(root: ParentNode): ThemeSwitchElements {
  const switcher = requireChild(root, '#theme-switch', HTMLElement);
  return {
    appContainer: requireChild(root, '#app-container', HTMLElement),
    buttons: Array.from(switcher.querySelectorAll('button')),
  };
}

function applyTheme(
    root: ParentNode, elements: ThemeSwitchElements, theme: StyleTheme): void {
  elements.appContainer.setAttribute('data-theme', theme);
  if (root === document && document.documentElement) {
    document.documentElement.setAttribute('data-theme', theme);
  }
  for (const button of elements.buttons) {
    const isChosen = button.dataset.theme === theme;
    button.setAttribute('aria-checked', String(isChosen));
    // The pills are story chips, which show a selection with this class.
    button.classList.toggle('active', isChosen);
  }
}

/**
 * Restores the remembered theme and binds live switching in `#theme-switch`.
 */
export function bindThemeSwitch(
    root: ParentNode = document,
    storage: ThemeStorage|null = defaultStorage()): void {
  const elements = themeSwitchElements(root);
  applyTheme(root, elements, loadStyleTheme(storage));
  for (const button of elements.buttons) {
    button.addEventListener('click', () => {
      const theme = parseTheme(button.dataset.theme);
      saveStyleTheme(theme, storage);
      applyTheme(root, elements, theme);
    });
  }
}
