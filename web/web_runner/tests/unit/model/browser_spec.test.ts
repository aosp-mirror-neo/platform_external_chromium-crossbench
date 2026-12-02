// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {browserArgRequiresGcsDownload, buildBrowserSpec, isAndroidPackageListed, latestInstallFallback, parseBrowserSpec, resolveLatestBrowserSpec, supportsVersionDownload} from '../../../src/model/browser_spec';

describe('browser specs', () => {
  it('builds, parses and classifies specs of downloadable versions', () => {
    expect(browserArgRequiresGcsDownload('cdp:chrome')).toBe(false);
    expect(browserArgRequiresGcsDownload('cdp:chrome-canary')).toBe(false);
    expect(browserArgRequiresGcsDownload('cdp:chrome-latest-canary'))
        .toBe(true);
    expect(browserArgRequiresGcsDownload('cdp:chrome-m156')).toBe(true);
    expect(browserArgRequiresGcsDownload('cdp:chrome-canary-157.0.8103.0'))
        .toBe(true);
    expect(buildBrowserSpec('cdp:chrome', 'm156'))
        .toBe('cdp:chrome-stable-m156');
    expect(buildBrowserSpec('cdp:chrome', 'canary-m157'))
        .toBe('cdp:chrome-canary-m157');
    expect(parseBrowserSpec('cdp:chrome-beta-m156'))
        .toEqual({baseBrowserArg: 'cdp:chrome-beta', version: 'm156'});
    expect(parseBrowserSpec('cdp:chrome-m156'))
        .toEqual({baseBrowserArg: 'cdp:chrome', version: 'm156'});
  });

  it('disables version downloads by default while keeping channel metadata',
     () => {
       expect(supportsVersionDownload('cdp:chrome')).toBe(false);
       expect(supportsVersionDownload('cdp:chrome-canary')).toBe(false);
       expect(supportsVersionDownload('cdp:chrome', true)).toBe(true);
       expect(supportsVersionDownload('cdp:chrome-canary', true)).toBe(true);
       expect(supportsVersionDownload('cdp:chromium', true)).toBe(false);
       expect(supportsVersionDownload('/path/to/chrome', true)).toBe(false);
     });
});

describe('latest-install fallback for a browser without a version', () => {
  it('stays disabled by default and describes downloadable channels when on',
     () => {
       expect(latestInstallFallback('cdp:chrome-beta')).toBeNull();
       expect(latestInstallFallback('cdp:chrome-beta', true)).toEqual({
         androidPackage: 'com.chrome.beta',
         name: 'Chrome Beta',
         latestSpec: 'cdp:chrome-latest-beta',
       });
       expect(latestInstallFallback('cdp:chromium', true)).toBeNull();
       expect(latestInstallFallback('cdp:chrome-beta-m156', true)).toBeNull();
     });

  it('matches whole package names in pm output', () => {
    const listing =
        'package:com.chrome.beta.extra\npackage:com.android.chrome\n';
    expect(isAndroidPackageListed(listing, 'com.android.chrome')).toBe(true);
    expect(isAndroidPackageListed(listing, 'com.chrome.beta')).toBe(false);
    expect(isAndroidPackageListed('', 'com.chrome.beta')).toBe(false);
  });
});

describe('resolveLatestBrowserSpec', () => {
  const replying = (body: unknown, status = 200) => {
    const urls: string[] = [];
    const fetchFn = (async (url: string) => {
                      urls.push(url);
                      return new Response(JSON.stringify(body), {status});
                    }) as unknown as typeof fetch;
    return {fetchFn, urls};
  };

  it('turns latest into the newest milestone of the channel', async () => {
    const {fetchFn, urls} = replying({versions: [{version: '158.0.7200.12'}]});
    expect(await resolveLatestBrowserSpec('cdp:chrome-latest-beta', fetchFn))
        .toBe('cdp:chrome-beta-m158');
    expect(urls).toHaveLength(1);
    expect(urls[0]).toContain('/platforms/android/channels/beta/versions');
  });

  it('leaves other specs alone without a lookup', async () => {
    const {fetchFn, urls} = replying({});
    expect(await resolveLatestBrowserSpec('cdp:chrome-beta', fetchFn))
        .toBe('cdp:chrome-beta');
    expect(await resolveLatestBrowserSpec('cdp:chrome-dev-m156', fetchFn))
        .toBe('cdp:chrome-dev-m156');
    expect(urls).toEqual([]);
  });

  it('fails clearly when the lookup gives no version', async () => {
    await expect(resolveLatestBrowserSpec(
                     'cdp:chrome-latest-dev', replying({versions: []}).fetchFn))
        .rejects.toThrow('latest Chrome dev version');
    await expect(resolveLatestBrowserSpec(
                     'cdp:chrome-latest-dev', replying({}, 503).fetchFn))
        .rejects.toThrow('HTTP 503');
  });
});
