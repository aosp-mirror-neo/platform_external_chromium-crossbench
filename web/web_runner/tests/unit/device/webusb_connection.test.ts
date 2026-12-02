// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {afterEach, describe, expect, it, vi} from 'vitest';

import {closeFailedUsbAttempt, formatWebUsbConnectError, listKnownUsbDevices, requestUsbDevice} from '../../../src/device/webusb_connection';

/** A `USBDevice` with an ADB interface, as far as the ADB library looks. */
function usbDevice(serialNumber: string) {
  return {
    serialNumber,
    vendorId: 0x18d1,
    productId: 0x4ee7,
    productName: 'Pixel',
    configurations: [{
      configurationValue: 1,
      interfaces: [{
        interfaceNumber: 0,
        alternates: [{
          alternateSetting: 0,
          interfaceClass: 0xff,
          interfaceSubclass: 0x42,
          interfaceProtocol: 1,
          endpoints: [],
        }],
      }],
    }],
  };
}

function stubWebUsb(usb: object): void {
  vi.stubGlobal('navigator', {usb});
}

describe('WebUSB device discovery', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('knows no devices, and cannot ask for one, without WebUSB', async () => {
    expect('usb' in navigator).toBe(false);
    expect(await listKnownUsbDevices()).toEqual([]);
    await expect(requestUsbDevice())
        .rejects.toThrow('WebUSB API is not supported in this browser.');
  });

  it('lists the granted devices that have an ADB interface', async () => {
    const noAdb = {...usbDevice('CAMERA'), configurations: []};
    stubWebUsb({
      getDevices: async () => [usbDevice('SERIAL1'), noAdb, usbDevice('')],
    });
    const devices = await listKnownUsbDevices();
    // The ADB library makes up a serial number for a device without one.
    expect(devices.map((device) => device.serial)).toEqual([
      'SERIAL1', '18d1x4ee7'
    ]);
    expect(devices[0].name).toBe('Pixel');
  });

  it('knows no devices if listing them fails', async () => {
    stubWebUsb({
      getDevices: async () => {
        throw new Error('SecurityError');
      },
    });
    expect(await listKnownUsbDevices()).toEqual([]);
  });

  it('returns the device chosen in the chooser', async () => {
    // The ADB library announces the chosen device with this DOM event.
    vi.stubGlobal('USBConnectionEvent', class {});
    const requestDevice = vi.fn(async () => usbDevice('SERIAL2'));
    stubWebUsb({requestDevice, dispatchEvent: () => true});
    const device = await requestUsbDevice();
    expect(device?.serial).toBe('SERIAL2');
    expect(requestDevice).toHaveBeenCalledTimes(1);
  });

  it('returns null if the chooser is dismissed, and passes failures on',
     async () => {
       const dismissed = new Error('No device selected.');
       dismissed.name = 'NotFoundError';
       stubWebUsb({
         requestDevice: async () => {
           throw dismissed;
         },
       });
       expect(await requestUsbDevice()).toBeNull();

       stubWebUsb({
         requestDevice: async () => {
           throw new Error('Must be handling a user gesture.');
         },
       });
       await expect(requestUsbDevice()).rejects.toThrow(/user gesture/);
     });
});

describe('formatWebUsbConnectError', () => {
  const inUse = /in use by another program .* `adb kill-server`/;

  it('explains what to do about a device that is in use', () => {
    expect(formatWebUsbConnectError(new Error('claimInterface failed')))
        .toMatch(inUse);
    const busy = new Error('busy');
    busy.name = 'DeviceBusyError';
    expect(formatWebUsbConnectError(busy)).toMatch(inUse);
    expect(formatWebUsbConnectError('Unable to claim interface.'))
        .toMatch(inUse);
  });

  it('passes other errors on as they are', () => {
    expect(formatWebUsbConnectError(new Error('No device selected.')))
        .toBe('No device selected.');
    expect(formatWebUsbConnectError('plain text')).toBe('plain text');
  });
});

describe('closeFailedUsbAttempt', () => {
  it('closes the device even if the streams cannot be closed', async () => {
    const close = vi.fn(async () => {});
    const device = {raw: {close}};
    const connection = {
      writable: {
        abort: async () => {
          throw new Error('locked');
        },
      },
      readable: {
        cancel: async () => {
          throw new Error('locked');
        },
      },
    };
    await closeFailedUsbAttempt(
        device as unknown as Parameters<typeof closeFailedUsbAttempt>[0],
        connection as unknown as Parameters<typeof closeFailedUsbAttempt>[1]);
    expect(close).toHaveBeenCalledTimes(1);
  });

  it('tolerates a device that cannot be closed or was never opened',
     async () => {
       const device = {
         raw: {
           close: async () => {
             throw new Error('unplugged');
           },
         },
       };
       await expect(
           closeFailedUsbAttempt(
               device as unknown as Parameters<typeof closeFailedUsbAttempt>[0],
               null))
           .resolves.toBeUndefined();
     });
});
