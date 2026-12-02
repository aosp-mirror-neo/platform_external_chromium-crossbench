// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The run-configuration part of the Web Runner page for tests: the real
 * `index.html` markup with every run-configuration view on one model.
 */

import {type ConfigStorage} from '../../src/model/config_store';
import {RunConfigModel} from '../../src/model/run_config';
import {BenchmarkPickerView} from '../../src/ui/benchmark_picker_view';
import {BrowserControlsView} from '../../src/ui/browser_controls_view';
import {requireElement} from '../../src/ui/dom';
import {FlagGridView} from '../../src/ui/flag_grid_view';
import {QuickControlsView} from '../../src/ui/quick_controls_view';
import {StoryPickerView} from '../../src/ui/story_picker_view';

import {loadIndexHtmlBody} from './app_harness';

export interface MountedBrowserControlsPage {
  model: RunConfigModel;
  browserView: BrowserControlsView;
}

/**
 * Mounts the run-configuration views on `index.html` and exposes the
 * `BrowserControlsView` so tests can feed discovered device browsers.
 */
export function mountBrowserControlsPage(storage?: ConfigStorage|null):
    MountedBrowserControlsPage {
  loadIndexHtmlBody();
  const model = new RunConfigModel(storage);
  new BenchmarkPickerView(model);
  const browserView = new BrowserControlsView(model);
  new StoryPickerView(model);
  new QuickControlsView(model);
  new FlagGridView(model);
  return {model, browserView};
}

/**
 * Loads the page afresh, as a visit does, and returns the model its views
 * draw. The model remembers its configuration in `storage`: by default in
 * localStorage, like the page.
 */
export function mountRunConfigPage(storage?: ConfigStorage|null):
    RunConfigModel {
  return mountBrowserControlsPage(storage).model;
}

export function commandInput(): HTMLInputElement {
  return requireElement('cli-command-input', HTMLInputElement);
}

/** Replaces the text of the command bar, as typing or pasting does. */
export function typeCommand(command: string): void {
  commandInput().value = command;
  commandInput().dispatchEvent(new Event('input'));
}

/** Removes `id` from the loaded page, as renaming it in index.html would. */
export function renameElementId(id: string): void {
  requireElement(id, HTMLElement).id = `${id}-renamed`;
}
