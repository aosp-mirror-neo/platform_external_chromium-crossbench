// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Two-way synchronization engine between visual CLI Flag controls and raw
 * Crossbench command-line strings.
 */

import {type BenchmarkDescriptor, type CliFlagDescriptor} from './catalog';

export type FlagControlValue = string|boolean|string[];

export interface RunnerCommandState {
  benchmarkName: string;
  browser: string;
  flagValues: Record<string, FlagControlValue>;
  extraTokens: string[];
}

const CB_BINARIES = new Set(['./cb.py', 'cb.py', 'cb', 'crossbench']);
const PYTHON_RUNNERS = new Set(['python', 'python3', 'vpython3']);

export function tokenizeCommandLine(cmdStr: string): string[] {
  const trimmed = cmdStr.trim();
  if (!trimmed) {
    return [];
  }
  const tokens: string[] = [];
  let current = '';
  let inDoubleQuote = false;
  let inSingleQuote = false;
  let escape = false;

  for (let i = 0; i < trimmed.length; i++) {
    const char = trimmed[i];
    if (escape) {
      current += char;
      escape = false;
    } else if (char === '\\' && !inSingleQuote) {
      escape = true;
    } else if (char === '"' && !inSingleQuote) {
      inDoubleQuote = !inDoubleQuote;
    } else if (char === '\'' && !inDoubleQuote) {
      inSingleQuote = !inSingleQuote;
    } else if (/\s/.test(char) && !inDoubleQuote && !inSingleQuote) {
      if (current.length > 0) {
        tokens.push(current);
        current = '';
      }
    } else {
      current += char;
    }
  }
  if (current.length > 0) {
    tokens.push(current);
  }

  if (tokens.length > 0) {
    if (CB_BINARIES.has(tokens[0])) {
      tokens.shift();
    } else if (
        PYTHON_RUNNERS.has(tokens[0]) && tokens.length > 1 &&
        CB_BINARIES.has(tokens[1])) {
      tokens.splice(0, 2);
    }
  }

  return tokens;
}

function quoteShellToken(token: string): string {
  if (token.length === 0) {
    return '\'\'';
  }
  if (/^[a-zA-Z0-9_\-./:=,*+@#]+$/.test(token)) {
    return token;
  }
  return `'${token.replace(/'/g, '\'\\\'\'')}'`;
}

function formatTokensAsCommand(tokens: string[]): string {
  return tokens.map(quoteShellToken).join(' ');
}

function buildFlagLookup(flags: CliFlagDescriptor[]): Map < string, {
  descriptor: CliFlagDescriptor;
  negatedBoolean?: boolean
}
> {
  const map = new Map < string, {
    descriptor: CliFlagDescriptor;
    negatedBoolean?: boolean
  }
  >();
  for (const desc of flags) {
    for (const opt of desc.flags) {
      if (desc.kind === 'boolean' && opt.startsWith('--no-') &&
          desc.flags.some(
              (f) => !f.startsWith('--no-') && f.startsWith('--'))) {
        map.set(opt, {descriptor: desc, negatedBoolean: true});
      } else {
        map.set(opt, {descriptor: desc, negatedBoolean: false});
      }
    }
  }
  return map;
}

/** Whether `next` is the value of the flag that precedes it. */
function takesValue(descriptor: CliFlagDescriptor, next: string): boolean {
  if (next.startsWith('-')) {
    return false;
  }
  // An optional value must be one of the choices, when there are any;
  // otherwise the flag is bare and `next` is something else.
  if (descriptor.optionalValue && descriptor.choices &&
      descriptor.choices.length > 0) {
    return descriptor.choices.includes(next);
  }
  return true;
}

/**
 * Whether an optional-value flag is switched on, bare or with a value.
 */
export function isOptionalFlagOn(value: FlagControlValue|undefined): boolean {
  return value === true || (typeof value === 'string' && value !== '');
}

/**
 * Moves bare optional-value flags that are held as unrecognised extra
 * tokens, as older versions stored them, into the flag values, where the
 * controls can see them.
 */
export function adoptBareOptionalFlags(
    state: RunnerCommandState, benchmark?: BenchmarkDescriptor|null): void {
  const lookup = buildFlagLookup(benchmark?.flags ?? []);
  state.extraTokens = state.extraTokens.filter((token) => {
    const descriptor = lookup.get(token)?.descriptor;
    if (!descriptor?.optionalValue) {
      return true;
    }
    if (state.flagValues[descriptor.primaryFlag] === undefined) {
      state.flagValues[descriptor.primaryFlag] = true;
    }
    return false;
  });
}

export function serializeStateToTokens(
    state: RunnerCommandState,
    benchmark?: BenchmarkDescriptor|null,
    ): string[] {
  const tokens: string[] = [];
  if (state.benchmarkName) {
    tokens.push(state.benchmarkName);
  }
  if (state.browser) {
    tokens.push('--browser', state.browser);
  }

  const descriptors = benchmark?.flags ?? [];
  const descriptorByFlag = new Map<string, CliFlagDescriptor>();
  for (const d of descriptors) {
    descriptorByFlag.set(d.primaryFlag, d);
  }

  for (const [primaryFlag, val] of Object.entries(state.flagValues)) {
    const desc = descriptorByFlag.get(primaryFlag);
    if (typeof val === 'boolean') {
      const defaultBool =
          typeof desc?.defaultValue === 'boolean' ? desc.defaultValue : false;
      if (val === defaultBool) {
        continue;
      }
      if (desc) {
        if (val) {
          const posOpt =
              desc.flags.find((f) => !f.startsWith('--no-')) ?? primaryFlag;
          tokens.push(posOpt);
        } else {
          const negOpt = desc.flags.find((f) => f.startsWith('--no-'));
          if (negOpt) {
            tokens.push(negOpt);
          } else if (desc.booleanTarget === false) {
            tokens.push(primaryFlag);
          }
        }
      } else if (val) {
        tokens.push(primaryFlag);
      }
      continue;
    }

    if (Array.isArray(val)) {
      for (const item of val) {
        const trimmed = item.trim();
        if (trimmed) {
          tokens.push(`${primaryFlag}=${trimmed}`);
        }
      }
      continue;
    }

    const strVal = String(val).trim();
    if (!strVal) {
      continue;
    }
    if (desc?.defaultValue !== null && desc?.defaultValue !== undefined &&
        String(desc.defaultValue) === strVal) {
      continue;
    }
    tokens.push(`${primaryFlag}=${strVal}`);
  }

  for (const extra of state.extraTokens) {
    if (extra.trim()) {
      tokens.push(extra);
    }
  }

  return tokens;
}

export function serializeStateToCommandLine(
    state: RunnerCommandState,
    benchmark?: BenchmarkDescriptor|null,
    ): string {
  return formatTokensAsCommand(serializeStateToTokens(state, benchmark));
}

export function parseCommandLineToState(
    cmdStr: string,
    benchmarks: BenchmarkDescriptor[],
    currentBenchmark?: BenchmarkDescriptor|null,
    ): RunnerCommandState {
  const tokens = tokenizeCommandLine(cmdStr);
  let benchmarkName = currentBenchmark?.name ?? '';
  let idx = 0;

  if (tokens.length > 0 && !tokens[0].startsWith('-')) {
    benchmarkName = tokens[0];
    idx = 1;
  }

  const matchedBenchmark = benchmarks.find(
                               (b) => b.name === benchmarkName ||
                                   b.aliases.includes(benchmarkName)) ??
      currentBenchmark ?? null;

  if (matchedBenchmark && matchedBenchmark.name !== benchmarkName &&
      matchedBenchmark.aliases.includes(benchmarkName)) {
    benchmarkName = matchedBenchmark.name;
  }

  const lookup = buildFlagLookup(matchedBenchmark?.flags ?? []);
  let browser = '';
  const flagValues: Record<string, FlagControlValue> = {};
  const extraTokens: string[] = [];

  while (idx < tokens.length) {
    const tok = tokens[idx];

    if (tok === '--browser' || tok === '-b') {
      if (idx + 1 < tokens.length) {
        browser = tokens[idx + 1];
        idx += 2;
        continue;
      }
    }
    if (tok.startsWith('--browser=')) {
      browser = tok.slice('--browser='.length);
      idx++;
      continue;
    }

    let optName = tok;
    let inlineVal: string|undefined = undefined;
    const eqIdx = tok.indexOf('=');
    if (tok.startsWith('-') && eqIdx !== -1) {
      optName = tok.slice(0, eqIdx);
      inlineVal = tok.slice(eqIdx + 1);
    }

    const found = lookup.get(optName);
    if (!found) {
      extraTokens.push(tok);
      idx++;
      continue;
    }

    const {descriptor, negatedBoolean} = found;
    const key = descriptor.primaryFlag;

    if (descriptor.kind === 'boolean' && inlineVal === undefined) {
      if (negatedBoolean) {
        flagValues[key] = false;
      } else {
        flagValues[key] = descriptor.booleanTarget ?? true;
      }
      idx++;
      continue;
    }

    let resolvedVal = inlineVal;
    if (resolvedVal === undefined) {
      const next = idx + 1 < tokens.length ? tokens[idx + 1] : undefined;
      if (next !== undefined && takesValue(descriptor, next)) {
        resolvedVal = next;
        idx += 2;
      } else if (descriptor.optionalValue) {
        // A bare flag such as --fast: on, with its built-in value.
        flagValues[key] = true;
        idx++;
        continue;
      } else {
        extraTokens.push(tok);
        idx++;
        continue;
      }
    } else {
      idx++;
    }

    if (descriptor.kind === 'multi') {
      const prev = flagValues[key];
      const list = Array.isArray(prev) ? [...prev] : [];
      list.push(resolvedVal);
      flagValues[key] = list;
    } else {
      flagValues[key] = resolvedVal;
    }
  }

  return {
    benchmarkName,
    browser,
    flagValues,
    extraTokens,
  };
}
