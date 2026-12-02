// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The Debug card at the bottom of the page, which the footer's Debug button
 * shows and hides. It is closed at the start of every visit.
 */

import {requireChild, setVisible} from './dom';

/** Binds the footer's Debug button to the Debug card. */
export function bindDebugMenu(root: ParentNode = document): void {
  const toggle = requireChild(root, '#btn-debug-toggle', HTMLButtonElement);
  const card = requireChild(root, '#debug-card', HTMLElement);

  const setOpen = (isOpen: boolean): void => {
    setVisible(card, isOpen);
    toggle.classList.toggle('active', isOpen);
    toggle.setAttribute('aria-expanded', String(isOpen));
  };

  setOpen(false);
  // The card opens below the button and the page stays where it is: the
  // card is not scrolled into view.
  toggle.addEventListener('click', () => {
    setOpen(card.hasAttribute('hidden'));
  });
}
