// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {type GitRunner, injectGitRevisionIntoHtml, isHeadCommitPublished} from '../../../scripts/check_git_status.mjs';

const HASH = 'e3036b83f848244f5d8b09232ce918cf1f4c47d8';
const FOOTER = 'Revision: <a id="crossbench-revision-link" ' +
    'href="https://chromium.googlesource.com/crossbench" target="_blank" ' +
    'rel="noopener noreferrer">dev</a>';

function gitRunner(status: number, stdout: string): GitRunner {
  return () => ({status, stdout, stderr: ''});
}

describe('Footer revision', () => {
  it('links published commits to their commit page', () => {
    const html = injectGitRevisionIntoHtml(FOOTER, HASH, true);
    expect(html).toContain(
        `href="https://chromium.googlesource.com/crossbench/+/${HASH}"`);
    expect(html).toContain('>e3036b83</a>');
  });

  it('does not link commits that only exist locally', () => {
    const html = injectGitRevisionIntoHtml(FOOTER, HASH, false);
    expect(html).not.toContain('href=');
    expect(html).not.toContain('<a ');
    expect(html).toContain('>e3036b83 (unpublished)</span>');
    expect(html).toContain(`title="${HASH} (not published upstream)"`);
  });

  it('leaves the placeholder alone without a valid hash', () => {
    expect(injectGitRevisionIntoHtml(FOOTER, '', true)).toBe(FOOTER);
    expect(injectGitRevisionIntoHtml(FOOTER, 'not-a-hash', false)).toBe(FOOTER);
  });

  it('treats a commit as published only if a remote branch contains it', () => {
    expect(isHeadCommitPublished(gitRunner(0, '  origin/main'))).toBe(true);
    expect(isHeadCommitPublished(gitRunner(0, ''))).toBe(false);
    expect(isHeadCommitPublished(gitRunner(128, 'fatal'))).toBe(false);
  });
});
