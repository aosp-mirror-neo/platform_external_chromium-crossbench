// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {allVariantLabelsInOrder, formatBenchmarkVariantName, groupBenchmarks, isSelectableWebPowerVersion, resolveWebPowerVersion, suiteVariantOptions} from '../../../src/model/benchmark_groups';
import {makeBenchmarkDescriptor, makeFlag} from '../../support/app_harness';

const makeBenchmark = (name: string) => makeBenchmarkDescriptor(name);

function makeWebPower(
    choices: string[] = ['1.1', '2.0'], defaultValue: string|null = '1.1') {
  return makeBenchmarkDescriptor('web-power', {
    flags: [makeFlag('--web-power-version', {
      group: 'Benchmark',
      kind: 'choice',
      choices,
      defaultValue,
    })],
  });
}

describe('groupBenchmarks', () => {
  it('groups every benchmark into exactly one suite card', () => {
    // Deliberately unsorted, to check the picker's own ordering.
    const names = [
      'webxprt5',
      'speedometer_3.1',
      'speedometer_main',
      'speedometer_2.10',
      'speedometer_2.9',
      'web-power-scroll',
      'web-power-idle',
      'loadline2-tablet',
      'motionmark_1.3',
      'loadline-phone',
      'powerline',
      'loading',
      'loadline2-phone',
      'jetstream_3.0',
    ];
    const catalog = names.map(makeBenchmark);

    const groups = groupBenchmarks(catalog);
    expect(groups.map((g) => [g.title, g.benchmarks.map((b) => b.name)]))
        .toEqual([
          [
            'Speedometer',
            [
              'speedometer_2.9',
              'speedometer_2.10',
              'speedometer_3.1',
              'speedometer_main',
            ],
          ],
          // LoadLine 1 and LoadLine 2 share one suite.
          [
            'LoadLine',
            ['loadline-phone', 'loadline2-phone', 'loadline2-tablet'],
          ],
          ['Web Power', ['web-power-idle', 'web-power-scroll']],
          ['JetStream', ['jetstream_3.0']],
          ['MotionMark', ['motionmark_1.3']],
          // The catch-all group always comes last. Powerline is a separate
          // benchmark, not a Web Power variant.
          ['Other', ['loading', 'powerline', 'webxprt5']],
        ]);
  });
});

describe('Web Power version resolution', () => {
  it('matches exact choices, expands all-digit majors, and falls back to ' +
         'default',
     () => {
       const multiMinor = makeWebPower(['1.2', '1.10', '2.0'], '1.2');
       expect(resolveWebPowerVersion(multiMinor, undefined)).toBe('1.2');
       expect(resolveWebPowerVersion(multiMinor, '2.0')).toBe('2.0');
       expect(resolveWebPowerVersion(multiMinor, '1')).toBe('1.10');
       expect(resolveWebPowerVersion(multiMinor, '02')).toBe('2.0');
       // Dotted strings are not prefix-expanded.
       expect(resolveWebPowerVersion(multiMinor, '1.1')).toBe('1.1');

       const withPatch = makeWebPower(['1.1', '1.1.2'], '1.1');
       expect(resolveWebPowerVersion(withPatch, '1.1')).toBe('1.1');

       expect(resolveWebPowerVersion(makeBenchmark('web-power'), undefined))
           .toBe('');
       expect(resolveWebPowerVersion(makeWebPower(['1.1'], null), undefined))
           .toBe('');
     });

  it('appends the resolved version only when multiple choices exist', () => {
    const multi = makeWebPower(['1.1', '2.0'], '1.1');
    expect(formatBenchmarkVariantName(multi, undefined)).toBe('web-power-1.1');
    expect(formatBenchmarkVariantName(multi, '2')).toBe('web-power-2.0');
    expect(formatBenchmarkVariantName(makeWebPower(['1.1'], '1.1'), '1.1'))
        .toBe('web-power');
    expect(formatBenchmarkVariantName(makeBenchmark('web-power'), '2.0'))
        .toBe('web-power');
    expect(formatBenchmarkVariantName(makeBenchmark('web-power-idle'), '2.0'))
        .toBe('web-power-idle');
    expect(formatBenchmarkVariantName(makeBenchmark('loadline2-phone'), '2.0'))
        .toBe('loadline2-phone');
  });

  it('sorts multi-digit version choices naturally in popover and slide order',
     () => {
       const wp = makeWebPower(['2.10', '1.10', '1.2', '2.1'], '1.2');
       const catalog = [makeBenchmark('loadline2-phone'), wp];
       const wpGroup =
           groupBenchmarks(catalog).find((g) => g.id === 'web-power')!;
       expect(suiteVariantOptions(wpGroup, 'web-power').map((o) => o.label))
           .toEqual([
             'web-power-1.2',
             'web-power-1.10',
             'web-power-2.1',
             'web-power-2.10',
           ]);
       expect(allVariantLabelsInOrder(catalog)).toEqual([
         'loadline2-phone',
         'web-power-1.2',
         'web-power-1.10',
         'web-power-2.1',
         'web-power-2.10',
       ]);
     });

  it('recognizes only selectable version choices and valid major shorthand',
     () => {
       const wp = makeWebPower(['1.1', '1.2', '2.0', '2.1'], '1.1');
       expect(isSelectableWebPowerVersion(wp, '')).toBe(true);
       expect(isSelectableWebPowerVersion(wp, '1.2')).toBe(true);
       expect(isSelectableWebPowerVersion(wp, '2.1')).toBe(true);
       expect(isSelectableWebPowerVersion(wp, '1')).toBe(true);
       expect(isSelectableWebPowerVersion(wp, '02')).toBe(true);
       expect(isSelectableWebPowerVersion(wp, '9.9')).toBe(false);
       expect(isSelectableWebPowerVersion(wp, '2.0.0')).toBe(false);
       expect(isSelectableWebPowerVersion(wp, ' 2.0 ')).toBe(false);
       expect(isSelectableWebPowerVersion(wp, '3')).toBe(false);
       expect(isSelectableWebPowerVersion(wp, true)).toBe(false);
       expect(isSelectableWebPowerVersion(makeBenchmark('web-power'), '1.1'))
           .toBe(false);
     });
});
