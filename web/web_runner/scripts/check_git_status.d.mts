// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

export declare const REPO_ROOT: string;

export interface GitRunResult {
  status: number;
  stdout: string;
  stderr: string;
  error?: Error;
}

export type GitRunner = (args: string[], cwd?: string) => GitRunResult;

export declare function defaultGitRunner(
    args: string[], cwd?: string): GitRunResult;
export declare function getGitCommitHash(runGit?: GitRunner): string;
export declare function isHeadCommitPublished(runGit?: GitRunner): boolean;
export declare function injectGitRevisionIntoHtml(
    html: string, gitHash: string, isPublished?: boolean): string;
export declare function verifyGitStatusForBuild(runGit?: GitRunner): string;
