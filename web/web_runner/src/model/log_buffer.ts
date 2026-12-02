// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The lines of the live console: what was logged on which stream, how many
 * lines each stream holds, and which of them the current filter shows. Old
 * lines are dropped once there are too many. Nothing here touches the page.
 */

import {type LogLevel, type LogStream} from '../protocol/worker_protocol';

/** One line of the console. */
export interface LogEntry {
  readonly id: number;
  /** When the line was logged, in milliseconds since the epoch. */
  readonly timestamp: number;
  readonly stream: LogStream;
  readonly level: LogLevel;
  readonly text: string;
}

export type StreamFilter = 'all'|LogStream;

/** How many lines are kept; the oldest make room for new ones. */
export const MAX_LOG_ENTRIES = 5000;

interface MutableLogEntry extends LogEntry {
  text: string;
}

function emptyCounts(): Record<StreamFilter, number> {
  return {all: 0, stdout: 0, stderr: 0, system: 0};
}

export class LogBuffer {
  private entries: MutableLogEntry[] = [];
  private nextId = 1;
  private counts = emptyCounts();
  private streamFilter: StreamFilter = 'all';
  private searchQuery = '';

  /** `now` tells the time, for the timestamps of new lines. */
  constructor(
      private readonly now: () => number = () => Date.now(),
      private readonly maxEntries: number = MAX_LOG_ENTRIES) {}

  /**
   * Adds `message`, one entry per line of it, and returns the new entries
   * in order. The empty last line of a message that ends in a line break is
   * left out.
   */
  append(message: string, level: LogLevel, stream: LogStream): LogEntry[] {
    const lines = String(message).split('\n');
    const added: LogEntry[] = [];
    for (let i = 0; i < lines.length; i++) {
      // Drop trailing empty newline created by batched stdout flushes.
      if (i === lines.length - 1 && lines.length > 1 && lines[i] === '') {
        continue;
      }
      const entry: MutableLogEntry = {
        id: this.nextId++,
        timestamp: this.now(),
        stream,
        level,
        text: lines[i],
      };
      this.entries.push(entry);
      this.counts.all++;
      this.counts[stream]++;
      this.evictOverflow();
      added.push(entry);
    }
    return added;
  }

  private evictOverflow(): void {
    if (this.entries.length <= this.maxEntries) {
      return;
    }
    const evicted = this.entries.shift();
    if (evicted) {
      this.counts.all = Math.max(0, this.counts.all - 1);
      this.counts[evicted.stream] =
          Math.max(0, this.counts[evicted.stream] - 1);
    }
  }

  /** Replaces the text of entry `id`. Returns false if it is gone. */
  updateText(id: number, text: string): boolean {
    const entry = this.entries.find((e) => e.id === id);
    if (!entry) {
      return false;
    }
    entry.text = text;
    return true;
  }

  clear(): void {
    this.entries = [];
    this.counts = emptyCounts();
  }

  getStreamFilter(): StreamFilter {
    return this.streamFilter;
  }

  setStreamFilter(stream: StreamFilter): void {
    this.streamFilter = stream;
  }

  /** Shows only lines that contain `query`, whatever its case. */
  setSearchQuery(query: string): void {
    this.searchQuery = query.trim().toLowerCase();
  }

  /** The number of lines held for `stream`, whatever the filter. */
  count(stream: StreamFilter): number {
    return this.counts[stream];
  }

  /** True when the stream filter and the search both let `entry` through. */
  matchesFilter(entry: LogEntry): boolean {
    if (this.streamFilter !== 'all' && entry.stream !== this.streamFilter) {
      return false;
    }
    return !this.searchQuery ||
        entry.text.toLowerCase().includes(this.searchQuery);
  }

  visibleEntries(): LogEntry[] {
    return this.entries.filter((entry) => this.matchesFilter(entry));
  }

  /** The visible lines as text, each with its time and stream. */
  visiblePlainText(): string {
    return this.visibleEntries()
        .map((e) => {
          const iso = new Date(e.timestamp).toISOString().slice(11, 23);
          return `[${iso}] [${e.stream.toUpperCase()}] ${e.text}`;
        })
        .join('\n');
  }
}
