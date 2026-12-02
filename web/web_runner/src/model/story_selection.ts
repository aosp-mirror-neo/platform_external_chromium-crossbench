// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Story selection for the quick story picker.
 *
 * Without a `--stories` flag Crossbench runs a benchmark's default stories,
 * which is often a subset of all stories. The picker therefore starts from
 * the default set and lets stories be added to or removed from it, rather
 * than treating "no flag" as "nothing selected".
 */

/** Crossbench keyword for a benchmark's default stories. */
const DEFAULT_STORIES_KEYWORD = 'default';
/** Crossbench keyword for every story of a benchmark. */
const ALL_STORIES_KEYWORD = 'all';

export interface StorySelection {
  /**
   * - `default`: no flag, or the `default` keyword.
   * - `explicit`: a list of known story names, or the `all` keyword.
   * - `custom`: the value has parts the picker cannot resolve, such as a
   *   pattern, so `selected` only holds the parts it does recognise.
   */
  kind: 'default'|'explicit'|'custom';
  /** Known stories the value selects. */
  selected: Set<string>;
  /** The raw flag value, for `custom` selections. */
  customValue?: string;
}

function parseTokens(raw: unknown): string[] {
  if (typeof raw !== 'string') {
    return [];
  }
  return raw.split(',').map((token) => token.trim()).filter(Boolean);
}

function sameMembers(a: ReadonlySet<string>, b: readonly string[]): boolean {
  return a.size === new Set(b).size && b.every((name) => a.has(name));
}

/** Resolves a `--stories` flag value to the stories it will run. */
export function resolveStorySelection(
    raw: unknown, stories: readonly string[],
    defaultStories: readonly string[]): StorySelection {
  const tokens = parseTokens(raw);
  if (tokens.length === 0 ||
      (tokens.length === 1 && tokens[0] === DEFAULT_STORIES_KEYWORD)) {
    return {kind: 'default', selected: new Set(defaultStories)};
  }
  if (tokens.length === 1 && tokens[0] === ALL_STORIES_KEYWORD) {
    return {kind: 'explicit', selected: new Set(stories)};
  }
  const known = new Set(stories);
  const selected = new Set(tokens.filter((token) => known.has(token)));
  if (selected.size !== tokens.length) {
    return {kind: 'custom', selected, customValue: String(raw)};
  }
  return {kind: 'explicit', selected};
}

/**
 * Returns the `--stories` value that selects exactly `selected`, or null when
 * no flag is needed: either the default set, or nothing at all, is selected.
 */
export function storyFlagValue(
    selected: ReadonlySet<string>, stories: readonly string[],
    defaultStories: readonly string[]): string|null {
  if (selected.size === 0 || sameMembers(selected, defaultStories)) {
    return null;
  }
  if (sameMembers(selected, stories)) {
    return ALL_STORIES_KEYWORD;
  }
  // Catalog order keeps the value stable regardless of click order.
  return stories.filter((story) => selected.has(story)).join(',');
}

/** Returns `selected` with `story` added or removed. */
export function toggleStory(
    selected: ReadonlySet<string>, story: string): Set<string> {
  const next = new Set(selected);
  if (!next.delete(story)) {
    next.add(story);
  }
  return next;
}

/**
 * One-line description of what will run. `cleared` means the user removed
 * every story, in which case Crossbench falls back to the default set.
 */
export function describeStorySelection(
    selection: StorySelection, stories: readonly string[],
    defaultStories: readonly string[], cleared: boolean): string {
  const total = stories.length;
  const defaults = defaultStories.length;
  if (cleared) {
    return `No stories selected, so the default set (${defaults} of ${
        total}) will run.`;
  }
  if (selection.kind === 'custom') {
    return `Custom --stories value "${selection.customValue}".`;
  }
  if (selection.kind === 'default' ||
      sameMembers(selection.selected, defaultStories)) {
    if (defaults === total) {
      return `Running all ${total} stories (the default).`;
    }
    return `Running the default set: ${defaults} of ${total} stories.`;
  }
  const count = selection.selected.size;
  if (count === total) {
    return `Running all ${total} stories.`;
  }
  const added = [...selection.selected]
                    .filter((story) => !defaultStories.includes(story))
                    .length;
  const removed =
      defaultStories.filter((story) => !selection.selected.has(story)).length;
  const changes: string[] = [];
  if (added > 0) {
    changes.push(`${added} added`);
  }
  if (removed > 0) {
    changes.push(`${removed} removed`);
  }
  return `Running ${count} of ${total} stories (default set with ${
      changes.join(', ')}).`;
}

const STORY_NAME_COLLATOR =
    new Intl.Collator('en', {numeric: true, sensitivity: 'base'});

/**
 * The order in which the picker lists `stories`: the default ones first,
 * then the others, each group alphabetically.
 */
export function sortStoriesForDisplay(
    stories: readonly string[], defaultStories: readonly string[]): string[] {
  const defaults = new Set(defaultStories);
  const byName = (a: string, b: string) => STORY_NAME_COLLATOR.compare(a, b);
  return [
    ...stories.filter((story) => defaults.has(story)).sort(byName),
    ...stories.filter((story) => !defaults.has(story)).sort(byName),
  ];
}

/** One chip of the story picker. */
export interface StoryEntry {
  story: string;
  /** What the chip says: `story` without its category's name. */
  label: string;
}

/**
 * One row of the story picker: the stories of one category, split into
 * those of the default set and the others.
 */
export interface StoryGroup {
  /** The category's name, or the empty string without categories. */
  name: string;
  defaults: StoryEntry[];
  extras: StoryEntry[];
}

/** Name of the row for stories that share a category with no other. */
export const UNCATEGORISED_GROUP_NAME = 'Other';

/**
 * Categories are used only if at least this share of the stories falls in
 * one that has several stories. Below it, most stories would land in the
 * uncategorised row and the rows would say little.
 */
const MIN_CATEGORISED_SHARE = 0.5;

const CATEGORY_SEPARATOR = /[-_]/;

/** The text before a story's first `-` or `_`, or '' if it has neither. */
function storyCategory(story: string): string {
  const cut = story.search(CATEGORY_SEPARATOR);
  return cut > 0 ? story.slice(0, cut) : '';
}

/**
 * The length of the longest run of leading words that all of `stories`
 * have in common, leaving each at least one word of its own. Words end at a
 * `-` or `_`. For `page-load-cnn` and `page-load-msn` this is the length of
 * `page-load`.
 */
function commonPrefixLength(stories: readonly string[]): number {
  const words = stories.map((story) => story.split(CATEGORY_SEPARATOR));
  const [first, ...others] = words;
  const longest = Math.min(...words.map((list) => list.length)) - 1;
  let shared = 0;
  while (shared < longest &&
         others.every((list) => list[shared] === first[shared])) {
    shared++;
  }
  // The words, and a separator after each but the last.
  const letters = first.slice(0, shared).reduce((n, w) => n + w.length, 0);
  return letters + Math.max(shared - 1, 0);
}

/**
 * The stories of each category that several of `stories` share, by the
 * category's first word. Empty if those stories are too few of them.
 */
function sharedCategories(stories: readonly string[]): Map<string, string[]> {
  const members = new Map<string, string[]>();
  for (const story of stories) {
    const category = storyCategory(story);
    if (category) {
      members.set(category, [...(members.get(category) ?? []), story]);
    }
  }
  const shared = new Map<string, string[]>();
  let categorised = 0;
  for (const [category, list] of members) {
    if (list.length > 1) {
      shared.set(category, list);
      categorised += list.length;
    }
  }
  if (categorised < stories.length * MIN_CATEGORISED_SHARE) {
    return new Map();
  }
  return shared;
}

/**
 * The rows in which the picker lists `stories`. Stories whose names start
 * with the same word, such as `TodoMVC-React` and `TodoMVC-Vue`, share a
 * row. The row is named after everything their names start with in common,
 * which can be several words, such as `page-load`; their chips leave that
 * out. Stories alone in their category share a last row. A benchmark whose
 * names mostly have nothing in common gets a single unnamed row.
 *
 * Rows, and the stories of each half of a row, are in alphabetical order.
 */
export function groupStoriesForDisplay(
    stories: readonly string[],
    defaultStories: readonly string[]): StoryGroup[] {
  const defaults = new Set(defaultStories);
  const shared = sharedCategories(stories);
  const fallbackName = shared.size > 0 ? UNCATEGORISED_GROUP_NAME : '';
  const named = new Map<string, StoryGroup>();
  const fallback: StoryGroup = {name: fallbackName, defaults: [], extras: []};

  for (const story of sortStoriesForDisplay(stories, defaultStories)) {
    const category = storyCategory(story);
    const members = shared.get(category);
    let group = fallback;
    let label = story;
    if (members) {
      const nameLength = commonPrefixLength(members);
      group = named.get(category) ??
          {name: story.slice(0, nameLength), defaults: [], extras: []};
      named.set(category, group);
      label = story.slice(nameLength + 1);
    }
    const half = defaults.has(story) ? group.defaults : group.extras;
    half.push({story, label});
  }

  const groups = [...named.values()].sort(
      (a, b) => STORY_NAME_COLLATOR.compare(a.name, b.name));
  if (fallback.defaults.length + fallback.extras.length > 0) {
    groups.push(fallback);
  }
  return groups;
}
