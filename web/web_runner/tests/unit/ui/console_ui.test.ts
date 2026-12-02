// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it} from 'vitest';

import {ConsoleController} from '../../../src/ui/console_ui';
import {loadIndexHtmlBody} from '../../support/app_harness';
import {renameElementId} from '../../support/run_config_page';

describe('ConsoleController', () => {
  beforeEach(() => {
    loadIndexHtmlBody();
  });

  it('streams and filters stdout, stderr, and system logs cleanly', () => {
    const consoleCtrl = new ConsoleController();
    consoleCtrl.bindDom();

    consoleCtrl.append('Runner initialized', 'info', 'system');
    consoleCtrl.append(
        'Iteration 1/5 score: 42.1\nIteration 2/5 score: 43.0\n', 'info',
        'stdout');
    consoleCtrl.append('Thermal throttling warning', 'error', 'stderr');

    expect(document.querySelectorAll('#console-output .console-line').length)
        .toBe(4);

    consoleCtrl.setStreamFilter('stdout');
    const stdoutOnly = consoleCtrl.getVisiblePlainText();
    expect(stdoutOnly).toContain('Iteration 1/5');
    expect(stdoutOnly).not.toContain('Thermal throttling');

    consoleCtrl.setStreamFilter('stderr');
    const stderrOnly = consoleCtrl.getVisiblePlainText();
    expect(stderrOnly).toContain('Thermal throttling warning');
    expect(stderrOnly).not.toContain('Iteration 1/5');
  });

  it('updates console countdown entries in place without adding rows', () => {
    const consoleCtrl = new ConsoleController();
    consoleCtrl.bindDom();
    const id = consoleCtrl.append('Waiting: 30.0s', 'info', 'stdout');
    expect(id).toBeGreaterThan(0);

    consoleCtrl.updateEntryText(id, 'Waiting: 27.4s remaining (of 30.0s)');
    const out = document.getElementById('console-output')!;
    expect(out.querySelectorAll('.console-line').length).toBe(1);
    expect(out.textContent).toContain('Waiting: 27.4s remaining (of 30.0s)');

    consoleCtrl.updateEntryText(id, 'Waiting: 30.0s');
    expect(consoleCtrl.getVisiblePlainText()).toContain('Waiting: 30.0s');
  });

  it('submits via Send button or Enter key, echoes response, and supports ' +
         'cancellation',
     async () => {
       const consoleCtrl = new ConsoleController();
       consoleCtrl.bindDom();

       const stdinBar = document.getElementById('console-stdin-bar')!;
       const stdinInput =
           document.getElementById('console-stdin-input') as HTMLInputElement;
       const sendBtn = document.getElementById('btn-console-stdin-send') as
           HTMLButtonElement;
       const consoleCard = document.getElementById('console-card')!;

       // 1. Send button submits typed value and hides the bar.
       const p1 = consoleCtrl.requestInput('Continue? [Yn]');
       expect(stdinBar.hidden).toBe(false);
       expect(consoleCard.classList.contains('awaiting-stdin')).toBe(true);
       stdinInput.value = 'y';
       sendBtn.click();
       expect(await p1).toEqual({kind: 'line', text: 'y'});
       expect(stdinBar.hidden).toBe(true);
       expect(consoleCard.classList.contains('awaiting-stdin')).toBe(false);
       expect(consoleCtrl.getVisiblePlainText()).toContain('stdin> y');

       // 2. Enter key submits empty or typed response.
       const p2 = consoleCtrl.requestInput('Press enter to start:');
       stdinInput.dispatchEvent(new KeyboardEvent('keydown', {key: 'Enter'}));
       expect(await p2).toEqual({kind: 'line', text: ''});
       expect(consoleCtrl.getVisiblePlainText()).toContain('stdin> <Enter>');

       // 3. Cancellation resolves EOF reply and hides bar.
       const p3 = consoleCtrl.requestInput('Continue? [Yn]');
       consoleCtrl.cancelPendingInput();
       expect(await p3).toEqual({kind: 'eof'});
       expect(stdinBar.hidden).toBe(true);
     });

  it('resolves with the timeout reply when nobody answers in time',
     async () => {
       const consoleCtrl = new ConsoleController();
       consoleCtrl.bindDom();
       const stdinBar = document.getElementById('console-stdin-bar')!;

       const reply = consoleCtrl.requestInput('Continue? [Yn]', 5);
       expect(stdinBar.hidden).toBe(false);
       expect(await reply).toEqual({kind: 'timeout'});
       expect(stdinBar.hidden).toBe(true);
       expect(consoleCtrl.getVisiblePlainText()).not.toContain('stdin>');
     });

  it('shows the lines of the chosen stream that match the search', () => {
    const consoleCtrl = new ConsoleController();
    consoleCtrl.bindDom();
    consoleCtrl.append('alpha one\nbeta two', 'info', 'stdout');
    consoleCtrl.append('alpha three', 'error', 'stderr');
    const rows = () =>
        Array.from(document.querySelectorAll('#console-output .console-msg'))
            .map((row) => row.textContent);
    const button = (id: string) => document.getElementById(id)!;
    expect(button('btn-stream-all').textContent).toBe('All (3)');
    expect(button('btn-stream-stdout').textContent).toBe('stdout (2)');

    const search =
        document.getElementById('console-search') as HTMLInputElement;
    search.value = ' ALPHA ';
    search.dispatchEvent(new Event('input'));
    expect(rows()).toEqual(['alpha one', 'alpha three']);

    button('btn-stream-stderr').click();
    expect(rows()).toEqual(['alpha three']);
    expect(button('btn-stream-stderr').getAttribute('aria-pressed'))
        .toBe('true');
    expect(button('btn-stream-all').getAttribute('aria-pressed')).toBe('false');

    button('btn-console-clear').click();
    expect(rows()).toEqual([]);
    expect(button('btn-stream-all').textContent).toBe('All (0)');
  });

  it('fails loudly when an element it needs was renamed', () => {
    const ids = [
      'console-card',
      'console-output',
      'console-search',
      'console-autoscroll-pill',
      'btn-console-wrap',
      'btn-console-clear',
      'btn-console-copy',
      'btn-console-download',
      'console-stdin-bar',
      'console-stdin-input',
      'btn-console-stdin-send',
      'btn-stream-all',
      'btn-stream-stdout',
      'btn-stream-stderr',
      'btn-stream-system',
    ];
    for (const id of ids) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => new ConsoleController(), id).toThrow(`"${id}"`);
    }
  });
});
