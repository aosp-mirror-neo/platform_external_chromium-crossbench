// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {chooseAvailableBrowser, discoverInstalledBrowsers, type InstalledBrowserInfo, isBrowserRunnableOnDevice, parseDumpsysVersionName} from '../../../src/model/installed_browsers';

describe('installed_browsers', () => {
  it('extracts versionName tokens from dumpsys package output', () => {
    expect(parseDumpsysVersionName(
               '    versionCode=704903833\n' +
               '    versionName=155.0.7049.38\n'))
        .toBe('155.0.7049.38');
    expect(parseDumpsysVersionName('versionName=157.0.8103.0-dev\r\n'))
        .toBe('157.0.8103.0-dev');
    expect(parseDumpsysVersionName('Packages:\n  pkg=com.android.chrome\n'))
        .toBeNull();
    expect(parseDumpsysVersionName('')).toBeNull();
  });

  it('discovers installed Android browsers and their exact versions',
     async () => {
       const encoder = new TextEncoder();
       const commands: string[] = [];
       const browsers = await discoverInstalledBrowsers(async (cmd) => {
         commands.push(cmd);
         if (cmd === 'pm list packages') {
           return encoder.encode(
               'package:com.android.chrome\n' +
               'package:com.chrome.canary\n' +
               'package:org.chromium.chrome\n');
         }
         if (cmd.startsWith('dumpsys package com.android.chrome ')) {
           return encoder.encode('    versionName=155.0.7049.38\n');
         }
         if (cmd.startsWith('dumpsys package com.chrome.canary ')) {
           return '    versionName=157.0.8103.0\n';
         }
         if (cmd.startsWith('dumpsys package org.chromium.chrome ')) {
           throw new Error('dumpsys failed');
         }
         return '';
       });

       expect(commands).toEqual([
         'pm list packages',
         'dumpsys package com.android.chrome | grep -m 1 versionName',
         'dumpsys package com.chrome.canary | grep -m 1 versionName',
         'dumpsys package org.chromium.chrome | grep -m 1 versionName',
       ]);
       expect(browsers).toEqual([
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
       ]);
     });

  it('marks all channels uninstalled when pm list packages fails', async () => {
    const browsers = await discoverInstalledBrowsers(async () => {
      throw new Error('ADB closed');
    });
    expect(browsers.length).toBe(5);
    expect(browsers.every((b) => !b.installed && b.version === null))
        .toBe(true);
  });

  it('chooses an installed browser or preserves custom CLI specs', () => {
    const onlyCanaryAndDev: InstalledBrowserInfo[] = [
      {
        browserArg: 'cdp:chrome',
        shortName: 'Chrome Stable',
        androidPackage: 'com.android.chrome',
        installed: false,
        version: null,
      },
      {
        browserArg: 'cdp:chrome-dev',
        shortName: 'Chrome Dev',
        androidPackage: 'com.chrome.dev',
        installed: true,
        version: '156.0.7100.0',
      },
      {
        browserArg: 'cdp:chrome-canary',
        shortName: 'Chrome Canary',
        androidPackage: 'com.chrome.canary',
        installed: true,
        version: '157.0.8103.0',
      },
    ];

    // Falls back to first installed when Stable is missing.
    expect(chooseAvailableBrowser('cdp:chrome', onlyCanaryAndDev))
        .toBe('cdp:chrome-dev');
    // Keeps Canary when Canary is already selected and installed.
    expect(chooseAvailableBrowser('cdp:chrome-canary', onlyCanaryAndDev))
        .toBe('cdp:chrome-canary');
    // Preserves a custom browser typed on the CLI.
    expect(chooseAvailableBrowser('/custom/chrome', onlyCanaryAndDev))
        .toBe('/custom/chrome');
    // Returns null when no known browsers are installed.
    const noneInstalled =
        onlyCanaryAndDev.map((b) => ({...b, installed: false, version: null}));
    expect(chooseAvailableBrowser('cdp:chrome', noneInstalled)).toBeNull();
  });

  it('reports whether the selected browser can run on the connected device',
     () => {
       const onlyCanary: InstalledBrowserInfo[] = [
         {
           browserArg: 'cdp:chrome',
           shortName: 'Chrome Stable',
           androidPackage: 'com.android.chrome',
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
       ];

       expect(isBrowserRunnableOnDevice('cdp:chrome-canary', null)).toBe(false);
       expect(isBrowserRunnableOnDevice('cdp:chrome', onlyCanary)).toBe(false);
       expect(isBrowserRunnableOnDevice('cdp:chrome-canary', onlyCanary))
           .toBe(true);
       expect(isBrowserRunnableOnDevice('/custom/chrome', onlyCanary))
           .toBe(true);
     });
});
