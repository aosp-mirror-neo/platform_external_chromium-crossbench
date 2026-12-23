// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The count on the Advanced button of the mode switch. Settings made in
 * Advanced stay in effect in Basic, where the card that shows them is
 * hidden; the count says that there are some, and the button's tooltip
 * names them.
 */

import {hasWebPowerVersionChoices, isSelectableWebPowerVersion, WEB_POWER_VERSION_FLAG} from '../model/benchmark_groups';
import {type RunConfigModel} from '../model/run_config';

import {requireElement, setVisible} from './dom';

const STORIES_FLAG = '--stories';

export class OverrideCountView {
  private readonly count: HTMLSpanElement;
  private readonly button: HTMLElement;
  // The button's tooltip without any overrides.
  private readonly plainTitle: string;

  constructor(private readonly model: RunConfigModel) {
    this.count = requireElement('advanced-override-count', HTMLSpanElement);
    const button = this.count.parentElement;
    if (!button) {
      throw new Error('#advanced-override-count has no parent');
    }
    this.button = button;
    this.plainTitle = button.title;

    this.model.subscribe(() => this.render());
    this.render();
  }

  /** What differs from the active benchmark's defaults, by name. */
  private overrides(): string[] {
    const bench = this.model.getActiveBenchmark();
    if (!bench) {
      return [];
    }
    const modified = this.model.getModifiedFlags();
    // When Web Power exposes multiple versions in the suite picker (visible in
    // Basic mode), picking a selectable version is not a hidden Advanced
    // override. Unrecognized values (e.g. typed via CLI) still count.
    if (hasWebPowerVersionChoices(bench)) {
      const version = this.model.getState().flagValues[WEB_POWER_VERSION_FLAG];
      if (version === undefined ||
          isSelectableWebPowerVersion(bench, version)) {
        modified.delete(WEB_POWER_VERSION_FLAG);
      }
    }
    const names = [...modified, ...this.model.getState().extraTokens];
    // An emptied story selection is an override with no flag of its own.
    if (this.model.getStoryChoice()?.cleared && !modified.has(STORIES_FLAG)) {
      names.push(STORIES_FLAG);
    }
    return names;
  }

  private render(): void {
    const names = this.overrides();
    setVisible(this.count, names.length > 0);
    this.count.textContent = String(names.length);
    if (names.length === 0) {
      this.button.title = this.plainTitle;
      return;
    }
    const noun = names.length === 1 ? 'setting differs' : 'settings differ';
    this.button.title = `${this.plainTitle}\n${names.length} ${
        noun} from the defaults, also in Basic: ${names.join(', ')}`;
  }
}
