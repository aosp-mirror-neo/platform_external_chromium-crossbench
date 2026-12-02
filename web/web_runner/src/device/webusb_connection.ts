// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Finding Android devices over WebUSB and authenticating with their ADB
 * daemon.
 */

import {type AdbCredentialStore, AdbDaemonTransport} from '@yume-chan/adb';
import {type AdbDaemonWebUsbConnection, type AdbDaemonWebUsbDevice, AdbDaemonWebUsbDeviceManager} from '@yume-chan/adb-daemon-webusb';

import {errorMessage} from '../util/errors';

/**
 * The parts of WebUSB that are needed here. The DOM typings of this project
 * do not cover WebUSB, which also leaves the `USB` and `USBDevice` types in
 * the ADB library's declarations unresolved.
 */
interface WebUsbDevice {
  close(): Promise<void>;
}

/** `navigator.usb`. It is only handed to the ADB library. */
interface WebUsb {
  getDevices(): Promise<WebUsbDevice[]>;
  requestDevice(options: {filters: object[]}): Promise<WebUsbDevice>;
}

export interface ConnectOptions {
  /** Fired if ADB authentication is still waiting on the phone prompt. */
  onAuthPrompt?: () => void;
  /** Maximum milliseconds to wait for ADB RSA authentication (default 60s). */
  authTimeoutMs?: number;
}

const DEFAULT_AUTH_PROMPT_DELAY_MS = 1500;
const DEFAULT_AUTH_TIMEOUT_MS = 60_000;

const AUTH_TIMEOUT_MESSAGE =
    'Timed out waiting for USB debugging authorization on the Android ' +
    'device. Unlock the phone, tap "Allow", and reconnect.';

function getWebUsb(): WebUsb|null {
  if (typeof navigator === 'undefined') {
    return null;
  }
  return (navigator as Navigator & {usb?: WebUsb}).usb ?? null;
}

/**
 * Rewrites low-level WebUSB / `@yume-chan/adb-daemon-webusb` errors (including
 * its `"The device is already in used by another program"` message) into clear,
 * actionable instructions.
 */
export function formatWebUsbConnectError(err: unknown): string {
  const raw = errorMessage(err);
  if (/already in used? by another program/i.test(raw) ||
      /unable to claim interface/i.test(raw) || /claimInterface/i.test(raw) ||
      (err instanceof Error && err.name === 'DeviceBusyError')) {
    return 'This Android device is in use by another program (such as a ' +
        'local adb server or chrome://inspect). Run `adb kill-server` in ' +
        'your terminal or close the other program, then try again.';
  }
  return raw;
}

/** Shows the browser's device chooser. Returns null if it was dismissed. */
export async function requestUsbDevice(): Promise<AdbDaemonWebUsbDevice|null> {
  const usb = getWebUsb();
  if (!usb) {
    throw new Error(
        'WebUSB API is not supported in this browser. Please use a browser ' +
        'with WebUSB support (e.g. Google Chrome).');
  }
  const device = await new AdbDaemonWebUsbDeviceManager(usb).requestDevice();
  return device ?? null;
}

/**
 * The ADB devices this site has been granted access to. They can be
 * connected without the chooser dialog. Does not open or claim any device.
 */
export async function listKnownUsbDevices(): Promise<AdbDaemonWebUsbDevice[]> {
  const usb = getWebUsb();
  if (!usb) {
    return [];
  }
  try {
    const devices = await new AdbDaemonWebUsbDeviceManager(usb).getDevices();
    return devices.filter((device) => Boolean(device.serial));
  } catch {
    return [];
  }
}

/**
 * Authenticates with the ADB daemon behind an open USB connection. The user
 * may have to confirm this on the device: `onAuthPrompt` fires if it takes
 * long enough for that to be the likely reason.
 */
export async function authenticateUsbConnection(
    device: AdbDaemonWebUsbDevice, connection: AdbDaemonWebUsbConnection,
    credentialStore: AdbCredentialStore,
    options: ConnectOptions): Promise<AdbDaemonTransport> {
  const timers: Array<ReturnType<typeof setTimeout>> = [];
  try {
    if (options.onAuthPrompt) {
      timers.push(setTimeout(() => {
        options.onAuthPrompt?.();
      }, DEFAULT_AUTH_PROMPT_DELAY_MS));
    }
    const authentication = AdbDaemonTransport.authenticate({
      serial: device.serial || 'usb-device',
      connection,
      credentialStore,
    });
    const timeoutMs = options.authTimeoutMs ?? DEFAULT_AUTH_TIMEOUT_MS;
    if (timeoutMs <= 0) {
      return await authentication;
    }
    const timeout = new Promise<never>((_, reject) => {
      timers.push(setTimeout(() => {
        reject(new Error(AUTH_TIMEOUT_MESSAGE));
      }, timeoutMs));
    });
    return await Promise.race([authentication, timeout]);
  } finally {
    for (const timer of timers) {
      clearTimeout(timer);
    }
  }
}

/**
 * Lets go of a device whose connection attempt failed, so that it can be
 * opened again. `connection` is null if opening the device itself failed.
 */
export async function closeFailedUsbAttempt(
    device: AdbDaemonWebUsbDevice,
    connection: AdbDaemonWebUsbConnection|null): Promise<void> {
  if (connection) {
    try {
      await connection.writable.abort();
    } catch {
      // Stream may already be locked or closed.
    }
    try {
      await connection.readable.cancel();
    } catch {
      // Stream may already be locked or closed.
    }
  }
  try {
    const usbDevice: WebUsbDevice = device.raw;
    await usbDevice.close();
  } catch {
    // Device may already be closed or unplugged.
  }
}
