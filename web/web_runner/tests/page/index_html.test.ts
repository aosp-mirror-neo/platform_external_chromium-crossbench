// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/** How `index.html` is laid out, before any script touches it. */

import {beforeEach, describe, expect, it} from 'vitest';

import {loadIndexHtmlBody} from '../support/app_harness';

describe('index.html', () => {
  beforeEach(() => {
    loadIndexHtmlBody();
  });

  it('keeps top-level cards non-collapsible while collapsing Story ' +
         'Configuration subsections',
     () => {
       const header = document.querySelector('header.app-header')!;
       // The logo is inline: an image file would arrive after the first paint.
       expect(header.querySelector('svg.app-logo')).not.toBeNull();
       expect(header.querySelector('img')).toBeNull();
       const modeSwitch = document.getElementById('ui-mode-switch')!;
       const engineBadge = document.getElementById('engine-status-badge')!;
       expect(header.contains(modeSwitch)).toBe(true);
       expect(header.contains(engineBadge)).toBe(true);
       expect(
           modeSwitch.compareDocumentPosition(engineBadge) &
           Node.DOCUMENT_POSITION_FOLLOWING)
           .toBeTruthy();

       // Basic differs from Advanced by one card only.
       expect(
           Array.from(document.querySelectorAll('.advanced-only'), (e) => e.id))
           .toEqual(['story-card']);

       // The Debug card is in the footer, and is checked further down.
       const headings = Array
                            .from(document.querySelectorAll(
                                '#benchmark-panel section.card h3'))
                            .map((el) => el.textContent?.trim());
       expect(headings).toEqual([
         'Story Configuration',
         'Device & Run',
         'Live Console',
         'Results',
       ]);

       // None of the top-level cards are collapsible <details> drawers.
       const cards = Array.from(
           document.querySelectorAll('#benchmark-panel section.card'));
       expect(cards.map((c) => c.id)).toEqual([
         'story-card',
         'run-device-card',
         'console-card',
         'results-card',
       ]);
       for (const card of cards) {
         expect(card.firstElementChild?.tagName).toBe('DIV');
         expect(card.firstElementChild?.classList.contains('card-header-row'))
             .toBe(true);
         expect(card.querySelector('details.card-drawer')).toBeNull();
       }

       // The benchmark tabs head a panel that holds every card.
       const frame = document.getElementById('benchmark-frame')!;
       const panel = document.getElementById('benchmark-panel')!;
       expect(frame.firstElementChild?.id).toBe('benchmark-suite-tabs');
       expect(cards.every((card) => card.parentElement === panel)).toBe(true);
       const step2 = document.getElementById('story-card')!;
       const step3 = document.getElementById('run-device-card')!;

       // Card 2 holds only collapsed subsections: Stories, Cloud Storage/WPR
       // Archives, and Flags, which also has the repetitions.
       const repeatInput = document.getElementById('quick-repeat-input')!;
       expect(repeatInput.closest('details')?.id).toBe('flags-drawer');
       expect(document.querySelector(
                          '#flags-drawer > summary > span')!.textContent)
           .toBe('Flags and command line');

       const storySubsections = [
         'quick-stories-wrap',
         'archive-details-drawer',
         'flags-drawer',
       ];
       for (const id of storySubsections) {
         const drawer = document.getElementById(id)!;
         expect(step2.contains(drawer)).toBe(true);
         expect(drawer.tagName).toBe('DETAILS');
         expect(drawer.classList.contains('flag-drawer')).toBe(true);
         expect(drawer.hasAttribute('open')).toBe(false);
       }
       expect(document.getElementById('quick-stories-wrap')!.querySelector(
                  '#quick-stories-picker'))
           .not.toBeNull();
       expect(document.getElementById('current-upload-panel')!.hasAttribute(
                  'open'))
           .toBe(false);

       // Download progress and errors stay outside the recordings subsection.
       const archiveDrawer = document.getElementById('archive-details-drawer')!;
       for (const id of ['archive-progress-wrap', 'archive-error-box']) {
         expect(step2.querySelector(`#${id}`)).not.toBeNull();
         expect(archiveDrawer.querySelector(`#${id}`)).toBeNull();
       }

       // Device & Run puts device connection (Step 1) above browser selection
       // and Run (Step 2).
       expect(step3.querySelector('#cli-command-input')).toBeNull();
       const deviceChip = document.getElementById('connection-status')!;
       expect(deviceChip.textContent).toBe('Device: disconnected');
       expect(step3.contains(deviceChip)).toBe(true);
       const btnConnect = step3.querySelector('#btn-connect')!;
       const browserPills = step3.querySelector<HTMLElement>('#browser-pills')!;
       expect(btnConnect).not.toBeNull();
       expect(browserPills.hidden).toBe(false);
       expect(
           btnConnect.compareDocumentPosition(browserPills) &
           Node.DOCUMENT_POSITION_FOLLOWING)
           .toBeTruthy();
       expect(step3.querySelector('#btn-refresh-browsers')).toBeNull();
       expect(step3.querySelector('#btn-disconnect')).not.toBeNull();
       expect(step3.querySelector('#btn-run-benchmark')).not.toBeNull();
       expect(step3.querySelector('#run-confirm')).not.toBeNull();
       for (const id
                of ['wpr-access-notice', 'wpr-basic-progress-wrap',
                    'wpr-auth-error']) {
         const elem = step3.querySelector<HTMLElement>(`#${id}`);
         expect(elem).not.toBeNull();
         expect(elem?.hidden).toBe(true);
       }

       const flagsDrawer = document.getElementById('flags-drawer')!;
       for (const id
                of ['cli-command-input',
                    'quick-env-validation-select',
                    'quick-fast-checkbox',
                    'advanced-flags-grid',
       ]) {
         expect(flagsDrawer.querySelector(`#${id}`)).not.toBeNull();
       }
       expect(document.getElementById('console-card')!.querySelector(
                  '#console-output'))
           .not.toBeNull();

       // The footer's Debug button shows a card, hidden at first, that holds
       // the theme pills.
       const footer = document.querySelector('footer.app-footer')!;
       const debugToggle = document.getElementById('btn-debug-toggle')!;
       const debugCard = document.getElementById('debug-card')!;
       expect(footer.contains(debugToggle)).toBe(true);
       expect(debugToggle.getAttribute('aria-expanded')).toBe('false');
       expect(footer.lastElementChild).toBe(debugCard);
       expect(debugCard.classList.contains('card')).toBe(true);
       expect(debugCard.hasAttribute('hidden')).toBe(true);
       expect(debugCard.querySelector('h3')!.textContent).toBe('Debug');
       const pills = Array.from(
           debugCard.querySelectorAll<HTMLElement>('#theme-switch button'));
       expect(pills.map((b) => b.dataset.theme)).toEqual([
         'classic', 'crisp', 'tonal', 'workbench'
       ]);
       expect(pills.every((b) => b.classList.contains('story-chip')))
           .toBe(true);

       // Every debug control is an entry of one shape: a name, a note and
       // the control. Nothing sits in the card outside an entry.
       const list = debugCard.querySelector('.debug-entries')!;
       const entries = Array.from(list.children);
       expect(entries.length).toBeGreaterThan(1);
       for (const entry of entries) {
         expect(entry.className).toBe('debug-entry');
         expect(Array.from(entry.children, (child) => child.classList[0]))
             .toEqual(['debug-entry-text', 'debug-entry-control']);
         expect(entry.querySelector('.debug-entry-name')!.textContent)
             .not.toBe('');
         expect(entry.querySelector('.debug-entry-note')!.textContent)
             .not.toBe('');
       }
       expect(Array.from(debugCard.children, (child) => child.className))
           .toEqual(['card-header-row', 'debug-entries']);
       expect(list.querySelector('#theme-switch')).not.toBeNull();
       expect(list.querySelector('#debug-show-unvetted')).not.toBeNull();
     });
});
