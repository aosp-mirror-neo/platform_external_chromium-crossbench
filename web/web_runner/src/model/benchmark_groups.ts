// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * How the benchmark picker arranges the catalog: which suite a benchmark
 * belongs to, the order of the suites, and which variants are listed.
 */

import {type BenchmarkDescriptor} from './catalog';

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
export function listedVariants(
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

/** Short inline badge text for `benchmarkName` inside `groupId`'s button. */
export function variantSubLabel(
    groupId: string, benchmarkName: string): string {
  if (groupId === 'web-power' && benchmarkName === 'web-power') {
    // TODO: Read Web Power's version programmatically via cli_catalog.py
    // (from crossbench.benchmarks.web_power.base.VERSION_STRING).
    return '1.1';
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
