// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {queryDeviceModel} from '../../../src/app/device_session';
import {fetchPublicHttps} from '../../../src/app/host_services';
import {loadLastDeviceSerial, MAX_RECONNECT_OPTIONS, reconnectCandidates, saveLastDeviceSerial} from '../../../src/device/device_picker';
import {type WebAdbBridge} from '../../../src/device/webadb_bridge';

class FakeStorage {
  readonly items = new Map<string, string>();

  getItem(key: string): string|null {
    return this.items.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.items.set(key, value);
  }
}

class BrokenStorage {
  getItem(): string|null {
    throw new Error('storage disabled');
  }

  setItem(): void {
    throw new Error('quota exceeded');
  }
}

describe('One-click device reconnection', () => {
  const none = new Set<string>();

  it('offers the single known device', () => {
    expect(reconnectCandidates(['PHONE1'], none, '')).toEqual(['PHONE1']);
    expect(reconnectCandidates(['PHONE1'], none, 'PHONE1')).toEqual([
      'PHONE1',
    ]);
  });

  it('offers nothing when no device is known', () => {
    expect(reconnectCandidates([], none, 'PHONE1')).toEqual([]);
  });

  it('never offers a device that another tab is holding', () => {
    const held = new Set(['PHONE1']);
    expect(reconnectCandidates(['PHONE1'], held, 'PHONE1')).toEqual([]);
    expect(reconnectCandidates(['PHONE1', 'PHONE2'], held, 'PHONE1')).toEqual([
      'PHONE2'
    ]);
  });

  it('lists the device used last first', () => {
    const known = ['PHONE1', 'PHONE2', 'PHONE3'];
    expect(reconnectCandidates(known, none, 'PHONE3')).toEqual([
      'PHONE3',
      'PHONE1',
      'PHONE2',
    ]);
    // An unknown or unset last device leaves the order alone.
    expect(reconnectCandidates(known, none, 'GONE')).toEqual(known);
    expect(reconnectCandidates(known, none, '')).toEqual(known);
  });

  it('ignores duplicates and empty serials', () => {
    expect(reconnectCandidates(['PHONE1', '', 'PHONE1'], none, '')).toEqual([
      'PHONE1'
    ]);
  });

  it('falls back to the chooser when there are too many devices', () => {
    const many =
        Array.from({length: MAX_RECONNECT_OPTIONS + 1}, (_, i) => `PHONE${i}`);
    expect(reconnectCandidates(many, none, 'PHONE0')).toEqual([]);
    // Devices held elsewhere do not count towards the limit.
    expect(reconnectCandidates(many, new Set(['PHONE0']), '').length)
        .toBe(MAX_RECONNECT_OPTIONS);
  });

  it('remembers the last device, best-effort', () => {
    const storage = new FakeStorage();
    expect(loadLastDeviceSerial(storage)).toBe('');
    saveLastDeviceSerial('PHONE1', storage);
    expect(loadLastDeviceSerial(storage)).toBe('PHONE1');

    expect(loadLastDeviceSerial(null)).toBe('');
    expect(() => saveLastDeviceSerial('PHONE1', null)).not.toThrow();
    const broken = new BrokenStorage();
    expect(loadLastDeviceSerial(broken)).toBe('');
    expect(() => saveLastDeviceSerial('PHONE1', broken)).not.toThrow();
  });
});

describe('Android model discovery over WebADB', () => {
  it('queries ro.product.model and falls back to USB deviceName', async () => {
    const fakeAdb = {
      isConnected: true,
      deviceName: 'USB Fallback',
      async shell(cmd: string): Promise<Uint8Array> {
        const enc = (s: string) => new TextEncoder().encode(s);
        if (cmd === 'getprop ro.product.model') {
          return enc('Pixel 10 Pro XL\n');
        }
        return enc('');
      },
    } as unknown as WebAdbBridge;

    expect(await queryDeviceModel(fakeAdb)).toBe('Pixel 10 Pro XL');
  });
});

describe('fetchPublicHttps', () => {
  const blocked = (async () => {
                    throw new TypeError('Failed to fetch');
                  }) as unknown as typeof fetch;

  it('returns the reply of a readable site', async () => {
    const fetchFn = (async () => new Response('hello', {status: 404})) as
        unknown as typeof fetch;
    expect(await fetchPublicHttps(new URL('https://a.example/x'), fetchFn))
        .toEqual({status: 404, text: 'hello', verified: true});
  });

  it('passes a benchmark site the page cannot fetch as unverified',
     async () => {
       const url = new URL('https://chromium-workloads.web.app/speedometer/');
       expect(await fetchPublicHttps(url, blocked))
           .toEqual({status: 200, text: '', verified: false});
     });

  it('still fails when a Google API cannot be fetched', async () => {
    const url = new URL('https://versionhistory.googleapis.com/v1/chrome');
    await expect(fetchPublicHttps(url, blocked))
        .rejects.toThrow('Failed to fetch');
  });
});
