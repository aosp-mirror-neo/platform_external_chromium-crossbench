// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {afterEach, describe, expect, it, vi} from 'vitest';

import {fetchGcsMetadata, GcsError, isGcsAuthError, isGcsUploadAuthError, parseGcsUrl, resolveGcsUploadDestination, uploadGcsArchive} from '../../../src/cloud/gcs_client';
import {clearAllAuthTokens} from '../../../src/cloud/gis_auth';

describe('GCS URL Parsing, Generation Support, and Upload', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    clearAllAuthTokens();
    localStorage.clear();
  });

  it('parses standard and #generation GCS URLs', () => {
    expect(parseGcsUrl('gs://chrome-partner-loadline/archive_phone.wprgo'))
        .toEqual({
          bucket: 'chrome-partner-loadline',
          objectName: 'archive_phone.wprgo',
        });

    expect(parseGcsUrl(
               'gs://chrome-partner-loadline/power/' +
               'cnn_20260513.wprgo#1778683962813986'))
        .toEqual({
          bucket: 'chrome-partner-loadline',
          objectName: 'power/cnn_20260513.wprgo',
          generation: '1778683962813986',
        });

    expect(
        () => parseGcsUrl(
            'gs://chrome-partner-loadline/power/cnn.wprgo#notanumber'))
        .toThrow(/Invalid GCS generation/);
  });

  it('resolves upload bucket destinations and rejects path traversal', () => {
    expect(resolveGcsUploadDestination(
               'gs://web-power-crossbench-export/', '1234-uuid.tar.gz'))
        .toEqual({
          bucket: 'web-power-crossbench-export',
          objectName: '1234-uuid.tar.gz',
          canonicalGsUrl: 'gs://web-power-crossbench-export/1234-uuid.tar.gz',
        });

    expect(
        resolveGcsUploadDestination('gs://my-bucket/team/runs', 'abcd.tar.gz'))
        .toEqual({
          bucket: 'my-bucket',
          objectName: 'team/runs/abcd.tar.gz',
          canonicalGsUrl: 'gs://my-bucket/team/runs/abcd.tar.gz',
        });

    expect(
        () => resolveGcsUploadDestination(
            'gs://my-bucket/../escape/', 'abcd.tar.gz'))
        .toThrow(/traversal/);
    expect(
        () => resolveGcsUploadDestination('gs://my-bucket/', '../evil.tar.gz'))
        .toThrow(/Disallowed archive filename/);
  });

  it('validates gzip magic bytes and uploads tar.gz with Bearer header',
     async () => {
       const fetchSpy =
           vi.spyOn(globalThis, 'fetch')
               .mockResolvedValue(new Response(
                   JSON.stringify({name: 'run1.tar.gz'}), {status: 200}));

       // Gzip magic header 0x1f 0x8b.
       const gzPayload = new Uint8Array([0x1f, 0x8b, 0x08, 0x00, 0x01, 0x02]);
       const url = await uploadGcsArchive(
           'gs://web-power-crossbench-export/',
           'run1.tar.gz',
           gzPayload,
           'mock-oauth-write-token',
       );
       expect(url).toBe('gs://web-power-crossbench-export/run1.tar.gz');
       expect(fetchSpy).toHaveBeenCalledTimes(1);

       const [reqUrl, reqInit] = fetchSpy.mock.calls[0];
       expect(reqUrl).toBe(
           'https://storage.googleapis.com/upload/storage/v1/b/' +
           'web-power-crossbench-export/o?uploadType=media&name=run1.tar.gz');
       const headers = reqInit?.headers as Headers;
       expect(headers.get('Authorization'))
           .toBe('Bearer mock-oauth-write-token');
       expect(headers.get('Content-Type')).toBe('application/gzip');

       // Reject non-gzip bytes claiming to be .tar.gz.
       await expect(uploadGcsArchive(
                        'gs://web-power-crossbench-export/', 'bad.tar.gz',
                        new Uint8Array([0x50, 0x4b]), 'mock-oauth-write-token'))
           .rejects.toThrow(/gzip header validation/);
     });

  it('quotes the reason Cloud Storage gives for a 403', async () => {
    const forbidden = (message: string) => new Response(
        JSON.stringify({error: {code: 403, message}}), {status: 403});
    const failure = async () => {
      try {
        await fetchGcsMetadata('gs://bucket/restricted.wprgo', 'token');
      } catch (err) {
        return err as GcsError;
      }
      throw new Error('Expected the metadata fetch to fail.');
    };
    vi.spyOn(globalThis, 'fetch')
        .mockResolvedValueOnce(forbidden(
            'user@example.com does not have storage.objects.get access.'))
        .mockResolvedValueOnce(
            forbidden('Request had insufficient authentication scopes.'))
        .mockResolvedValueOnce(new Response('Forbidden', {status: 403}));

    const noAccess = await failure();
    expect(noAccess.message)
        .toBe(
            'GCS authorization failed (403). user@example.com does not ' +
            'have storage.objects.get access.');
    expect(isGcsAuthError(noAccess)).toBe(true);
    expect(noAccess.bucket).toBe('bucket');
    expect(noAccess.status).toBe(403);
    expect(noAccess.authReason).toBe('forbidden');
    expect(noAccess.accountEmail).toBe('user@example.com');

    const noScope = await failure();
    expect(noScope.message).toContain('did not include Cloud Storage access');
    expect(isGcsAuthError(noScope)).toBe(true);
    expect(noScope.authReason).toBe('missing-scope');
    expect(noScope.accountEmail).toBe('');

    // Without a readable reason the generic advice is kept.
    const generic = await failure();
    expect(generic.message)
        .toBe(
            'GCS authorization failed (403). Ensure you are signed in with ' +
            'an authorized account.');
    expect(generic.authReason).toBe('forbidden');
    expect(generic.accountEmail).toBe('');
  });

  it('distinguishes 401/403 GCS auth errors from 404 errors', async () => {
    vi.spyOn(globalThis, 'fetch')
        .mockResolvedValueOnce(new Response('Unauthorized', {status: 401}))
        .mockResolvedValueOnce(new Response('Not Found', {status: 404}))
        .mockResolvedValueOnce(new Response('Forbidden', {status: 403}));

    let err401: unknown;
    try {
      await fetchGcsMetadata('gs://bucket/restricted.wprgo', '');
    } catch (err) {
      err401 = err;
    }
    expect(isGcsAuthError(err401)).toBe(true);
    expect((err401 as GcsError).authReason).toBe('unauthenticated');
    expect((err401 as GcsError).status).toBe(401);

    let err404: unknown;
    try {
      await fetchGcsMetadata('gs://bucket/missing.wprgo', '');
    } catch (err) {
      err404 = err;
    }
    expect(isGcsAuthError(err404)).toBe(false);

    let uploadErr403: unknown;
    try {
      await uploadGcsArchive(
          'gs://web-power-crossbench-export/',
          'run1.tar.gz',
          new Uint8Array([0x1f, 0x8b, 0x08]),
          'wrong-account-token',
      );
    } catch (err) {
      uploadErr403 = err;
    }
    expect(isGcsUploadAuthError(uploadErr403)).toBe(true);
    expect((uploadErr403 as GcsError).bucket)
        .toBe('web-power-crossbench-export');
    expect((uploadErr403 as GcsError).authReason).toBe('forbidden');
  });
});
