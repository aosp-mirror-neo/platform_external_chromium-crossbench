// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Renders the browser pills inside "Device & Run". Before a device connects,
 * the five pills stay mounted inside `#browser-pills.unprobed`
 * (`visibility: hidden`) so their layout space is reserved without showing the
 * blocks until installed versions have been discovered.
 */

import {BROWSER_OPTIONS, parseBrowserSpec} from '../model/browser_spec';
import {type InstalledBrowserInfo} from '../model/installed_browsers';
import {type RunConfigModel} from '../model/run_config';

import {el, requireElement} from './dom';

export class BrowserControlsView {
  private readonly pillsContainer: HTMLDivElement;

  private connected = false;
  private browsers: readonly InstalledBrowserInfo[]|null = null;
  private interactionDisabled = false;

  constructor(private readonly model: RunConfigModel) {
    this.pillsContainer = requireElement('browser-pills', HTMLDivElement);

    this.model.subscribe(() => this.render());
    this.render();
  }

  /** Updates the connected device's discovered browser inventory. */
  setDeviceBrowsers(
      connected: boolean,
      browsers: readonly InstalledBrowserInfo[]|null): void {
    this.connected = connected;
    this.browsers = connected ? browsers : null;
    this.render();
  }

  /** Disables switching browsers while a benchmark run is active. */
  setDisabled(disabled: boolean): void {
    if (this.interactionDisabled === disabled) {
      return;
    }
    this.interactionDisabled = disabled;
    this.render();
  }

  private render(): void {
    const probed = this.connected && this.browsers !== null;
    this.pillsContainer.classList.toggle('unprobed', !probed);
    this.pillsContainer.setAttribute('aria-hidden', String(!probed));

    const parsed = parseBrowserSpec(this.model.getState().browser);
    this.pillsContainer.classList.toggle(
        'has-custom', Boolean(parsed.customOptionLabel));

    const items: readonly InstalledBrowserInfo[] = probed && this.browsers ?
        this.browsers :
        BROWSER_OPTIONS.map((opt) => ({
                              browserArg: opt.browserArg,
                              shortName: opt.shortName,
                              androidPackage: opt.androidPackage,
                              installed: false,
                              version: null,
                            }));

    const pills: HTMLButtonElement[] = items.map(
        (item) => this.renderStandardPill(item, parsed.baseBrowserArg, probed));

    if (parsed.customOptionLabel) {
      pills.push(this.renderCustomPill(parsed.baseBrowserArg, probed));
    }

    this.pillsContainer.replaceChildren(...pills);
  }

  private renderStandardPill(
      item: InstalledBrowserInfo, selectedArg: string,
      probed: boolean): HTMLButtonElement {
    const selected =
        probed && item.installed && selectedArg === item.browserArg;
    const classes = ['browser-pill'];
    if (probed && !item.installed) {
      classes.push('missing');
    } else if (selected) {
      classes.push('selected');
    }

    const versionLabel = !probed ?
        '' :
        (item.installed ? (item.version || 'Installed') : 'Not installed');
    const title = !probed ?
        '' :
        (item.installed ?
             `${item.shortName} (${item.androidPackage}) — ` +
                 `--browser ${item.browserArg}` :
             `${item.shortName} (${item.androidPackage}) is not installed ` +
                 'on this device');

    return el(
        'button',
        {
          type: 'button',
          className: classes.join(' '),
          disabled: !probed || !item.installed || this.interactionDisabled,
          title,
          dataset: {browser: item.browserArg},
          attrs: {
            role: 'radio',
            'aria-checked': String(selected),
            tabindex: !probed ? '-1' : undefined,
          },
          onClick: () => {
            if (probed && item.installed && !this.interactionDisabled) {
              this.model.setBrowser(item.browserArg, 'installed', '');
            }
          },
        },
        el('span', {className: 'browser-pill-name', text: item.shortName}),
        el('span', {className: 'browser-pill-ver', text: versionLabel}),
    );
  }

  private renderCustomPill(browserArg: string, probed: boolean):
      HTMLButtonElement {
    const classes = ['browser-pill'];
    if (probed) {
      classes.push('selected');
    }
    return el(
        'button',
        {
          type: 'button',
          className: classes.join(' '),
          disabled: !probed || this.interactionDisabled,
          title: `--browser ${browserArg}`,
          dataset: {browser: browserArg},
          attrs: {
            role: 'radio',
            'aria-checked': String(probed),
            tabindex: !probed ? '-1' : undefined,
          },
        },
        el('span', {className: 'browser-pill-name', text: 'Custom'}),
        el('span', {className: 'browser-pill-ver', text: browserArg}),
    );
  }
}
