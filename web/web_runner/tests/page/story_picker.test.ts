// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The Stories subsection together with the rest of the run configuration on
 * the real page: the picker, the repetitions and the command line agree.
 */

import {beforeEach, describe, expect, it} from 'vitest';

import {type BenchmarkDescriptor} from '../../src/model/catalog';
import {type RunConfigModel} from '../../src/model/run_config';
import {makeBenchmarkDescriptor, makeFlag} from '../support/app_harness';
import {mountRunConfigPage} from '../support/run_config_page';

const STORIES = ['a', 'b', 'c', 'd'];
const DEFAULTS = ['a', 'c'];
const makeStoryBenchmark =
    (name: string, stories: string[], defaultStories: string[]) =>
        makeBenchmarkDescriptor(name, {
          stories,
          defaultStories,
          flags: [makeFlag('--stories', {
            group: 'Stories',
            defaultValue: 'default',
          })],
        });

describe('Story picker', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  const chips = () => Array.from(
      document.querySelectorAll<HTMLElement>('#quick-stories-chips button'));
  const activeChips = () =>
      chips()
          .filter((chip) => chip.classList.contains('active'))
          .map((chip) => chip.textContent);
  const clickChip = (name: string) =>
      chips().find((chip) => chip.textContent === name)!.click();
  const summary = () =>
      document.getElementById('quick-stories-summary')!.textContent;
  const storiesFlag = (ctrl: RunConfigModel) =>
      ctrl.getState().flagValues['--stories'];

  function setUp(bench: BenchmarkDescriptor): RunConfigModel {
    const ctrl = mountRunConfigPage();
    ctrl.setCatalog([bench]);
    ctrl.selectBenchmark(bench.name);
    return ctrl;
  }

  it('shows the default set as selected and adds to it on click', () => {
    const ctrl =
        setUp(makeStoryBenchmark('speedometer_3.1', STORIES, DEFAULTS));
    expect(activeChips()).toEqual(['a', 'c']);
    expect(summary()).toContain('Running the default set: 2 of 4 stories.');
    expect(storiesFlag(ctrl)).toBeUndefined();

    clickChip('b');
    // Default stories are listed before the others.
    expect(activeChips()).toEqual(['a', 'c', 'b']);
    expect(storiesFlag(ctrl)).toBe('a,b,c');
    expect(ctrl.getBenchmarkArgs().join(' ')).toContain('a,b,c');

    // Removing the addition returns to the flag-less default.
    clickChip('b');
    expect(storiesFlag(ctrl)).toBeUndefined();
    expect(activeChips()).toEqual(['a', 'c']);
  });

  it('marks a removed default story', () => {
    setUp(makeStoryBenchmark('speedometer_3.1', STORIES, DEFAULTS));
    clickChip('a');
    const chip = chips().find((c) => c.textContent === 'a')!;
    expect(chip.classList.contains('default-hint')).toBe(true);
    expect(chip.classList.contains('active')).toBe(false);
  });

  it('supports All, None and Default', () => {
    const ctrl =
        setUp(makeStoryBenchmark('speedometer_3.1', STORIES, DEFAULTS));
    document.getElementById('btn-stories-all')!.click();
    expect(storiesFlag(ctrl)).toBe('all');
    expect(activeChips()).toEqual(['a', 'c', 'b', 'd']);

    document.getElementById('btn-stories-none')!.click();
    expect(storiesFlag(ctrl)).toBeUndefined();
    expect(activeChips()).toEqual([]);
    expect(summary()).toContain('No stories selected');

    // From an empty selection a click runs only that story.
    clickChip('d');
    expect(storiesFlag(ctrl)).toBe('d');
    expect(activeChips()).toEqual(['d']);

    document.getElementById('btn-stories-default')!.click();
    expect(storiesFlag(ctrl)).toBeUndefined();
    expect(activeChips()).toEqual(['a', 'c']);
  });

  it('lists every story of a long list', () => {
    const stories = Array.from({length: 100}, (_, i) => `s${i}`);
    const defaults = [stories[0], stories[90]];
    setUp(makeStoryBenchmark('speedometer_3.1', stories, defaults));

    expect(chips().length).toBe(stories.length);
    expect(chips().slice(0, 2).map((chip) => chip.textContent))
        .toEqual(defaults);
    expect(activeChips()).toEqual(defaults);
    expect(document.getElementById('quick-stories-toggle')).toBeNull();
  });

  it('shows the default repetitions and takes a custom count', () => {
    const bench = makeStoryBenchmark('speedometer_3.1', STORIES, DEFAULTS);
    bench.defaultRepetitions = 5;
    const ctrl = setUp(bench);
    const input =
        document.getElementById('quick-repeat-input') as HTMLInputElement;
    expect(input.placeholder).toBe('Default (5)');

    input.value = '3';
    input.dispatchEvent(new Event('input'));
    expect(summary()).toBe('Running the default set: 2 of 4 stories.');
    expect(ctrl.getState().flagValues['--repeat']).toBe('3');
  });

  it('hides the stories subsection while keeping repetitions reachable when ' +
         'there is no story list',
     () => {
       const bench = makeStoryBenchmark('speedometer_3.1', [], []);
       bench.defaultRepetitions = 2;
       setUp(bench);
       const drawer = document.getElementById('quick-stories-wrap')!;
       const input =
           document.getElementById('quick-repeat-input') as HTMLInputElement;
       expect(drawer.hidden).toBe(true);
       expect(input.placeholder).toBe('Default (2)');
     });

  it('clears a custom repetition count and resets the whole card', () => {
    const bench = makeStoryBenchmark('speedometer_3.1', STORIES, DEFAULTS);
    bench.defaultRepetitions = 5;
    const ctrl = setUp(bench);
    const input =
        document.getElementById('quick-repeat-input') as HTMLInputElement;
    const clear = document.getElementById('btn-clear-repeat')!;
    const reset = document.getElementById('btn-reset-story-config')!;
    const typeRepeat = (value: string) => {
      input.value = value;
      input.dispatchEvent(new Event('input'));
    };
    const shown = (elem: HTMLElement) => !elem.hidden;

    // Nothing to reset while everything is at its default.
    expect(shown(clear)).toBe(false);
    expect(shown(reset)).toBe(false);

    typeRepeat('3');
    expect(shown(clear)).toBe(true);
    expect(shown(reset)).toBe(true);
    expect(input.classList.contains('modified')).toBe(true);

    clear.click();
    expect(input.value).toBe('');
    expect(input.placeholder).toBe('Default (5)');
    expect(ctrl.getState().flagValues['--repeat']).toBeUndefined();
    expect(shown(clear)).toBe(false);
    expect(shown(reset)).toBe(false);

    // The header button resets the stories along with the repetitions.
    typeRepeat('1');
    clickChip('b');
    expect(storiesFlag(ctrl)).toBe('a,b,c');
    reset.click();
    expect(ctrl.getState().flagValues['--repeat']).toBeUndefined();
    expect(storiesFlag(ctrl)).toBeUndefined();
    expect(activeChips()).toEqual(DEFAULTS);
    expect(input.value).toBe('');
    expect(shown(reset)).toBe(false);

    // Deselecting every story changes no flag, but can still be reset.
    document.getElementById('btn-stories-none')!.click();
    expect(shown(reset)).toBe(true);
    reset.click();
    expect(activeChips()).toEqual(DEFAULTS);
  });
});
