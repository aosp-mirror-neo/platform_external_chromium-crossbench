// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Builds the WebPageReplay `wpr` binary for `android/arm64`, which is pushed
 * to the device.
 */

import {spawnSync} from 'node:child_process';
import {existsSync, mkdirSync} from 'node:fs';
import {dirname, resolve} from 'node:path';

function findWprBuildRoot(repoRoot) {
  const localBuildScript =
      resolve(repoRoot, 'third_party/webpagereplay/scripts/build.py');
  if (existsSync(localBuildScript)) {
    return {root: repoRoot, script: localBuildScript};
  }

  // Fallback for git worktrees where gclient submodules live in the main repo.
  const gitCommon = spawnSync(
      '/usr/bin/env',
      ['git', 'rev-parse', '--git-common-dir'],
      {cwd: repoRoot, encoding: 'utf-8'},
  );
  if (gitCommon.status === 0 && gitCommon.stdout) {
    const commonGitDir = resolve(repoRoot, gitCommon.stdout.trim());
    const mainRepoRoot = dirname(commonGitDir);
    const mainBuildScript =
        resolve(mainRepoRoot, 'third_party/webpagereplay/scripts/build.py');
    if (existsSync(mainBuildScript)) {
      return {root: mainRepoRoot, script: mainBuildScript};
    }
  }
  return null;
}

export function buildWprAndroid(repoRoot, androidArm64BinDir) {
  mkdirSync(androidArm64BinDir, {recursive: true});
  const wprDest = resolve(androidArm64BinDir, 'wpr');

  // Always build: Go only recompiles what changed (<1s when clean), and an
  // existing binary may predate a WebPageReplay roll.
  const found = findWprBuildRoot(repoRoot);
  if (!found) {
    throw new Error(
        `WebPageReplay build script not found under ${repoRoot} ` +
            '(or parent git worktree). Ensure gclient sync has been run.',
    );
  }

  console.log(`Building WPR binary for android/arm64 using ${found.script}...`);
  const result = spawnSync(
      '/usr/bin/env',
      [
        'vpython3',
        found.script,
        '--os',
        'android',
        '--arch',
        'arm64',
        '--out-dir',
        androidArm64BinDir,
        '--binary',
        'wpr',
      ],
      {stdio: 'inherit', cwd: found.root},
  );

  if (result.error) {
    throw new Error(
        `Failed to execute WPR build script: ${result.error.message}`,
        {cause: result.error},
    );
  }
  if (result.status !== 0) {
    throw new Error(`Failed to build WPR binary (exit code ${result.status})`);
  }
  if (!existsSync(wprDest)) {
    throw new Error(`Expected WPR binary was not produced at ${wprDest}`);
  }
  console.log(`Built WPR binary successfully at ${wprDest}`);
}
