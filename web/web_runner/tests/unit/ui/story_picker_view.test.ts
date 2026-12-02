// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {RunConfigModel} from '../../../src/model/run_config';
import {StoryPickerView} from '../../../src/ui/story_picker_view';
import {loadIndexHtmlBody, makeBenchmarkDescriptor, makeFlag} from '../../support/app_harness';
import {commandInput, renameElementId} from '../../support/run_config_page';

// The picker driven together with the other views is covered in
// tests/story_selection.test.ts.
describe('StoryPickerView', () => {
  const storyBenchmark = (name: string, stories: string[]) =>
      makeBenchmarkDescriptor(name, {
        stories,
        defaultStories: stories.slice(0, 1),
        flags: [makeFlag('--stories', {group: 'Stories'})],
      });
  const manyStories = Array.from({length: 100}, (_, i) => `s${i}`);
  const chips = () => Array.from(
      document.querySelectorAll<HTMLElement>('#quick-stories-chips button'));

  /** Only the story picker, on a model that remembers nothing. */
  function mount(...benchmarks: ReturnType<typeof storyBenchmark>[]):
      RunConfigModel {
    loadIndexHtmlBody();
    const model = new RunConfigModel(null);
    new StoryPickerView(model);
    model.setCatalog(benchmarks);
    return model;
  }

  it('draws its part of the page without the other views', () => {
    const model = mount(storyBenchmark('speedometer_3.1', ['a', 'b']));
    expect(chips().map((chip) => chip.textContent)).toEqual(['a', 'b']);
    expect(chips().map((chip) => chip.getAttribute('aria-pressed'))).toEqual([
      'true', 'false'
    ]);
    expect(chips().map((chip) => chip.title)).toEqual([
      'a (part of the default set)', 'b'
    ]);

    chips()[1].click();
    expect(model.getState().flagValues['--stories']).toBe('all');
    // The command bar belongs to another view.
    expect(commandInput().value).toBe('');
  });

  it('follows changes made elsewhere, such as a typed command line', () => {
    const model = mount(storyBenchmark('speedometer_3.1', ['a', 'b', 'c']));
    model.applyCommandLine('speedometer_3.1 --stories=b,c');
    expect(
        chips()
            .filter((chip) => chip.classList.contains('active'))
            .map((chip) => chip.textContent))
        .toEqual(['b', 'c']);
    expect(document.getElementById('quick-stories-summary')!.textContent)
        .toBe('Running 2 of 3 stories (default set with 2 added, 1 removed).');

    model.applyCommandLine('speedometer_3.1 --stories=Todo.*');
    expect(document.getElementById('quick-stories-summary')!.textContent)
        .toBe('Custom --stories value "Todo.*".');
  });

  describe('the rows of chips', () => {
    const container = () => document.getElementById('quick-stories-chips')!;
    const rows = () => Array.from(container().children) as HTMLElement[];
    const texts = (parent: Element, selector: string) =>
        Array.from(parent.querySelectorAll(selector), (e) => e.textContent);
    /** What each row says: its name, then the chips of each side. */
    const layout = () =>
        rows()
            .filter((row) => !row.classList.contains('story-group-head'))
            .map(
                (row) =>
                    [row.querySelector('.story-group-name')!.textContent,
                     ...Array.from(
                         row.querySelectorAll('.story-group-side'),
                         (side) => texts(side, 'button').join(' ')),
    ]);
    const benchmark = (stories: string[], defaultStories: string[]) =>
        makeBenchmarkDescriptor('speedometer_3.1', {
          stories,
          defaultStories,
          flags: [makeFlag('--stories', {group: 'Stories'})],
        });

    it('has a row per category, split into default and other stories', () => {
      const model = mount(benchmark(
          [
            'TodoMVC-Vue', 'TodoMVC-Vue-Complex-DOM', 'TodoMVC-React',
            'Charts-chartjs', 'Charts-plot', 'Perf-Dashboard'
          ],
          ['TodoMVC-Vue', 'Charts-plot', 'Charts-chartjs', 'Perf-Dashboard']));
      expect(layout()).toEqual([
        ['Charts', 'chartjs plot', ''],
        ['TodoMVC', 'Vue', 'React Vue-Complex-DOM'],
        ['Other', 'Perf-Dashboard', ''],
      ]);
      expect(container().className)
          .toBe('story-groups has-categories has-extras');
      // The headings count each side, and a side without stories says so.
      expect(texts(rows()[0], '.story-col-head')).toEqual([
        'Default set4', 'Extras2'
      ]);
      expect(texts(container(), '.story-group-none')).toEqual(['None', 'None']);

      // A chip leaves its category out, and still stands for the story.
      const react = chips().find((chip) => chip.textContent === 'React')!;
      expect(react.title).toBe('TodoMVC-React');
      react.click();
      expect(model.getState().flagValues['--stories'])
          .toBe(
              'TodoMVC-Vue,TodoMVC-React,Charts-chartjs,Charts-plot,' +
              'Perf-Dashboard');
    });

    it('has one unnamed row when the names have little in common', () => {
      mount(benchmark(['Leaves', 'Multiply', 'Canvas Arcs'], ['Multiply']));
      expect(layout()).toEqual([['', 'Multiply', 'Canvas Arcs Leaves']]);
      expect(container().className).toBe('story-groups has-extras');
    });

    it('has no second side when every story is in the default set', () => {
      const stories = ['idle-cnn', 'idle-msn', 'scroll-cnn', 'scroll-msn'];
      mount(benchmark(stories, stories));
      expect(layout()).toEqual([['idle', 'cnn msn'], ['scroll', 'cnn msn']]);
      expect(container().className).toBe('story-groups has-categories');
      expect(container().querySelector('.story-group-head')).toBeNull();
    });
  });

  it('lists every story, for each benchmark in turn', () => {
    const model = mount(
        storyBenchmark('speedometer_3.1', manyStories),
        storyBenchmark('jetstream_3.0', manyStories.slice(0, 60)));
    expect(chips().length).toBe(100);

    model.selectBenchmark('jetstream_3.0');
    expect(chips().length).toBe(60);
  });

  it('hides the section and empties it without a story list', () => {
    const model = mount(
        storyBenchmark('speedometer_3.1', ['a', 'b']),
        makeBenchmarkDescriptor('jetstream_3.0'));
    const drawer = document.getElementById('quick-stories-wrap')!;
    expect(drawer.hidden).toBe(false);

    model.selectBenchmark('jetstream_3.0');
    expect(drawer.hidden).toBe(true);
    expect(chips()).toEqual([]);
    expect(document.getElementById('quick-stories-summary')!.textContent)
        .toBe('');
  });

  it('fails loudly when an element it needs was renamed', () => {
    for (const id
             of ['quick-stories-wrap',
                 'quick-stories-chips',
                 'btn-stories-none',
    ]) {
      loadIndexHtmlBody();
      renameElementId(id);
      expect(() => new StoryPickerView(new RunConfigModel(null))).toThrow(id);
    }
  });
});
