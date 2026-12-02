// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The editable command bar, synced two-way with the run configuration, and
 * the controls for the most used flags: repetitions, fast mode, allowed
 * build types and environment validation.
 */

import {isOptionalFlagOn} from '../model/flag_sync';
import {type RunConfigModel} from '../model/run_config';

import {copyWithFeedback, requireElement, setVisible} from './dom';

/** A `<select>` that sets one flag, and is unset at its default value. */
interface QuickSelectSpec {
  selectId: string;
  flag: string;
  defaultValue: string;
  /** Shown only for benchmarks that have the flag. */
  wrapperId?: string;
}

const QUICK_SELECT_SPECS: readonly QuickSelectSpec[] = [
  {
    selectId: 'quick-build-type-select',
    flag: '--allow-build-type',
    defaultValue: 'user',
    wrapperId: 'quick-build-type-wrap',
  },
  {
    selectId: 'quick-env-validation-select',
    flag: '--env-validation',
    defaultValue: 'prompt',
  },
];

/**
 * Flags with their own control here. The grid of flag cards leaves them
 * out, so that each flag is offered once.
 */
export const QUICK_CONTROL_FLAGS: ReadonlySet<string> = new Set([
  '--repeat',
  '--fast',
  ...QUICK_SELECT_SPECS.map((spec) => spec.flag),
]);

interface QuickSelect {
  spec: QuickSelectSpec;
  select: HTMLSelectElement;
  wrapper: HTMLDivElement|null;
}

export class QuickControlsView {
  private readonly commandInput: HTMLInputElement;
  private readonly repeatInput: HTMLInputElement;
  private readonly clearRepeatButton: HTMLButtonElement;
  private readonly fastCheckbox: HTMLInputElement;
  private readonly selects: QuickSelect[];

  // The text field whose edit is being applied. It is not written back to,
  // which would disturb what the user is typing.
  private fieldBeingEdited: HTMLInputElement|null = null;

  // Drawn on the first change: until the catalog arrives there is no
  // command line to show.
  constructor(private readonly model: RunConfigModel) {
    this.commandInput = requireElement('cli-command-input', HTMLInputElement);
    this.repeatInput = requireElement('quick-repeat-input', HTMLInputElement);
    this.clearRepeatButton =
        requireElement('btn-clear-repeat', HTMLButtonElement);
    this.fastCheckbox = requireElement('quick-fast-checkbox', HTMLInputElement);
    this.selects = QUICK_SELECT_SPECS.map(
        (spec) => ({
          spec,
          select: requireElement(spec.selectId, HTMLSelectElement),
          wrapper: spec.wrapperId ?
              requireElement(spec.wrapperId, HTMLDivElement) :
              null,
        }));
    this.bindEvents();
    this.model.subscribe(() => this.render());
  }

  private bindEvents(): void {
    this.commandInput.addEventListener('input', () => {
      this.applyEdit(
          this.commandInput,
          () => this.model.applyCommandLine(this.commandInput.value));
    });
    const copyButton = requireElement('btn-copy-cli', HTMLButtonElement);
    copyButton.addEventListener('click', () => {
      void copyWithFeedback(copyButton, `./cb.py ${this.commandInput.value}`);
    });

    this.repeatInput.addEventListener('input', () => {
      const value = this.repeatInput.value.trim() || undefined;
      this.applyEdit(
          this.repeatInput, () => this.model.setFlagValue('--repeat', value));
    });
    this.clearRepeatButton.addEventListener('click', () => {
      this.model.setFlagValue('--repeat', undefined);
    });
    this.fastCheckbox.addEventListener('change', () => {
      this.model.setFlagValue(
          '--fast', this.fastCheckbox.checked ? true : undefined);
    });
    for (const {spec, select} of this.selects) {
      select.addEventListener('change', () => {
        const value = select.value;
        this.model.setFlagValue(
            spec.flag,
            !value || value === spec.defaultValue ? undefined : value);
      });
    }
  }

  /** Changes the model from what was typed into `field`. */
  private applyEdit(field: HTMLInputElement, change: () => void): void {
    this.fieldBeingEdited = field;
    try {
      change();
    } finally {
      this.fieldBeingEdited = null;
    }
  }

  private render(): void {
    if (this.fieldBeingEdited !== this.commandInput) {
      this.commandInput.value = this.model.getCommandLine();
    }
    this.renderRepetitions();
    const flagValues = this.model.getState().flagValues;
    this.fastCheckbox.checked = isOptionalFlagOn(flagValues['--fast']);
    this.renderSelects();
  }

  private renderRepetitions(): void {
    const bench = this.model.getActiveBenchmark();
    const repeat = this.model.getState().flagValues['--repeat'];
    const explicitRepeat = typeof repeat === 'string' ? repeat : '';
    this.repeatInput.placeholder = bench?.defaultRepetitions ?
        `Default (${bench.defaultRepetitions})` :
        'Default';
    if (this.fieldBeingEdited !== this.repeatInput) {
      this.repeatInput.value = explicitRepeat;
    }
    const hasRepeat = explicitRepeat !== '';
    setVisible(this.clearRepeatButton, hasRepeat);
    this.repeatInput.classList.toggle('modified', hasRepeat);
  }

  private renderSelects(): void {
    const bench = this.model.getActiveBenchmark();
    const flagValues = this.model.getState().flagValues;
    for (const {spec, select, wrapper} of this.selects) {
      if (wrapper) {
        const isSupported = Boolean(
            bench?.flags.some((flag) => flag.primaryFlag === spec.flag));
        setVisible(wrapper, isSupported);
      }
      const current = flagValues[spec.flag];
      select.value = typeof current === 'string' ? current : spec.defaultValue;
    }
  }
}
