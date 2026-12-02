// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Coordinates USB device ownership between tabs of this site, using the Web
 * Locks API: a tab holds one lock per connected device for as long as it is
 * connected. The browser releases the lock when the tab closes or crashes, so
 * there are never stale "in use" markers.
 *
 * Locks are only visible to tabs on the same origin. Other sites, a host-side
 * adb server or chrome://inspect holding the device cannot be detected here.
 */

const DEVICE_LOCK_PREFIX = 'crossbench-web-runner-device:';

/** The subset of `navigator.locks` that is used here. */
export interface LockManagerLike {
  request(
      name: string, options: {ifAvailable: boolean},
      callback: (lock: unknown) => Promise<void>| void): Promise<unknown>;
  query(): Promise<{held?: Array<{name?: string}>}>;
}

function defaultLockManager(): LockManagerLike|null {
  if (typeof navigator === 'undefined') {
    return null;
  }
  // Not every browser has Web Locks, whatever the DOM typings say.
  return navigator.locks ?? null;
}

export function deviceLockName(serial: string): string {
  return `${DEVICE_LOCK_PREFIX}${serial}`;
}

/**
 * Returns whether a tab should warn that it cannot get a device: there are
 * known devices, and every one of them is held by another tab. A spare,
 * unheld device means the tab can simply use that one.
 */
export function allDevicesHeldElsewhere(
    knownSerials: ReadonlyArray<string>,
    heldElsewhere: ReadonlySet<string>): boolean {
  return knownSerials.length > 0 &&
      knownSerials.every((serial) => heldElsewhere.has(serial));
}

/** User-facing explanation for devices that other tabs are holding. */
export function deviceInUseMessage(serials: ReadonlyArray<string>): string {
  if (serials.length === 1) {
    return `Your device (${serials[0]}) is in use by another Crossbench ` +
        'Web Runner tab. Disconnect it there, or connect a different device.';
  }
  return `All your devices (${serials.join(', ')}) are in use by other ` +
      'Crossbench Web Runner tabs. Disconnect one there, or connect a ' +
      'different device.';
}

export class DeviceLockRegistry {
  // Serial number to the function that releases this tab's lock on it.
  private readonly releases = new Map<string, () => void>();
  // Serial number to a promise that settles once this tab's lock request is
  // over, which for a granted lock is when the browser has freed it.
  private readonly requests = new Map<string, Promise<void>>();
  // Locks this tab has given up but that the browser has not freed yet.
  // Until it has, they still show up as held and cannot be taken again.
  private readonly releasing = new Map<string, Promise<void>>();
  // One entry per lock snapshot being fetched: the serials this tab held at
  // any point since that fetch began. A snapshot can be older than the
  // moment it is read, so a lock this tab took and gave up in between would
  // otherwise look like another tab's.
  private readonly heldDuringQuery = new Set<Set<string>>();

  constructor(
      private readonly locks: LockManagerLike|null = defaultLockManager()) {}

  /**
   * Claims a device for this tab. Returns false only if another tab holds
   * it. Browsers without Web Locks, and unexpected failures, do not block
   * connecting: the lock is advisory.
   */
  async acquire(serial: string): Promise<boolean> {
    const locks = this.locks;
    if (!locks || this.releases.has(serial)) {
      return true;
    }
    // A lock this tab just gave up must be free before it can be retaken.
    await this.releasing.get(serial);
    return new Promise<boolean>((resolveAcquired) => {
      const holdLock = (lock: unknown) => {
        if (!lock) {
          this.requests.delete(serial);
          resolveAcquired(false);
          return undefined;
        }
        resolveAcquired(true);
        for (const seen of this.heldDuringQuery) {
          seen.add(serial);
        }
        // The lock is held until this promise settles.
        return new Promise<void>((release) => {
          this.releases.set(serial, release);
        });
      };
      try {
        const request =
            locks.request(deviceLockName(serial), {ifAvailable: true}, holdLock)
                .then(() => undefined, () => {
                  resolveAcquired(true);
                });
        this.requests.set(serial, request);
      } catch {
        resolveAcquired(true);
      }
    });
  }

  release(serial: string): void {
    const release = this.releases.get(serial);
    if (!release) {
      return;
    }
    this.releases.delete(serial);
    const freed = this.requests.get(serial);
    this.requests.delete(serial);
    if (freed) {
      this.releasing.set(serial, freed);
      void freed.then(() => {
        if (this.releasing.get(serial) === freed) {
          this.releasing.delete(serial);
        }
      });
    }
    release();
  }

  releaseAll(): void {
    for (const serial of Array.from(this.releases.keys())) {
      this.release(serial);
    }
  }

  /** Serial numbers of the devices held by other tabs of this site. */
  async serialsHeldElsewhere(): Promise<Set<string>> {
    const held = new Set<string>();
    if (!this.locks) {
      return held;
    }
    const ownDuringQuery =
        new Set<string>([...this.releases.keys(), ...this.releasing.keys()]);
    this.heldDuringQuery.add(ownDuringQuery);
    try {
      const snapshot = await this.locks.query();
      for (const lock of snapshot.held ?? []) {
        const name = lock.name ?? '';
        if (!name.startsWith(DEVICE_LOCK_PREFIX)) {
          continue;
        }
        const serial = name.slice(DEVICE_LOCK_PREFIX.length);
        // This tab's own locks are not "elsewhere". That includes ones it
        // held only while the snapshot was on its way, and ones it has
        // given up that the browser has not freed yet.
        if (!ownDuringQuery.has(serial) && !this.releases.has(serial) &&
            !this.releasing.has(serial)) {
          held.add(serial);
        }
      }
    } catch {
      // Without a snapshot there is nothing to warn about.
    } finally {
      this.heldDuringQuery.delete(ownDuringQuery);
    }
    return held;
  }
}
