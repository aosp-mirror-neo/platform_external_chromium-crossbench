// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it} from 'vitest';

import {RunConfigModel} from '../../../src/model/run_config';
import {QuickControlsView} from '../../../src/ui/quick_controls_view';
import {loadIndexHtmlBody, makeBenchmarkDescriptor, makeFlag} from '../../support/app_harness';
import {commandInput, mountRunConfigPage, renameElementId, typeCommand} from '../../support/run_config_page';

// The fast-mode checkbox is covered in tests/optional_flags.test.ts and the
// repetitions field in tests/story_selection.test.ts.
describe('QuickControlsView', () => {
  beforeEach(() => {
    // The run configuration is remembered between page loads.
    localStorage.clear();
  });

  const webPower = () => makeBenchmarkDescriptor('web-power', {
    stories: ['ajnews', 'cnn', 'msn'],
    defaultStories: ['ajnews', 'cnn', 'msn'],
    defaultUploadBucket: 'gs://web-power-crossbench-export/',
    defaultRepetitions: 5,
    flags: [
      makeFlag('--allow-build-type', {
        group: 'Benchmark',
        defaultValue: 'user',
      }),
      makeFlag('--env-validation', {
        group: 'Environment',
        kind: 'choice',
        choices: ['prompt', 'warn', 'skip', 'throw'],
        defaultValue: 'prompt',
      }),
      makeFlag('--repeat', {kind: 'number', defaultValue: 5}),
    ],
  });
  const loadline = () => makeBenchmarkDescriptor('loadline2-phone', {
    stories: ['amazon', 'cnn', 'wikipedia'],
    defaultStories: ['amazon', 'cnn', 'wikipedia'],
    archives: [{
      url: 'gs://chrome-partner-loadline/archive_phone_20260331.wprgo',
      label: 'phone',
    }],
    defaultRepetitions: 50,
    flags: [
      makeFlag('--repeat', {kind: 'number', defaultValue: 50}),
      makeFlag('--stories', {group: 'Stories'}),
    ],
  });
  const select = (id: string) =>
      document.getElementById(id) as HTMLSelectElement;
  const repeatInput = () =>
      document.getElementById('quick-repeat-input') as HTMLInputElement;

  /** Only the quick controls, on a model that remembers nothing. */
  function mountAlone(): RunConfigModel {
    loadIndexHtmlBody();
    const model = new RunConfigModel(null);
    new QuickControlsView(model);
    model.setCatalog([loadline(), webPower()]);
    return model;
  }

  it('renders benchmark presets, dynamic flag cards, and syncs two-way ' +
         'with CLI bar',
     () => {
       const model = mountRunConfigPage();
       model.setCatalog([loadline(), webPower()]);

       model.selectBenchmark('web-power');
       const cliInput = commandInput();
       expect(cliInput.value).toContain('web-power');
       expect(cliInput.value).toContain('--env-validation=warn');

       // Simulate user editing CLI bar directly.
       cliInput.value =
           'web-power --browser cdp:chrome-dev --allow-build-type=* --extra';
       cliInput.dispatchEvent(new Event('input'));

       expect(model.getBenchmarkArgs()).toEqual([
         'web-power',
         '--browser',
         'cdp:chrome-dev',
         '--allow-build-type=*',
         '--extra',
       ]);
     });

  it('leaves the command line alone while it is being typed', () => {
    const model = mountAlone();
    // The model would write this command differently.
    const typed = '  loadline2-phone   -b cdp:chrome-dev --repeat 3';
    typeCommand(typed);
    expect(commandInput().value).toBe(typed);
    expect(model.getCommandLine())
        .toBe('loadline2-phone --browser cdp:chrome-dev --repeat=3');
    expect(repeatInput().value).toBe('3');

    // A change made elsewhere rewrites it.
    model.setFlagValue('--repeat', '4');
    expect(commandInput().value)
        .toBe('loadline2-phone --browser cdp:chrome-dev --repeat=4');
  });

  it('draws its part of the page without the other views', () => {
    const model = mountAlone();
    expect(commandInput().value).toBe('loadline2-phone --browser cdp:chrome');
    expect(repeatInput().placeholder).toBe('Default (50)');

    repeatInput().value = '7';
    repeatInput().dispatchEvent(new Event('input'));
    expect(model.getState().flagValues['--repeat']).toBe('7');
    expect(commandInput().value).toContain('--repeat=7');
    const clear = document.getElementById('btn-clear-repeat')!;
    expect(clear.hidden).toBe(false);
    expect(repeatInput().classList.contains('modified')).toBe(true);

    clear.click();
    expect(model.getState().flagValues['--repeat']).toBeUndefined();
    expect(repeatInput().value).toBe('');
    expect(clear.hidden).toBe(true);
    // The flag cards belong to another view.
    expect(document.getElementById('advanced-flags-grid')!.children.length)
        .toBe(0);
  });

  it('sets flags from the quick selects, unset at their default', () => {
    const model = mountAlone();
    model.selectBenchmark('web-power');
    const env = select('quick-env-validation-select');
    const pick = (element: HTMLSelectElement, value: string) => {
      element.value = value;
      element.dispatchEvent(new Event('change'));
    };
    // Web Power starts with validation set to warn.
    expect(env.value).toBe('warn');

    pick(env, 'skip');
    expect(model.getState().flagValues['--env-validation']).toBe('skip');
    pick(env, 'prompt');
    expect(model.getState().flagValues['--env-validation']).toBeUndefined();

    const buildType = select('quick-build-type-select');
    pick(buildType, '*');
    expect(model.getState().flagValues['--allow-build-type']).toBe('*');
    expect(commandInput().value).toContain('--allow-build-type=*');
    pick(buildType, 'user');
    expect(model.getState().flagValues['--allow-build-type']).toBeUndefined();
  });

  it('offers the build type only where the benchmark has the flag', () => {
    const model = mountAlone();
    const wrap = document.getElementById('quick-build-type-wrap')!;
    expect(wrap.hidden).toBe(true);
    model.selectBenchmark('web-power');
    expect(wrap.hidden).toBe(false);
  });

  it('fails loudly when an element it needs was renamed', () => {
    for (const id
             of ['cli-command-input',
                 'btn-copy-cli',
                 'quick-repeat-input',
                 'btn-clear-repeat',
                 'quick-fast-checkbox',
                 'quick-build-type-wrap',
                 'quick-env-validation-select',
    ]) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => new QuickControlsView(new RunConfigModel(null))).toThrow(id);
    }
  });
});
