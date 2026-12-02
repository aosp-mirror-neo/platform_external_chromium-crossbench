// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {CONFIG_STORAGE_KEY, type ConfigStorage, emptySavedConfig, loadSavedConfig, sanitizeSavedConfig, saveConfig} from '../../../src/model/config_store';

class FakeStorage implements ConfigStorage {
  readonly items = new Map<string, string>();

  getItem(key: string): string|null {
    return this.items.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.items.set(key, value);
  }
}

class BrokenStorage implements ConfigStorage {
  getItem(): string|null {
    throw new Error('storage disabled');
  }

  setItem(): void {
    throw new Error('quota exceeded');
  }
}

describe('Saved runner configuration', () => {
  it('round-trips a configuration through storage', () => {
    const storage = new FakeStorage();
    const config = {
      lastBenchmark: 'web-power',
      browser: 'cdp:chrome',
      benchmarks: {
        'web-power': {
          flagValues: {
            '--env-validation': 'warn',
            '--fast': true,
            '--stories': ['cnn', 'msn'],
          },
          extraTokens: ['--custom-flag=1'],
        },
      },
    };

    saveConfig(config, storage);

    expect(storage.items.has(CONFIG_STORAGE_KEY)).toBe(true);
    expect(loadSavedConfig(storage)).toEqual(config);
  });

  it('starts empty without stored data or without storage', () => {
    expect(loadSavedConfig(new FakeStorage())).toEqual(emptySavedConfig());
    expect(loadSavedConfig(null)).toEqual(emptySavedConfig());
  });

  it('survives storage that throws', () => {
    const storage = new BrokenStorage();
    expect(loadSavedConfig(storage)).toEqual(emptySavedConfig());
    expect(() => saveConfig(emptySavedConfig(), storage)).not.toThrow();
  });

  it('treats corrupt JSON as no saved configuration', () => {
    const storage = new FakeStorage();
    storage.setItem(CONFIG_STORAGE_KEY, '{not json');
    expect(loadSavedConfig(storage)).toEqual(emptySavedConfig());
  });

  it('drops malformed parts but keeps the valid ones', () => {
    const config = sanitizeSavedConfig({
      lastBenchmark: 42,
      browser: 'cdp:chrome',
      benchmarks: {
        good: {flagValues: {'--repeat': '3', '--bad': 7}, extraTokens: []},
        noTokens: {flagValues: {}},
        badTokens: {flagValues: {}, extraTokens: [1, 2]},
        notAnObject: 'nope',
      },
    });

    expect(config).toEqual({
      lastBenchmark: '',
      browser: 'cdp:chrome',
      benchmarks: {
        good: {flagValues: {'--repeat': '3'}, extraTokens: []},
      },
    });
    expect(sanitizeSavedConfig(null)).toEqual(emptySavedConfig());
    expect(sanitizeSavedConfig([])).toEqual(emptySavedConfig());
  });

  it('never copies prototype-polluting keys', () => {
    const raw = JSON.parse(
        '{"benchmarks": {"__proto__": {"flagValues": {}, "extraTokens": []},' +
        ' "ok": {"flagValues": {"__proto__": "x", "--a": "b"},' +
        ' "extraTokens": []}}}');
    const config = sanitizeSavedConfig(raw);

    expect(Object.keys(config.benchmarks)).toEqual(['ok']);
    expect(Object.keys(config.benchmarks.ok.flagValues)).toEqual(['--a']);
    expect(({} as Record<string, unknown>).flagValues).toBeUndefined();
  });

  it('persists runWarningDismissed only when true', () => {
    const storage = new FakeStorage();
    saveConfig({...emptySavedConfig(), runWarningDismissed: true}, storage);
    expect(loadSavedConfig(storage).runWarningDismissed).toBe(true);

    expect(
        sanitizeSavedConfig({runWarningDismissed: false}).runWarningDismissed)
        .toBeUndefined();
    expect(
        sanitizeSavedConfig({runWarningDismissed: 'yes'}).runWarningDismissed)
        .toBeUndefined();
  });
});
