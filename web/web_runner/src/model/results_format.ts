// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * How results are worded: batch timestamps, device names, archive file
 * names, and the cells of a score table.
 */

/** What names a batch of results and the archives exported from it. */
export interface ResultBatchIdentity {
  benchmarkName?: string;
  startedAt?: Date;
  deviceName?: string|null;
  deviceSerial?: string|null;
}

const pad2 = (n: number): string => String(n).padStart(2, '0');

/** Formats a batch start timestamp for UI display and archive filenames. */
export function formatBatchTimestamp(date: Date):
    {display: string; slug: string} {
  const y = date.getFullYear();
  const mo = pad2(date.getMonth() + 1);
  const d = pad2(date.getDate());
  const h = pad2(date.getHours());
  const mi = pad2(date.getMinutes());
  const s = pad2(date.getSeconds());
  return {
    display: `${y}-${mo}-${d} ${h}:${mi}:${s}`,
    slug: `${y}-${mo}-${d}_${h}-${mi}-${s}`,
  };
}

/** Sanitizes a free-form label into a safe filename component. */
function sanitizeFilenamePart(raw: string): string {
  const cleaned =
      raw.trim().replace(/[^A-Za-z0-9._-]+/g, '-').replace(/^-+|-+$/g, '');
  return cleaned || 'results';
}

/** Formats human-readable and filename-safe device identifiers. */
export function formatDeviceIdentity(
    deviceName?: string|null,
    deviceSerial?: string|null,
    ): {display: string; slug: string} {
  const name = (deviceName || '').trim();
  const serial = (deviceSerial || '').trim();
  if (name && serial && name.toLowerCase() !== serial.toLowerCase()) {
    return {
      display: `${name} (${serial})`,
      slug: sanitizeFilenamePart(name),
    };
  }
  if (name) {
    return {display: name, slug: sanitizeFilenamePart(name)};
  }
  if (serial) {
    return {display: serial, slug: sanitizeFilenamePart(serial)};
  }
  return {display: 'Android device', slug: 'android-device'};
}

/**
 * Builds the identifier passed to `adbBridge.serial` in the worker so
 * Crossbench's `cb_browser` column records the device name and batch start
 * `date_time` instead of `webusb-device.1`.
 */
export function formatWorkerDeviceId(
    deviceName?: string|null,
    deviceSerial?: string|null,
    startedAt: Date = new Date(),
    ): string {
  const dev = formatDeviceIdentity(deviceName, deviceSerial);
  const ts = formatBatchTimestamp(startedAt);
  return `${dev.slug.toLowerCase()}_${ts.slug}`;
}

/** Builds a descriptive local download filename for a batch or story. */
export function buildResultArchiveFilename(
    batch: ResultBatchIdentity,
    ext: 'zip'|'tar.gz',
    storyName?: string,
    ): string {
  const ts = formatBatchTimestamp(batch.startedAt ?? new Date()).slug;
  const dev = formatDeviceIdentity(batch.deviceName, batch.deviceSerial).slug;
  const target =
      sanitizeFilenamePart(storyName || batch.benchmarkName || 'crossbench');
  return `${ts}_${dev}_${target}.${ext}`;
}

/** The line that heads a batch: when it ran, on what, and which benchmark. */
export function formatBatchHeader(batch: {
  benchmarkName: string,
  startedAt: Date,
  deviceName: string|null,
  deviceSerial: string|null,
}): string {
  const ts = formatBatchTimestamp(batch.startedAt).display;
  const dev =
      formatDeviceIdentity(batch.deviceName, batch.deviceSerial).display;
  return `${ts} • ${dev} • ${batch.benchmarkName}`;
}

/** True when a score table cell holds no measurement. */
export function isMissingCellValue(value: string): boolean {
  const normalized = value.trim().toLowerCase();
  return normalized === '' || normalized === 'nan' || normalized === 'no data';
}

/** True when a score table row, given its first cell, is a total. */
export function isTotalRowLabel(firstCell: string): boolean {
  const label = firstCell.trim().toLowerCase();
  return label === 'total' || label === 'total_score' || label === 'score' ||
      label === 'geomean';
}

const ONE_DECIMAL_POWER_COLUMNS = new Set([
  'odpm_total_mw',
  'bits_cpu_mw',
  'bits_soc_total_mw',
]);

const PLAIN_NUMBER_RE = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i;

/**
 * Formats ODPM and BITS milliwatt columns (`odpm_total_mw`, `bits_cpu_mw`,
 * `bits_soc_total_mw`, and `*_mw` columns) to 1 decimal place rounded to the
 * nearest tenth, always keeping a trailing `.0` when exact.
 */
export function formatPowerCellValue(
    columnHeader: string, rawValue: string): string {
  const col = columnHeader.trim().toLowerCase();
  if (!ONE_DECIMAL_POWER_COLUMNS.has(col) && !col.endsWith('_mw')) {
    return rawValue;
  }
  const trimmed = rawValue.trim();
  if (!PLAIN_NUMBER_RE.test(trimmed)) {
    return rawValue;
  }
  const num = Number(trimmed);
  if (!Number.isFinite(num)) {
    return rawValue;
  }
  const rounded = Math.round((num + Math.sign(num) * Number.EPSILON) * 10) / 10;
  return Object.is(rounded, -0) ? '0.0' : rounded.toFixed(1);
}
