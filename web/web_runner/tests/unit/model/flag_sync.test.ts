// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {type BenchmarkDescriptor} from '../../../src/model/catalog';
import {adoptBareOptionalFlags, isOptionalFlagOn, parseCommandLineToState, type RunnerCommandState, serializeStateToCommandLine, serializeStateToTokens, tokenizeCommandLine} from '../../../src/model/flag_sync';
import {makeBenchmarkDescriptor, makeFlag} from '../../support/app_harness';

describe('Two-Way CLI Flag Sync', () => {
  const mockBenchmarks: BenchmarkDescriptor[] = [
    {
      name: 'web-power',
      aliases: ['wp'],
      summary: 'Web Power benchmark',
      family: 'web-power',
      stories: ['ajnews', 'cnn', 'msn', 'youtube'],
      defaultStories: ['ajnews', 'cnn', 'msn'],
      archives: [],
      defaultUploadBucket: 'gs://web-power-crossbench-export/',
      defaultRepetitions: 5,
      flags: [
        {
          primaryFlag: '--repeat',
          flags: ['-r', '--repeat'],
          dest: 'repeat',
          group: 'Runner',
          kind: 'number',
          help: 'Number of repetitions',
          defaultValue: 5,
        },
        {
          primaryFlag: '--fast',
          flags: ['--fast'],
          dest: 'fast',
          group: 'Runner',
          kind: 'boolean',
          help: 'Fast mode',
          defaultValue: false,
          booleanTarget: true,
        },
        {
          primaryFlag: '--symlinks',
          flags: ['--symlinks', '--no-symlinks'],
          dest: 'create_symlinks',
          group: 'Runner',
          kind: 'boolean',
          help: 'Create symlinks',
          defaultValue: true,
          booleanTarget: true,
        },
        {
          primaryFlag: '--allow-build-type',
          flags: ['--allow-build-type'],
          dest: 'allowed_build_types',
          group: 'Benchmark',
          kind: 'string',
          help: 'Allowed Android build types',
          defaultValue: 'user',
        },
        {
          primaryFlag: '--probe',
          flags: ['-P', '--probe'],
          dest: 'probe',
          group: 'Probes',
          kind: 'multi',
          help: 'Attach probes',
          defaultValue: null,
        },
      ],
    },
  ];

  it('strips cb.py and python prefixes when tokenizing', () => {
    expect(tokenizeCommandLine('vpython3 ./cb.py web-power --fast')).toEqual([
      'web-power', '--fast'
    ]);
    expect(tokenizeCommandLine('./cb.py loadline2-phone --repeat 10')).toEqual([
      'loadline2-phone', '--repeat', '10'
    ]);
  });

  it('round-trips visual state and raw extra flags cleanly', () => {
    const cmd = 'wp --browser cdp:chrome-canary -r 3 --fast --no-symlinks ' +
        '--allow-build-type=user,userdebug -P perfetto -P video ' +
        '--custom-flag=1';
    const state =
        parseCommandLineToState(cmd, mockBenchmarks, mockBenchmarks[0]);

    expect(state.benchmarkName).toBe('web-power');
    expect(state.browser).toBe('cdp:chrome-canary');
    expect(state.flagValues['--repeat']).toBe('3');
    expect(state.flagValues['--fast']).toBe(true);
    expect(state.flagValues['--symlinks']).toBe(false);
    expect(state.flagValues['--allow-build-type']).toBe('user,userdebug');
    expect(state.flagValues['--probe']).toEqual(['perfetto', 'video']);
    expect(state.extraTokens).toEqual(['--custom-flag=1']);

    const tokens = serializeStateToTokens(state, mockBenchmarks[0]);
    expect(tokens).toEqual([
      'web-power',
      '--browser',
      'cdp:chrome-canary',
      '--repeat=3',
      '--fast',
      '--no-symlinks',
      '--allow-build-type=user,userdebug',
      '--probe=perfetto',
      '--probe=video',
      '--custom-flag=1',
    ]);

    const serialized = serializeStateToCommandLine(state, mockBenchmarks[0]);
    expect(serialized).toContain('web-power --browser cdp:chrome-canary');
  });
});

// --fast as Crossbench defines it: usable bare, or with one of its modes.
const BENCHMARK: BenchmarkDescriptor = makeBenchmarkDescriptor('web-power', {
  stories: ['idle-cnn'],
  defaultStories: ['idle-cnn'],
  defaultRepetitions: 5,
  flags: [
    makeFlag('--fast', {
      kind: 'choice',
      choices: ['throw', 'prompt', 'warn', 'skip', 'strict'],
      optionalValue: true,
      constValue: 'warn',
    }),
    makeFlag('--upload-results', {optionalValue: true, constValue: null}),
    makeFlag('--repeat', {kind: 'number', defaultValue: 5}),
  ],
});

const parse = (command: string) =>
    parseCommandLineToState(command, [BENCHMARK], BENCHMARK);

describe('Flags with an optional value', () => {
  it('reads a bare flag as switched on, not as an unknown token', () => {
    const state = parse('web-power --browser cdp:chrome --fast');
    expect(state.flagValues['--fast']).toBe(true);
    expect(state.extraTokens).toEqual([]);
    expect(serializeStateToCommandLine(state, BENCHMARK))
        .toBe('web-power --browser cdp:chrome --fast');
  });

  it('stays bare when followed by another flag', () => {
    const state = parse('web-power --fast --repeat 3');
    expect(state.flagValues['--fast']).toBe(true);
    expect(state.flagValues['--repeat']).toBe('3');
  });

  it('reads a value given inline or as the next token', () => {
    expect(parse('web-power --fast=strict').flagValues['--fast'])
        .toBe('strict');
    expect(parse('web-power --fast skip').flagValues['--fast']).toBe('skip');
    expect(
        serializeStateToCommandLine(parse('web-power --fast skip'), BENCHMARK))
        .toBe('web-power --fast=skip');
  });

  it('does not swallow a following token that is not one of its values', () => {
    const state = parse('web-power --fast something-else');
    expect(state.flagValues['--fast']).toBe(true);
    expect(state.extraTokens).toEqual(['something-else']);
  });

  it('takes any next token as the value when there are no choices', () => {
    expect(parse('web-power --upload-results gs://bucket/dir')
               .flagValues['--upload-results'])
        .toBe('gs://bucket/dir');
    expect(parse('web-power --upload-results').flagValues['--upload-results'])
        .toBe(true);
  });

  it('counts bare and valued forms as on', () => {
    expect(isOptionalFlagOn(true)).toBe(true);
    expect(isOptionalFlagOn('strict')).toBe(true);
    expect(isOptionalFlagOn(undefined)).toBe(false);
    expect(isOptionalFlagOn(false)).toBe(false);
    expect(isOptionalFlagOn('')).toBe(false);
  });

  it('adopts bare flags that were stored as unknown tokens', () => {
    const state: RunnerCommandState = {
      benchmarkName: 'web-power',
      browser: 'cdp:chrome',
      flagValues: {},
      extraTokens: ['--fast', '--mystery'],
    };
    adoptBareOptionalFlags(state, BENCHMARK);
    expect(state.flagValues['--fast']).toBe(true);
    expect(state.extraTokens).toEqual(['--mystery']);

    // An explicit value is not overwritten, and the duplicate is dropped.
    const valued: RunnerCommandState = {
      benchmarkName: 'web-power',
      browser: 'cdp:chrome',
      flagValues: {'--fast': 'strict'},
      extraTokens: ['--fast'],
    };
    adoptBareOptionalFlags(valued, BENCHMARK);
    expect(valued.flagValues['--fast']).toBe('strict');
    expect(valued.extraTokens).toEqual([]);
  });
});
