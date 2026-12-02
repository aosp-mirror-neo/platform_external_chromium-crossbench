// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The Fast mode checkbox and the `--fast` flag of the command line, on the
 * real page with every run-configuration view.
 */

import {beforeEach, describe, expect, it} from 'vitest';

import {type BenchmarkDescriptor} from '../../src/model/catalog';
import {CONFIG_STORAGE_KEY} from '../../src/model/config_store';
import {type RunConfigModel} from '../../src/model/run_config';
import {makeBenchmarkDescriptor, makeFlag} from '../support/app_harness';
import {commandInput, mountRunConfigPage, typeCommand} from '../support/run_config_page';

// --fast as Crossbench defines it: usable bare, or with one of its modes.
const BENCHMARK: BenchmarkDescriptor = makeBenchmarkDescriptor('web-power', {
  stories: ['idle-cnn'],
  defaultStories: ['idle-cnn'],
  defaultRepetitions: 5,
  flags: [
    makeFlag('--fast', {
      kind: 'choice',
      choices: ['throw', 'prompt', 'warn', 'skip', 'strict'],
      optionalValue: true,
      constValue: 'warn',
    }),
    makeFlag('--upload-results', {optionalValue: true, constValue: null}),
    makeFlag('--repeat', {kind: 'number', defaultValue: 5}),
  ],
});
describe('Fast-mode checkbox and command line', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  const checkbox = () =>
      document.getElementById('quick-fast-checkbox') as HTMLInputElement;
  const fastCount = () =>
      commandInput().value.split(' ').filter((t) => t === '--fast').length;

  function setUp(): RunConfigModel {
    const ctrl = mountRunConfigPage();
    ctrl.setCatalog([BENCHMARK]);
    ctrl.selectBenchmark('web-power');
    return ctrl;
  }

  it('ticks the checkbox when --fast is typed, in any form', () => {
    setUp();
    expect(checkbox().checked).toBe(false);
    typeCommand('web-power --browser cdp:chrome --fast');
    expect(checkbox().checked).toBe(true);
    typeCommand('web-power --browser cdp:chrome --fast=strict');
    expect(checkbox().checked).toBe(true);
    typeCommand('web-power --browser cdp:chrome');
    expect(checkbox().checked).toBe(false);
  });

  it('adds and removes exactly one --fast from the checkbox', () => {
    setUp();
    typeCommand('web-power --browser cdp:chrome --fast');
    // Unticking must remove the typed flag, not leave it behind.
    checkbox().checked = false;
    checkbox().dispatchEvent(new Event('change'));
    expect(fastCount()).toBe(0);

    checkbox().checked = true;
    checkbox().dispatchEvent(new Event('change'));
    expect(fastCount()).toBe(1);
  });

  it('repairs a remembered configuration from before this was fixed', () => {
    localStorage.setItem(CONFIG_STORAGE_KEY, JSON.stringify({
      lastBenchmark: 'web-power',
      browser: 'cdp:chrome',
      benchmarks: {'web-power': {flagValues: {}, extraTokens: ['--fast']}},
    }));
    setUp();
    expect(checkbox().checked).toBe(true);
    expect(fastCount()).toBe(1);

    checkbox().checked = false;
    checkbox().dispatchEvent(new Event('change'));
    expect(fastCount()).toBe(0);
  });

  it('offers --fast once: as the checkbox, not also as a flag card', () => {
    setUp();
    const cardNames =
        Array.from(document.querySelectorAll('#advanced-flags-grid .flag-name'))
            .map((name) => name.textContent);
    expect(cardNames).not.toContain('--fast');
  });
});
