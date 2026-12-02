// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {allDevicesHeldElsewhere, deviceInUseMessage, deviceLockName, DeviceLockRegistry, type LockManagerLike} from '../../../src/device/device_locks';

/**
 * In-memory stand-in for `navigator.locks`, shared between registries to
 * simulate several tabs of the same site.
 */
class FakeLockManager implements LockManagerLike {
  readonly held = new Set<string>();

  async request(
      name: string, options: {ifAvailable: boolean},
      callback: (lock: unknown) => Promise<void>| void): Promise<unknown> {
    if (this.held.has(name)) {
      expect(options.ifAvailable).toBe(true);
      return callback(null);
    }
    this.held.add(name);
    try {
      return await callback({name});
    } finally {
      this.held.delete(name);
    }
  }

  async query(): Promise<{held?: Array<{name?: string}>}> {
    return {
      held: [
        ...Array.from(this.held, (name) => ({name})),
        // Locks of unrelated features must be ignored.
        {name: 'some-other-lock'},
        {},
      ],
    };
  }
}

/**
 * Like the browser, frees a lock a moment after its holder lets go, so that
 * it is briefly still listed as held.
 */
class SlowReleaseLockManager extends FakeLockManager {
  override async request(
      name: string, _options: {ifAvailable: boolean},
      callback: (lock: unknown) => Promise<void>| void): Promise<unknown> {
    if (this.held.has(name)) {
      return callback(null);
    }
    this.held.add(name);
    try {
      return await callback({name});
    } finally {
      await new Promise((resolve) => setTimeout(resolve, 5));
      this.held.delete(name);
    }
  }
}

/**
 * Takes its snapshot when asked but delivers it only when told to, like a
 * browser answering a query after the locks have changed again.
 */
class DelayedQueryLockManager extends FakeLockManager {
  private deliver: Array<() => void> = [];

  override async query(): Promise<{held?: Array<{name?: string}>}> {
    const snapshot = await super.query();
    await new Promise<void>((resolve) => this.deliver.push(resolve));
    return snapshot;
  }

  deliverSnapshots(): void {
    for (const resolve of this.deliver.splice(0)) {
      resolve();
    }
  }
}

class ThrowingLockManager implements LockManagerLike {
  request(): Promise<unknown> {
    return Promise.reject(new Error('locks unavailable'));
  }

  query(): Promise<{held?: Array<{name?: string}>}> {
    return Promise.reject(new Error('locks unavailable'));
  }
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('Device locks between tabs', () => {
  it('lets only one tab hold a device, until it is released', async () => {
    const locks = new FakeLockManager();
    const tabA = new DeviceLockRegistry(locks);
    const tabB = new DeviceLockRegistry(locks);

    expect(await tabA.acquire('PHONE1')).toBe(true);
    expect(await tabB.acquire('PHONE1')).toBe(false);
    // Asking again in the owning tab is harmless.
    expect(await tabA.acquire('PHONE1')).toBe(true);

    expect(await tabB.serialsHeldElsewhere()).toEqual(new Set(['PHONE1']));
    // A tab's own device is not "elsewhere".
    expect(await tabA.serialsHeldElsewhere()).toEqual(new Set());

    tabA.release('PHONE1');
    await settle();
    expect(locks.held.has(deviceLockName('PHONE1'))).toBe(false);
    expect(await tabB.serialsHeldElsewhere()).toEqual(new Set());
    expect(await tabB.acquire('PHONE1')).toBe(true);
  });

  it('does not mistake a lock it just released for another tab', async () => {
    const locks = new SlowReleaseLockManager();
    const tabA = new DeviceLockRegistry(locks);
    const tabB = new DeviceLockRegistry(locks);

    // A failed connection attempt: claim the device, then give it up.
    expect(await tabA.acquire('PHONE1')).toBe(true);
    tabA.release('PHONE1');

    // The browser still lists the lock, but it is this tab's own.
    expect(locks.held.has(deviceLockName('PHONE1'))).toBe(true);
    expect(await tabA.serialsHeldElsewhere()).toEqual(new Set());
    // Another tab cannot tell, and correctly sees it as taken for now.
    expect(await tabB.serialsHeldElsewhere()).toEqual(new Set(['PHONE1']));

    // Retrying straight away waits for the lock instead of failing.
    expect(await tabA.acquire('PHONE1')).toBe(true);
    expect(await tabA.serialsHeldElsewhere()).toEqual(new Set());
    tabA.release('PHONE1');
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(locks.held.size).toBe(0);
    expect(await tabB.serialsHeldElsewhere()).toEqual(new Set());
  });

  it('ignores its own lock in a snapshot that arrives late', async () => {
    const locks = new DelayedQueryLockManager();
    const tabA = new DeviceLockRegistry(locks);

    // A check starts just before a connection attempt...
    expect(await tabA.acquire('PHONE1')).toBe(true);
    const duringAttempt = tabA.serialsHeldElsewhere();
    await settle();
    // ...the attempt fails and the lock is given up and freed...
    tabA.release('PHONE1');
    await settle();
    expect(locks.held.size).toBe(0);
    // ...and only then does the snapshot, which still lists it, arrive.
    locks.deliverSnapshots();
    expect(await duringAttempt).toEqual(new Set());
  });

  it('ignores a lock taken and dropped while a snapshot is pending',
     async () => {
       const locks = new DelayedQueryLockManager();
       const tabA = new DeviceLockRegistry(locks);
       const tabB = new DeviceLockRegistry(locks);
       expect(await tabB.acquire('PHONE2')).toBe(true);

       // Order the browser may produce: lock granted, snapshot taken, lock
       // released, snapshot delivered.
       expect(await tabA.acquire('PHONE1')).toBe(true);
       const check = tabA.serialsHeldElsewhere();
       await settle();
       tabA.release('PHONE1');
       await settle();
       locks.deliverSnapshots();
       // Another tab's device is still reported.
       expect(await check).toEqual(new Set(['PHONE2']));
     });

  it('lets different tabs hold different devices', async () => {
    const locks = new FakeLockManager();
    const tabA = new DeviceLockRegistry(locks);
    const tabB = new DeviceLockRegistry(locks);

    expect(await tabA.acquire('PHONE1')).toBe(true);
    expect(await tabB.acquire('PHONE2')).toBe(true);
    expect(await tabA.serialsHeldElsewhere()).toEqual(new Set(['PHONE2']));

    tabA.releaseAll();
    tabB.releaseAll();
    await settle();
    expect(locks.held.size).toBe(0);
  });

  it('never blocks connecting when locks are missing or broken', async () => {
    const unsupported = new DeviceLockRegistry(null);
    expect(await unsupported.acquire('PHONE1')).toBe(true);
    expect(await unsupported.serialsHeldElsewhere()).toEqual(new Set());
    unsupported.release('PHONE1');

    const broken = new DeviceLockRegistry(new ThrowingLockManager());
    expect(await broken.acquire('PHONE1')).toBe(true);
    expect(await broken.serialsHeldElsewhere()).toEqual(new Set());
  });

  it('warns only when every known device is held by another tab', () => {
    const held = new Set(['PHONE1', 'PHONE2']);
    expect(allDevicesHeldElsewhere(['PHONE1'], held)).toBe(true);
    expect(allDevicesHeldElsewhere(['PHONE1', 'PHONE2'], held)).toBe(true);
    // A spare device can simply be connected, so there is nothing to warn of.
    expect(allDevicesHeldElsewhere(['PHONE1', 'PHONE3'], held)).toBe(false);
    // No known devices: the user has not paired anything yet.
    expect(allDevicesHeldElsewhere([], held)).toBe(false);
    expect(allDevicesHeldElsewhere(['PHONE1'], new Set())).toBe(false);
  });

  it('names the devices in the warning', () => {
    expect(deviceInUseMessage(['PHONE1']))
        .toBe(
            'Your device (PHONE1) is in use by another Crossbench Web Runner ' +
            'tab. Disconnect it there, or connect a different device.');
    expect(deviceInUseMessage([
      'PHONE1', 'PHONE2'
    ])).toContain('All your devices (PHONE1, PHONE2) are in use');
  });
});
