// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Remembers the user's benchmark configuration between visits, in
 * localStorage. Only benchmark names, browser choice and CLI flags are
 * stored; credentials and tokens never are.
 */

import {type FlagControlValue} from './flag_sync';

interface SavedBenchmarkConfig {
  flagValues: Record<string, FlagControlValue>;
  extraTokens: string[];
}

export interface SavedRunnerConfig {
  /** The benchmark that was selected last, or '' if none. */
  lastBenchmark: string;
  /** The browser that was selected last, or '' if none. */
  browser: string;
  /** Flags per benchmark, for benchmarks that differ from their defaults. */
  benchmarks: Record<string, SavedBenchmarkConfig>;
  /** True once the user said not to ask again before Chrome Stable runs. */
  runWarningDismissed?: boolean;
}

export type ConfigStorage = Pick<Storage, 'getItem'|'setItem'>;

/** Bump the suffix when the stored shape changes incompatibly. */
export const CONFIG_STORAGE_KEY = 'crossbench_web_runner_config_v1';

// Keys that must never be copied from untrusted JSON onto a plain object.
const UNSAFE_KEYS = new Set(['__proto__', 'constructor', 'prototype']);

export function emptySavedConfig(): SavedRunnerConfig {
  return {lastBenchmark: '', browser: '', benchmarks: {}};
}

function defaultStorage(): ConfigStorage|null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    // Accessing localStorage can throw, e.g. when cookies are blocked.
    return null;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) &&
      value.every((item) => typeof item === 'string');
}

function isFlagValue(value: unknown): value is FlagControlValue {
  return typeof value === 'string' || typeof value === 'boolean' ||
      isStringArray(value);
}

function sanitizeBenchmarkConfig(raw: unknown): SavedBenchmarkConfig|null {
  if (!isRecord(raw) || !isRecord(raw.flagValues) ||
      !isStringArray(raw.extraTokens)) {
    return null;
  }
  const flagValues: Record<string, FlagControlValue> = {};
  for (const [flag, value] of Object.entries(raw.flagValues)) {
    if (!UNSAFE_KEYS.has(flag) && isFlagValue(value)) {
      flagValues[flag] = value;
    }
  }
  return {flagValues, extraTokens: [...raw.extraTokens]};
}

/** Validates untrusted stored data, dropping anything malformed. */
export function sanitizeSavedConfig(raw: unknown): SavedRunnerConfig {
  const config = emptySavedConfig();
  if (!isRecord(raw)) {
    return config;
  }
  if (typeof raw.lastBenchmark === 'string') {
    config.lastBenchmark = raw.lastBenchmark;
  }
  if (typeof raw.browser === 'string') {
    config.browser = raw.browser;
  }
  if (isRecord(raw.benchmarks)) {
    for (const [name, rawBenchmark] of Object.entries(raw.benchmarks)) {
      const benchmark = sanitizeBenchmarkConfig(rawBenchmark);
      if (!UNSAFE_KEYS.has(name) && benchmark) {
        config.benchmarks[name] = benchmark;
      }
    }
  }
  if (raw.runWarningDismissed === true) {
    config.runWarningDismissed = true;
  }
  return config;
}

export function loadSavedConfig(storage: ConfigStorage|null = defaultStorage()):
    SavedRunnerConfig {
  if (!storage) {
    return emptySavedConfig();
  }
  try {
    const text = storage.getItem(CONFIG_STORAGE_KEY);
    return text ? sanitizeSavedConfig(JSON.parse(text)) : emptySavedConfig();
  } catch {
    // Unreadable or corrupt data is treated as no saved configuration.
    return emptySavedConfig();
  }
}

export function saveConfig(
    config: SavedRunnerConfig,
    storage: ConfigStorage|null = defaultStorage()): void {
  if (!storage) {
    return;
  }
  try {
    storage.setItem(CONFIG_STORAGE_KEY, JSON.stringify(config));
  } catch {
    // Storage may be full or disabled; remembering settings is best-effort.
  }
}
