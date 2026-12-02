// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {describeStorySelection, groupStoriesForDisplay, resolveStorySelection, sortStoriesForDisplay, storyFlagValue, toggleStory} from '../../../src/model/story_selection';

const STORIES = ['a', 'b', 'c', 'd'];
const DEFAULTS = ['a', 'c'];

describe('resolveStorySelection', () => {
  it('treats a missing flag and the keyword as the default set', () => {
    for (const raw of [undefined, '', 'default', true]) {
      const selection = resolveStorySelection(raw, STORIES, DEFAULTS);
      expect(selection.kind).toBe('default');
      expect([...selection.selected]).toEqual(DEFAULTS);
    }
  });

  it('expands the all keyword', () => {
    const selection = resolveStorySelection('all', STORIES, DEFAULTS);
    expect(selection.kind).toBe('explicit');
    expect([...selection.selected]).toEqual(STORIES);
  });

  it('resolves lists of known stories', () => {
    const selection = resolveStorySelection('b, d', STORIES, DEFAULTS);
    expect(selection.kind).toBe('explicit');
    expect([...selection.selected]).toEqual(['b', 'd']);
  });

  it('flags values it cannot fully resolve as custom', () => {
    const selection = resolveStorySelection('b,Todo.*', STORIES, DEFAULTS);
    expect(selection.kind).toBe('custom');
    expect([...selection.selected]).toEqual(['b']);
    expect(selection.customValue).toBe('b,Todo.*');
  });
});

describe('storyFlagValue', () => {
  it('needs no flag for the default set, in any order', () => {
    expect(storyFlagValue(new Set(['c', 'a']), STORIES, DEFAULTS)).toBeNull();
  });

  it('needs no flag for an empty selection', () => {
    expect(storyFlagValue(new Set(), STORIES, DEFAULTS)).toBeNull();
  });

  it('uses the all keyword for every story', () => {
    expect(storyFlagValue(new Set(STORIES), STORIES, DEFAULTS)).toBe('all');
  });

  it('prefers no flag when the default set is every story', () => {
    expect(storyFlagValue(new Set(STORIES), STORIES, STORIES)).toBeNull();
  });

  it('lists stories in catalog order', () => {
    expect(storyFlagValue(new Set(['d', 'a']), STORIES, DEFAULTS)).toBe('a,d');
  });
});

describe('toggleStory', () => {
  it('adds to the defaults without dropping them', () => {
    const selection = resolveStorySelection(undefined, STORIES, DEFAULTS);
    const next = toggleStory(selection.selected, 'b');
    expect(storyFlagValue(next, STORIES, DEFAULTS)).toBe('a,b,c');
  });

  it('removes a selected story and leaves the input untouched', () => {
    const selected = new Set(DEFAULTS);
    expect([...toggleStory(selected, 'a')]).toEqual(['c']);
    expect([...selected]).toEqual(DEFAULTS);
  });
});

describe('describeStorySelection', () => {
  const describeRaw = (raw: unknown, cleared = false) => describeStorySelection(
      resolveStorySelection(raw, STORIES, DEFAULTS), STORIES, DEFAULTS,
      cleared);

  it('says how much of the benchmark the default set covers', () => {
    expect(describeRaw(undefined))
        .toContain('Running the default set: 2 of 4 stories.');
    expect(describeRaw('c,a')).toContain('Running the default set: 2 of 4');
  });

  it('describes changes relative to the default set', () => {
    expect(describeRaw('a,b,c'))
        .toContain('Running 3 of 4 stories (default set with 1 added).');
    expect(describeRaw('b'))
        .toContain(
            'Running 1 of 4 stories (default set with 1 added, 2 removed).');
    expect(describeRaw('all')).toContain('Running all 4 stories.');
  });

  it('explains that an empty selection falls back to the default', () => {
    expect(describeRaw(undefined, true))
        .toContain(
            'No stories selected, so the default set (2 of 4) will run.');
  });

  it('shows custom values verbatim', () => {
    expect(describeRaw('Todo.*')).toContain('Custom --stories value "Todo.*".');
  });

  it('says so when the default is every story', () => {
    const selection = resolveStorySelection(undefined, STORIES, STORIES);
    expect(describeStorySelection(selection, STORIES, STORIES, false))
        .toContain('Running all 4 stories (the default).');
  });
});

describe('sortStoriesForDisplay', () => {
  it('lists default stories first, then the rest, each alphabetically', () => {
    const stories = [
      'TodoMVC-jQuery',
      'TodoMVC-Vue-Complex-DOM',
      'TodoMVC-Backbone',
      'TodoMVC-Angular',
      'TodoMVC-JavaScript-ES5',
      'TodoMVC-Vue',
    ];
    const defaults = ['TodoMVC-Vue', 'TodoMVC-jQuery', 'TodoMVC-Backbone'];
    expect(sortStoriesForDisplay(stories, defaults)).toEqual([
      'TodoMVC-Backbone',
      'TodoMVC-jQuery',
      'TodoMVC-Vue',
      'TodoMVC-Angular',
      'TodoMVC-JavaScript-ES5',
      'TodoMVC-Vue-Complex-DOM',
    ]);
    // The catalog's order is left as it was.
    expect(stories[0]).toBe('TodoMVC-jQuery');
  });

  it('sorts without regard to case, and numbers by value', () => {
    expect(sortStoriesForDisplay(['b10', 'B2', 'a'], [])).toEqual([
      'a', 'B2', 'b10'
    ]);
  });
});

describe('groupStoriesForDisplay', () => {
  const labels = (stories: string[], defaults: string[]) =>
      groupStoriesForDisplay(stories, defaults)
          .map(
              (group) =>
                  [group.name,
                   group.defaults.map((entry) => entry.label),
                   group.extras.map((entry) => entry.label),
  ]);

  it('puts stories that start with the same word in a row of that name', () => {
    const stories = [
      'TodoMVC-Vue',
      'Perf-Dashboard',
      'TodoMVC-Angular',
      'Editor-TipTap',
      'TodoMVC-Vue-Complex-DOM',
      'Editor-CodeMirror',
      'React-Stockcharts-SVG',
    ];
    const defaults = ['TodoMVC-Vue', 'Editor-TipTap', 'Perf-Dashboard'];
    expect(labels(stories, defaults)).toEqual([
      ['Editor', ['TipTap'], ['CodeMirror']],
      ['TodoMVC', ['Vue'], ['Angular', 'Vue-Complex-DOM']],
      // Stories alone in their category keep their whole name.
      ['Other', ['Perf-Dashboard'], ['React-Stockcharts-SVG']],
    ]);
  });

  it('names a row after all the words its stories start with', () => {
    const stories = [
      'page-load-cnn',
      'page-load-msn',
      'idle-cnn',
      'idle-msn',
      // Only the first word is shared by all three.
      'media_av1_240p',
      'media_av1_480p',
      'media_vp9_240p',
    ];
    expect(labels(stories, stories)).toEqual([
      ['idle', ['cnn', 'msn'], []],
      ['media', ['av1_240p', 'av1_480p', 'vp9_240p'], []],
      ['page-load', ['cnn', 'msn'], []],
    ]);
  });

  it('leaves every story a label, however much the names share', () => {
    expect(labels(['a-b', 'a-b-c'], [])).toEqual([
      ['a', [], ['b', 'b-c']],
    ]);
  });

  it('keeps the whole story name beside the shortened label', () => {
    const [group] =
        groupStoriesForDisplay(['media_av1', 'media_vp9'], ['media_vp9']);
    expect(group).toEqual({
      name: 'media',
      defaults: [{story: 'media_vp9', label: 'vp9'}],
      extras: [{story: 'media_av1', label: 'av1'}],
    });
  });

  it('uses one unnamed row when few stories share a category', () => {
    // Two of five stories share one: less than half.
    const stories = ['google_doc', 'google_search', 'amazon', 'cnn', 'bbc'];
    expect(labels(stories, ['cnn'])).toEqual([
      ['', ['cnn'], ['amazon', 'bbc', 'google_doc', 'google_search']],
    ]);
    expect(labels(['Leaves', 'Canvas Arcs'], [])).toEqual([
      ['', [], ['Canvas Arcs', 'Leaves']],
    ]);
  });

  it('returns no rows without stories', () => {
    expect(groupStoriesForDisplay([], [])).toEqual([]);
  });
});
