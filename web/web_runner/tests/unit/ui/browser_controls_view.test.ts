// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {beforeEach, describe, expect, it} from 'vitest';

import {CONFIG_STORAGE_KEY} from '../../../src/model/config_store';
import {type InstalledBrowserInfo} from '../../../src/model/installed_browsers';
import {RunConfigModel} from '../../../src/model/run_config';
import {BrowserControlsView} from '../../../src/ui/browser_controls_view';
import {loadIndexHtmlBody, makeBenchmarkDescriptor} from '../../support/app_harness';
import {commandInput, mountBrowserControlsPage, renameElementId, typeCommand} from '../../support/run_config_page';

const SAMPLE_BROWSERS: readonly InstalledBrowserInfo[] = [
  {
    browserArg: 'cdp:chrome',
    shortName: 'Chrome Stable',
    androidPackage: 'com.android.chrome',
    installed: true,
    version: '155.0.7049.38',
  },
  {
    browserArg: 'cdp:chrome-beta',
    shortName: 'Chrome Beta',
    androidPackage: 'com.chrome.beta',
    installed: false,
    version: null,
  },
  {
    browserArg: 'cdp:chrome-dev',
    shortName: 'Chrome Dev',
    androidPackage: 'com.chrome.dev',
    installed: false,
    version: null,
  },
  {
    browserArg: 'cdp:chrome-canary',
    shortName: 'Chrome Canary',
    androidPackage: 'com.chrome.canary',
    installed: true,
    version: '157.0.8103.0',
  },
  {
    browserArg: 'cdp:chromium',
    shortName: 'Chromium',
    androidPackage: 'org.chromium.chrome',
    installed: true,
    version: null,
  },
];

describe('BrowserControlsView', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  const pills = () => Array.from(
      document.querySelectorAll<HTMLButtonElement>('#browser-pills button'));
  const pillFor = (browserArg: string) =>
      pills().find((b) => b.dataset.browser === browserArg)!;

  function mount(connected = true) {
    const page = mountBrowserControlsPage();
    page.model.setCatalog([makeBenchmarkDescriptor('loadline2-phone')]);
    if (connected) {
      page.browserView.setDeviceBrowsers(true, SAMPLE_BROWSERS);
    }
    return page;
  }

  it('reserves space invisibly until an Android device connects', () => {
    const {browserView} = mount(false);
    const pillsWrap = document.getElementById('browser-pills')!;

    // Space is reserved (not `hidden`), but blocks are invisible (`unprobed`).
    expect(pillsWrap.hidden).toBe(false);
    expect(pillsWrap.classList.contains('unprobed')).toBe(true);
    expect(pillsWrap.getAttribute('aria-hidden')).toBe('true');
    expect(pills().length).toBe(5);
    expect(pills().every((b) => b.disabled)).toBe(true);

    // Connecting reveals the blocks; disconnecting hides them in place again.
    browserView.setDeviceBrowsers(true, SAMPLE_BROWSERS);
    expect(pillsWrap.classList.contains('unprobed')).toBe(false);
    expect(pillsWrap.getAttribute('aria-hidden')).toBe('false');
    expect(pills().length).toBe(5);

    browserView.setDeviceBrowsers(false, null);
    expect(pillsWrap.classList.contains('unprobed')).toBe(true);
    expect(pillsWrap.getAttribute('aria-hidden')).toBe('true');
  });

  it('renders installed pills with live versions and missing channels muted',
     () => {
       localStorage.removeItem(CONFIG_STORAGE_KEY);
       const {model} = mount(true);
       const cliInput = commandInput();

       expect(
           pills().map(
               (b) => ({
                 browser: b.dataset.browser,
                 name: b.querySelector('.browser-pill-name')?.textContent,
                 ver: b.querySelector('.browser-pill-ver')?.textContent,
                 disabled: b.disabled,
                 missing: b.classList.contains('missing'),
                 selected: b.classList.contains('selected'),
               })))
           .toEqual([
             {
               browser: 'cdp:chrome',
               name: 'Chrome Stable',
               ver: '155.0.7049.38',
               disabled: false,
               missing: false,
               selected: true,
             },
             {
               browser: 'cdp:chrome-beta',
               name: 'Chrome Beta',
               ver: 'Not installed',
               disabled: true,
               missing: true,
               selected: false,
             },
             {
               browser: 'cdp:chrome-dev',
               name: 'Chrome Dev',
               ver: 'Not installed',
               disabled: true,
               missing: true,
               selected: false,
             },
             {
               browser: 'cdp:chrome-canary',
               name: 'Chrome Canary',
               ver: '157.0.8103.0',
               disabled: false,
               missing: false,
               selected: false,
             },
             {
               browser: 'cdp:chromium',
               name: 'Chromium',
               ver: 'Installed',
               disabled: false,
               missing: false,
               selected: false,
             },
           ]);

       // Clicking an installed pill updates the model and CLI command bar.
       pillFor('cdp:chrome-canary').click();
       expect(model.getState().browser).toBe('cdp:chrome-canary');
       expect(pillFor('cdp:chrome-canary').getAttribute('aria-checked'))
           .toBe('true');
       expect(pillFor('cdp:chrome').getAttribute('aria-checked')).toBe('false');
       expect(cliInput.value).toContain('--browser cdp:chrome-canary');

       // Clicking a missing/disabled channel does nothing.
       pillFor('cdp:chrome-beta').click();
       expect(model.getState().browser).toBe('cdp:chrome-canary');

       // Typing a versioned browser spec in the CLI bar clamps to the
       // installed channel.
       typeCommand('loadline2-phone --browser cdp:chrome-canary-m157');
       expect(model.getState().browser).toBe('cdp:chrome-canary');
       expect(model.getBrowserVersionMode()).toBe('installed');

       // Connect button precedes browser pills in Device & Run.
       const runDeviceCard = document.getElementById('run-device-card')!;
       const btnConnect = document.getElementById('btn-connect')!;
       const pillsWrap = document.getElementById('browser-pills')!;
       expect(runDeviceCard.contains(btnConnect)).toBe(true);
       expect(runDeviceCard.contains(pillsWrap)).toBe(true);
       expect(
           btnConnect.compareDocumentPosition(pillsWrap) &
           Node.DOCUMENT_POSITION_FOLLOWING)
           .toBeTruthy();
     });

  it('asks before runs on whichever browser is picked, until told to stop',
     () => {
       localStorage.removeItem(CONFIG_STORAGE_KEY);
       const {model} = mount(true);

       expect(model.needsRunConfirmation()).toBe(true);
       pillFor('cdp:chrome-canary').click();
       expect(model.needsRunConfirmation()).toBe(true);

       model.stopAskingBeforeRuns();
       expect(model.needsRunConfirmation()).toBe(false);
       pillFor('cdp:chrome').click();
       expect(model.needsRunConfirmation()).toBe(false);
       expect(mount(true).model.needsRunConfirmation()).toBe(false);
     });

  it('renders a custom browser typed in the command line as a selected pill',
     () => {
       mount(true);
       typeCommand('loadline2-phone --browser /path/to/chrome');
       const custom = pills().at(-1)!;
       expect(document.getElementById('browser-pills')!.classList.contains(
                  'has-custom'))
           .toBe(true);
       expect(custom.querySelector('.browser-pill-name')?.textContent)
           .toBe('Custom');
       expect(custom.querySelector('.browser-pill-ver')?.textContent)
           .toBe('/path/to/chrome');
       expect(custom.classList.contains('selected')).toBe(true);
     });

  it('disables switching pills while a benchmark is running', () => {
    const {model, browserView} = mount(true);
    browserView.setDisabled(true);
    expect(pills().every((b) => b.disabled)).toBe(true);
    pillFor('cdp:chrome-canary').click();
    expect(model.getState().browser).toBe('cdp:chrome');

    browserView.setDisabled(false);
    expect(pillFor('cdp:chrome-canary').disabled).toBe(false);
    expect(pillFor('cdp:chrome-beta').disabled).toBe(true);
  });

  it('draws its part of the page without the other views', () => {
    loadIndexHtmlBody();
    const model = new RunConfigModel(null);
    const view = new BrowserControlsView(model);
    view.setDeviceBrowsers(true, SAMPLE_BROWSERS);

    pillFor('cdp:chrome-canary').click();
    expect(model.getState().browser).toBe('cdp:chrome-canary');
    expect(commandInput().value).toBe('');
  });

  it('fails loudly when an element it needs was renamed', () => {
    loadIndexHtmlBody();
    renameElementId('browser-pills');
    expect(() => new BrowserControlsView(new RunConfigModel(null)))
        .toThrow('browser-pills');
  });
});
