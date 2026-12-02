// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Crossbench `--browser` values for Android Chrome: the browsers the page
 * offers, and building, parsing and classifying specs such as `cdp:chrome`,
 * `cdp:chrome-latest-beta` or `cdp:chrome-canary-m157`.
 */

type ChromeChannel = 'canary'|'dev'|'beta'|'stable';

export interface BrowserOption {
  browserArg: string;
  shortName: string;
  label: string;
  downloadChannel?: ChromeChannel;
  androidPackage: string;
}

export const BROWSER_OPTIONS: ReadonlyArray<BrowserOption> = [
  {
    browserArg: 'cdp:chrome',
    shortName: 'Chrome Stable',
    label: 'Chrome Stable (cdp:chrome)',
    downloadChannel: 'stable',
    androidPackage: 'com.android.chrome',
  },
  {
    browserArg: 'cdp:chrome-beta',
    shortName: 'Chrome Beta',
    label: 'Chrome Beta (cdp:chrome-beta)',
    downloadChannel: 'beta',
    androidPackage: 'com.chrome.beta',
  },
  {
    browserArg: 'cdp:chrome-dev',
    shortName: 'Chrome Dev',
    label: 'Chrome Dev (cdp:chrome-dev)',
    downloadChannel: 'dev',
    androidPackage: 'com.chrome.dev',
  },
  {
    browserArg: 'cdp:chrome-canary',
    shortName: 'Chrome Canary',
    label: 'Chrome Canary (cdp:chrome-canary)',
    downloadChannel: 'canary',
    androidPackage: 'com.chrome.canary',
  },
  {
    browserArg: 'cdp:chromium',
    shortName: 'Chromium',
    label: 'Chromium (cdp:chromium)',
    androidPackage: 'org.chromium.chrome',
  },
];

// Downloading "Latest" or "Specific" Chrome versions from gs://chrome-signed
// is hidden until signed-in accounts can read that bucket; only the browser
// already installed on the device is allowed for now.
export const ALLOW_BROWSER_VERSION_DOWNLOAD = false;

export const DEFAULT_BROWSER = 'cdp:chrome';

const CHANNEL_TO_BASE_BROWSER: Record<ChromeChannel, string> = {
  stable: 'cdp:chrome',
  beta: 'cdp:chrome-beta',
  dev: 'cdp:chrome-dev',
  canary: 'cdp:chrome-canary',
};

/**
 * True when a version of `baseBrowserArg`, one of the `BROWSER_OPTIONS`, can
 * be downloaded and installed instead of running what is on the device.
 */
export function supportsVersionDownload(
    baseBrowserArg: string,
    allowDownload: boolean = ALLOW_BROWSER_VERSION_DOWNLOAD): boolean {
  if (!allowDownload) {
    return false;
  }
  return BROWSER_OPTIONS.some(
      (b) => b.browserArg === baseBrowserArg && Boolean(b.downloadChannel));
}

/**
 * True when `browserArg` asks Crossbench's `ChromeDownloaderAndroid` to fetch
 * and install an official Chrome build from `gs://chrome-signed`.
 */
export function browserArgRequiresGcsDownload(browserArg: string): boolean {
  const normalized = browserArg.trim().toLowerCase();
  return normalized.startsWith('cdp:chrome-latest-') ||
      /^cdp:(?:google[- ])?chr(?:ome)?-(?:(?:stable|beta|dev|canary)-)?m?\d/
          .test(normalized);
}

function formatDownloadSpec(
    channel: ChromeChannel, rawVersion: string): string {
  const trimmed = rawVersion.trim();
  if (trimmed.includes(':')) {
    return trimmed;
  }
  const stripped =
      trimmed.replace(/^(?:google[- ])?chr(?:ome)?[- ]+/i, '').trim();
  if (!stripped || stripped.toLowerCase() === 'latest') {
    return `cdp:chrome-latest-${channel}`;
  }
  const slug = stripped.replace(/\s+/g, '-');
  if (/^(?:latest-)?(?:canary|dev|beta|stable)\b/i.test(slug)) {
    return `cdp:chrome-${slug}`;
  }
  const normalizedVer = /^\d{2,3}$/.test(slug) ? `m${slug}` : slug;
  return `cdp:chrome-${channel}-${normalizedVer}`;
}

/**
 * For a browser selected without a version to install, describes how to fall
 * back to installing the latest build when the device does not have it.
 * Returns null when version downloads are disabled, a version is given, or the
 * browser cannot be downloaded.
 */
export function latestInstallFallback(
    browserArg: string,
    allowDownload: boolean = ALLOW_BROWSER_VERSION_DOWNLOAD):
    {androidPackage: string; name: string; latestSpec: string}|null {
  if (!allowDownload) {
    return null;
  }
  const opt = BROWSER_OPTIONS.find((b) => b.browserArg === browserArg.trim());
  if (!opt?.downloadChannel || !opt.androidPackage) {
    return null;
  }
  return {
    androidPackage: opt.androidPackage,
    name: opt.label.replace(/ \(.*\)$/, ''),
    latestSpec: `cdp:chrome-latest-${opt.downloadChannel}`,
  };
}

const LATEST_CHANNEL_SPEC_RE = /^cdp:chrome-latest-(canary|dev|beta|stable)$/i;

/**
 * Turns a `cdp:chrome-latest-<channel>` spec into that channel's newest
 * milestone (`cdp:chrome-<channel>-m<N>`), looked up in Chrome's version
 * history. Crossbench's Android downloader rejects a channel without a
 * version, so "latest" has to be made concrete here. Other specs are returned
 * unchanged.
 */
export async function resolveLatestBrowserSpec(
    browserArg: string, fetchFn: typeof fetch = fetch): Promise<string> {
  const match = LATEST_CHANNEL_SPEC_RE.exec(browserArg.trim());
  if (!match) {
    return browserArg;
  }
  const channel = match[1].toLowerCase();
  const failure = `Could not look up the latest Chrome ${channel} version`;
  const res = await fetchFn(
      'https://versionhistory.googleapis.com/v1/chrome/platforms/android/' +
      `channels/${channel}/versions?order_by=version%20desc&pageSize=1`);
  if (!res.ok) {
    throw new Error(`${failure} (HTTP ${res.status}).`);
  }
  const newest = (await res.json())?.versions?.[0]?.version;
  const milestone = /^(\d+)\./.exec(String(newest ?? ''))?.[1];
  if (!milestone) {
    throw new Error(`${failure}.`);
  }
  return `cdp:chrome-${channel}-m${milestone}`;
}

/** True when `pm list packages` output lists exactly `androidPackage`. */
export function isAndroidPackageListed(
    pmListOutput: string, androidPackage: string): boolean {
  return pmListOutput.split('\n').some(
      (line) => line.trim() === `package:${androidPackage}`);
}

export function buildBrowserSpec(
    baseBrowserArg: string, rawVersion: string): string {
  const opt = BROWSER_OPTIONS.find((b) => b.browserArg === baseBrowserArg);
  if (!opt?.downloadChannel || !rawVersion.trim()) {
    return baseBrowserArg || 'cdp:chrome';
  }
  return formatDownloadSpec(opt.downloadChannel, rawVersion);
}

export function parseBrowserSpec(browserArg: string):
    {baseBrowserArg: string; version: string; customOptionLabel?: string} {
  const trimmed = browserArg.trim() || 'cdp:chrome';
  if (BROWSER_OPTIONS.some((b) => b.browserArg === trimmed)) {
    return {baseBrowserArg: trimmed, version: ''};
  }
  if (browserArgRequiresGcsDownload(trimmed)) {
    const stripped = trimmed.replace(/^cdp:/i, '')
                         .replace(/^(?:google[- ])?chr(?:ome)?-/i, '');
    const latest = /^latest-(canary|dev|beta|stable)$/i.exec(stripped);
    if (latest) {
      const ch = latest[1].toLowerCase() as ChromeChannel;
      return {baseBrowserArg: CHANNEL_TO_BASE_BROWSER[ch], version: 'latest'};
    }
    const prefixed = /^(canary|dev|beta|stable)-(.+)$/i.exec(stripped);
    if (prefixed) {
      const ch = prefixed[1].toLowerCase() as ChromeChannel;
      return {
        baseBrowserArg: CHANNEL_TO_BASE_BROWSER[ch],
        version: prefixed[2],
      };
    }
    if (/^m?\d+(?:\.\d+){0,3}$/i.test(stripped)) {
      return {baseBrowserArg: 'cdp:chrome', version: stripped};
    }
    return {
      baseBrowserArg: 'cdp:chrome-canary',
      version: stripped || 'latest',
    };
  }
  return {
    baseBrowserArg: trimmed,
    version: '',
    customOptionLabel: `Custom (${trimmed})`,
  };
}
