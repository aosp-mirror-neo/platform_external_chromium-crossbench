// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {ResultsHistory, type ResultsHistoryChange} from '../../../src/model/results_history';
import {type BenchmarkResultsSummary} from '../../../src/protocol/worker_protocol';

function summaryOf(
    runDir: string,
    extra: Partial<BenchmarkResultsSummary> = {}): BenchmarkResultsSummary {
  return {runDir, tables: [], stories: [], ...extra};
}

/** A history and every change it announced, in order. */
function watchedHistory():
    {history: ResultsHistory, changes: ResultsHistoryChange[]} {
  const history = new ResultsHistory();
  const changes: ResultsHistoryChange[] = [];
  history.subscribe((change) => changes.push(change));
  return {history, changes};
}

const runDirs = (history: ResultsHistory) =>
    history.getPastBatches().map((batch) => batch.summary.runDir);

describe('ResultsHistory', () => {
  it('starts empty and idle', () => {
    const history = new ResultsHistory();
    expect(history.getCurrentBatch()).toBeNull();
    expect(history.getPastBatches()).toEqual([]);
    expect(history.hasBatches()).toBe(false);
    expect(history.isRunInProgress()).toBe(false);
  });

  it('makes the first results the current batch', () => {
    const {history, changes} = watchedHistory();
    const startedAt = new Date(2026, 10, 20, 22, 38, 8);
    history.recordSummary(summaryOf('/results/run_1'), {
      benchmarkName: 'web-power',
      startedAt,
      deviceName: 'Pixel 11 Pro',
      deviceSerial: 'SERIAL1',
    });

    expect(history.getCurrentBatch()).toMatchObject({
      failed: false,
      benchmarkName: 'web-power',
      startedAt,
      deviceName: 'Pixel 11 Pro',
      deviceSerial: 'SERIAL1',
      uploadedGsUrl: null,
    });
    expect(history.hasBatches()).toBe(true);
    expect(changes).toEqual([{kind: 'batches', currentBatchChanged: true}]);
  });

  it('fills in what the run did not say', () => {
    const history = new ResultsHistory();
    const before = Date.now();
    history.recordSummary(summaryOf(
        '/results/2026-11-20_223808_speedometer_3.1',
        {deviceModel: 'Pixel 9'}));

    const batch = history.getCurrentBatch()!;
    expect(batch.benchmarkName).toBe('speedometer_3.1');
    expect(batch.deviceName).toBe('Pixel 9');
    expect(batch.deviceSerial).toBeNull();
    expect(batch.startedAt.getTime()).toBeGreaterThanOrEqual(before);

    // A device name that was given wins over the model in the summary.
    history.recordSummary(
        summaryOf('/results/other', {deviceModel: 'Pixel 9'}),
        {deviceName: 'My phone'});
    expect(history.getCurrentBatch()!.deviceName).toBe('My phone');
    expect(history.getCurrentBatch()!.benchmarkName).toBe('other');
  });

  it('ignores a summary without a results directory', () => {
    const {history, changes} = watchedHistory();
    history.beginNewRun();
    history.recordSummary(summaryOf(''));
    expect(history.hasBatches()).toBe(false);
    expect(history.isRunInProgress()).toBe(true);
    expect(changes).toHaveLength(1);
  });

  it('puts the current batch away when a run starts', () => {
    const {history, changes} = watchedHistory();
    history.recordSummary(summaryOf('/results/run_1'));
    changes.length = 0;

    history.beginNewRun();
    expect(history.getCurrentBatch()).toBeNull();
    expect(runDirs(history)).toEqual(['/results/run_1']);
    expect(history.isRunInProgress()).toBe(true);
    expect(changes).toEqual([{kind: 'batches', currentBatchChanged: true}]);

    // With nothing in the current slot only the progress changes.
    history.finishRun();
    history.beginNewRun();
    expect(changes.slice(1)).toEqual([
      {kind: 'batches', currentBatchChanged: false},
      {kind: 'batches', currentBatchChanged: false},
    ]);
  });

  it('ends a run that produced no results', () => {
    const {history, changes} = watchedHistory();
    history.finishRun();
    expect(changes).toEqual([]);

    history.beginNewRun();
    history.finishRun();
    expect(history.isRunInProgress()).toBe(false);
    expect(changes).toHaveLength(2);
  });

  it('keeps earlier batches, newest first', () => {
    const history = new ResultsHistory();
    history.recordSummary(summaryOf('/results/run_1'));
    history.beginNewRun();
    history.recordSummary(summaryOf('/results/run_2'));
    // Results of another run arrive without a run having been announced.
    history.recordSummary(summaryOf('/results/run_3'));

    expect(history.isRunInProgress()).toBe(false);
    expect(history.getCurrentBatch()!.summary.runDir).toBe('/results/run_3');
    expect(runDirs(history)).toEqual(['/results/run_2', '/results/run_1']);
  });

  it('updates a known batch where it is', () => {
    const {history, changes} = watchedHistory();
    const startedAt = new Date(2026, 0, 1);
    history.recordSummary(summaryOf('/results/run_1'), {
      benchmarkName: 'web-power',
      startedAt,
      deviceName: 'Pixel',
      deviceSerial: 'SERIAL1',
    });
    history.recordSummary(summaryOf('/results/run_2'));
    const pastBatch = history.getPastBatches()[0];
    changes.length = 0;

    const tables = [{title: 'Scores', filename: 's.csv', csvText: 'a\n1\n'}];
    history.recordSummary(
        summaryOf('/results/run_1', {tables}), {failed: true});

    expect(history.getPastBatches()[0]).toBe(pastBatch);
    expect(pastBatch.summary.tables).toEqual(tables);
    expect(pastBatch.failed).toBe(true);
    // What the update does not say stays as it was.
    expect(pastBatch).toMatchObject({
      benchmarkName: 'web-power',
      startedAt,
      deviceName: 'Pixel',
      deviceSerial: 'SERIAL1',
    });
    expect(history.getCurrentBatch()!.summary.runDir).toBe('/results/run_2');
    expect(changes).toEqual([{kind: 'batches', currentBatchChanged: false}]);

    history.recordSummary(summaryOf('/results/run_1'), {
      benchmarkName: 'renamed',
      deviceName: 'Other',
      deviceSerial: 'SERIAL2',
    });
    expect(pastBatch).toMatchObject({
      failed: false,
      benchmarkName: 'renamed',
      deviceName: 'Other',
      deviceSerial: 'SERIAL2',
    });
  });

  it('records where a batch and its stories were uploaded', () => {
    const {history, changes} = watchedHistory();
    history.recordSummary(summaryOf('/results/run_1'));
    history.recordSummary(summaryOf('/results/run_2'));
    changes.length = 0;

    history.recordUpload('/results/run_2', undefined, 'gs://b/all.tar.gz');
    history.recordUpload('/results/run_1', 'cnn', 'gs://b/cnn.tar.gz');
    history.recordUpload('/results/unknown', undefined, 'gs://b/x.tar.gz');

    const current = history.getCurrentBatch()!;
    const past = history.getPastBatches()[0];
    expect(current.uploadedGsUrl).toBe('gs://b/all.tar.gz');
    expect(current.storyUploadedGsUrls.size).toBe(0);
    expect(past.uploadedGsUrl).toBeNull();
    expect(past.storyUploadedGsUrls.get('cnn')).toBe('gs://b/cnn.tar.gz');
    expect(changes).toEqual([
      {kind: 'upload', runDir: '/results/run_2', storyName: undefined},
      {kind: 'upload', runDir: '/results/run_1', storyName: 'cnn'},
    ]);
  });

  it('stops telling a listener that unsubscribed', () => {
    const history = new ResultsHistory();
    let calls = 0;
    const unsubscribe = history.subscribe(() => calls++);
    history.beginNewRun();
    unsubscribe();
    history.finishRun();
    expect(calls).toBe(1);
  });
});
