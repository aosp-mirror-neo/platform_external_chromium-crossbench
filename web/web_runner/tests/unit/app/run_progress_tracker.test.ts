// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';

import {RunProgressTracker} from '../../../src/app/run_progress_tracker';
import {loadIndexHtmlBody} from '../../support/app_harness';

describe('RunProgressTracker', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    loadIndexHtmlBody();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('tracks RUN progress, story names, countdowns, and stdin prompts',
     async () => {
       const consoleUpdates: Array<[number, string]> = [];
       const tracker = new RunProgressTracker((id, text) => {
         consoleUpdates.push([id, text]);
       });

       const row = document.getElementById('run-progress-row')!;
       const status = document.getElementById('run-progress-status')!;
       const pct = document.getElementById('run-progress-pct')!;

       tracker.beginRun();
       expect(row.classList.contains('is-running')).toBe(true);

       tracker.handleLogLine('RUN 1/4');
       expect(pct.textContent).toBe('3%');
       expect(status.textContent).toContain('Run 1 of 4');

       tracker.handleLogLine('story=idle-cnn, index=0');
       expect(status.textContent).toContain('idle-cnn');

       tracker.maybeStartCountdown('Waiting: 2.0s', 7);
       expect(consoleUpdates.length).toBeGreaterThan(0);

       // Stdin prompt temporarily overrides status text and restores it after.
       let statusDuringStdin = '';
       const out = await tracker.withStdinPrompt(async () => {
         statusDuringStdin = status.textContent || '';
         return 42;
       });
       expect(out).toBe(42);
       expect(statusDuringStdin).toContain('Waiting for input');
       expect(status.textContent).toContain('idle-cnn');

       tracker.endRun();
       expect(row.classList.contains('is-running')).toBe(false);
     });

  it('warns against leaving the page only while a benchmark runs', () => {
    const tracker = new RunProgressTracker(() => {});
    const banner = document.getElementById('running-warning-banner')!;
    // Whether the browser would ask before closing or reloading the page.
    const asksBeforeLeaving = () => {
      const event = new Event('beforeunload', {cancelable: true});
      window.dispatchEvent(event);
      return event.defaultPrevented;
    };

    expect(banner.hidden).toBe(true);
    expect(asksBeforeLeaving()).toBe(false);

    tracker.beginRun();
    expect(banner.hidden).toBe(false);
    expect(banner.textContent).toContain('Do not close or reload this page');
    expect(asksBeforeLeaving()).toBe(true);

    tracker.endRun();
    expect(banner.hidden).toBe(true);
    expect(asksBeforeLeaving()).toBe(false);
  });
});
