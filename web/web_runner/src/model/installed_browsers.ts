// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Discovers which Chromium browsers are installed on a connected Android
 * device and extracts their `versionName`s from `pm` / `dumpsys package`.
 */

import {BROWSER_OPTIONS, isAndroidPackageListed, parseBrowserSpec} from './browser_spec';

export interface InstalledBrowserInfo {
  browserArg: string;
  shortName: string;
  androidPackage: string;
  installed: boolean;
  version: string|null;
}

export type ShellRunner = (command: string) => Promise<Uint8Array|string>;

function decodeOutput(raw: Uint8Array|string): string {
  return typeof raw === 'string' ? raw : new TextDecoder().decode(raw);
}

/**
 * Extracts the first `versionName=...` token from `dumpsys package` output.
 */
export function parseDumpsysVersionName(dumpsysOutput: string): string|null {
  const match = /\bversionName=([^\s\r\n]+)/.exec(dumpsysOutput);
  return match?.[1] ? match[1].trim() : null;
}

/**
 * Queries `pm list packages` and `dumpsys package <pkg>` to report installation
 * state and exact version for every browser in `BROWSER_OPTIONS`.
 */
export async function discoverInstalledBrowsers(shell: ShellRunner):
    Promise<InstalledBrowserInfo[]> {
  let pmOutput = '';
  try {
    pmOutput = decodeOutput(await shell('pm list packages'));
  } catch {
    return BROWSER_OPTIONS.map((opt) => ({
                                 browserArg: opt.browserArg,
                                 shortName: opt.shortName,
                                 androidPackage: opt.androidPackage,
                                 installed: false,
                                 version: null,
                               }));
  }

  const results: InstalledBrowserInfo[] = [];
  for (const opt of BROWSER_OPTIONS) {
    const installed = isAndroidPackageListed(pmOutput, opt.androidPackage);
    let version: string|null = null;
    if (installed) {
      try {
        const cmd =
            `dumpsys package ${opt.androidPackage} | grep -m 1 versionName`;
        const dump = decodeOutput(await shell(cmd));
        version = parseDumpsysVersionName(dump);
      } catch {
        version = null;
      }
    }
    results.push({
      browserArg: opt.browserArg,
      shortName: opt.shortName,
      androidPackage: opt.androidPackage,
      installed,
      version,
    });
  }
  return results;
}

/**
 * Picks which browser should be active once `browsers` have been discovered on
 * the connected device:
 * - Preserves `currentBrowser` if it is a custom CLI browser (not one of the
 *   known Android channels) or if that channel is installed on the device.
 * - Otherwise selects the first installed browser on the device, or returns
 *   `null` when none of the known browsers are installed.
 */
export function chooseAvailableBrowser(
    currentBrowser: string, browsers: readonly InstalledBrowserInfo[]): string|
    null {
  const parsed = parseBrowserSpec(currentBrowser);
  if (parsed.customOptionLabel) {
    return currentBrowser;
  }
  const matching = browsers.find((b) => b.browserArg === parsed.baseBrowserArg);
  if (matching?.installed) {
    return matching.browserArg;
  }
  return browsers.find((b) => b.installed)?.browserArg ?? null;
}

/**
 * True when `currentBrowser` can be launched on the connected device given the
 * latest `browsers` scan (either an installed channel or a custom CLI spec).
 */
export function isBrowserRunnableOnDevice(
    currentBrowser: string,
    browsers: readonly InstalledBrowserInfo[]|null): boolean {
  if (!browsers) {
    return false;
  }
  const parsed = parseBrowserSpec(currentBrowser);
  if (parsed.customOptionLabel) {
    return true;
  }
  return browsers.some(
      (b) => b.browserArg === parsed.baseBrowserArg && b.installed);
}
