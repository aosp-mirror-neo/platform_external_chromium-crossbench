// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Decides which WPR archives a run needs and how their state is presented.
 *
 * Archives download automatically in the background (when public or signed in)
 * or just-in-time when clicking Run, keeping Cloud Storage out of the user's
 * way unless manual cache management is wanted.
 */

import {type BenchmarkArchiveRef} from './catalog';

const GS_WPRGO_URL_RE = /gs:\/\/[a-z0-9._-]+\/[^\s"',}]+\.wprgo(?:#\d+)?/gi;

// Other flags sharing `--network`'s `network_config` group in Crossbench.
const OTHER_NETWORK_FLAGS = new Set([
  '--network-config',
  '--local-file-server',
  '--local-fileserver',
  '--file-server',
  '--fileserver',
  '--wpr',
  '--web-page-replay',
]);

/**
 * Whether a `--network` argument explicitly selects Crossbench's live network
 * (not `"default"` or `"{}"`, which keep `is_default() == True` and still let
 * benchmarks such as Web Power use their pre-recorded WPR archives).
 */
function isLiveNetworkValue(value: string): boolean {
  if (value.toLowerCase() === 'live') {
    return true;
  }
  if (!value.startsWith('{')) {
    return false;
  }
  try {
    const parsed: unknown = JSON.parse(value);
    if (typeof parsed !== 'object' || parsed === null ||
        Array.isArray(parsed)) {
      return false;
    }
    const type = (parsed as Record<string, unknown>)['type'];
    return typeof type === 'string' && type.toLowerCase() === 'live';
  } catch {
    return false;
  }
}

/**
 * Whether `args` explicitly select Crossbench's live network (for example
 * `--network=live`, `--network live`, or `--network={"type":"live"}`),
 * skipping WPR archive replay and its download/sign-in requirement.
 */
export function usesLiveNetwork(args: readonly string[]): boolean {
  let isLive = false;
  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (arg === '--') {
      break;
    }
    if (arg === '--network') {
      const next =
          i + 1 < args.length && !args[i + 1].startsWith('-') ? args[++i] : '';
      isLive = isLiveNetworkValue(next);
      continue;
    }
    if (arg.startsWith('--network=')) {
      isLive = isLiveNetworkValue(arg.slice('--network='.length));
      continue;
    }
    const eqIdx = arg.indexOf('=');
    const flagName = eqIdx === -1 ? arg : arg.slice(0, eqIdx);
    if (OTHER_NETWORK_FLAGS.has(flagName)) {
      isLive = false;
      if (eqIdx === -1 && i + 1 < args.length && !args[i + 1].startsWith('-')) {
        i++;
      }
    }
  }
  return isLive;
}

/**
 * Returns the archives needed to run `selectedStories`. Pass null when the
 * selection cannot be resolved to story names, such as a pattern; then every
 * archive is kept. Archives that do not list their stories are always needed.
 */
export function requiredArchives(
    archives: readonly BenchmarkArchiveRef[],
    selectedStories: ReadonlySet<string>|null): BenchmarkArchiveRef[] {
  if (selectedStories === null) {
    return [...archives];
  }
  return archives.filter(
      (archive) => !archive.stories ||
          archive.stories.some((story) => selectedStories.has(story)));
}

/**
 * Extracts `gs://.../*.wprgo` URLs referenced directly in CLI arguments (for
 * example via `--network=gs://bucket/archive.wprgo`).
 */
export function cliGsArchives(args: readonly string[]): BenchmarkArchiveRef[] {
  const seen = new Set<string>();
  const found: BenchmarkArchiveRef[] = [];
  for (const arg of args) {
    const matches = arg.match(GS_WPRGO_URL_RE);
    if (!matches) {
      continue;
    }
    for (const url of matches) {
      if (!seen.has(url)) {
        seen.add(url);
        found.push({url, label: 'CLI flag'});
      }
    }
  }
  return found;
}

/** Identifies a set of archives, to detect when it changes. */
export function archiveSetKey(archives: readonly BenchmarkArchiveRef[]):
    string {
  return archives.map((archive) => archive.url).join('\n');
}

/** Why an archive is left out of silent unauthenticated background fetches. */
export type ArchiveSkipReason = 'failed'|'evicted'|'needs-auth';

type ArchiveRowState =
    'cached'|'downloading'|'failed'|'evicted'|'needs-sign-in'|'queued';

interface ArchiveRowInputs {
  isCached: boolean;
  isDownloading: boolean;
  skipReason?: ArchiveSkipReason;
  isSignedIn: boolean;
}

export function archiveRowState(inputs: ArchiveRowInputs): ArchiveRowState {
  if (inputs.isCached) {
    return 'cached';
  }
  if (inputs.isDownloading) {
    return 'downloading';
  }
  if (inputs.skipReason === 'failed' || inputs.skipReason === 'evicted') {
    return inputs.skipReason;
  }
  return inputs.isSignedIn ? 'queued' : 'needs-sign-in';
}

const MEGABYTE = 1024 * 1024;

export function archiveRowLabel(
    state: ArchiveRowState, sizeBytes: number = 0): string {
  switch (state) {
    case 'cached':
      return `Cached (${(sizeBytes / MEGABYTE).toFixed(1)} MB)`;
    case 'downloading':
      return 'Downloading…';
    case 'failed':
      return 'Download failed';
    case 'evicted':
      return 'Not cached (downloads on Run)';
    case 'needs-sign-in':
      return 'Downloads automatically on Run';
    case 'queued':
      return 'Downloading automatically…';
  }
}

/** Badge colour class for a row state. */
export function archiveRowBadgeClass(state: ArchiveRowState): string {
  if (state === 'cached') {
    return 'connected';
  }
  return state === 'failed' ? 'expired' : 'warning';
}

interface DownloadButtonInputs {
  missingCount: number;
  isDownloading: boolean;
  isSignedIn: boolean;
  hasFailures: boolean;
  anyArchiveNeedsAuth?: boolean;
}

/** Badge shown when a Google sign-in is the only thing missing. */
const SIGN_IN_NEEDED_BADGE = 'Sign-in needed';

/** CTA label used when the download button also starts Google Sign-In. */
export const SIGN_IN_AND_DOWNLOAD_LABEL = 'Sign in & Download';

/**
 * Label for the WPR download CTA button, or null when it has nothing to add:
 * nothing is missing, a download is running, or what is missing downloads by
 * itself or from its own row.
 */
export function downloadButtonLabel(inputs: DownloadButtonInputs): string|null {
  if (inputs.missingCount === 0 || inputs.isDownloading) {
    return null;
  }
  if (inputs.hasFailures) {
    return 'Retry Download';
  }
  if (!inputs.isSignedIn && inputs.anyArchiveNeedsAuth) {
    return SIGN_IN_AND_DOWNLOAD_LABEL;
  }
  return null;
}

export type ArchiveHighlightTone = 'none'|'ready'|'info'|'warning'|'error';

interface ArchiveSectionInputs {
  totalCount: number;
  cachedCount: number;
  isDownloading: boolean;
  isSignedIn: boolean;
  anyArchiveNeedsAuth: boolean;
  hasFailures: boolean;
}

interface ArchiveSectionPresentation {
  drawerTitle: string;
  drawerTone: ArchiveHighlightTone;
  badgeText: string|null;
  badgeVariant: ''|'connected'|'info'|'warning'|'expired';
  autoExpandDrawer: boolean;
  /** True when the only thing missing is a Google sign-in. */
  needsSignIn: boolean;
  ctaLabel: string|null;
  ctaPrimary: boolean;
}

/**
 * Computes how the recordings (WPR & Cloud Storage) `<details>` drawer is
 * titled, badged, highlighted, and auto-expanded. It depends only on the
 * benchmark's archives, never on the browser choice.
 */
export function archiveSectionPresentation(inputs: ArchiveSectionInputs):
    ArchiveSectionPresentation {
  const missingCount = Math.max(0, inputs.totalCount - inputs.cachedCount);
  const ctaLabel = downloadButtonLabel({
    missingCount,
    isDownloading: inputs.isDownloading,
    isSignedIn: inputs.isSignedIn,
    hasFailures: inputs.hasFailures,
    anyArchiveNeedsAuth: inputs.anyArchiveNeedsAuth,
  });

  if (inputs.totalCount === 0) {
    return {
      drawerTitle: 'Cloud Storage Auth & Custom WPR Archives',
      drawerTone: 'none',
      badgeText: null,
      badgeVariant: '',
      autoExpandDrawer: false,
      needsSignIn: false,
      ctaLabel: null,
      ctaPrimary: false,
    };
  }

  const countBadge = `${inputs.cachedCount}/${inputs.totalCount} cached`;

  if (inputs.hasFailures) {
    return {
      drawerTitle: 'WPR archive download failed — retry or check sign-in',
      drawerTone: 'error',
      badgeText: countBadge,
      badgeVariant: 'expired',
      autoExpandDrawer: true,
      needsSignIn: false,
      ctaLabel,
      ctaPrimary: true,
    };
  }

  if (missingCount > 0) {
    if (inputs.isDownloading) {
      return {
        drawerTitle: 'Downloading required WPR archives…',
        drawerTone: 'warning',
        badgeText: countBadge,
        badgeVariant: 'warning',
        autoExpandDrawer: false,
        needsSignIn: false,
        ctaLabel: null,
        ctaPrimary: false,
      };
    }
    const needsSignIn = !inputs.isSignedIn && inputs.anyArchiveNeedsAuth;
    const noun = missingCount === 1 ? 'archive' : 'archives';
    // Nothing has gone wrong yet: this is a to-do, so it stays calm and
    // collapsed. Red is kept for downloads that failed.
    return {
      drawerTitle: needsSignIn ?
          `Recordings: sign in with Google to download ${missingCount} ${
              noun}` :
          `Recordings: ${missingCount} ${noun} to download (downloads on Run)`,
      drawerTone: 'info',
      badgeText: needsSignIn ? SIGN_IN_NEEDED_BADGE : countBadge,
      badgeVariant: 'info',
      autoExpandDrawer: false,
      needsSignIn,
      ctaLabel,
      ctaPrimary: true,
    };
  }

  return {
    drawerTitle: 'WPR archives',
    drawerTone: 'ready',
    badgeText: countBadge,
    badgeVariant: '',
    autoExpandDrawer: false,
    needsSignIn: false,
    ctaLabel: null,
    ctaPrimary: false,
  };
}
