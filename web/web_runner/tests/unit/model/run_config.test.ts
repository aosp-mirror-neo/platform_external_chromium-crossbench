// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// The model must work where there is no page at all.
// @vitest-environment node

import {beforeEach, describe, expect, it} from 'vitest';

import {cliGsArchives} from '../../../src/model/archive_selection';
import {type BenchmarkDescriptor} from '../../../src/model/catalog';
import {CONFIG_STORAGE_KEY, type ConfigStorage} from '../../../src/model/config_store';
import {type RunConfigChange, RunConfigModel} from '../../../src/model/run_config';
import {makeBenchmarkDescriptor, makeFlag} from '../../support/app_harness';

const makeBenchmark = (name: string) => makeBenchmarkDescriptor(name);

class FakeStorage implements ConfigStorage {
  readonly items = new Map<string, string>();

  getItem(key: string): string|null {
    return this.items.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.items.set(key, value);
  }

  stored(): {lastBenchmark: string, benchmarks: Record<string, unknown>} {
    return JSON.parse(this.items.get(CONFIG_STORAGE_KEY)!);
  }
}

let storage: FakeStorage;

beforeEach(() => {
  storage = new FakeStorage();
});

function modelWith(benchmarks: BenchmarkDescriptor[]): RunConfigModel {
  const model = new RunConfigModel(storage);
  model.setCatalog(benchmarks);
  return model;
}

describe('RunConfigModel without a page', () => {
  it('runs where document and window do not exist', () => {
    expect(typeof document).toBe('undefined');
    expect(typeof window).toBe('undefined');
    const model = modelWith([makeBenchmark('loadline2-phone')]);
    expect(model.getBenchmarkArgs()).toEqual([
      'loadline2-phone',
      '--browser',
      'cdp:chrome',
    ]);
  });

  it('remembers nothing without storage', () => {
    const model = new RunConfigModel(null);
    model.setCatalog([makeBenchmark('loadline2-phone')]);
    model.applyCommandLine('loadline2-phone --browser cdp:chrome-dev --x');
    expect(model.getState().browser).toBe('cdp:chrome-dev');

    const next = new RunConfigModel(null);
    next.setCatalog([makeBenchmark('loadline2-phone')]);
    expect(next.getState().browser).toBe('cdp:chrome');
  });
});

describe('RunConfigModel subscribers', () => {
  it('are told of each change, and whether the benchmark changed', () => {
    const model = new RunConfigModel(storage);
    const changes: RunConfigChange[] = [];
    const unsubscribe = model.subscribe((change) => changes.push(change));

    model.setCatalog(['loadline2-phone', 'web-power'].map(makeBenchmark));
    model.selectBenchmark('web-power');
    model.setFlagValue('--repeat', '3');
    model.setBrowser('cdp:chrome-dev', 'installed', '');
    model.applyCommandLine('web-power --browser cdp:chrome');
    model.applyCommandLine('loadline2-phone --browser cdp:chrome');
    model.resetToDefaults();
    expect(changes.map((change) => change.benchmarkChanged)).toEqual([
      true,
      true,
      false,
      false,
      false,
      true,
      false,
    ]);

    unsubscribe();
    model.setFlagValue('--repeat', '4');
    expect(changes).toHaveLength(7);
  });

  it('see the new state when they are called', () => {
    const model =
        modelWith(['loadline2-phone', 'web-power'].map(makeBenchmark));
    const seen: string[] = [];
    model.subscribe(() => seen.push(model.getCommandLine()));
    model.selectBenchmark('web-power');
    expect(seen).toEqual(
        ['web-power --browser cdp:chrome --env-validation=warn']);
  });
});

describe('RunConfigModel command line', () => {
  it('syncs two-way with an edited command line', () => {
    const model = modelWith([
      makeBenchmarkDescriptor('loadline2-phone', {
        stories: ['amazon', 'cnn', 'wikipedia'],
        defaultStories: ['amazon', 'cnn', 'wikipedia'],
        archives: [{
          url: 'gs://chrome-partner-loadline/archive_phone_20260331.wprgo',
          label: 'phone',
        }],
        defaultRepetitions: 50,
        flags: [
          makeFlag('--repeat', {kind: 'number', defaultValue: 50}),
          makeFlag('--stories', {group: 'Stories'}),
        ],
      }),
      makeBenchmarkDescriptor('web-power', {
        stories: ['ajnews', 'cnn', 'msn'],
        defaultStories: ['ajnews', 'cnn', 'msn'],
        defaultUploadBucket: 'gs://web-power-crossbench-export/',
        defaultRepetitions: 5,
        flags: [
          makeFlag('--allow-build-type', {
            group: 'Benchmark',
            defaultValue: 'user',
          }),
          makeFlag('--env-validation', {
            group: 'Environment',
            kind: 'choice',
            choices: ['prompt', 'warn', 'skip', 'throw'],
            defaultValue: 'prompt',
          }),
        ],
      }),
    ]);

    model.selectBenchmark('web-power');
    expect(model.getCommandLine()).toContain('web-power');
    expect(model.getCommandLine()).toContain('--env-validation=warn');

    model.applyCommandLine(
        'web-power --browser cdp:chrome-dev --allow-build-type=* --extra');
    expect(model.getBenchmarkArgs()).toEqual([
      'web-power',
      '--browser',
      'cdp:chrome-dev',
      '--allow-build-type=*',
      '--extra',
    ]);
  });

  it('replaces the browser for one call only', () => {
    const model = modelWith([makeBenchmark('loadline2-phone')]);
    expect(model.getBenchmarkArgs('cdp:chrome-beta-m158')).toEqual([
      'loadline2-phone',
      '--browser',
      'cdp:chrome-beta-m158',
    ]);
    expect(model.getState().browser).toBe('cdp:chrome');
  });

  it('lists the archives of the selected stories and of the flags', () => {
    const archive = (label: string) =>
        ({url: `gs://bucket/${label}.wprgo`, label, stories: [label]});
    const model = modelWith([makeBenchmarkDescriptor('loadline2-phone', {
      stories: ['a', 'b'],
      defaultStories: ['a'],
      archives: [archive('a'), archive('b')],
      flags: [makeFlag('--stories', {group: 'Stories'})],
    })]);
    const urls = () => model.getRequiredArchives().map((a) => a.url);

    expect(urls()).toEqual(['gs://bucket/a.wprgo']);
    model.selectAllStories();
    expect(urls()).toEqual(['gs://bucket/a.wprgo', 'gs://bucket/b.wprgo']);
    model.applyCommandLine(
        'loadline2-phone --stories=b --network=gs://other/extra.wprgo');
    expect(urls()).toEqual(['gs://bucket/b.wprgo', 'gs://other/extra.wprgo']);

    model.applyCommandLine('loadline2-phone --network=live');
    expect(urls()).toEqual([]);
    model.applyCommandLine('loadline2-phone --network live');
    expect(urls()).toEqual([]);
    model.applyCommandLine('loadline2-phone --network=\'{"type":"live"}\'');
    expect(urls()).toEqual([]);
    model.applyCommandLine('loadline2-phone --network=default');
    expect(urls()).toEqual(['gs://bucket/a.wprgo']);
  });

  it('skips benchmark archives when --network is set to live via flagValues',
     () => {
       const model = modelWith([makeBenchmarkDescriptor('loadline2-phone', {
         archives: [{url: 'gs://bucket/a.wprgo', label: 'a'}],
         flags: [makeFlag('--network', {group: 'Network'})],
       })]);
       model.setFlagValue('--network', 'live');
       expect(model.getRequiredArchives()).toEqual([]);
       model.setFlagValue('--network', undefined);
       expect(model.getRequiredArchives().map((a) => a.url)).toEqual([
         'gs://bucket/a.wprgo',
       ]);
     });
});

describe('RunConfigModel benchmark defaults', () => {
  it('defaults environment validation to warn where the flag exists', () => {
    const bench = makeBenchmarkDescriptor('loadline2-phone', {
      flags: [makeFlag('--env-validation', {
        group: 'Environment',
        kind: 'choice',
        choices: ['prompt', 'warn', 'skip', 'throw'],
        defaultValue: 'prompt',
      })],
    });
    expect(modelWith([bench]).getBenchmarkArgs()).toEqual([
      'loadline2-phone',
      '--browser',
      'cdp:chrome',
      '--env-validation=warn',
    ]);
  });

  it('defaults a benchmark with a recording to replaying it', () => {
    const speedometer = makeBenchmarkDescriptor('speedometer_3.1', {
      hostedUrlFlag: '--live',
      flags: [
        makeFlag('--live', {
          group: 'Stories',
          kind: 'boolean',
          booleanTarget: true,
        }),
        makeFlag('--network', {group: 'Network'}),
      ],
    });
    const model = modelWith([makeBenchmark('loadline2-phone'), speedometer]);
    model.selectBenchmark('speedometer_3.1');

    const args = model.getBenchmarkArgs();
    expect(args).not.toContain('--live');
    const network = args.find((arg) => arg.startsWith('--network='));
    expect(JSON.parse(network!.slice('--network='.length))).toEqual({
      type: 'wpr',
      url: 'gs://chrome-partner-loadline/' +
          'archive_speedometer_3.1_20261113.wprgo',
      persist_server: true,
      run_on_device: true,
    });
    // The recording is picked up for caching like any archive on the CLI.
    expect(cliGsArchives(args).map((archive) => archive.url)).toEqual([
      'gs://chrome-partner-loadline/archive_speedometer_3.1_20261113.wprgo',
    ]);
    expect(model.getRequiredArchives().map((archive) => archive.url)).toEqual([
      'gs://chrome-partner-loadline/archive_speedometer_3.1_20261113.wprgo',
    ]);
  });

  it('defaults press benchmarks to their hosted URL flag', () => {
    const speedometer = makeBenchmarkDescriptor('speedometer_3.1', {
      hostedUrlFlag: '--live',
      flags: [
        makeFlag('--live', {
          flags: ['--live', '--live-url', '--browser-ben', '--browserben'],
          group: 'Stories',
          kind: 'boolean',
          booleanTarget: true,
        }),
        makeFlag('--official', {
          flags: ['--official', '--official-url'],
          group: 'Stories',
          kind: 'boolean',
          booleanTarget: true,
        }),
      ],
    });
    const model = modelWith([makeBenchmark('loadline2-phone'), speedometer]);

    // Benchmarks without a hosted URL flag get no extra defaults.
    expect(model.getBenchmarkArgs()).toEqual([
      'loadline2-phone',
      '--browser',
      'cdp:chrome',
    ]);

    model.selectBenchmark('speedometer_3.1');
    expect(model.getBenchmarkArgs()).toEqual([
      'speedometer_3.1',
      '--browser',
      'cdp:chrome',
      '--live',
    ]);

    // Any alias of a const flag maps back onto the same toggle.
    model.applyCommandLine(
        'speedometer_3.1 --browser cdp:chrome --official-url');
    expect(model.getState().flagValues).toEqual({'--official': true});
  });

  it('prefers LoadLine 2, then Web Power, then the first benchmark', () => {
    const active = (names: string[]) =>
        modelWith(names.map(makeBenchmark)).getState().benchmarkName;
    expect(active(['web-power', 'loadline2-phone'])).toBe('loadline2-phone');
    expect(active(['jetstream_3.0', 'web-power'])).toBe('web-power');
    storage = new FakeStorage();
    expect(active(['jetstream_3.0', 'motionmark_1.3'])).toBe('jetstream_3.0');
  });
});

describe('RunConfigModel remembered configuration', () => {
  const liveFlag = makeFlag('--live', {
    flags: ['--live', '--live-url'],
    group: 'Stories',
    kind: 'boolean',
    booleanTarget: true,
  });
  const repeatFlag = makeFlag('--repeat', {kind: 'number', defaultValue: 1});
  const catalog = (): BenchmarkDescriptor[] =>
      [makeBenchmarkDescriptor('loadline2-phone', {flags: [repeatFlag]}),
       makeBenchmarkDescriptor('speedometer_3.1', {
         hostedUrlFlag: '--live',
         flags: [liveFlag, repeatFlag],
       }),
  ];

  // Simulates a page load: a fresh model reading the same storage.
  const loadPage = (benchmarks = catalog()) => modelWith(benchmarks);

  it('restores the last benchmark, browser and flags on the next visit', () => {
    const first = loadPage();
    first.selectBenchmark('speedometer_3.1');
    first.applyCommandLine(
        'speedometer_3.1 --browser cdp:chrome-dev --live --repeat 7 ' +
        '--custom');

    const second = loadPage();
    expect(second.getState()).toEqual({
      benchmarkName: 'speedometer_3.1',
      browser: 'cdp:chrome-dev',
      flagValues: {'--live': true, '--repeat': '7'},
      extraTokens: ['--custom'],
    });
    expect(second.getBenchmarkArgs()).toEqual([
      'speedometer_3.1',
      '--browser',
      'cdp:chrome-dev',
      '--live',
      '--repeat=7',
      '--custom',
    ]);
  });

  it('starts each visit on the installed browser of the last channel', () => {
    for (const spec of ['cdp:chrome-latest-beta', 'cdp:chrome-beta-m156']) {
      const first = loadPage();
      first.applyCommandLine(`loadline2-phone --browser ${spec}`);
      expect(first.getState().browser).toBe('cdp:chrome-beta');
      expect(first.getBrowserVersionMode()).toBe('installed');

      const next = loadPage();
      expect(next.getState().browser).toBe('cdp:chrome-beta');
      expect(next.getBrowserVersionMode()).toBe('installed');
    }
  });

  it('remembers flags per benchmark when switching between them', () => {
    const model = loadPage();
    model.applyCommandLine('loadline2-phone --browser cdp:chrome --repeat 3');
    model.selectBenchmark('speedometer_3.1');
    // Speedometer was never configured, so it gets its defaults.
    expect(model.getState().flagValues).toEqual({'--live': true});

    model.selectBenchmark('loadline2-phone');
    expect(model.getState().flagValues).toEqual({'--repeat': '3'});
  });

  it('remembers each variant of a suite separately', () => {
    const variants = ['loadline-phone', 'loadline-tablet', 'loadline2-phone'];
    const model = loadPage(variants.map(
        (name) => makeBenchmarkDescriptor(name, {flags: [repeatFlag]})));
    model.selectBenchmark('loadline-phone');
    model.applyCommandLine('loadline-phone --browser cdp:chrome --repeat 3');
    model.selectBenchmark('loadline-tablet');
    expect(model.getState().flagValues).toEqual({});
    model.applyCommandLine('loadline-tablet --browser cdp:chrome --repeat 5');
    model.selectBenchmark('loadline2-phone');
    expect(model.getState().flagValues).toEqual({});

    expect(Object.keys(storage.stored().benchmarks).sort()).toEqual([
      'loadline-phone', 'loadline-tablet'
    ]);
    model.selectBenchmark('loadline-phone');
    expect(model.getState().flagValues).toEqual({'--repeat': '3'});
    model.selectBenchmark('loadline-tablet');
    expect(model.getState().flagValues).toEqual({'--repeat': '5'});
  });

  it('counts as modified only what differs from the benchmark defaults', () => {
    const modified = (model: RunConfigModel) => [...model.getModifiedFlags()];
    const model = loadPage();
    model.selectBenchmark('speedometer_3.1');
    // The benchmark's own default, --live, is not a modification.
    expect(model.getState().flagValues).toEqual({'--live': true});
    expect(modified(model)).toEqual([]);
    expect(model.canResetToDefaults()).toBe(false);

    model.applyCommandLine(
        'speedometer_3.1 --browser cdp:chrome --live --repeat 7');
    expect(modified(model)).toEqual(['--repeat']);
    expect(model.canResetToDefaults()).toBe(true);

    // Removing a default is a modification too.
    model.applyCommandLine('speedometer_3.1 --browser cdp:chrome');
    expect(modified(model)).toEqual(['--live']);

    // Another benchmark is judged against its own defaults.
    model.selectBenchmark('loadline2-phone');
    expect(modified(model)).toEqual([]);
    model.selectBenchmark('speedometer_3.1');
    expect(modified(model)).toEqual(['--live']);
  });

  it('remembers that a default flag was deliberately removed', () => {
    const first = loadPage();
    first.selectBenchmark('speedometer_3.1');
    first.applyCommandLine('speedometer_3.1 --browser cdp:chrome');

    expect(loadPage().getState().flagValues).toEqual({});
  });

  it('stores nothing for a benchmark left at its defaults', () => {
    const model = loadPage();
    model.selectBenchmark('speedometer_3.1');

    expect(storage.stored().lastBenchmark).toBe('speedometer_3.1');
    expect(storage.stored().benchmarks).toEqual({});
  });

  it('resets a benchmark back to its defaults', () => {
    const model = loadPage();
    model.selectBenchmark('speedometer_3.1');
    model.applyCommandLine(
        'speedometer_3.1 --browser cdp:chrome --repeat 9 --extra');

    model.resetToDefaults();

    expect(model.getState().flagValues).toEqual({'--live': true});
    expect(model.getState().extraTokens).toEqual([]);
    expect(loadPage().getState().flagValues).toEqual({'--live': true});
  });

  it('drops remembered flags that the benchmark no longer has', () => {
    const first = loadPage();
    first.applyCommandLine('loadline2-phone --browser cdp:chrome --repeat 3');
    expect(first.getState().flagValues).toEqual({'--repeat': '3'});

    // After an update, loadline2-phone only has a --fast flag.
    const fastFlag = {...repeatFlag, primaryFlag: '--fast', flags: ['--fast']};
    const updated = [{...makeBenchmark('loadline2-phone'), flags: [fastFlag]}];
    expect(loadPage(updated).getState().flagValues).toEqual({});
  });

  it('ignores a remembered benchmark that no longer exists', () => {
    storage.setItem(
        CONFIG_STORAGE_KEY,
        JSON.stringify({lastBenchmark: 'gone', browser: '', benchmarks: {}}));
    expect(loadPage().getState().benchmarkName).toBe('loadline2-phone');
  });

  it('ignores corrupt stored data', () => {
    storage.setItem(CONFIG_STORAGE_KEY, '{not json');
    expect(loadPage().getState().benchmarkName).toBe('loadline2-phone');
  });

  it('does not overwrite the saved configuration before restoring it', () => {
    const first = loadPage();
    first.selectBenchmark('speedometer_3.1');

    // Changes before a non-empty catalog arrives must not clobber storage.
    const second = new RunConfigModel(storage);
    second.setCatalog([]);
    second.setCatalog(catalog());
    expect(second.getState().benchmarkName).toBe('speedometer_3.1');
  });

  it('repairs bare optional flags stored as unknown tokens', () => {
    storage.setItem(CONFIG_STORAGE_KEY, JSON.stringify({
      lastBenchmark: 'web-power',
      browser: 'cdp:chrome',
      benchmarks: {'web-power': {flagValues: {}, extraTokens: ['--fast']}},
    }));
    const model = modelWith([makeBenchmarkDescriptor('web-power', {
      flags: [makeFlag('--fast', {optionalValue: true, constValue: 'warn'})],
    })]);
    expect(model.getState().flagValues).toEqual({'--fast': true});
    expect(model.getState().extraTokens).toEqual([]);
  });
});

describe('RunConfigModel browser', () => {
  const model = () => modelWith([makeBenchmark('loadline2-phone')]);

  const BROWSERS = [
    'cdp:chrome',
    'cdp:chrome-beta',
    'cdp:chrome-dev',
    'cdp:chrome-canary',
    'cdp:chromium',
  ];

  it('asks before runs on every browser', () => {
    const config = model();
    for (const browser of BROWSERS) {
      config.setBrowser(browser, 'installed', '');
      expect(config.needsRunConfirmation(), browser).toBe(true);
    }
  });

  it('stops asking on every browser once told to on one', () => {
    const config = model();
    config.setBrowser('cdp:chrome-canary', 'installed', '');
    config.stopAskingBeforeRuns();

    // The answer holds for the other browsers, and across page loads.
    for (const asked of [config, model()]) {
      for (const browser of BROWSERS) {
        asked.setBrowser(browser, 'installed', '');
        expect(asked.needsRunConfirmation(), browser).toBe(false);
      }
    }
  });

  it('clamps latest and specific browser requests to the installed channel',
     () => {
       const config = model();
       const spec = () => config.getState().browser;

       expect(config.getBrowserVersionMode()).toBe('installed');
       config.setBrowser('cdp:chrome', 'latest', '');
       expect(spec()).toBe('cdp:chrome');
       expect(config.getBrowserVersionMode()).toBe('installed');

       config.setBrowser('cdp:chrome-beta', 'specific', '156');
       expect(spec()).toBe('cdp:chrome-beta');
       expect(config.getBrowserVersionMode()).toBe('installed');

       config.setBrowser('cdp:chrome-beta', 'installed', '156');
       expect(spec()).toBe('cdp:chrome-beta');
       expect(config.getBrowserVersionMode()).toBe('installed');
     });

  it('normalizes versioned browser specs typed in the command line', () => {
    const config = model();
    config.applyCommandLine('loadline2-phone --browser cdp:chrome-beta-m156');
    expect(config.getState().browser).toBe('cdp:chrome-beta');
    expect(config.getBrowserVersionMode()).toBe('installed');

    config.applyCommandLine(
        'loadline2-phone --browser cdp:chrome-latest-canary');
    expect(config.getState().browser).toBe('cdp:chrome-canary');
    expect(config.getBrowserVersionMode()).toBe('installed');
  });

  it('runs browsers that cannot be downloaded as installed', () => {
    const config = model();
    config.setBrowser('cdp:chromium', 'specific', 'm156');
    expect(config.getState().browser).toBe('cdp:chromium');
    expect(config.getBrowserVersionMode()).toBe('installed');

    config.setBrowser('cdp:chrome-canary', 'installed', '');
    expect(config.getBrowserVersionMode()).toBe('installed');
  });
});

describe('RunConfigModel stories', () => {
  const STORIES = ['a', 'b', 'c', 'd'];
  const DEFAULTS = ['a', 'c'];
  const storyBenchmark = (name: string, stories = STORIES) =>
      makeBenchmarkDescriptor(name, {
        stories,
        defaultStories: stories.length > 0 ? DEFAULTS : [],
        flags: [makeFlag('--stories', {
          group: 'Stories',
          defaultValue: 'default',
        })],
      });
  const storiesFlag = (model: RunConfigModel) =>
      model.getState().flagValues['--stories'];
  const selected =
      (model: RunConfigModel) => [...model.getStoryChoice()!.selected];

  it('starts from the default set and toggles stories', () => {
    const model = modelWith([storyBenchmark('speedometer_3.1')]);
    expect(selected(model)).toEqual(DEFAULTS);
    expect(model.getStoryChoice()!.selection.kind).toBe('default');
    expect(storiesFlag(model)).toBeUndefined();

    model.toggleStory('b');
    expect(storiesFlag(model)).toBe('a,b,c');
    expect(model.getBenchmarkArgs().join(' ')).toContain('a,b,c');

    // Removing the addition returns to the flag-less default.
    model.toggleStory('b');
    expect(storiesFlag(model)).toBeUndefined();
    expect(selected(model)).toEqual(DEFAULTS);
  });

  it('supports all, none and the default set', () => {
    const model = modelWith([storyBenchmark('speedometer_3.1')]);
    model.selectAllStories();
    expect(storiesFlag(model)).toBe('all');
    expect(selected(model)).toEqual(STORIES);

    model.selectStories(new Set());
    expect(storiesFlag(model)).toBeUndefined();
    expect(selected(model)).toEqual([]);
    expect(model.getStoryChoice()!.cleared).toBe(true);
    // Deselecting every story changes no flag, but can still be reset.
    expect(model.getModifiedFlags().size).toBe(0);
    expect(model.canResetToDefaults()).toBe(true);

    // From an empty selection a toggle runs only that story.
    model.toggleStory('d');
    expect(storiesFlag(model)).toBe('d');
    expect(model.getStoryChoice()!.cleared).toBe(false);

    model.selectDefaultStories();
    expect(storiesFlag(model)).toBeUndefined();
    expect(selected(model)).toEqual(DEFAULTS);
  });

  it('forgets a cleared selection on reset, on a typed command and on ' +
         'another benchmark',
     () => {
       const model = modelWith(
           [storyBenchmark('speedometer_3.1'), storyBenchmark('web-power')]);
       const clear = () => {
         model.selectStories(new Set());
         expect(model.getStoryChoice()!.cleared).toBe(true);
       };

       clear();
       model.resetToDefaults();
       expect(model.getStoryChoice()!.cleared).toBe(false);

       clear();
       model.applyCommandLine('speedometer_3.1 --browser cdp:chrome');
       expect(model.getStoryChoice()!.cleared).toBe(false);

       clear();
       model.selectBenchmark('web-power');
       expect(model.getStoryChoice()!.cleared).toBe(false);
       expect(selected(model)).toEqual(DEFAULTS);
     });

  it('has no story choice for a benchmark without a story list', () => {
    const model = modelWith([storyBenchmark('speedometer_3.1', [])]);
    expect(model.getStoryChoice()).toBeNull();
    model.selectAllStories();
    model.toggleStory('a');
    expect(storiesFlag(model)).toBeUndefined();
  });
});

describe('RunConfigModel Web Power version flags', () => {
  it('applies flag overrides atomically in selectBenchmark and reads active ' +
         'or remembered flags via getFlagValueForBenchmark',
     () => {
       const wp = makeBenchmarkDescriptor('web-power', {
         flags: [makeFlag('--web-power-version', {
           kind: 'choice',
           choices: ['1.1', '1.2', '2.0', '2.1'],
           defaultValue: '1.1',
         })],
       });
       const model = new RunConfigModel(null);
       model.setCatalog([makeBenchmark('loadline2-phone'), wp]);

       const changes: RunConfigChange[] = [];
       model.subscribe((change) => changes.push(change));
       model.selectBenchmark('web-power', {'--web-power-version': '2.1'});
       expect(changes).toEqual([{benchmarkChanged: true}]);
       expect(
           model.getFlagValueForBenchmark('web-power', '--web-power-version'))
           .toBe('2.1');
       expect(model.getFlagValueForBenchmark('web-power', '--missing'))
           .toBeUndefined();

       // Switching away preserves the remembered value for lookup.
       model.selectBenchmark('loadline2-phone');
       expect(
           model.getFlagValueForBenchmark('web-power', '--web-power-version'))
           .toBe('2.1');

       // Passing undefined clears the flag in one commit.
       changes.length = 0;
       model.selectBenchmark('web-power', {'--web-power-version': undefined});
       expect(changes).toEqual([{benchmarkChanged: true}]);
       expect(
           model.getFlagValueForBenchmark('web-power', '--web-power-version'))
           .toBeUndefined();
     });

  it('prunes saved --web-power-version when retired, malformed, or newly ' +
         'default, while leaving flagless catalogs untouched',
     () => {
       const storage = new FakeStorage();
       storage.setItem(CONFIG_STORAGE_KEY, JSON.stringify({
         lastBenchmark: 'loadline2-phone',
         browser: 'cdp:chrome',
         benchmarks: {
           'web-power': {
             flagValues:
                 {'--env-validation': 'warn', '--web-power-version': '2.0'},
             extraTokens: [],
           },
         },
       }));

       // Retired 2.0 is dropped for both inactive lookup and restore.
       const retiredCatalog = [
         makeBenchmark('loadline2-phone'),
         makeBenchmarkDescriptor('web-power', {
           flags: [makeFlag('--web-power-version', {
             kind: 'choice',
             choices: ['2.1', '3.0'],
             defaultValue: '2.1',
           })],
         }),
       ];
       const retired = new RunConfigModel(storage);
       retired.setCatalog(retiredCatalog);
       expect(
           retired.getFlagValueForBenchmark('web-power', '--web-power-version'))
           .toBeUndefined();
       retired.selectBenchmark('web-power');
       expect(retired.getState().flagValues['--web-power-version'])
           .toBeUndefined();

       // Saved 2.0 that becomes the sole default is also dropped.
       storage.setItem(CONFIG_STORAGE_KEY, JSON.stringify({
         lastBenchmark: 'web-power',
         browser: 'cdp:chrome',
         benchmarks: {
           'web-power': {
             flagValues:
                 {'--env-validation': 'warn', '--web-power-version': '2.0'},
             extraTokens: [],
           },
         },
       }));
       const soleDefault = new RunConfigModel(storage);
       soleDefault.setCatalog([makeBenchmarkDescriptor('web-power', {
         flags: [makeFlag('--web-power-version', {
           kind: 'choice',
           choices: ['2.0'],
           defaultValue: '2.0',
         })],
       })]);
       expect(soleDefault.getState().flagValues['--web-power-version'])
           .toBeUndefined();
       expect(soleDefault.getModifiedFlags().has('--web-power-version'))
           .toBe(false);

       // Flagless catalog leaves the saved value untouched.
       storage.setItem(CONFIG_STORAGE_KEY, JSON.stringify({
         lastBenchmark: 'loadline2-phone',
         browser: 'cdp:chrome',
         benchmarks: {
           'web-power': {
             flagValues: {'--web-power-version': '2.0'},
             extraTokens: [],
           },
         },
       }));
       const flagless = new RunConfigModel(storage);
       flagless.setCatalog(
           [makeBenchmark('loadline2-phone'), makeBenchmark('web-power')]);
       expect(flagless.getFlagValueForBenchmark(
                  'web-power', '--web-power-version'))
           .toBe('2.0');

       // Malformed (non-string) saved value and shorthand resolving to the new
       // default are both pruned.
       storage.setItem(CONFIG_STORAGE_KEY, JSON.stringify({
         lastBenchmark: 'web-power',
         browser: 'cdp:chrome',
         benchmarks: {
           'web-power': {
             flagValues:
                 {'--env-validation': 'warn', '--web-power-version': true},
             extraTokens: [],
           },
         },
       }));
       const multiV2 = [makeBenchmarkDescriptor('web-power', {
         flags: [makeFlag('--web-power-version', {
           kind: 'choice',
           choices: ['1.1', '2.0', '2.1'],
           defaultValue: '2.1',
         })],
       })];
       const malformed = new RunConfigModel(storage);
       malformed.setCatalog(multiV2);
       expect(malformed.getState().flagValues['--web-power-version'])
           .toBeUndefined();

       storage.setItem(CONFIG_STORAGE_KEY, JSON.stringify({
         lastBenchmark: 'web-power',
         browser: 'cdp:chrome',
         benchmarks: {
           'web-power': {
             flagValues:
                 {'--env-validation': 'warn', '--web-power-version': '2'},
             extraTokens: [],
           },
         },
       }));
       const shorthandDefault = new RunConfigModel(storage);
       shorthandDefault.setCatalog(multiV2);
       expect(shorthandDefault.getState().flagValues['--web-power-version'])
           .toBeUndefined();

       // Live CLI edits are never silently pruned while active.
       soleDefault.applyCommandLine(
           'web-power --browser cdp:chrome --web-power-version=9.9');
       expect(soleDefault.getState().flagValues['--web-power-version'])
           .toBe('9.9');
     });
});
