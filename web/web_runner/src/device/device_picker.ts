// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Decides which previously granted devices to offer for one-click
 * reconnection, and remembers which device was used last.
 *
 * The browser keeps a site's WebUSB permission for a device, so such a
 * device can be reopened without the chooser dialog. A click is still
 * required: the page never claims a device by itself.
 */

/** Above this many candidates, the chooser dialog is the clearer UI. */
export const MAX_RECONNECT_OPTIONS = 3;

const LAST_DEVICE_STORAGE_KEY = 'crossbench_web_runner_last_device_v1';

type SerialStorage = Pick<Storage, 'getItem'|'setItem'>;

function defaultStorage(): SerialStorage|null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    // Accessing localStorage can throw, e.g. when cookies are blocked.
    return null;
  }
}

/**
 * Returns the serial numbers to offer as "Reconnect" buttons: devices this
 * site may access that no other tab is holding, with the one used last
 * first. Returns nothing when there are too many to list.
 */
export function reconnectCandidates(
    knownSerials: ReadonlyArray<string>, heldElsewhere: ReadonlySet<string>,
    lastSerial: string): string[] {
  const free = Array.from(new Set(knownSerials))
                   .filter((serial) => serial && !heldElsewhere.has(serial));
  if (free.length > MAX_RECONNECT_OPTIONS) {
    return [];
  }
  const lastIndex = free.indexOf(lastSerial);
  if (lastIndex > 0) {
    free.splice(lastIndex, 1);
    free.unshift(lastSerial);
  }
  return free;
}

export function loadLastDeviceSerial(
    storage: SerialStorage|null = defaultStorage()): string {
  try {
    return storage?.getItem(LAST_DEVICE_STORAGE_KEY) ?? '';
  } catch {
    return '';
  }
}

export function saveLastDeviceSerial(
    serial: string, storage: SerialStorage|null = defaultStorage()): void {
  try {
    storage?.setItem(LAST_DEVICE_STORAGE_KEY, serial);
  } catch {
    // Remembering the device is best-effort.
  }
}
