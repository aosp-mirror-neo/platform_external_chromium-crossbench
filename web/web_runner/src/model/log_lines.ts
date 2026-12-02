// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Interprets the lines Crossbench writes to stdout and stderr.
 */

/**
 * Returns what a terminal would be left showing for `text`.
 *
 * Crossbench announces transient steps as `"   <step>   \r"`, to be
 * overwritten by the next one. Output reaches the page a line at a time, so
 * a whole series of them arrives glued to the front of the next real line.
 * Only the text after the last carriage return is meant to remain.
 */
export function visibleLogText(text: string): string {
  if (!text.includes('\r')) {
    return text;
  }
  const segments = text.split('\r').filter((part) => part.trim() !== '');
  if (segments.length === 0) {
    return '';
  }
  return segments[segments.length - 1].trimEnd();
}

export interface RunProgress {
  /** One-based number of the run that is starting. */
  current: number;
  total: number;
}

// Terminal colour codes, which may wrap a log line.
const ANSI_COLOUR_CODES = /\x1b\[[0-9;]*m/g;

/** Recognises Crossbench's "RUN 3/10" line, printed when a run starts. */
export function parseRunProgress(line: string): RunProgress|null {
  const match = line.replace(ANSI_COLOUR_CODES, '')
                    .match(/(?:^|[^A-Za-z0-9])RUN\s+(\d+)\s*\/\s*(\d+)\s*$/);
  if (!match) {
    return null;
  }
  const current = parseInt(match[1], 10);
  const total = parseInt(match[2], 10);
  if (total <= 0 || current <= 0 || current > total) {
    return null;
  }
  return {current, total};
}

/** Recognises the "story=<name>, index=<n>" line that follows it. */
export function parseStoryName(line: string): string|null {
  const match = line.replace(ANSI_COLOUR_CODES, '')
                    .match(/\bstory=([^,\s]+),\s*index=\d+/);
  return match ? match[1] : null;
}

/**
 * Percentage to show while run `current` is under way: the runs before it
 * are done, and it has only started. Kept off 0 and 100, which mean "not
 * running" and "completed".
 */
export function runProgressPercent(progress: RunProgress): number {
  const done = ((progress.current - 1) / progress.total) * 100;
  return Math.min(98, Math.max(3, Math.round(done)));
}

/** Status line for a run, optionally naming its story and active wait step. */
export function runProgressLabel(
    progress: RunProgress, story: string|null = null,
    detail: string|null = null): string {
  const base = `Run ${progress.current} of ${progress.total}`;
  const withStory = story ? `${base}: ${story}` : base;
  return detail ? `${withStory} — ${detail}` : withStory;
}

export interface CountdownInfo {
  label: string;
  totalSeconds: number;
}

/**
 * Recognises Crossbench's `ui.countdown` output (e.g. `Waiting: 30.0s`,
 * `Waiting: 1.0m15.0s`, `Cooling down: 10.0s`). On non-TTY streams Crossbench
 * prints this line once before sleeping.
 */
const COUNTDOWN_LINE_RE = new RegExp(
    '^(Waiting|Cooling down):\\s*' +
        '(?:(\\d+(?:\\.\\d+)?)h)?' +
        '(?:(\\d+(?:\\.\\d+)?)m)?' +
        '(\\d+(?:\\.\\d+)?)s$',
    'i');

export function parseCountdownLine(line: string): CountdownInfo|null {
  const clean = line.replace(ANSI_COLOUR_CODES, '').trim();
  const match = clean.match(COUNTDOWN_LINE_RE);
  if (!match) {
    return null;
  }
  const hours = match[2] ? parseFloat(match[2]) : 0;
  const minutes = match[3] ? parseFloat(match[3]) : 0;
  const seconds = parseFloat(match[4]);
  const totalSeconds = hours * 3600 + minutes * 60 + seconds;
  if (!Number.isFinite(totalSeconds) || totalSeconds <= 0) {
    return null;
  }
  return {label: match[1], totalSeconds};
}

/** Formats a positive duration in seconds in compact human-readable form. */
export function formatDurationSeconds(seconds: number): string {
  const clamped = Math.max(0, seconds);
  const wholeHours = Math.floor(clamped / 3600);
  const remAfterHours = clamped - wholeHours * 3600;
  const wholeMinutes = Math.floor(remAfterHours / 60);
  const remSeconds = remAfterHours - wholeMinutes * 60;

  if (wholeHours > 0) {
    return `${wholeHours}h${wholeMinutes}m${Math.round(remSeconds)}s`;
  }
  if (wholeMinutes > 0) {
    return `${wholeMinutes}m${remSeconds.toFixed(1)}s`;
  }
  return `${remSeconds.toFixed(1)}s`;
}

/**
 * Formats a live countdown line while `remainingSeconds > 0`, or the settled
 * Crossbench line once finished.
 */
export function formatCountdownLine(
    info: CountdownInfo, remainingSeconds: number): string {
  if (remainingSeconds <= 0) {
    return `${info.label}: ${formatDurationSeconds(info.totalSeconds)}`;
  }
  return `${info.label}: ${formatDurationSeconds(remainingSeconds)} ` +
      `remaining (of ${formatDurationSeconds(info.totalSeconds)})`;
}

/**
 * Explains a run that died because the selected browser is not on the device,
 * or returns null for any other failure. Crossbench only reports the missing
 * Android package, which does not tell the user how to proceed.
 */
export function missingBrowserHint(errorText: string): string|null {
  // The traceback also quotes the source line, which has `{package}` here.
  const match = /Package '([^'{}]+)' is not installed/.exec(errorText);
  if (!match) {
    return null;
  }
  return `The selected browser (${match[1]}) is not installed on this ` +
      'device. Pick a browser that is already on the device.';
}
