// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Programmatic Crossbench CLI benchmark & flag schema introspection.
 * Runs against the real `CrossBenchCLI` inside Pyodide so every registered
 * benchmark and its `CBArgumentParser` flags are discovered dynamically.
 *
 * These are the types of the catalog. The code producing it is
 * `web/web_runner/python/cb_web_runner/cli_catalog.py`.
 */

type CliFlagKind =|'boolean'|'choice'|'number'|'duration'|'multi'|'string';

export type CliFlagGroup =|'Benchmark'|'Stories'|'Runner'|'Browser'|'Network'|
    'Probes'|'Environment'|'Debug';

export interface CliFlagDescriptor {
  /** Primary option string (e.g. '--repeat' or '--stabilization-time'). */
  primaryFlag: string;
  /** All option strings registered for this action. */
  flags: string[];
  /** Python argparse destination attribute name. */
  dest: string;
  /** UI group classification. */
  group: CliFlagGroup;
  /** Control widget kind. */
  kind: CliFlagKind;
  /** Help text from CrossBenchCLI. */
  help: string;
  /** Default value formatted as a displayable primitive, if any. */
  defaultValue: string|number|boolean|null;
  /** Allowed string choices when kind === 'choice'. */
  choices?: string[];
  /** Placeholder / metavar hint. */
  metavar?: string;
  /** For boolean flags, whether passing primaryFlag sets true or false. */
  booleanTarget?: boolean;
  /**
   * Whether the flag may be passed without a value, like `--fast`. Such a
   * bare flag is held as `true` in the flag values, and a flag with a
   * value as that value.
   */
  optionalValue?: boolean;
  /** What a bare optional-value flag stands for, if known. */
  constValue?: string|number|boolean|null;
}

export interface BenchmarkArchiveRef {
  url: string;
  label: string;
  /**
   * The stories that replay this archive. When absent, every story of
   * the benchmark needs it.
   */
  stories?: string[];
}

export type BenchmarkFamily =
    |'loadline'|'web-power'|'speedometer'|'jetstream'|'motionmark'|'other';

export interface BenchmarkDescriptor {
  name: string;
  aliases: string[];
  summary: string;
  family: BenchmarkFamily;
  stories: string[];
  defaultStories: string[];
  archives: BenchmarkArchiveRef[];
  defaultUploadBucket: string;
  defaultRepetitions: number|null;
  flags: CliFlagDescriptor[];
  /**
   * Flag (`--live` or `--official`) selecting a hosted copy of the benchmark,
   * or '' if there is none. Press benchmarks otherwise default to a host-side
   * local file server, which does not exist in the browser.
   */
  hostedUrlFlag?: string;
}

export interface CliCatalog {
  version: string;
  benchmarks: BenchmarkDescriptor[];
}
