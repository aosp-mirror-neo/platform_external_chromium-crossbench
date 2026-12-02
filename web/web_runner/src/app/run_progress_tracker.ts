// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Tracks live Crossbench progress (`RUN x/y`, story names, and sleep/cooldown
 * countdowns) and updates the run progress bar and console countdown lines.
 * While a benchmark runs, it also warns against leaving the page.
 */

import {type CountdownInfo, formatCountdownLine, formatDurationSeconds, parseCountdownLine, parseRunProgress, parseStoryName, type RunProgress, runProgressLabel, runProgressPercent} from '../model/log_lines';
import {requireElement, setVisible} from '../ui/dom';

const COUNTDOWN_TICK_MS = 200;

const STDIN_PROMPT_STATUS = 'Waiting for input in Live Console below…';

/** Tooltip of the progress row while a benchmark runs. */
const RUNNING_HINT = 'Benchmark is running. Keep this tab open and avoid ' +
    'touching the device screen until it completes.';

const IDLE_ENGINE_WAITING = 'Waiting for Engine: Ready…';
const IDLE_ENGINE_ERROR = 'Engine failed to load (see Live Console)';
const IDLE_ENGINE_READY = 'Ready';
const IDLE_LABELS =
    new Set([IDLE_ENGINE_READY, IDLE_ENGINE_WAITING, IDLE_ENGINE_ERROR]);

/**
 * Makes the browser ask before the page is closed or reloaded. A run that is
 * cut off leaves its changes on the device, such as Chrome's command-line
 * file.
 */
function confirmLeaving(event: BeforeUnloadEvent): void {
  event.preventDefault();
  // Browsers that predate `preventDefault()` here need this instead.
  event.returnValue = true;
}

export class RunProgressTracker {
  private readonly warningBanner: HTMLDivElement;
  private readonly progressRow: HTMLDivElement;
  private readonly progressBar: HTMLDivElement;
  private readonly progressStatus: HTMLSpanElement;
  private readonly progressPct: HTMLSpanElement;

  private running = false;
  private currentProgress: RunProgress|null = null;
  private currentStoryName: string|null = null;
  private activeCountdown: {
    entryId: number; info: CountdownInfo; startedAtMs: number;
    timer: ReturnType<typeof setInterval>;
  }|null = null;

  constructor(
      private readonly updateConsoleEntry: (id: number, text: string) => void) {
    this.warningBanner =
        requireElement('running-warning-banner', HTMLDivElement);
    this.progressRow = requireElement('run-progress-row', HTMLDivElement);
    this.progressBar = requireElement('run-progress-bar', HTMLDivElement);
    this.progressStatus =
        requireElement('run-progress-status', HTMLSpanElement);
    this.progressPct = requireElement('run-progress-pct', HTMLSpanElement);
  }

  get isRunning(): boolean {
    return this.running;
  }

  syncIdleEngineStatus(ready: boolean, failed: boolean): void {
    if (this.running) {
      return;
    }
    const current = this.progressStatus.textContent || IDLE_ENGINE_READY;
    if (!IDLE_LABELS.has(current)) {
      return;
    }
    if (failed) {
      this.setProgress(0, IDLE_ENGINE_ERROR);
      return;
    }
    this.setProgress(0, ready ? IDLE_ENGINE_READY : IDLE_ENGINE_WAITING);
  }

  beginRun(): void {
    this.running = true;
    this.currentProgress = null;
    this.currentStoryName = null;
    this.syncRunningRowStyle();
  }

  endRun(): void {
    this.finishCountdown();
    this.running = false;
    this.currentProgress = null;
    this.currentStoryName = null;
    this.syncRunningRowStyle();
  }

  setProgress(pct: number, label: string): void {
    this.progressBar.style.width = `${pct}%`;
    this.progressStatus.textContent = label;
    this.progressStatus.title = label;
    this.progressPct.textContent = `${pct}%`;
  }

  handleLogLine(line: string): void {
    if (!this.running) {
      return;
    }
    const progress = parseRunProgress(line);
    if (progress) {
      this.currentProgress = progress;
      this.currentStoryName = null;
      this.setProgress(
          runProgressPercent(progress), runProgressLabel(progress));
      return;
    }
    const story = parseStoryName(line);
    if (story && this.currentProgress) {
      this.currentStoryName = story;
      this.setProgress(
          runProgressPercent(this.currentProgress),
          runProgressLabel(this.currentProgress, story));
    }
  }

  maybeStartCountdown(line: string, entryId: number): void {
    if (!this.running || entryId <= 0) {
      return;
    }
    const info = parseCountdownLine(line);
    if (!info || info.totalSeconds < 0.5) {
      return;
    }
    const startedAtMs = Date.now();
    const updateTick = () => {
      const elapsedSec = (Date.now() - startedAtMs) / 1000;
      const remainingSec = Math.max(0, info.totalSeconds - elapsedSec);
      this.updateConsoleEntry(entryId, formatCountdownLine(info, remainingSec));
      if (this.currentProgress) {
        const detail = remainingSec > 0 ?
            `${info.label}: ${formatDurationSeconds(remainingSec)} remaining` :
            null;
        this.setProgress(
            runProgressPercent(this.currentProgress),
            runProgressLabel(
                this.currentProgress, this.currentStoryName, detail));
      }
      if (remainingSec <= 0) {
        this.finishCountdown();
      }
    };
    updateTick();
    this.activeCountdown = {
      entryId,
      info,
      startedAtMs,
      timer: setInterval(updateTick, COUNTDOWN_TICK_MS),
    };
  }

  finishCountdown(): void {
    if (!this.activeCountdown) {
      return;
    }
    const {entryId, info, timer} = this.activeCountdown;
    this.activeCountdown = null;
    clearInterval(timer);
    this.updateConsoleEntry(entryId, formatCountdownLine(info, 0));
  }

  async withStdinPrompt<T>(task: () => Promise<T>): Promise<T> {
    const prevStatus = this.progressStatus.textContent || '';
    if (this.running) {
      this.progressStatus.textContent = STDIN_PROMPT_STATUS;
    }
    try {
      return await task();
    } finally {
      if (this.progressStatus.textContent === STDIN_PROMPT_STATUS) {
        this.progressStatus.textContent = prevStatus;
      }
    }
  }

  private syncRunningRowStyle(): void {
    this.progressRow.classList.toggle('is-running', this.running);
    this.progressRow.title = this.running ? RUNNING_HINT : '';
    setVisible(this.warningBanner, this.running);
    if (this.running) {
      window.addEventListener('beforeunload', confirmLeaving);
    } else {
      window.removeEventListener('beforeunload', confirmLeaving);
    }
  }
}
