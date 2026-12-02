// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * First-class observability console for live `stdout`, `stderr`, and runner
 * system events. It draws the lines that a `LogBuffer` holds.
 */

import {LogBuffer, type LogEntry, type StreamFilter} from '../model/log_buffer';
import {type StdinReply} from '../protocol/host_api';
import {type LogLevel, type LogStream} from '../protocol/worker_protocol';

import {copyWithFeedback, downloadBlob, el, requireElement, setVisible} from './dom';

/** The console follows new output while it is this close to the bottom. */
const AUTO_SCROLL_SLACK_PX = 28;

const STREAM_BUTTON_IDS: ReadonlyArray<[StreamFilter, string]> = [
  ['all', 'btn-stream-all'],
  ['stdout', 'btn-stream-stdout'],
  ['stderr', 'btn-stream-stderr'],
  ['system', 'btn-stream-system'],
];

function buildRow(entry: LogEntry): HTMLElement {
  return el(
      'div',
      {
        className: `console-line stream-${entry.stream} level-${entry.level}`,
        dataset: {entryId: String(entry.id)},
      },
      el('span', {
        className: 'console-ts',
        text: new Date(entry.timestamp).toISOString().slice(11, 19),
      }),
      el('span', {
        className: `console-stream-tag tag-${entry.stream}`,
        text: entry.stream,
      }),
      el('span', {className: 'console-msg', text: entry.text}),
  );
}

export class ConsoleController {
  private readonly buffer = new LogBuffer();
  private wrapLines = true;
  private autoScroll = true;
  private pendingStdin: {
    resolve: (reply: StdinReply) => void;
    timer: ReturnType<typeof setTimeout>| null;
  }|null = null;

  private readonly card: HTMLElement;
  private readonly output: HTMLDivElement;
  private readonly searchInput: HTMLInputElement;
  private readonly autoScrollPill: HTMLButtonElement;
  private readonly wrapButton: HTMLButtonElement;
  private readonly clearButton: HTMLButtonElement;
  private readonly copyButton: HTMLButtonElement;
  private readonly downloadButton: HTMLButtonElement;
  private readonly stdinBar: HTMLDivElement;
  private readonly stdinInput: HTMLInputElement;
  private readonly stdinSendButton: HTMLButtonElement;
  private readonly filterButtons: ReadonlyMap<StreamFilter, HTMLButtonElement>;

  constructor() {
    this.card = requireElement('console-card', HTMLElement);
    this.output = requireElement('console-output', HTMLDivElement);
    this.searchInput = requireElement('console-search', HTMLInputElement);
    this.autoScrollPill =
        requireElement('console-autoscroll-pill', HTMLButtonElement);
    this.wrapButton = requireElement('btn-console-wrap', HTMLButtonElement);
    this.clearButton = requireElement('btn-console-clear', HTMLButtonElement);
    this.copyButton = requireElement('btn-console-copy', HTMLButtonElement);
    this.downloadButton =
        requireElement('btn-console-download', HTMLButtonElement);
    this.stdinBar = requireElement('console-stdin-bar', HTMLDivElement);
    this.stdinInput = requireElement('console-stdin-input', HTMLInputElement);
    this.stdinSendButton =
        requireElement('btn-console-stdin-send', HTMLButtonElement);
    this.filterButtons = new Map(STREAM_BUTTON_IDS.map(
        ([stream, id]) => [stream, requireElement(id, HTMLButtonElement)]));
  }

  bindDom(): void {
    for (const [stream, button] of this.filterButtons) {
      button.addEventListener('click', () => this.setStreamFilter(stream));
    }
    this.searchInput.addEventListener('input', () => {
      this.buffer.setSearchQuery(this.searchInput.value);
      this.rerenderAll();
    });
    this.bindScrolling();
    this.bindToolbar();
    this.bindStdin();

    this.updateFilterButtonLabels();
    this.updateAutoScrollBadge();
  }

  private bindScrolling(): void {
    this.output.addEventListener('scroll', () => {
      const distanceToBottom = this.output.scrollHeight -
          this.output.scrollTop - this.output.clientHeight;
      this.autoScroll = distanceToBottom <= AUTO_SCROLL_SLACK_PX;
      this.updateAutoScrollBadge();
    });
    this.autoScrollPill.addEventListener('click', () => {
      this.autoScroll = true;
      this.scrollToBottom();
      this.updateAutoScrollBadge();
    });
  }

  private bindToolbar(): void {
    this.wrapButton.addEventListener('click', () => {
      this.wrapLines = !this.wrapLines;
      this.output.classList.toggle('nowrap', !this.wrapLines);
      this.wrapButton.classList.toggle('active', this.wrapLines);
    });
    this.clearButton.addEventListener('click', () => this.clear());
    this.copyButton.addEventListener('click', () => {
      void copyWithFeedback(this.copyButton, this.getVisiblePlainText());
    });
    this.downloadButton.addEventListener('click', () => {
      downloadBlob(
          this.getVisiblePlainText(),
          `crossbench-console-${Date.now()}.log`,
          'text/plain;charset=utf-8',
      );
    });
  }

  private bindStdin(): void {
    const submitTypedInput = () => {
      this.finishPendingInput({kind: 'line', text: this.stdinInput.value});
    };
    this.stdinSendButton.addEventListener('click', submitTypedInput);
    this.stdinInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        submitTypedInput();
      }
    });
  }

  /**
   * Activates the interactive `stdin` bar at the bottom of the Live Console and
   * resolves once the user submits a line, `timeoutMs` elapses, or cancelled.
   */
  requestInput(_promptText: string, timeoutMs = 0): Promise<StdinReply> {
    this.cancelPendingInput();
    const stream = this.buffer.getStreamFilter();
    if (stream !== 'all' && stream !== 'stdout') {
      this.setStreamFilter('all');
    }
    this.autoScroll = true;
    this.scrollToBottom();
    this.updateAutoScrollBadge();

    this.stdinInput.value = '';
    this.card.classList.add('awaiting-stdin');
    setVisible(this.stdinBar, true);
    this.stdinBar.scrollIntoView({behavior: 'smooth', block: 'nearest'});
    this.stdinInput.focus();

    return new Promise<StdinReply>((resolve) => {
      const timer = timeoutMs > 0 ? setTimeout(() => {
        this.finishPendingInput({kind: 'timeout'});
      }, timeoutMs) : null;
      this.pendingStdin = {resolve, timer};
    });
  }

  cancelPendingInput(): void {
    this.finishPendingInput({kind: 'eof'});
  }

  private finishPendingInput(reply: StdinReply): void {
    const active = this.pendingStdin;
    if (!active) {
      return;
    }
    this.pendingStdin = null;
    if (active.timer !== null) {
      clearTimeout(active.timer);
    }
    this.stdinInput.value = '';
    setVisible(this.stdinBar, false);
    this.card.classList.remove('awaiting-stdin');

    if (reply.kind === 'line') {
      this.append(`stdin> ${reply.text || '<Enter>'}`, 'info', 'system');
    }
    active.resolve(reply);
  }

  /**
   * Logs `message`, one row per line of it. Returns the id of the last row,
   * for `updateEntryText`, or 0 when nothing was logged.
   */
  append(
      message: string,
      level: LogLevel = 'info',
      stream: LogStream = 'system',
      ): number {
    const added = this.buffer.append(message, level, stream);
    for (const entry of added) {
      if (this.buffer.matchesFilter(entry)) {
        this.output.appendChild(buildRow(entry));
      }
    }
    this.updateFilterButtonLabels();
    if (this.autoScroll) {
      this.scrollToBottom();
    }
    return added.at(-1)?.id ?? 0;
  }

  /** Updates an existing log entry's text in place (used for countdowns). */
  updateEntryText(id: number, text: string): void {
    if (!this.buffer.updateText(id, text)) {
      return;
    }
    // A row that the filter hides has nothing to update.
    const msgSpan =
        this.output.querySelector(`[data-entry-id="${id}"] .console-msg`);
    if (msgSpan) {
      msgSpan.textContent = text;
    }
  }

  clear(): void {
    this.buffer.clear();
    this.output.replaceChildren();
    this.updateFilterButtonLabels();
  }

  setStreamFilter(stream: StreamFilter): void {
    this.buffer.setStreamFilter(stream);
    for (const [key, button] of this.filterButtons) {
      button.classList.toggle('active', key === stream);
      button.setAttribute('aria-pressed', String(key === stream));
    }
    this.rerenderAll();
  }

  getVisiblePlainText(): string {
    return this.buffer.visiblePlainText();
  }

  private rerenderAll(): void {
    this.output.replaceChildren(...this.buffer.visibleEntries().map(buildRow));
    if (this.autoScroll) {
      this.scrollToBottom();
    }
  }

  private scrollToBottom(): void {
    this.output.scrollTop = this.output.scrollHeight;
  }

  private updateAutoScrollBadge(): void {
    setVisible(this.autoScrollPill, !this.autoScroll);
  }

  private updateFilterButtonLabels(): void {
    for (const [stream, button] of this.filterButtons) {
      const label = stream === 'all' ? 'All' : stream;
      button.textContent = `${label} (${this.buffer.count(stream)})`;
    }
  }
}
