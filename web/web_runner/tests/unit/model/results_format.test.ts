// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {buildResultArchiveFilename, formatBatchHeader, formatBatchTimestamp, formatDeviceIdentity, formatPowerCellValue, formatWorkerDeviceId, isMissingCellValue, isTotalRowLabel} from '../../../src/model/results_format';

describe('results formatting', () => {
  it('formats batch timestamps, device identities, and archive filenames',
     () => {
       const dt = new Date(2026, 10, 20, 9, 5, 3);
       expect(formatBatchTimestamp(dt)).toEqual({
         display: '2026-11-20 09:05:03',
         slug: '2026-11-20_09-05-03',
       });
       expect(formatDeviceIdentity('Pixel 9 Pro', '67311FDDV000X4')).toEqual({
         display: 'Pixel 9 Pro (67311FDDV000X4)',
         slug: 'Pixel-9-Pro',
       });
       expect(formatWorkerDeviceId('Pixel 9 Pro', '67311FDDV000X4', dt))
           .toBe('pixel-9-pro_2026-11-20_09-05-03');
       expect(buildResultArchiveFilename(
                  {
                    benchmarkName: 'web-power',
                    startedAt: dt,
                    deviceName: 'Pixel 9 Pro',
                    deviceSerial: '67311FDDV000X4',
                  },
                  'zip', 'web-power-idle-cnn'))
           .toBe('2026-11-20_09-05-03_Pixel-9-Pro_web-power-idle-cnn.zip');
     });

  it('formats ODPM and BITS power columns to 1 decimal place with trailing .0',
     () => {
       expect(formatPowerCellValue('odpm_total_mw', '1141.6241239395056'))
           .toBe('1141.6');
       expect(formatPowerCellValue('odpm_total_mw', '1141.66')).toBe('1141.7');
       expect(formatPowerCellValue('odpm_total_mw', '190')).toBe('190.0');
       expect(formatPowerCellValue('bits_cpu_mw', '48.96')).toBe('49.0');
       expect(formatPowerCellValue('bits_soc_total_mw', '1.05')).toBe('1.1');
       expect(formatPowerCellValue('cb_run', '0')).toBe('0');
     });

  it('leaves other columns and anything that is not a number alone', () => {
    expect(formatPowerCellValue('rail_x_mw', '12.34')).toBe('12.3');
    expect(formatPowerCellValue('odpm_total_mw', 'n/a')).toBe('n/a');
    expect(formatPowerCellValue('odpm_total_mw', '-0.01')).toBe('0.0');
    expect(formatPowerCellValue('score', '12.345')).toBe('12.345');
  });

  it('names a device by what is known about it', () => {
    expect(formatDeviceIdentity('Pixel 9', 'pixel 9')).toEqual({
      display: 'Pixel 9',
      slug: 'Pixel-9',
    });
    expect(formatDeviceIdentity(null, 'ABC/123')).toEqual({
      display: 'ABC/123',
      slug: 'ABC-123',
    });
    expect(formatDeviceIdentity('', null)).toEqual({
      display: 'Android device',
      slug: 'android-device',
    });
  });

  it('heads a batch with its time, device and benchmark', () => {
    expect(formatBatchHeader({
      benchmarkName: 'web-power',
      startedAt: new Date(2026, 10, 20, 22, 38, 8),
      deviceName: 'Pixel 11 Pro',
      deviceSerial: '67311FDDV000X4',
    })).toBe('2026-11-20 22:38:08 • Pixel 11 Pro (67311FDDV000X4) • web-power');
  });

  it('names an archive after the benchmark when no story is given', () => {
    const startedAt = new Date(2026, 0, 2, 3, 4, 5);
    expect(buildResultArchiveFilename(
               {benchmarkName: 'jet stream', startedAt}, 'tar.gz'))
        .toBe('2026-01-02_03-04-05_android-device_jet-stream.tar.gz');
    expect(buildResultArchiveFilename({startedAt}, 'zip'))
        .toBe('2026-01-02_03-04-05_android-device_crossbench.zip');
  });

  it('recognises cells without a value and rows that are totals', () => {
    for (const missing of ['', '  ', 'NaN', 'no data']) {
      expect(isMissingCellValue(missing), missing).toBe(true);
    }
    expect(isMissingCellValue('0')).toBe(false);
    for (const total of ['total', 'TOTAL_SCORE', ' Score ', 'geomean']) {
      expect(isTotalRowLabel(total), total).toBe(true);
    }
    expect(isTotalRowLabel('idle-cnn')).toBe(false);
  });
});
