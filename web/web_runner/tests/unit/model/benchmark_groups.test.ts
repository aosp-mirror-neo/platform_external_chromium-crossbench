// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {groupBenchmarks} from '../../../src/model/benchmark_groups';
import {makeBenchmarkDescriptor} from '../../support/app_harness';

const makeBenchmark = (name: string) => makeBenchmarkDescriptor(name);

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
