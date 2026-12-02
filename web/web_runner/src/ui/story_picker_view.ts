// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The story picker: one chip per story of the active benchmark, a line that
 * says what will run, and shortcuts for the default set, all and none. Every
 * story is always listed, however many there are.
 *
 * The chips are laid out in rows, one per category of story, and each row
 * has the stories of the default set on one side and the others on the
 * other.
 */

import {type RunConfigModel, type StoryChoice} from '../model/run_config';
import {describeStorySelection, groupStoriesForDisplay, type StoryEntry, type StoryGroup} from '../model/story_selection';

import {el, requireElement, setVisible} from './dom';

const DEFAULT_SIDE_NAME = 'Default set';
const EXTRA_SIDE_NAME = 'Extras';

export class StoryPickerView {
  private readonly drawer: HTMLDetailsElement;
  private readonly chips: HTMLDivElement;
  private readonly summary: HTMLSpanElement;

  // Drawn on the first change: until the catalog arrives there is nothing to
  // choose from.
  constructor(private readonly model: RunConfigModel) {
    this.drawer = requireElement('quick-stories-wrap', HTMLDetailsElement);
    this.chips = requireElement('quick-stories-chips', HTMLDivElement);
    this.summary = requireElement('quick-stories-summary', HTMLSpanElement);

    requireElement('btn-stories-default', HTMLButtonElement)
        .addEventListener('click', () => this.model.selectDefaultStories());
    requireElement('btn-stories-all', HTMLButtonElement)
        .addEventListener('click', () => this.model.selectAllStories());
    requireElement('btn-stories-none', HTMLButtonElement)
        .addEventListener('click', () => this.model.selectStories(new Set()));

    this.model.subscribe(() => this.render());
  }

  private render(): void {
    const choice = this.model.getStoryChoice();
    setVisible(this.drawer, choice !== null);
    if (!choice) {
      this.chips.replaceChildren();
      this.summary.textContent = '';
      return;
    }
    this.summary.textContent = describeStorySelection(
        choice.selection, choice.stories, choice.defaultStories,
        choice.cleared);

    const groups =
        groupStoriesForDisplay(choice.stories, choice.defaultStories);
    const hasCategories = groups.some((group) => group.name !== '');
    const hasExtras = groups.some((group) => group.extras.length > 0);
    // The stylesheet lays the rows out according to these two.
    this.chips.classList.toggle('has-categories', hasCategories);
    this.chips.classList.toggle('has-extras', hasExtras);

    const rows = groups.map((group) => this.buildRow(group, choice, hasExtras));
    if (hasExtras) {
      rows.unshift(this.buildHeadingRow(groups));
    }
    this.chips.replaceChildren(...rows);
  }

  /** Names the two sides of the rows and says how many stories each has. */
  private buildHeadingRow(groups: readonly StoryGroup[]): HTMLElement {
    const count = (side: 'defaults'|'extras') =>
        groups.reduce((sum, group) => sum + group[side].length, 0);
    const heading = (text: string, total: number) =>
        el('div', {className: 'story-col-head'}, text,
           el('span', {className: 'story-col-count', text: String(total)}));
    return el(
        'div', {className: 'story-group-row story-group-head'},
        el('div', {className: 'story-group-name'}),
        heading(DEFAULT_SIDE_NAME, count('defaults')),
        heading(EXTRA_SIDE_NAME, count('extras')));
  }

  private buildRow(group: StoryGroup, choice: StoryChoice, hasExtras: boolean):
      HTMLElement {
    const side = (entries: readonly StoryEntry[], sideName: string) => {
      const cell =
          el('div', {
            className: 'story-group-side variants-wrap',
            attrs: {'data-side-name': sideName},
          },
             ...entries.map((entry) => this.buildChip(entry, choice)));
      if (entries.length === 0) {
        cell.append(el('span', {className: 'story-group-none', text: 'None'}));
      }
      return cell;
    };
    const row =
        el('div', {className: 'story-group-row'},
           el('div', {className: 'story-group-name', text: group.name}),
           side(group.defaults, DEFAULT_SIDE_NAME));
    if (hasExtras) {
      row.append(side(group.extras, EXTRA_SIDE_NAME));
    }
    return row;
  }

  private buildChip(entry: StoryEntry, choice: StoryChoice): HTMLButtonElement {
    const story = entry.story;
    const isSelected = choice.selected.has(story);
    const isDefault = choice.defaultStories.includes(story);
    return el('button', {
      type: 'button',
      className: 'story-chip' + (isSelected ? ' active' : '') +
          (!isSelected && isDefault ? ' default-hint' : ''),
      text: entry.label,
      // The chip may leave out the category; this is the whole name.
      attrs: {'aria-pressed': String(isSelected), 'data-story': story},
      title: isDefault ? `${story} (part of the default set)` : story,
      onClick: () => this.model.toggleStory(story),
    });
  }
}
