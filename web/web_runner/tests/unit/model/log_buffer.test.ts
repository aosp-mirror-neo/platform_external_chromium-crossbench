// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {LogBuffer, MAX_LOG_ENTRIES} from '../../../src/model/log_buffer';

const texts = (buffer: LogBuffer) =>
    buffer.visibleEntries().map((entry) => entry.text);

describe('LogBuffer', () => {
  it('adds one entry per line, with rising ids and the time', () => {
    let now = 1000;
    const buffer = new LogBuffer(() => now++);
    const added = buffer.append('one\ntwo\n', 'info', 'stdout');

    expect(added).toEqual([
      {id: 1, timestamp: 1000, stream: 'stdout', level: 'info', text: 'one'},
      {id: 2, timestamp: 1001, stream: 'stdout', level: 'info', text: 'two'},
    ]);
    expect(buffer.append('three', 'error', 'stderr')[0].id).toBe(3);
  });

  it('keeps empty lines except the one a final line break leaves', () => {
    const buffer = new LogBuffer();
    buffer.append('a\n\nb\n', 'info', 'stdout');
    buffer.append('', 'info', 'system');
    buffer.append('\n', 'info', 'system');
    expect(texts(buffer)).toEqual(['a', '', 'b', '', '']);
  });

  it('counts the lines of each stream', () => {
    const buffer = new LogBuffer();
    buffer.append('a\nb', 'info', 'stdout');
    buffer.append('c', 'error', 'stderr');
    buffer.append('d', 'info', 'system');
    expect(buffer.count('all')).toBe(4);
    expect(buffer.count('stdout')).toBe(2);
    expect(buffer.count('stderr')).toBe(1);
    expect(buffer.count('system')).toBe(1);

    buffer.clear();
    expect(buffer.count('all')).toBe(0);
    expect(buffer.count('stdout')).toBe(0);
    expect(texts(buffer)).toEqual([]);
    // Ids are not reused after clearing.
    expect(buffer.append('e', 'info', 'system')[0].id).toBe(5);
  });

  it('filters by stream and by a search that ignores case', () => {
    const buffer = new LogBuffer();
    buffer.append('Alpha out\nbeta out', 'info', 'stdout');
    buffer.append('alpha err', 'error', 'stderr');
    expect(buffer.getStreamFilter()).toBe('all');

    buffer.setStreamFilter('stdout');
    expect(buffer.getStreamFilter()).toBe('stdout');
    expect(texts(buffer)).toEqual(['Alpha out', 'beta out']);

    buffer.setSearchQuery('  ALPHA ');
    expect(texts(buffer)).toEqual(['Alpha out']);

    buffer.setStreamFilter('all');
    expect(texts(buffer)).toEqual(['Alpha out', 'alpha err']);
    // The counts are about what is held, not what is shown.
    expect(buffer.count('stdout')).toBe(2);

    buffer.setSearchQuery('');
    expect(texts(buffer)).toHaveLength(3);
  });

  it('says whether a single entry passes the filter', () => {
    const buffer = new LogBuffer();
    buffer.setStreamFilter('stderr');
    const [out] = buffer.append('out', 'info', 'stdout');
    const [err] = buffer.append('err', 'error', 'stderr');
    expect(buffer.matchesFilter(out)).toBe(false);
    expect(buffer.matchesFilter(err)).toBe(true);
  });

  it('replaces the text of an entry that is still held', () => {
    const buffer = new LogBuffer();
    const [entry] = buffer.append('Waiting: 30.0s', 'info', 'stdout');
    expect(buffer.updateText(entry.id, 'Waiting: 27.4s')).toBe(true);
    expect(texts(buffer)).toEqual(['Waiting: 27.4s']);
    expect(buffer.updateText(999, 'nothing')).toBe(false);
  });

  it('drops the oldest lines beyond the limit, and their counts', () => {
    const buffer = new LogBuffer(() => 0, 3);
    buffer.append('out 1', 'info', 'stdout');
    buffer.append('err 2\nerr 3', 'error', 'stderr');
    buffer.append('sys 4', 'info', 'system');

    expect(texts(buffer)).toEqual(['err 2', 'err 3', 'sys 4']);
    expect(buffer.count('all')).toBe(3);
    expect(buffer.count('stdout')).toBe(0);
    expect(buffer.count('stderr')).toBe(2);
    expect(buffer.updateText(1, 'gone')).toBe(false);
  });

  it('holds 5,000 lines by default', () => {
    expect(MAX_LOG_ENTRIES).toBe(5000);
    const buffer = new LogBuffer();
    const lines = Array.from({length: 5002}, (_, i) => `line ${i}`);
    buffer.append(lines.join('\n'), 'info', 'stdout');
    expect(buffer.count('all')).toBe(5000);
    expect(buffer.visibleEntries()[0].text).toBe('line 2');
  });

  it('writes the visible lines as text with time and stream', () => {
    const buffer = new LogBuffer(() => Date.UTC(2026, 0, 2, 3, 4, 5, 678));
    buffer.append('hello', 'info', 'stdout');
    buffer.append('oops', 'error', 'stderr');
    expect(buffer.visiblePlainText())
        .toBe('[03:04:05.678] [STDOUT] hello\n[03:04:05.678] [STDERR] oops');
    buffer.setStreamFilter('stderr');
    expect(buffer.visiblePlainText()).toBe('[03:04:05.678] [STDERR] oops');
  });
});
