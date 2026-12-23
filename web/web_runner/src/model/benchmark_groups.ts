// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * How the benchmark picker arranges the catalog: which suite a benchmark
 * belongs to, the order of the suites, and which variants are listed.
 */

import {type BenchmarkDescriptor, type CliFlagDescriptor} from './catalog';

interface BenchmarkGroupSpec {
  id: string;
  title: string;
  description: string;
  matches: (bench: BenchmarkDescriptor) => boolean;
}

export interface BenchmarkGroup {
  id: string;
  title: string;
  description: string;
  benchmarks: BenchmarkDescriptor[];
}

// Listed in display order. The first matching spec wins, and the last spec
// is a catch-all, so every benchmark in the catalog lands in exactly one group.
const BENCHMARK_GROUP_SPECS: ReadonlyArray<BenchmarkGroupSpec> = [
  {
    id: 'speedometer',
    title: 'Speedometer',
    description: 'Web application responsiveness benchmark.',
    matches: (bench) => bench.family === 'speedometer',
  },
  {
    id: 'loadline',
    title: 'LoadLine',
    description: 'Realistic mobile & tablet page-loading benchmark using ' +
        'WPR replay and Perfetto metrics (LoadLine 2 and the original ' +
        'LoadLine).',
    matches: (bench) =>
        bench.family === 'loadline' || bench.name.startsWith('loadline'),
  },
  {
    id: 'web-power',
    title: 'Web Power',
    description: 'On-device power rail (ODPM) benchmark across Idle, ' +
        'Scroll, Page-Load, and Media-Playback workloads.',
    matches: (bench) => bench.family === 'web-power',
  },
  {
    id: 'jetstream',
    title: 'JetStream',
    description: 'JavaScript and WebAssembly benchmark suite.',
    matches: (bench) => bench.family === 'jetstream',
  },
  {
    id: 'motionmark',
    title: 'MotionMark',
    description: 'Graphics and animation rendering benchmark.',
    matches: (bench) => bench.family === 'motionmark',
  },
  {
    id: 'other',
    title: 'Other',
    description: 'All remaining Crossbench benchmarks.',
    matches: () => true,
  },
];

// Suites that offer only these of their benchmarks. Web Power's others are
// story subsets, picked through the story selection instead. LoadLine's
// others are the original LoadLine and the debug, fast and Web API variants.
const SOLE_BENCHMARKS: Readonly<Record<string, readonly string[]>> = {
  'web-power': ['web-power'],
  loadline: ['loadline2-phone', 'loadline2-tablet'],
};

// The variants a suite starts on, in order of preference.
const RECOMMENDED_BENCHMARKS: Readonly<Record<string, readonly string[]>> = {
  loadline: ['loadline2-phone', 'loadline2-tablet'],
  speedometer: ['speedometer_3.1'],
  jetstream: ['jetstream_3.0'],
  motionmark: ['motionmark_2.0-preview'],
};

const SUITE_NAME_PREFIXES: Readonly<Record<string, RegExp>> = {
  speedometer: /^speedometer_/,
  loadline: /^loadline-?/,
  'web-power': /^web-power-?/,
  jetstream: /^jetstream_/,
  motionmark: /^motionmark_/,
};

const NATURAL_COLLATOR =
    new Intl.Collator('en', {numeric: true, sensitivity: 'base'});

/** Suite `{id, title}` that `bench` belongs to. */
export function suiteForBenchmark(bench: BenchmarkDescriptor|null):
    {id: string; title: string} {
  if (!bench) {
    return BENCHMARK_GROUP_SPECS[0];
  }
  return BENCHMARK_GROUP_SPECS.find((spec) => spec.matches(bench)) ??
      BENCHMARK_GROUP_SPECS[BENCHMARK_GROUP_SPECS.length - 1];
}

/**
 * The variants of `group` the picker offers at all. Suites with sole
 * benchmarks offer only those, plus the active one if it is another.
 */
function listedVariants(
    group: BenchmarkGroup, activeName: string): BenchmarkDescriptor[] {
  const soleNames = SOLE_BENCHMARKS[group.id];
  if (!soleNames) {
    return group.benchmarks;
  }
  const sole = group.benchmarks.filter(
      (bench) => soleNames.includes(bench.name) || bench.name === activeName);
  return sole.length === 0 ? group.benchmarks : sole;
}

/**
 * Benchmark that clicking `group`'s main button selects: `rememberedName` if
 * valid for the suite, else its primary recommended/latest release, or null
 * for the `Other` catch-all before any `Other` benchmark has been chosen.
 */
export function defaultSuiteVariant(
    group: BenchmarkGroup, rememberedName = ''): string|null {
  const listed = listedVariants(group, rememberedName);
  if (listed.length === 0) {
    return null;
  }
  if (rememberedName && listed.some((b) => b.name === rememberedName)) {
    return rememberedName;
  }
  if (group.id === 'other') {
    return null;
  }
  for (const name of RECOMMENDED_BENCHMARKS[group.id] ?? []) {
    if (listed.some((b) => b.name === name)) {
      return name;
    }
  }
  const stable = listed.filter((b) => !/(_main|-preview|-debug)$/.test(b.name));
  const pool = stable.length > 0 ? stable : listed;
  return pool[pool.length - 1].name;
}

export const WEB_POWER_BENCHMARK = 'web-power';
export const WEB_POWER_VERSION_FLAG = '--web-power-version';

const ALL_DIGITS_RE = /^\d+$/;

/** One selectable entry in a suite tab's variant popover. */
export interface SuiteVariantOption {
  /** Display name in the popover and tab tooltip (e.g. 'web-power-2.0'). */
  label: string;
  /** Real Crossbench benchmark name (e.g. 'web-power'). */
  benchmarkName: string;
  /** Selected `--web-power-version` value for version-backed Web Power rows. */
  version?: string;
  /** Optional menu item tooltip when the benchmark carries a summary. */
  title?: string;
}

function webPowerVersionFlag(bench: BenchmarkDescriptor|undefined):
    CliFlagDescriptor|undefined {
  if (!bench || bench.name !== WEB_POWER_BENCHMARK) {
    return undefined;
  }
  return bench.flags.find((f) => f.primaryFlag === WEB_POWER_VERSION_FLAG);
}

/** Whether `bench` exposes multiple Web Power versions in the suite picker. */
export function hasWebPowerVersionChoices(
    bench: BenchmarkDescriptor|undefined|null): boolean {
  return (webPowerVersionFlag(bench ?? undefined)?.choices?.length ?? 0) > 1;
}

/** Available `--web-power-version` choices in natural ascending order. */
function webPowerVersionChoices(bench: BenchmarkDescriptor|undefined):
    string[] {
  const choices = webPowerVersionFlag(bench)?.choices ?? [];
  return [...choices].sort(NATURAL_COLLATOR.compare);
}

/** Default `--web-power-version` from the catalog, or '' when absent. */
export function defaultWebPowerVersion(bench: BenchmarkDescriptor|undefined):
    string {
  const value = webPowerVersionFlag(bench)?.defaultValue;
  return value === null || value === undefined ? '' : String(value);
}

/**
 * Resolves `selectedVersion` against `bench`'s `--web-power-version` flag.
 * Matches `WebPowerVersion.parse`: exact choice wins; all-digit strings expand
 * to the latest matching `A.x` choice; omitted values use `defaultValue`.
 */
export function resolveWebPowerVersion(
    bench: BenchmarkDescriptor|undefined,
    selectedVersion: string|undefined): string {
  const flag = webPowerVersionFlag(bench);
  if (!flag) {
    return '';
  }
  if (selectedVersion) {
    const choices = flag.choices ?? [];
    if (choices.includes(selectedVersion)) {
      return selectedVersion;
    }
    if (ALL_DIGITS_RE.test(selectedVersion)) {
      const majorPrefix = `${selectedVersion.replace(/^0+(?=\d)/, '')}.`;
      const matching = choices.filter((c) => c.startsWith(majorPrefix));
      if (matching.length > 0) {
        return matching.sort(NATURAL_COLLATOR.compare)[matching.length - 1];
      }
    }
    return selectedVersion;
  }
  return defaultWebPowerVersion(bench);
}

/**
 * Whether `value` selects one of `bench`'s `--web-power-version` choices
 * (empty string denotes the default; all-digit shorthand resolves first).
 */
export function isSelectableWebPowerVersion(
    bench: BenchmarkDescriptor|undefined|null, value: unknown): boolean {
  const choices = webPowerVersionFlag(bench ?? undefined)?.choices ?? [];
  if (choices.length === 0 || typeof value !== 'string') {
    return false;
  }
  return value === '' ||
      choices.includes(resolveWebPowerVersion(bench ?? undefined, value));
}

/**
 * Display name of `bench` as a picker variant or result batch (e.g.
 * 'web-power-2.0' when Web Power offers multiple versions, else `bench.name`).
 */
export function formatBenchmarkVariantName(
    bench: BenchmarkDescriptor|undefined|null,
    selectedVersion?: string): string {
  if (!bench) {
    return '';
  }
  if (hasWebPowerVersionChoices(bench)) {
    const version = resolveWebPowerVersion(bench, selectedVersion);
    return version ? `${bench.name}-${version}` : bench.name;
  }
  return bench.name;
}

function expandBenchmarkOptions(benchmarks: readonly BenchmarkDescriptor[]):
    SuiteVariantOption[] {
  const options: SuiteVariantOption[] = [];
  for (const bench of benchmarks) {
    const title = bench.summary && bench.summary !== bench.name ?
        bench.summary :
        undefined;
    if (hasWebPowerVersionChoices(bench)) {
      for (const version of webPowerVersionChoices(bench)) {
        options.push({
          label: `${bench.name}-${version}`,
          benchmarkName: bench.name,
          version,
          title,
        });
      }
      continue;
    }
    options.push({label: bench.name, benchmarkName: bench.name, title});
  }
  return options;
}

/**
 * The variant entries shown in `group`'s popover. When `web-power` declares
 * multiple `--web-power-version` choices, each version appears as its own row.
 */
export function suiteVariantOptions(
    group: BenchmarkGroup, activeName: string): SuiteVariantOption[] {
  return expandBenchmarkOptions(listedVariants(group, activeName));
}

/**
 * All variant labels across `benchmarks` in tab-then-popover order, used to
 * pick the slide direction when switching variants.
 */
export function allVariantLabelsInOrder(
    benchmarks: ReadonlyArray<BenchmarkDescriptor>): string[] {
  return groupBenchmarks(benchmarks)
      .flatMap((group) => expandBenchmarkOptions(group.benchmarks))
      .map((option) => option.label);
}

/** Short inline badge text for `benchmarkName` inside `groupId`'s button. */
export function variantSubLabel(
    groupId: string, benchmarkName: string, bench?: BenchmarkDescriptor,
    selectedVersion?: string): string {
  if (groupId === 'web-power' && benchmarkName === WEB_POWER_BENCHMARK) {
    return resolveWebPowerVersion(bench, selectedVersion);
  }
  const prefix = SUITE_NAME_PREFIXES[groupId];
  return prefix ? benchmarkName.replace(prefix, '') : benchmarkName;
}

/**
 * Buckets every benchmark into its suite group, in the display order of the
 * suite specs (`Other` last), dropping empty groups.
 */
export function groupBenchmarks(benchmarks: ReadonlyArray<BenchmarkDescriptor>):
    BenchmarkGroup[] {
  const groups: BenchmarkGroup[] =
      BENCHMARK_GROUP_SPECS.map((spec) => ({
                                  id: spec.id,
                                  title: spec.title,
                                  description: spec.description,
                                  benchmarks: [],
                                }));
  for (const bench of benchmarks) {
    const group =
        groups[BENCHMARK_GROUP_SPECS.findIndex((spec) => spec.matches(bench))];
    group.benchmarks.push(bench);
  }
  for (const group of groups) {
    group.benchmarks.sort((a, b) => NATURAL_COLLATOR.compare(a.name, b.name));
  }
  return groups.filter((group) => group.benchmarks.length > 0);
}
