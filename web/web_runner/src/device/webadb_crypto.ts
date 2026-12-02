// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * WebADB RSA Keypair Generation and IndexedDB Credential Store.
 */

import {type AdbCredentialStore, type AdbPrivateKey} from '@yume-chan/adb';

const ADB_CREDENTIALS_DB_NAME = 'adb_credentials';
const ADB_CREDENTIALS_DB_VERSION = 1;
const ADB_CREDENTIALS_STORE_NAME = 'keys';

/** A key as it is kept in IndexedDB. */
interface StoredAdbKey {
  buffer: Uint8Array|ArrayBuffer;
  name?: string;
}

function hasIndexedDb(): boolean {
  return typeof indexedDB !== 'undefined';
}

function openAdbCredentialDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request =
        indexedDB.open(ADB_CREDENTIALS_DB_NAME, ADB_CREDENTIALS_DB_VERSION);
    request.onupgradeneeded = (event) => {
      const db = (event.target as IDBOpenDBRequest).result;
      if (!db.objectStoreNames.contains(ADB_CREDENTIALS_STORE_NAME)) {
        db.createObjectStore(ADB_CREDENTIALS_STORE_NAME, {autoIncrement: true});
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

/**
 * Runs `run` in a transaction on the key store. Resolves, once the
 * transaction is complete, with what `run` passed to `setResult`, or with
 * `initialResult` if it passed nothing.
 */
async function withKeyStore<T>(
    mode: IDBTransactionMode,
    run: (store: IDBObjectStore, setResult: (val: T) => void) => void,
    initialResult: T,
    ): Promise<T> {
  const db = await openAdbCredentialDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(ADB_CREDENTIALS_STORE_NAME, mode);
    let result = initialResult;
    run(tx.objectStore(ADB_CREDENTIALS_STORE_NAME), (val) => {
      result = val;
    });
    tx.oncomplete = () => {
      db.close();
      resolve(result);
    };
    tx.onerror = () => {
      db.close();
      reject(tx.error);
    };
  });
}

async function getStoredAdbKeys(): Promise<AdbPrivateKey[]> {
  return withKeyStore<AdbPrivateKey[]>('readonly', (store, setResult) => {
    const req: IDBRequest<StoredAdbKey[]> = store.getAll();
    req.onsuccess = () => {
      setResult(req.result.map((item) => ({
                                 buffer: item.buffer instanceof Uint8Array ?
                                     item.buffer :
                                     new Uint8Array(item.buffer),
                                 name: item.name,
                               })));
    };
  }, []);
}

async function saveStoredAdbKey(key: AdbPrivateKey): Promise<void> {
  await withKeyStore('readwrite', (store) => {
    store.add({buffer: key.buffer, name: key.name});
  }, undefined);
}

/**
 * Persistent RSA Credential Store for WebADB authentication.
 * Uses Web Crypto API to generate RSA-2048 keys and IndexedDB for persistence.
 */
export class WebAdbCredentialStore implements AdbCredentialStore {
  private inMemoryKeys: AdbPrivateKey[] = [];

  async generateKey(): Promise<AdbPrivateKey> {
    if (!globalThis.crypto?.subtle) {
      throw new Error('Web Crypto API (crypto.subtle) is not available');
    }

    // ADB protocol mandates RSASSA-PKCS1-v1_5 with SHA-1 for adbd transport
    // authentication compatibility.
    const keyPair = await globalThis.crypto.subtle.generateKey(
        {
          name: 'RSASSA-PKCS1-v1_5',
          modulusLength: 2048,
          publicExponent: new Uint8Array([0x01, 0x00, 0x01]),
          hash: 'SHA-1',
        },
        true, ['sign']);

    const pkcs8 =
        await globalThis.crypto.subtle.exportKey('pkcs8', keyPair.privateKey);
    const key: AdbPrivateKey = {
      buffer: new Uint8Array(pkcs8),
      name: 'crossbench@web',
    };

    if (hasIndexedDb()) {
      await saveStoredAdbKey(key);
    } else {
      this.inMemoryKeys.push(key);
    }
    return key;
  }

  async * iterateKeys(): AsyncIterable<AdbPrivateKey> {
    yield* hasIndexedDb() ? await getStoredAdbKeys() : this.inMemoryKeys;
  }
}
