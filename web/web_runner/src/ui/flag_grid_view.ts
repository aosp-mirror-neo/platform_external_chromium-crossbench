// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The grid of flag cards: one control per CLI flag of the active benchmark,
 * filtered by group, search text and "modified only", with the count of
 * modified flags and the buttons that reset them.
 */

import {type CliFlagDescriptor, type CliFlagGroup} from '../model/catalog';
import {type FlagControlValue} from '../model/flag_sync';
import {type RunConfigModel} from '../model/run_config';

import {el, requireElement, setVisible} from './dom';
import {QUICK_CONTROL_FLAGS} from './quick_controls_view';

type FlagGroupFilter = 'All'|CliFlagGroup;

const FLAG_GROUPS: readonly FlagGroupFilter[] = [
  'All',
  'Benchmark',
  'Stories',
  'Runner',
  'Browser',
  'Network',
  'Probes',
  'Environment',
  'Debug',
];

// Value of the dropdown entry that passes an optional-value flag bare.
// It cannot clash with a real choice, which never contains a space.
const BARE_FLAG_OPTION = 'bare flag';

type ApplyFlagValue = (value: FlagControlValue|undefined) => void;

function buildBooleanControl(
    desc: CliFlagDescriptor, current: FlagControlValue|undefined,
    apply: ApplyFlagValue): HTMLElement {
  const defaultBool =
      typeof desc.defaultValue === 'boolean' ? desc.defaultValue : false;
  const checked = typeof current === 'boolean' ? current : defaultBool;
  const label = el('span', {text: checked ? 'Enabled' : 'Disabled'});
  const checkbox = el('input', {
    type: 'checkbox',
    checked,
    onChange: (_, elem) => {
      label.textContent = elem.checked ? 'Enabled' : 'Disabled';
      apply(elem.checked === defaultBool ? undefined : elem.checked);
    },
  });
  return el('label', {className: 'toggle-label'}, checkbox, label);
}

function buildChoiceControl(
    desc: CliFlagDescriptor, choices: readonly string[],
    current: FlagControlValue|undefined, apply: ApplyFlagValue): HTMLElement {
  const hasConst = desc.constValue !== null && desc.constValue !== undefined;
  return el(
      'select',
      {
        onChange: (_, select) => apply(
            select.value === BARE_FLAG_OPTION ? true :
                                                select.value || undefined),
      },
      el('option', {
        value: '',
        text: desc.defaultValue !== null ? `Default (${desc.defaultValue})` :
                                           '(unset)',
      }),
      desc.optionalValue ? el('option', {
        value: BARE_FLAG_OPTION,
        text: hasConst ? `On (${desc.constValue})` : 'On',
        selected: current === true,
      }) :
                           null,
      choices.map(
          (choice) =>
              el('option',
                 {value: choice, text: choice, selected: current === choice})),
  );
}

function buildMultiControl(
    current: FlagControlValue|undefined, apply: ApplyFlagValue): HTMLElement {
  let value = '';
  if (Array.isArray(current)) {
    value = current.join(', ');
  } else if (typeof current === 'string') {
    value = current;
  }
  return el('input', {
    type: 'text',
    placeholder: 'Comma-separated values...',
    value,
    onInput: (_, input) => {
      const parts = input.value.split(',').map((s) => s.trim()).filter(Boolean);
      apply(parts.length > 0 ? parts : undefined);
    },
  });
}

function buildValueControl(
    desc: CliFlagDescriptor, current: FlagControlValue|undefined,
    apply: ApplyFlagValue): HTMLElement {
  let placeholder =
      desc.metavar || (desc.kind === 'duration' ? 'e.g. 10s, 2m' : 'Value...');
  if (desc.defaultValue !== null) {
    placeholder = `Default: ${desc.defaultValue}`;
  }
  return el('input', {
    type: desc.kind === 'number' ? 'number' : 'text',
    // Applied intentionally to all numeric inputs (including integer-only
    // flags, which Crossbench still validates on parse) so default step="1"
    // constraint validation does not reject decimals without splitting the
    // catalog schema.
    attrs: desc.kind === 'number' ? {step: 'any'} : undefined,
    placeholder,
    value: typeof current === 'string' ? current : '',
    onInput: (_, input) => apply(input.value.trim() || undefined),
  });
}

/** The control that edits one flag, chosen by the kind of the flag. */
function buildFlagControl(
    desc: CliFlagDescriptor, current: FlagControlValue|undefined,
    apply: ApplyFlagValue): HTMLElement {
  if (desc.kind === 'boolean') {
    return buildBooleanControl(desc, current, apply);
  }
  if (desc.kind === 'choice' && desc.choices && desc.choices.length > 0) {
    return buildChoiceControl(desc, desc.choices, current, apply);
  }
  if (desc.kind === 'multi') {
    return buildMultiControl(current, apply);
  }
  return buildValueControl(desc, current, apply);
}

export class FlagGridView {
  private readonly groupTabs: HTMLDivElement;
  private readonly grid: HTMLDivElement;
  private readonly modifiedBadge: HTMLSpanElement;
  private readonly resetCardButton: HTMLButtonElement;

  private activeGroup: FlagGroupFilter = 'All';
  private searchQuery = '';
  private isModifiedOnly = false;
  // True while a card's own edit is applied. The cards are then left as
  // they are: rebuilding them would take the focus from the edited one.
  private isApplyingCardEdit = false;

  // The cards are drawn on the first change: until the catalog arrives
  // there are no flags to show.
  constructor(private readonly model: RunConfigModel) {
    this.groupTabs = requireElement('flag-group-tabs', HTMLDivElement);
    this.grid = requireElement('advanced-flags-grid', HTMLDivElement);
    this.modifiedBadge =
        requireElement('modified-flags-badge', HTMLSpanElement);
    this.resetCardButton =
        requireElement('btn-reset-story-config', HTMLButtonElement);

    this.bindEvents();
    this.model.subscribe(() => this.render());
    this.renderGroupTabs();
  }

  private bindEvents(): void {
    const search = requireElement('flag-search-input', HTMLInputElement);
    search.addEventListener('input', () => {
      this.searchQuery = search.value.trim().toLowerCase();
      this.render();
    });
    const modifiedOnly = requireElement('flag-modified-only', HTMLInputElement);
    modifiedOnly.addEventListener('change', () => {
      this.isModifiedOnly = modifiedOnly.checked;
      this.render();
    });
    // The card header and the flags section offer the same reset.
    const resetFlagsButton =
        requireElement('btn-reset-flags', HTMLButtonElement);
    for (const button of [resetFlagsButton, this.resetCardButton]) {
      button.addEventListener('click', () => this.model.resetToDefaults());
    }
  }

  private render(): void {
    this.renderModifiedIndicators();
    if (!this.isApplyingCardEdit) {
      this.renderCards();
    }
  }

  private renderGroupTabs(): void {
    this.groupTabs.replaceChildren(
        ...FLAG_GROUPS.map((group) => el('button', {
                             type: 'button',
                             className: 'group-tab' +
                                 (this.activeGroup === group ? ' active' : ''),
                             text: group,
                             onClick: () => {
                               this.activeGroup = group;
                               this.renderGroupTabs();
                               this.render();
                             },
                           })));
  }

  /** Shows what differs from the defaults, and whether it can be reset. */
  private renderModifiedIndicators(): void {
    const count = this.model.getModifiedFlags().size +
        this.model.getState().extraTokens.length;
    this.modifiedBadge.textContent = `${count} modified`;
    setVisible(this.resetCardButton, this.model.canResetToDefaults());
  }

  private isShown(desc: CliFlagDescriptor, modified: ReadonlySet<string>):
      boolean {
    if (this.activeGroup !== 'All' && desc.group !== this.activeGroup) {
      return false;
    }
    if (this.isModifiedOnly && !modified.has(desc.primaryFlag)) {
      return false;
    }
    if (!this.searchQuery) {
      return true;
    }
    const haystack = `${desc.primaryFlag} ${desc.flags.join(' ')} ${desc.help}`
                         .toLowerCase();
    return haystack.includes(this.searchQuery);
  }

  private renderCards(): void {
    const allFlags =
        (this.model.getActiveBenchmark()?.flags ??
         []).filter((desc) => !QUICK_CONTROL_FLAGS.has(desc.primaryFlag));
    const modified = this.model.getModifiedFlags();
    const shownFlags = allFlags.filter((desc) => this.isShown(desc, modified));

    if (shownFlags.length === 0) {
      this.grid.replaceChildren(el('div', {
        className: 'empty-flags-msg',
        text: allFlags.length === 0 ?
            'Initializing Pyodide CLI introspector...' :
            'No flags match the current filter.',
      }));
      return;
    }
    this.grid.replaceChildren(...shownFlags.map(
        (desc) => this.buildCard(desc, modified.has(desc.primaryFlag))));
  }

  private buildCard(desc: CliFlagDescriptor, isModified: boolean): HTMLElement {
    const current = this.model.getState().flagValues[desc.primaryFlag];
    return el(
        'div',
        {className: 'flag-item' + (isModified ? ' modified' : '')},
        el(
            'div',
            {className: 'flag-item-header'},
            el('code', {className: 'flag-name', text: desc.primaryFlag}),
            el('span', {className: 'flag-group-tag', text: desc.group}),
            ),
        buildFlagControl(
            desc, current,
            (value) => this.applyCardEdit(desc.primaryFlag, value)),
        desc.help ? el('div', {className: 'flag-help', text: desc.help}) : null,
    );
  }

  private applyCardEdit(primaryFlag: string, value: FlagControlValue|undefined):
      void {
    this.isApplyingCardEdit = true;
    try {
      this.model.setFlagValue(primaryFlag, value);
    } finally {
      this.isApplyingCardEdit = false;
    }
  }
}
