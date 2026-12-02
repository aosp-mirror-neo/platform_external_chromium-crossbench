// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {formatCountdownLine, formatDurationSeconds, missingBrowserHint, parseCountdownLine, parseRunProgress, parseStoryName, runProgressLabel, runProgressPercent, visibleLogText} from '../../../src/model/log_lines';

describe('visibleLogText', () => {
  it('leaves ordinary lines alone', () => {
    expect(visibleLogText('RUN 1/2')).toBe('RUN 1/2');
    expect(visibleLogText('')).toBe('');
  });

  it('keeps only what follows the transient steps', () => {
    // As seen in a real run: several overwritten steps, then a real line.
    const line = '   Extracting Probe(cb.thermal_monitor)\r' +
        '   Writing Probe(cb.thermal_monitor)   \r' +
        '   Extracting Probe(cb.results)     \r' +
        'Downloading gs://bucket/cnn.wprgo';
    expect(visibleLogText(line)).toBe('Downloading gs://bucket/cnn.wprgo');
    expect(visibleLogText('   SplashScreen                  \rWaiting: 3.0s'))
        .toBe('Waiting: 3.0s');
  });

  it('shows the last step when nothing follows it', () => {
    expect(visibleLogText('   Show URL                      \r'))
        .toBe('   Show URL');
  });

  it('drops lines that are only padding', () => {
    expect(visibleLogText('   \r   \r')).toBe('');
  });
});

describe('parseRunProgress', () => {
  it('reads the line Crossbench prints when a run starts', () => {
    expect(parseRunProgress('RUN 1/2')).toEqual({current: 1, total: 2});
    expect(parseRunProgress('RUN 12 / 50')).toEqual({current: 12, total: 50});
    // Colour codes may wrap it.
    expect(parseRunProgress('\x1b[32mRUN 3/4\x1b[39m'))
        .toEqual({current: 3, total: 4});
  });

  it('ignores other lines that mention runs', () => {
    expect(parseRunProgress('🏃 SETUP 2 RUN(S)')).toBeNull();
    expect(parseRunProgress('❗ 2 RUNS COMPLETED WITH ERRORS')).toBeNull();
    expect(parseRunProgress('❗ 1/2 RUNS HAD 3 ERROR(S).')).toBeNull();
    expect(parseRunProgress('Preparing SESSION 0, RUN 0')).toBeNull();
    expect(parseRunProgress('RERUN 1/2')).toBeNull();
    expect(parseRunProgress('RUN 3/2')).toBeNull();
    expect(parseRunProgress('RUN 0/0')).toBeNull();
  });
});

describe('parseStoryName', () => {
  it('reads the story of the run that is starting', () => {
    expect(parseStoryName('🏃  story=web-power-idle-ajnews, index=0'))
        .toBe('web-power-idle-ajnews');
    expect(parseStoryName('📚 STORY: Story(name=web-power-idle-cnn)'))
        .toBeNull();
  });
});

describe('run progress display', () => {
  it('counts only finished runs towards the bar', () => {
    expect(runProgressPercent({current: 1, total: 2})).toBe(3);
    expect(runProgressPercent({current: 2, total: 2})).toBe(50);
    expect(runProgressPercent({current: 10, total: 10})).toBe(90);
    expect(runProgressPercent({current: 100, total: 100})).toBe(98);
  });

  it('names the run, its story, and optional countdown detail', () => {
    expect(runProgressLabel({current: 2, total: 5})).toBe('Run 2 of 5');
    expect(runProgressLabel({current: 2, total: 5}, 'idle-cnn'))
        .toBe('Run 2 of 5: idle-cnn');
    expect(
        runProgressLabel(
            {current: 1, total: 2}, 'idle-ajnews', 'Waiting: 2.4s remaining'))
        .toBe('Run 1 of 2: idle-ajnews — Waiting: 2.4s remaining');
  });
});

describe('countdown parsing and formatting', () => {
  it('parses Crossbench countdown lines in seconds, minutes, and hours', () => {
    expect(parseCountdownLine('Waiting: 3.0s'))
        .toEqual({label: 'Waiting', totalSeconds: 3});
    expect(parseCountdownLine('Waiting: 1.0m15.0s'))
        .toEqual({label: 'Waiting', totalSeconds: 75});
    expect(parseCountdownLine('Cooling down: 10.0s'))
        .toEqual({label: 'Cooling down', totalSeconds: 10});
    expect(parseCountdownLine('\x1b[32mWaiting: 1.0h2.0m3.5s\x1b[39m'))
        .toEqual({label: 'Waiting', totalSeconds: 3723.5});
    expect(parseCountdownLine('Waiting: 0s')).toBeNull();
    expect(parseCountdownLine('WPR: waiting for startup...')).toBeNull();
  });

  it('formats live remaining and settled countdown text', () => {
    expect(formatDurationSeconds(3)).toBe('3.0s');
    expect(formatDurationSeconds(75)).toBe('1m15.0s');
    const info = {label: 'Waiting', totalSeconds: 30};
    expect(formatCountdownLine(info, 27.4))
        .toBe('Waiting: 27.4s remaining (of 30.0s)');
    expect(formatCountdownLine(info, 0)).toBe('Waiting: 30.0s');
  });
});

describe('missingBrowserHint', () => {
  it('names the missing package and points at the browser choice', () => {
    const hint = missingBrowserHint(
        'ValueError: Package \'com.chrome.beta\' is not installed on ' +
        'adb(device_id=\'pixel\')');
    expect(hint).toContain('com.chrome.beta');
    expect(hint).toContain('Pick a browser that is already on the device.');
  });

  it('skips the source line quoted in the traceback', () => {
    const hint = missingBrowserHint(
        'raise ValueError(f"Package \'{package}\' is not installed on x")\n' +
        'ValueError: Package \'com.chrome.beta\' is not installed on adb()');
    expect(hint).toContain('(com.chrome.beta)');
  });

  it('ignores other failures', () => {
    expect(missingBrowserHint('Error: Failed to fetch')).toBeNull();
    expect(missingBrowserHint('')).toBeNull();
  });
});
