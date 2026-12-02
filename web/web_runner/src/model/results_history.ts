// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The results of this visit's runs: the batch of the latest run, the batches
 * of the runs before it, and where each was uploaded. Nothing here touches
 * the page; the results view subscribes and draws what this holds.
 */

import {type BenchmarkResultsSummary} from '../protocol/worker_protocol';

/** What is known about a run besides the summary of its results. */
export interface ResultBatchOptions {
  failed?: boolean;
  benchmarkName?: string;
  startedAt?: Date;
  deviceName?: string|null;
  deviceSerial?: string|null;
}

/** The results of one run. Its `summary.runDir` identifies it. */
export interface ResultBatch {
  readonly summary: BenchmarkResultsSummary;
  readonly failed: boolean;
  readonly benchmarkName: string;
  readonly startedAt: Date;
  readonly deviceName: string|null;
  readonly deviceSerial: string|null;
  /** Where the whole batch was last uploaded, as a `gs://` URL. */
  readonly uploadedGsUrl: string|null;
  /** Where each story uploaded on its own went, by story name. */
  readonly storyUploadedGsUrls: ReadonlyMap<string, string>;
}

interface BatchRecord {
  summary: BenchmarkResultsSummary;
  failed: boolean;
  benchmarkName: string;
  startedAt: Date;
  deviceName: string|null;
  deviceSerial: string|null;
  uploadedGsUrl: string|null;
  storyUploadedGsUrls: Map<string, string>;
}

/** What a change to the history involved. */
export type ResultsHistoryChange = {
  kind: 'batches',
  /** True when the current batch was put away or another took its place. */
  currentBatchChanged: boolean,
}|{
  /** An upload's destination was recorded; the batches are as they were. */
  kind: 'upload',
  runDir: string,
  storyName?: string,
};

export type ResultsHistoryListener = (change: ResultsHistoryChange) => void;

/** The benchmark a results directory is named after, if it says. */
function benchmarkNameFromRunDir(runDir: string): string {
  return runDir.split('/').pop()?.replace(/^\d{4}-\d{2}-\d{2}_\d+_/, '') ||
      'benchmark';
}

export class ResultsHistory {
  private currentBatch: BatchRecord|null = null;
  // Newest first.
  private pastBatches: BatchRecord[] = [];
  private runInProgress = false;
  private readonly listeners = new Set<ResultsHistoryListener>();

  /**
   * Calls `listener` after every change. Returns a function that stops
   * that.
   */
  subscribe(listener: ResultsHistoryListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  /** The batch of the latest run, unless a newer run has started since. */
  getCurrentBatch(): ResultBatch|null {
    return this.currentBatch;
  }

  /** The batches of earlier runs, newest first. */
  getPastBatches(): readonly ResultBatch[] {
    return this.pastBatches;
  }

  hasBatches(): boolean {
    return this.currentBatch !== null || this.pastBatches.length > 0;
  }

  /** True from `beginNewRun()` until the run's results or `finishRun()`. */
  isRunInProgress(): boolean {
    return this.runInProgress;
  }

  /**
   * Puts the current batch away with the past ones as soon as a new run
   * starts, so that stale scores do not stay in the current slot.
   */
  beginNewRun(): void {
    const hadCurrentBatch = this.archiveCurrentBatch();
    this.runInProgress = true;
    this.notify({kind: 'batches', currentBatchChanged: hadCurrentBatch});
  }

  /**
   * Ends the run in progress, if any, that finished or was interrupted
   * without `recordSummary` being called for a new results directory.
   */
  finishRun(): void {
    if (!this.runInProgress) {
      return;
    }
    this.runInProgress = false;
    this.notify({kind: 'batches', currentBatchChanged: false});
  }

  /**
   * Records the results of a run, which ends the run in progress. A summary
   * of a known results directory updates that batch where it is; any other
   * becomes the current batch. A summary without a results directory is
   * ignored.
   */
  recordSummary(
      summary: BenchmarkResultsSummary,
      options: ResultBatchOptions = {}): void {
    if (!summary.runDir) {
      return;
    }
    this.runInProgress = false;
    const deviceName = options.deviceName || summary.deviceModel || null;
    const existing = this.findBatch(summary.runDir);
    if (existing) {
      this.updateBatch(existing, summary, options, deviceName);
      this.notify({kind: 'batches', currentBatchChanged: false});
      return;
    }
    this.archiveCurrentBatch();
    this.currentBatch = {
      summary,
      failed: Boolean(options.failed),
      benchmarkName:
          options.benchmarkName || benchmarkNameFromRunDir(summary.runDir),
      startedAt: options.startedAt ?? new Date(),
      deviceName,
      deviceSerial: options.deviceSerial ?? null,
      uploadedGsUrl: null,
      storyUploadedGsUrls: new Map(),
    };
    this.notify({kind: 'batches', currentBatchChanged: true});
  }

  /**
   * Records that the batch in `runDir`, or only its story `storyName`, was
   * uploaded to `gsUrl`. An unknown `runDir` is ignored.
   */
  recordUpload(runDir: string, storyName: string|undefined, gsUrl: string):
      void {
    const batch = this.findBatch(runDir);
    if (!batch) {
      return;
    }
    if (storyName) {
      batch.storyUploadedGsUrls.set(storyName, gsUrl);
    } else {
      batch.uploadedGsUrl = gsUrl;
    }
    this.notify({kind: 'upload', runDir, storyName});
  }

  /** Moves the current batch to the past ones. Returns false if none. */
  private archiveCurrentBatch(): boolean {
    if (!this.currentBatch) {
      return false;
    }
    this.pastBatches.unshift(this.currentBatch);
    this.currentBatch = null;
    return true;
  }

  private findBatch(runDir: string): BatchRecord|null {
    if (this.currentBatch?.summary.runDir === runDir) {
      return this.currentBatch;
    }
    return this.pastBatches.find((b) => b.summary.runDir === runDir) ?? null;
  }

  private updateBatch(
      batch: BatchRecord, summary: BenchmarkResultsSummary,
      options: ResultBatchOptions, deviceName: string|null): void {
    batch.summary = summary;
    batch.failed = Boolean(options.failed);
    if (options.benchmarkName) {
      batch.benchmarkName = options.benchmarkName;
    }
    if (deviceName) {
      batch.deviceName = deviceName;
    }
    if (options.deviceSerial) {
      batch.deviceSerial = options.deviceSerial;
    }
  }

  private notify(change: ResultsHistoryChange): void {
    for (const listener of this.listeners) {
      listener(change);
    }
  }
}
