// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it} from 'vitest';

import {type BenchmarkDescriptor} from '../../../src/model/catalog';
import {RunConfigModel} from '../../../src/model/run_config';
import {FlagGridView} from '../../../src/ui/flag_grid_view';
import {loadIndexHtmlBody, makeBenchmarkDescriptor, makeFlag} from '../../support/app_harness';
import {commandInput, mountRunConfigPage, renameElementId, typeCommand} from '../../support/run_config_page';

describe('FlagGridView', () => {
  beforeEach(() => {
    // The run configuration is remembered between page loads.
    localStorage.clear();
  });

  const liveFlag = makeFlag('--live', {
    flags: ['--live', '--live-url'],
    group: 'Stories',
    kind: 'boolean',
    booleanTarget: true,
  });
  const repeatFlag = makeFlag('--repeat', {kind: 'number', defaultValue: 1});
  const catalog = (): BenchmarkDescriptor[] =>
      [makeBenchmarkDescriptor('loadline2-phone', {flags: [repeatFlag]}),
       makeBenchmarkDescriptor('speedometer_3.1', {
         hostedUrlFlag: '--live',
         flags: [liveFlag, repeatFlag],
       }),
  ];

  // Simulates a page load: a fresh page and model reading the same storage.
  function loadPage(benchmarks = catalog()): RunConfigModel {
    const model = mountRunConfigPage();
    model.setCatalog(benchmarks);
    return model;
  }

  const grid = () => document.getElementById('advanced-flags-grid')!;
  const cardNames = () => Array.from(grid().querySelectorAll('.flag-name'))
                              .map((name) => name.textContent);
  const card = (flag: string) =>
      Array.from(grid().querySelectorAll<HTMLElement>('.flag-item'))
          .find(
              (item) => item.querySelector('.flag-name')!.textContent === flag)!
      ;
  const badge = () =>
      document.getElementById('modified-flags-badge')!.textContent;

  it('counts as modified only what differs from the benchmark defaults', () => {
    const modifiedCards =
        () => [...document.querySelectorAll('.flag-item.modified .flag-name')]
                  .map((name) => name.textContent);
    const model = loadPage();
    model.selectBenchmark('speedometer_3.1');
    // The benchmark's own default, --live, is not a modification.
    expect(model.getState().flagValues).toEqual({'--live': true});
    expect(badge()).toBe('0 modified');
    expect(modifiedCards()).toEqual([]);

    typeCommand('speedometer_3.1 --browser cdp:chrome --live --repeat 7');
    expect(badge()).toBe('1 modified');

    // Removing a default is a modification too.
    typeCommand('speedometer_3.1 --browser cdp:chrome');
    expect(badge()).toBe('1 modified');
    expect(modifiedCards()).toEqual(['--live']);

    // Another benchmark is judged against its own defaults.
    model.selectBenchmark('loadline2-phone');
    expect(badge()).toBe('0 modified');
    model.selectBenchmark('speedometer_3.1');
    expect(badge()).toBe('1 modified');
  });

  it('resets a benchmark back to its defaults', () => {
    const model = loadPage();
    model.selectBenchmark('speedometer_3.1');
    typeCommand('speedometer_3.1 --browser cdp:chrome --repeat 9 --extra');

    document.getElementById('btn-reset-flags')!.click();

    expect(model.getState().flagValues).toEqual({'--live': true});
    expect(model.getState().extraTokens).toEqual([]);
    expect(loadPage().getState().flagValues).toEqual({'--live': true});
  });

  describe('cards', () => {
    const flags = [
      makeFlag('--verbose', {kind: 'boolean', group: 'Debug'}),
      makeFlag(
          '--probe', {kind: 'multi', group: 'Probes', help: 'Add a probe'}),
      makeFlag('--cool-down-time', {kind: 'duration', group: 'Runner'}),
      makeFlag('--splash', {
        kind: 'choice',
        choices: ['none', 'short'],
        defaultValue: 'short',
        optionalValue: true,
        constValue: 'none',
        group: 'Browser',
      }),
      makeFlag('--label', {metavar: 'NAME', group: 'Runner'}),
      // Offered by the quick controls, so not as a card.
      makeFlag('--repeat', {kind: 'number', defaultValue: 1}),
    ];

    /** Only the flag grid, on a model that remembers nothing. */
    function mountAlone(catalogFlags = flags): RunConfigModel {
      loadIndexHtmlBody();
      const model = new RunConfigModel(null);
      new FlagGridView(model);
      model.setCatalog(
          [makeBenchmarkDescriptor('loadline2-phone', {flags: catalogFlags})]);
      return model;
    }
    const value = (model: RunConfigModel, flag: string) =>
        model.getState().flagValues[flag];
    const typeInto = (flag: string, text: string) => {
      const input = card(flag).querySelector('input')!;
      input.value = text;
      input.dispatchEvent(new Event('input'));
      return input;
    };

    it('draws its part of the page without the other views', () => {
      mountAlone();
      expect(cardNames()).toEqual([
        '--verbose',
        '--probe',
        '--cool-down-time',
        '--splash',
        '--label',
      ]);
      expect(card('--probe').querySelector('.flag-group-tag')!.textContent)
          .toBe('Probes');
      expect(card('--probe').querySelector('.flag-help')!.textContent)
          .toBe('Add a probe');
      expect(card('--label').querySelector('.flag-help')).toBeNull();
      // The command bar belongs to another view.
      expect(commandInput().value).toBe('');
    });

    it('sets step="any" only on numeric flag inputs so decimals validate',
       () => {
         const model = mountAlone([
           makeFlag('--inline-ratio', {kind: 'number', group: 'Benchmark'}),
           makeFlag('--label', {group: 'Runner'}),
           makeFlag('--cool-down-time', {kind: 'duration', group: 'Runner'}),
         ]);
         const input = card('--inline-ratio').querySelector('input')!;
         expect(input.type).toBe('number');
         expect(input.getAttribute('step')).toBe('any');
         typeInto('--inline-ratio', '0.55');
         expect(input.validity.stepMismatch).toBe(false);
         expect(input.validity.valid).toBe(true);
         expect(value(model, '--inline-ratio')).toBe('0.55');

         expect(card('--label').querySelector('input')!.hasAttribute('step'))
             .toBe(false);
         expect(card('--cool-down-time')
                    .querySelector('input')!.hasAttribute('step'))
             .toBe(false);
       });

    it('builds a control that suits the kind of each flag', () => {
      const model = mountAlone();
      const placeholder = (flag: string) =>
          card(flag).querySelector('input')!.placeholder;
      expect(placeholder('--cool-down-time')).toBe('e.g. 10s, 2m');
      expect(placeholder('--label')).toBe('NAME');
      expect(placeholder('--probe')).toBe('Comma-separated values...');
      expect(Array.from(card('--splash').querySelectorAll('option'))
                 .map((option) => option.textContent))
          .toEqual(['Default (short)', 'On (none)', 'none', 'short']);

      const checkbox = card('--verbose').querySelector('input')!;
      checkbox.checked = true;
      checkbox.dispatchEvent(new Event('change'));
      expect(value(model, '--verbose')).toBe(true);
      expect(card('--verbose').querySelector('.toggle-label span')!.textContent)
          .toBe('Enabled');
      checkbox.checked = false;
      checkbox.dispatchEvent(new Event('change'));
      expect(value(model, '--verbose')).toBeUndefined();

      typeInto('--probe', 'power, , trace');
      expect(value(model, '--probe')).toEqual(['power', 'trace']);
      typeInto('--label', '  nightly ');
      expect(value(model, '--label')).toBe('nightly');

      const choice = card('--splash').querySelector('select')!;
      const pick = (option: string) => {
        choice.value = option;
        choice.dispatchEvent(new Event('change'));
      };
      pick('bare flag');
      expect(value(model, '--splash')).toBe(true);
      pick('none');
      expect(value(model, '--splash')).toBe('none');
      pick('');
      expect(value(model, '--splash')).toBeUndefined();
    });

    it('keeps the edited card in place, and so its focus', () => {
      const model = mountAlone();
      const input = typeInto('--label', 'nightly');
      expect(input.isConnected).toBe(true);
      expect(badge()).toBe('1 modified');

      // A change from elsewhere redraws the cards from the model.
      model.setFlagValue('--label', 'weekly');
      expect(input.isConnected).toBe(false);
      expect(card('--label').querySelector('input')!.value).toBe('weekly');
      expect(card('--label').classList.contains('modified')).toBe(true);
    });

    it('filters by group, by search text and to modified flags', () => {
      const model = mountAlone();
      const tab = (group: string) =>
          Array
              .from(document.querySelectorAll<HTMLElement>(
                  '#flag-group-tabs .group-tab'))
              .find((button) => button.textContent === group)!;
      expect(tab('All').classList.contains('active')).toBe(true);

      tab('Runner').click();
      expect(cardNames()).toEqual(['--cool-down-time', '--label']);
      expect(tab('Runner').classList.contains('active')).toBe(true);
      expect(tab('All').classList.contains('active')).toBe(false);

      const search =
          document.getElementById('flag-search-input') as HTMLInputElement;
      search.value = ' COOL ';
      search.dispatchEvent(new Event('input'));
      expect(cardNames()).toEqual(['--cool-down-time']);

      tab('Debug').click();
      expect(grid().textContent).toBe('No flags match the current filter.');

      search.value = '';
      search.dispatchEvent(new Event('input'));
      tab('All').click();
      model.setFlagValue('--label', 'nightly');
      const modifiedOnly =
          document.getElementById('flag-modified-only') as HTMLInputElement;
      modifiedOnly.checked = true;
      modifiedOnly.dispatchEvent(new Event('change'));
      expect(cardNames()).toEqual(['--label']);
    });

    it('offers the card reset only while something can be reset', () => {
      const model = mountAlone();
      const reset = document.getElementById('btn-reset-story-config')!;
      expect(reset.hidden).toBe(true);

      model.setFlagValue('--label', 'nightly');
      expect(reset.hidden).toBe(false);
      reset.click();
      expect(value(model, '--label')).toBeUndefined();
      expect(reset.hidden).toBe(true);
      expect(badge()).toBe('0 modified');
    });

    it('says so while the benchmark has no flags yet', () => {
      loadIndexHtmlBody();
      const model = new RunConfigModel(null);
      new FlagGridView(model);
      expect(grid().children.length).toBe(0);
      model.setCatalog([makeBenchmarkDescriptor('loadline2-phone')]);
      expect(grid().textContent)
          .toBe('Initializing Pyodide CLI introspector...');
    });
  });

  it('fails loudly when an element it needs was renamed', () => {
    for (const id
             of ['flag-group-tabs',
                 'advanced-flags-grid',
                 'modified-flags-badge',
                 'btn-reset-story-config',
                 'btn-reset-flags',
                 'flag-search-input',
                 'flag-modified-only',
    ]) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => new FlagGridView(new RunConfigModel(null))).toThrow(id);
    }
  });
});
