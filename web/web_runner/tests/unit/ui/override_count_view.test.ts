// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {RunConfigModel} from '../../../src/model/run_config';
import {OverrideCountView} from '../../../src/ui/override_count_view';
import {loadIndexHtmlBody, makeBenchmarkDescriptor, makeFlag} from '../../support/app_harness';
import {renameElementId} from '../../support/run_config_page';

describe('OverrideCountView', () => {
  const PLAIN_TITLE = 'Also choose stories, flags and recordings';
  const count = () => document.getElementById('advanced-override-count')!;
  const advancedButton = () => document.querySelector<HTMLElement>(
      '#ui-mode-switch [data-ui-mode="advanced"]')!;

  function mount(): RunConfigModel {
    loadIndexHtmlBody();
    const model = new RunConfigModel(null);
    new OverrideCountView(model);
    model.setCatalog([makeBenchmarkDescriptor('speedometer_3.1', {
      stories: ['a', 'b'],
      defaultStories: ['a'],
      flags: [
        makeFlag('--stories', {group: 'Stories'}),
        makeFlag('--repeat'),
      ],
    })]);
    return model;
  }

  it('is on the Advanced button, and hidden without overrides', () => {
    mount();
    expect(count().parentElement).toBe(advancedButton());
    expect(count().hidden).toBe(true);
    expect(advancedButton().title).toBe(PLAIN_TITLE);
  });

  it('counts and names what differs from the defaults', () => {
    const model = mount();
    model.setFlagValue('--repeat', '3');
    expect(count().hidden).toBe(false);
    expect(count().textContent).toBe('1');
    expect(advancedButton().title)
        .toBe(
            `${PLAIN_TITLE}\n1 setting differs from the defaults, also ` +
            'in Basic: --repeat');

    model.selectAllStories();
    expect(count().textContent).toBe('2');
    expect(advancedButton().title)
        .toContain('2 settings differ from the defaults');
    expect(advancedButton().title).toContain('--repeat, --stories');
  });

  it('counts an emptied story selection', () => {
    const model = mount();
    model.selectStories(new Set());
    expect(count().hidden).toBe(false);
    expect(count().textContent).toBe('1');
    expect(advancedButton().title).toContain('--stories');
  });

  it('counts command line arguments that are not flags it knows', () => {
    const model = mount();
    model.applyCommandLine('speedometer_3.1 --made-up=1');
    expect(count().textContent).toBe('1');
    expect(advancedButton().title).toContain('--made-up=1');
  });

  it('goes away again after a reset', () => {
    const model = mount();
    model.setFlagValue('--repeat', '3');
    model.resetToDefaults();
    expect(count().hidden).toBe(true);
    expect(advancedButton().title).toBe(PLAIN_TITLE);
  });

  it('fails loudly when its element was renamed', () => {
    loadIndexHtmlBody();
    renameElementId('advanced-override-count');
    expect(() => new OverrideCountView(new RunConfigModel(null)))
        .toThrow('advanced-override-count');
  });
});
