// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {archiveRowBadgeClass, archiveRowLabel, archiveRowState, archiveSectionPresentation, archiveSetKey, cliGsArchives, downloadButtonLabel, requiredArchives, usesLiveNetwork} from '../../../src/model/archive_selection';
import {type BenchmarkArchiveRef} from '../../../src/model/catalog';

const SHARED: BenchmarkArchiveRef = {
  url: 'gs://bucket/shared.wprgo',
  label: 'ajnews, msn',
  stories: ['idle-ajnews', 'idle-msn', 'scroll-ajnews'],
};
const CNN: BenchmarkArchiveRef = {
  url: 'gs://bucket/cnn.wprgo',
  label: 'cnn',
  stories: ['idle-cnn', 'scroll-cnn'],
};
const WHOLE_BENCHMARK: BenchmarkArchiveRef = {
  url: 'gs://bucket/loadline.wprgo',
  label: 'loadline2-phone',
};

describe('requiredArchives', () => {
  const urls = (archives: BenchmarkArchiveRef[]) =>
      archives.map((archive) => archive.url);

  it('keeps only the archives the selected stories replay', () => {
    expect(urls(requiredArchives([SHARED, CNN], new Set(['idle-cnn']))))
        .toEqual([CNN.url]);
    expect(urls(requiredArchives(
               [SHARED, CNN], new Set(['idle-cnn', 'scroll-ajnews']))))
        .toEqual([SHARED.url, CNN.url]);
  });

  it('always keeps archives that do not list their stories', () => {
    expect(urls(requiredArchives(
               [WHOLE_BENCHMARK, CNN], new Set(['something-else']))))
        .toEqual([WHOLE_BENCHMARK.url]);
  });

  it('keeps everything when the selection is unknown', () => {
    expect(urls(requiredArchives([SHARED, CNN], null))).toEqual([
      SHARED.url,
      CNN.url,
    ]);
  });
});

describe('cliGsArchives', () => {
  it('extracts deduplicated gs:// .wprgo URLs from CLI arguments', () => {
    const found = cliGsArchives([
      'loading',
      '--network=gs://my-bucket/path/site.wprgo#12345',
      '--other=1',
      '{"type":"wpr","path":"gs://my-bucket/path/site.wprgo#12345"}',
      'gs://other-bucket/second.wprgo',
    ]);
    expect(found).toEqual([
      {url: 'gs://my-bucket/path/site.wprgo#12345', label: 'CLI flag'},
      {url: 'gs://other-bucket/second.wprgo', label: 'CLI flag'},
    ]);
  });
});

describe('usesLiveNetwork', () => {
  it('detects explicit live network flags and ignores defaults or WPR', () => {
    expect(usesLiveNetwork(['web-power', '--network=live'])).toBe(true);
    expect(usesLiveNetwork(['web-power', '--network', 'live'])).toBe(true);
    expect(usesLiveNetwork(['web-power', '--network=LIVE'])).toBe(true);
    expect(usesLiveNetwork([
      'web-power', '--network={"type":"live"}'
    ])).toBe(true);
    expect(usesLiveNetwork([
      'web-power', '--network={"type":"LIVE","speed":"4G"}'
    ])).toBe(true);

    // "default" and "{}" keep is_default() true in Crossbench and still allow
    // benchmark-owned WPR replay.
    expect(usesLiveNetwork(['web-power', '--network=default'])).toBe(false);
    expect(usesLiveNetwork(['web-power', '--network={}'])).toBe(false);
    expect(usesLiveNetwork([
      'web-power', '--network={"type":"live"'
    ])).toBe(false);
    expect(usesLiveNetwork([
      'web-power', '--network=gs://bucket/live.wprgo'
    ])).toBe(false);
    expect(usesLiveNetwork([
      'web-power', '--network={"type":"wpr","url":"gs://b/a.wprgo"}'
    ])).toBe(false);
    expect(usesLiveNetwork(['web-power', '--network'])).toBe(false);
    expect(usesLiveNetwork(['web-power', '--', '--network=live'])).toBe(false);
    expect(usesLiveNetwork([
      'web-power', '--browser-flags=--network=live'
    ])).toBe(false);
    expect(usesLiveNetwork(['web-power'])).toBe(false);
  });

  it('follows the last network flag in the argument list', () => {
    expect(usesLiveNetwork([
      'web-power', '--network=live', '--wpr=gs://bucket/a.wprgo'
    ])).toBe(false);
    expect(usesLiveNetwork([
      'web-power', '--network=live', '--wpr', 'gs://bucket/a.wprgo'
    ])).toBe(false);
    expect(usesLiveNetwork([
      'web-power', '--network=live', '--network-config=cfg.hjson'
    ])).toBe(false);
    expect(usesLiveNetwork([
      'web-power', '--network=live', '--local-file-server=/tmp/dir'
    ])).toBe(false);
    expect(usesLiveNetwork([
      'web-power', '--wpr=gs://bucket/a.wprgo', '--network=live'
    ])).toBe(true);
    expect(usesLiveNetwork([
      'web-power', '--network', '--network=live'
    ])).toBe(true);
  });
});

describe('archiveSetKey', () => {
  it('changes exactly when the set of archives does', () => {
    expect(archiveSetKey([SHARED, CNN])).toBe(archiveSetKey([SHARED, CNN]));
    expect(archiveSetKey([SHARED, CNN])).not.toBe(archiveSetKey([SHARED]));
  });
});

describe('archive row state', () => {
  const base = {isCached: false, isDownloading: false, isSignedIn: false};

  it('indicates automatic download on Run when not yet cached', () => {
    const state = archiveRowState(base);
    expect(state).toBe('needs-sign-in');
    expect(archiveRowLabel(state)).toBe('Downloads automatically on Run');
    expect(archiveRowBadgeClass(state)).toBe('warning');
    expect(archiveRowState({...base, skipReason: 'needs-auth'}))
        .toBe('needs-sign-in');
    expect(
        archiveRowState({...base, isSignedIn: true, skipReason: 'needs-auth'}))
        .toBe('queued');
  });

  it('shows queued, downloading and cached in turn', () => {
    const queued = archiveRowState({...base, isSignedIn: true});
    expect(queued).toBe('queued');
    expect(archiveRowLabel(queued)).toBe('Downloading automatically…');
    expect(archiveRowState({...base, isSignedIn: true, isDownloading: true}))
        .toBe('downloading');
    const cached = archiveRowState({...base, isCached: true});
    expect(archiveRowLabel(cached, 3 * 1024 * 1024)).toBe('Cached (3.0 MB)');
    expect(archiveRowBadgeClass(cached)).toBe('connected');
  });

  it('reports failures and evictions instead of queueing', () => {
    const failed =
        archiveRowState({...base, isSignedIn: true, skipReason: 'failed'});
    expect(archiveRowLabel(failed)).toBe('Download failed');
    expect(archiveRowBadgeClass(failed)).toBe('expired');
    const evicted =
        archiveRowState({...base, isSignedIn: true, skipReason: 'evicted'});
    expect(evicted).toBe('evicted');
    expect(archiveRowLabel(evicted)).toBe('Not cached (downloads on Run)');
  });

  it('prefers the cache over a stale skip reason', () => {
    expect(archiveRowState({...base, isCached: true, skipReason: 'failed'}))
        .toBe('cached');
  });
});

describe('downloadButtonLabel & archiveSectionPresentation', () => {
  const base = {
    missingCount: 2,
    isDownloading: false,
    isSignedIn: true,
    hasFailures: false,
    anyArchiveNeedsAuth: true,
  };

  it('hides the button when there is nothing to do', () => {
    expect(downloadButtonLabel({...base, missingCount: 0})).toBeNull();
    expect(downloadButtonLabel({...base, isDownloading: true})).toBeNull();
  });

  it('labels sign-in, download, and retry CTAs distinctly', () => {
    expect(downloadButtonLabel({...base, isSignedIn: false}))
        .toBe('Sign in & Download');
    expect(downloadButtonLabel({...base, hasFailures: true}))
        .toBe('Retry Download');
    // Signed in, nothing failed: the rest downloads by itself.
    expect(downloadButtonLabel(base)).toBeNull();
  });

  it('computes unified drawer tone, badge, and title across states', () => {
    const noArchives = archiveSectionPresentation({
      totalCount: 0,
      cachedCount: 0,
      isDownloading: false,
      isSignedIn: false,
      anyArchiveNeedsAuth: false,
      hasFailures: false,
    });
    expect(noArchives.drawerTitle)
        .toBe('Cloud Storage Auth & Custom WPR Archives');
    expect(noArchives.drawerTone).toBe('none');
    expect(noArchives.badgeText).toBeNull();
    expect(noArchives.autoExpandDrawer).toBe(false);

    const allCached = archiveSectionPresentation({
      totalCount: 2,
      cachedCount: 2,
      isDownloading: false,
      isSignedIn: false,
      anyArchiveNeedsAuth: true,
      hasFailures: false,
    });
    expect(allCached.drawerTitle).not.toMatch(/Optional/i);
    expect(allCached.drawerTone).toBe('ready');
    expect(allCached.badgeText).toBe('2/2 cached');
    expect(allCached.drawerTitle).toBe('WPR archives');
    expect(allCached.badgeVariant).toBe('');
    expect(allCached.autoExpandDrawer).toBe(false);

    const missingAuth = archiveSectionPresentation({
      totalCount: 2,
      cachedCount: 0,
      isDownloading: false,
      isSignedIn: false,
      anyArchiveNeedsAuth: true,
      hasFailures: false,
    });
    // A first visit is a calm to-do: blue, collapsed, not an error.
    expect(missingAuth.drawerTitle)
        .toBe('Recordings: sign in with Google to download 2 archives');
    expect(missingAuth.drawerTone).toBe('info');
    expect(missingAuth.badgeText).toBe('Sign-in needed');
    expect(missingAuth.badgeVariant).toBe('info');
    expect(missingAuth.autoExpandDrawer).toBe(false);
    expect(missingAuth.needsSignIn).toBe(true);
    expect(missingAuth.ctaLabel).toBe('Sign in & Download');

    // Signed in with archives still to fetch is not an error either.
    const missingSignedIn = archiveSectionPresentation({
      totalCount: 2,
      cachedCount: 1,
      isDownloading: false,
      isSignedIn: true,
      anyArchiveNeedsAuth: true,
      hasFailures: false,
    });
    expect(missingSignedIn.drawerTone).toBe('info');
    expect(missingSignedIn.badgeText).toBe('1/2 cached');
    expect(missingSignedIn.needsSignIn).toBe(false);
    expect(missingSignedIn.autoExpandDrawer).toBe(false);

    const downloading = archiveSectionPresentation({
      totalCount: 2,
      cachedCount: 1,
      isDownloading: true,
      isSignedIn: true,
      anyArchiveNeedsAuth: true,
      hasFailures: false,
    });
    expect(downloading.drawerTone).toBe('warning');
    expect(downloading.badgeVariant).toBe('warning');
    expect(downloading.ctaLabel).toBeNull();

    const failed = archiveSectionPresentation({
      totalCount: 2,
      cachedCount: 1,
      isDownloading: false,
      isSignedIn: true,
      anyArchiveNeedsAuth: true,
      hasFailures: true,
    });
    expect(failed.drawerTone).toBe('error');
    expect(failed.badgeVariant).toBe('expired');
    expect(failed.autoExpandDrawer).toBe(true);
    expect(failed.ctaLabel).toBe('Retry Download');
  });
});
