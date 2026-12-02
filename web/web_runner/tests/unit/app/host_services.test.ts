// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it, vi} from 'vitest';

import {HostServices} from '../../../src/app/host_services';
import * as gcsClient from '../../../src/cloud/gcs_client';
import {type WebAdbBridge} from '../../../src/device/webadb_bridge';

function createStubAdb(overrides: Record<string, unknown> = {}): WebAdbBridge {
  return {
    isConnected: true,
    shell: vi.fn(async () => new Uint8Array([65])),
    push: vi.fn(async () => {}),
    pull: vi.fn(async () => new Uint8Array([1, 2, 3, 4, 5])),
    httpGetOverSocket: vi.fn(async () => ({status: 200, text: 'wpr-ok'})),
    spawnProcess: vi.fn(async () => 7),
    writeProcessStdin: vi.fn(async () => {}),
    closeProcessStdin: vi.fn(async () => {}),
    readProcessLog: vi.fn(
        () => ({text: 'hi', nextOffset: 2, isExited: false, exitCode: null})),
    killProcess: vi.fn(async () => {}),
    ...overrides,
  } as unknown as WebAdbBridge;
}

describe('HostServices', () => {
  it('streams pulled files and GCS objects in chunks and drops finished ' +
         'buffers',
     async () => {
       let gcsLoads = 0;
       const services = new HostServices({
         adb: createStubAdb(),
         loadGcsObject: async () => {
           gcsLoads++;
           return new Uint8Array([10, 20, 30, 40, 50]);
         },
         readStdin: async () => ({kind: 'eof'}),
         log: () => {},
       });

       expect(Array.from(await services.gcsDownloadChunk('gs://b/a', 0, 3)))
           .toEqual([10, 20, 30]);
       expect(Array.from(await services.gcsDownloadChunk('gs://b/a', 3, 3)))
           .toEqual([40, 50]);
       expect(gcsLoads).toBe(1);

       // Once finished, a fresh transfer from offset 0 reloads cleanly.
       expect(Array.from(await services.gcsDownloadChunk('gs://b/a', 0, 2)))
           .toEqual([10, 20]);
       expect(gcsLoads).toBe(2);

       expect(Array.from(await services.pullFileChunk('/sdcard/t.pb', 0, 3)))
           .toEqual([1, 2, 3]);
       expect(Array.from(await services.pullFileChunk('/sdcard/t.pb', 3, 3)))
           .toEqual([4, 5]);
     });

  it('returns null from gcsGetMetadata on 404 and falls back to ' +
         'loadGcsObject on auth errors',
     async () => {
       let cachedEntry: gcsClient.CachedGcsArchive|null = null;
       const cacheSpy = vi.spyOn(gcsClient, 'getCachedGcsArchive')
                            .mockImplementation(async () => cachedEntry);
       const metaSpy = vi.spyOn(gcsClient, 'fetchGcsMetadata')
                           .mockRejectedValueOnce(new gcsClient.GcsError(
                               'not found', 'metadata', 'not-found'))
                           .mockRejectedValueOnce(new gcsClient.GcsError(
                               'unauth', 'metadata', 'unauthorized'))
                           .mockRejectedValueOnce(new gcsClient.GcsError(
                               'unauth', 'metadata', 'unauthorized'));

       let allowDownload = true;
       const services = new HostServices({
         adb: createStubAdb(),
         loadGcsObject: async (url) => {
           if (!allowDownload) {
             throw new Error('sign-in cancelled');
           }
           cachedEntry = {
             url,
             filename: 'archive_abc.wprgo',
             md5Hash: 'abc==',
             size: 42,
             data: new Uint8Array(42),
             downloadedAt: 1,
           };
           return cachedEntry.data;
         },
         readStdin: async () => ({kind: 'eof'}),
         log: () => {},
       });

       expect(await services.gcsGetMetadata('gs://b/missing')).toBeNull();
       expect(await services.gcsGetMetadata('gs://b/private')).toEqual({
         name: 'archive_abc.wprgo',
         md5Hash: 'abc==',
         size: 42,
       });

       cachedEntry = null;
       allowDownload = false;
       await expect(services.gcsGetMetadata('gs://b/denied'))
           .rejects.toThrow('sign-in cancelled');
       cacheSpy.mockRestore();
       metaSpy.mockRestore();
     });

  it('routes loopback HTTP GETs over the device socket and blocks non-HTTPS',
     async () => {
       const adb = createStubAdb();
       const services = new HostServices({
         adb,
         loadGcsObject: async () => new Uint8Array(0),
         readStdin: async () => ({kind: 'line', text: 'ok'}),
         log: () => {},
       });

       expect(await services.httpGet('http://127.0.0.1:8080/healthz'))
           .toEqual({status: 200, text: 'wpr-ok'});
       expect(adb.httpGetOverSocket)
           .toHaveBeenCalledWith('tcp:8080', '/healthz', '127.0.0.1:8080');

       await expect(services.httpGet('http://example.com/insecure'))
           .rejects.toThrow('Disallowed HTTP GET protocol');
       await expect(services.httpGet('https://127.0.0.1:8443/'))
           .rejects.toThrow('Unsupported device loopback protocol');

       expect(await services.readStdin('Prompt?', 100))
           .toEqual({kind: 'line', text: 'ok'});
     });
});
