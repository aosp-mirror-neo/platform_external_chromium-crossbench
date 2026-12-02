// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Google Cloud Storage client for:
 * 1. Multi-archive WPR caching in IndexedDB (supporting `#generation` URLs).
 * 2. Uploading Crossbench `<uuid>.tar.gz` result archives to `gs://` buckets.
 */

import {readStreamBytes} from '../util/bytes';

const DB_NAME = 'crossbench_web_runner_gcs_cache';
const DB_VERSION = 1;
const STORE_NAME = 'archives';

// Guard against accidental multi-gigabyte browser memory exhaustion on upload.
const MAX_UPLOAD_ARCHIVE_BYTES = 512 * 1024 * 1024;

interface ParsedGcsUrl {
  bucket: string;
  objectName: string;
  generation?: string;
}

export interface CachedGcsArchive {
  url: string;
  filename: string;
  md5Hash: string;
  size: number;
  data: Uint8Array;
  downloadedAt: number;
}

interface GcsMetadata {
  name: string;
  bucket: string;
  size: number;
  md5Hash: string;
  generation?: string;
  updated?: string;
  etag?: string;
}

function splitGcsBucketAndPath(
    rawUrl: string, label = 'GCS URL'): {bucket: string; path: string} {
  const trimmed = rawUrl.trim();
  if (!trimmed.startsWith('gs://')) {
    throw new Error(`Invalid ${label} (must start with gs://): ${rawUrl}`);
  }
  const rest = trimmed.slice(5);
  const slashIdx = rest.indexOf('/');
  const bucket = slashIdx === -1 ? rest : rest.slice(0, slashIdx);
  const path = slashIdx === -1 ? '' : rest.slice(slashIdx + 1);
  if (!bucket || !/^[a-z0-9._-]+$/i.test(bucket)) {
    throw new Error(`Invalid GCS bucket name "${bucket}" in ${rawUrl}`);
  }
  return {bucket, path};
}

/** Parses a GCS object URL (`gs://bucket/path/to/object#12345`). */
export function parseGcsUrl(url: string): ParsedGcsUrl {
  const hashIdx = url.indexOf('#');
  const mainUrl = hashIdx === -1 ? url : url.slice(0, hashIdx);
  const rawGen = hashIdx === -1 ? '' : url.slice(hashIdx + 1).trim();
  if (rawGen && !/^\d+$/.test(rawGen)) {
    throw new Error(`Invalid GCS generation "${rawGen}" in URL: ${url}`);
  }
  const {bucket, path: objectName} = splitGcsBucketAndPath(mainUrl);
  if (!objectName) {
    throw new Error(`Invalid GCS URL (missing object path): ${url}`);
  }
  return rawGen ? {bucket, objectName, generation: rawGen} :
                  {bucket, objectName};
}

/**
 * Parses a GCS destination URL or bucket prefix (e.g.
 * `gs://web-power-crossbench-export/` or `gs://my-bucket/sub/dir/file.tar.gz`).
 */
export function resolveGcsUploadDestination(
    targetUrl: string, archiveFilename: string):
    {bucket: string; objectName: string; canonicalGsUrl: string} {
  if (!/^[a-zA-Z0-9_\-.]+\.(?:tar\.gz|tgz|zip)$/.test(archiveFilename) ||
      archiveFilename.includes('..')) {
    throw new Error(`Disallowed archive filename: ${archiveFilename}`);
  }
  const {bucket, path: prefix} =
      splitGcsBucketAndPath(targetUrl, 'upload target');
  if (prefix.split('/').includes('..')) {
    throw new Error(`Path traversal segment disallowed in ${targetUrl}`);
  }
  const isArchiveObject = /\.(?:tar\.gz|tgz|zip)$/.test(prefix);
  let objectName = archiveFilename;
  if (isArchiveObject) {
    objectName = prefix;
  } else if (prefix) {
    objectName = `${prefix.replace(/\/+$/, '')}/${archiveFilename}`;
  }
  return {
    bucket,
    objectName,
    canonicalGsUrl: `gs://${bucket}/${objectName}`,
  };
}

function safeFilename(name: string): string {
  return name.replace(/[^a-zA-Z0-9+\-_.]/g, '_').substring(0, 255);
}

function getExpectedArchiveFilename(url: string, md5Hash: string): string {
  const {objectName} = parseGcsUrl(url);
  const baseName = objectName.slice(objectName.lastIndexOf('/') + 1);
  const lastDot = baseName.lastIndexOf('.');
  const stem = lastDot !== -1 ? baseName.slice(0, lastDot) : baseName;
  const ext = lastDot !== -1 ? baseName.slice(lastDot) : '';
  return `${stem}_${safeFilename(md5Hash)}${ext}`;
}

function openGcsCacheDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('IndexedDB is not available in this environment.'));
      return;
    }
    const request = indexedDB.open(DB_NAME, DB_VERSION);
    const timeout = setTimeout(() => {
      reject(new Error('IndexedDB open timed out'));
    }, 3000);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE_NAME)) {
        request.result.createObjectStore(STORE_NAME, {keyPath: 'url'});
      }
    };
    request.onsuccess = () => {
      clearTimeout(timeout);
      resolve(request.result);
    };
    request.onerror = () => {
      clearTimeout(timeout);
      reject(request.error);
    };
  });
}

async function withArchiveStore<T>(
    mode: IDBTransactionMode,
    run: (store: IDBObjectStore) => IDBRequest<T>,
    ): Promise<T> {
  const db = await openGcsCacheDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, mode);
    const req = run(tx.objectStore(STORE_NAME));
    // Settle on the transaction, not the request. A write that does not fit
    // in the browser's storage aborts the transaction without failing the
    // request, and data only counts as stored once the transaction commits.
    tx.oncomplete = () => {
      db.close();
      resolve(req.result);
    };
    const fail = () => {
      db.close();
      reject(tx.error ?? req.error ?? new Error('IndexedDB write aborted.'));
    };
    tx.onabort = fail;
    tx.onerror = fail;
  });
}

export async function getCachedGcsArchive(url: string):
    Promise<CachedGcsArchive|null> {
  try {
    const res =
        await withArchiveStore('readonly', (store) => store.get(url.trim()));
    if (!res?.data) {
      return null;
    }
    if (!(res.data instanceof Uint8Array)) {
      res.data = new Uint8Array(res.data);
    }
    return res as CachedGcsArchive;
  } catch {
    return null;
  }
}

async function setCachedGcsArchive(archive: CachedGcsArchive): Promise<void> {
  try {
    await withArchiveStore('readwrite', (store) => store.put(archive));
  } catch (err) {
    const megabytes = (archive.size / (1024 * 1024)).toFixed(1);
    const reason = err instanceof Error ? err.message : String(err);
    throw new Error(
        `Could not store ${archive.filename} (${megabytes} MB) in this ` +
        `browser: ${reason} Incognito windows and nearly full disks have ` +
        'little storage; try a regular window or free up space.');
  }
}

export async function deleteCachedGcsArchive(url: string): Promise<void> {
  await withArchiveStore('readwrite', (store) => store.delete(url.trim()));
}

/**
 * Returns the piece of `data` starting at `offset`, at most `length` bytes
 * long. Without a length the rest of the data is returned.
 */
export function sliceArchiveChunk(
    data: Uint8Array, offset: number = 0, length?: number): Uint8Array {
  const start = Math.max(0, Math.min(Math.floor(offset) || 0, data.length));
  const end = length === undefined || !Number.isFinite(length) ?
      data.length :
      Math.min(data.length, start + Math.max(0, Math.floor(length)));
  return data.subarray(start, end);
}

async function fetchGcsEndpoint(
    url: string, token: string, extraInit?: RequestInit): Promise<Response> {
  if (!url.startsWith('https://storage.googleapis.com/')) {
    throw new Error(`GCS request must use HTTPS origin: ${url}`);
  }
  const headers = new Headers(extraInit?.headers);
  if (token && token.trim()) {
    headers.set('Authorization', `Bearer ${token.trim()}`);
  }
  const init: RequestInit = {
    ...extraInit,
    headers,
  };

  try {
    return await fetch(url, init);
  } catch (err) {
    const isLocalDev = typeof window !== 'undefined' &&
        (window.location?.hostname === '127.0.0.1' ||
         window.location?.hostname === 'localhost');
    if (isLocalDev && err instanceof TypeError) {
      const proxyUrl =
          url.replace('https://storage.googleapis.com/', '/gcs-proxy/');
      return await fetch(proxyUrl, init);
    }
    throw err;
  }
}

/** Cloud Storage bucket holding Crossbench's pre-recorded WPR archives. */
export const PARTNER_LOADLINE_BUCKET = 'chrome-partner-loadline';

/** One-time access request form for `PARTNER_LOADLINE_BUCKET`. */
export const PARTNER_LOADLINE_ACCESS_FORM_URL =
    'https://docs.google.com/forms/d/e/' +
    '1FAIpQLSdCb1LYPlDEKuOd1lP21yZ9YDEvjq-9W0a5X9k7QxM_YjskzA/viewform';

const KNOWN_AUTH_REQUIRED_BUCKETS = new Set([
  PARTNER_LOADLINE_BUCKET,
  'chrome-signed',
  'web-power-crossbench-export',
]);

/**
 * True when `url` belongs to a known ACL-protected GCS bucket where anonymous
 * requests always return 401, avoiding noisy unauthenticated DevTools 401 logs.
 */
export function bucketRequiresOAuth(url: string): boolean {
  try {
    return KNOWN_AUTH_REQUIRED_BUCKETS.has(parseGcsUrl(url).bucket);
  } catch {
    return false;
  }
}

type GcsOperation = 'metadata'|'download'|'upload';

/**
 * - `unauthorized`: there were no credentials, or Cloud Storage refused them
 *   (HTTP 401 or 403).
 * - `not-found`: the object does not exist (HTTP 404).
 * - `failed`: any other HTTP failure.
 */
type GcsFailure = 'unauthorized'|'not-found'|'failed';

/**
 * Why Cloud Storage refused a request with HTTP 401 or 403:
 * - `unauthenticated`: missing, invalid or expired credentials (HTTP 401).
 * - `forbidden`: the signed-in account lacks access to the bucket (HTTP 403).
 * - `missing-scope`: the token was not granted the Cloud Storage OAuth scope.
 */
export type GcsAuthReason = 'unauthenticated'|'forbidden'|'missing-scope';

export interface GcsErrorDetails {
  bucket?: string;
  status?: number;
  authReason?: GcsAuthReason;
  accountEmail?: string;
}

function failureForStatus(status: number): GcsFailure {
  if (status === 401 || status === 403) {
    return 'unauthorized';
  }
  return status === 404 ? 'not-found' : 'failed';
}

/** A Cloud Storage request that did not succeed. */
export class GcsError extends Error {
  readonly bucket: string;
  readonly status: number;
  readonly authReason?: GcsAuthReason;
  readonly accountEmail: string;

  constructor(
      message: string, readonly operation: GcsOperation,
      readonly failure: GcsFailure, details?: GcsErrorDetails) {
    super(message);
    this.name = 'GcsError';
    this.bucket = details?.bucket ?? '';
    this.status = details?.status ?? 0;
    this.authReason = details?.authReason;
    this.accountEmail = details?.accountEmail ?? '';
  }
}

/** True if reading an object failed for lack of valid credentials. */
export function isGcsAuthError(err: unknown): boolean {
  return err instanceof GcsError && err.operation !== 'upload' &&
      err.failure === 'unauthorized';
}

/** True if an upload failed for lack of valid credentials. */
export function isGcsUploadAuthError(err: unknown): boolean {
  return err instanceof GcsError && err.operation === 'upload' &&
      err.failure === 'unauthorized';
}

/** True if the object whose metadata was asked for does not exist. */
export function isGcsNotFoundError(err: unknown): boolean {
  return err instanceof GcsError && err.operation === 'metadata' &&
      err.failure === 'not-found';
}

// How Cloud Storage words a token that was not granted a storage scope.
const INSUFFICIENT_SCOPE_RE =
    /insufficient (?:authentication scopes|permission)/i;
// Cloud Storage 403 bodies typically start with "<email> does not have ...".
const GCS_DENIED_ACCOUNT_RE = /^([^\s@]+@[^\s@]+\.[^\s@]+)\s+does not have\b/i;

/**
 * Explains a 401 or 403 with Cloud Storage's own reason. It tells a sign-in
 * that lacks the storage permission apart from an account that has no access
 * to the bucket, which the status code alone does not.
 */
async function gcsAuthFailureInfo(res: Response, fallback: string):
    Promise<{detail: string; authReason: GcsAuthReason; accountEmail: string}> {
  let reason = '';
  try {
    const message: unknown = (await res.json())?.error?.message;
    reason = typeof message === 'string' ? message.trim() : '';
  } catch {
    // No JSON body to quote.
  }
  if (INSUFFICIENT_SCOPE_RE.test(reason)) {
    return {
      detail: 'The sign-in did not include Cloud Storage access. Sign in ' +
          'again and allow \u201cView your data in Google Cloud ' +
          'Storage\u201d on Google\u2019s permission screen.',
      authReason: 'missing-scope',
      accountEmail: '',
    };
  }
  const accountMatch = GCS_DENIED_ACCOUNT_RE.exec(reason);
  return {
    detail: reason || fallback,
    authReason: res.status === 401 ? 'unauthenticated' : 'forbidden',
    accountEmail: accountMatch ? accountMatch[1] : '',
  };
}

export async function fetchGcsMetadata(
    url: string, token: string): Promise<GcsMetadata> {
  const {bucket, objectName, generation} = parseGcsUrl(url);
  const encodedObject = encodeURIComponent(objectName);
  const genQuery =
      generation ? `?generation=${encodeURIComponent(generation)}` : '';
  const metaUrl = `https://storage.googleapis.com/storage/v1/b/${bucket}/o/${
      encodedObject}${genQuery}`;

  const res = await fetchGcsEndpoint(metaUrl, token);
  if (!res.ok) {
    if (res.status === 401 || res.status === 403) {
      const {detail, authReason, accountEmail} = await gcsAuthFailureInfo(
          res, 'Ensure you are signed in with an authorized account.');
      throw new GcsError(
          `GCS authorization failed (${res.status}). ${detail}`, 'metadata',
          'unauthorized',
          {bucket, status: res.status, authReason, accountEmail});
    }
    throw new GcsError(
        `Failed to fetch GCS metadata (${res.status}).`, 'metadata',
        failureForStatus(res.status), {bucket, status: res.status});
  }
  const json = await res.json();
  return {
    name: json.name || objectName,
    bucket: json.bucket || bucket,
    size: parseInt(json.size || '0', 10),
    md5Hash: json.md5Hash || '',
    generation: json.generation ? String(json.generation) : generation,
    updated: json.updated,
    etag: json.etag,
  };
}

export async function downloadGcsArchive(
    url: string,
    token: string,
    onProgress?: (loaded: number, total: number) => void,
    ): Promise<CachedGcsArchive> {
  const normalizedUrl = url.trim();
  const {bucket, objectName, generation} = parseGcsUrl(normalizedUrl);
  const encodedObject = encodeURIComponent(objectName);

  const metadata = await fetchGcsMetadata(normalizedUrl, token);
  if (!metadata.md5Hash || !metadata.md5Hash.trim()) {
    throw new Error(`GCS metadata for ${normalizedUrl} is missing md5Hash.`);
  }

  const genParam =
      generation ? `&generation=${encodeURIComponent(generation)}` : '';
  const mediaUrl = `https://storage.googleapis.com/storage/v1/b/${bucket}/o/` +
      `${encodedObject}?alt=media${genParam}`;
  const res = await fetchGcsEndpoint(mediaUrl, token);
  if (!res.ok) {
    if (res.status === 401 || res.status === 403) {
      const {detail, authReason, accountEmail} = await gcsAuthFailureInfo(
          res, 'Please sign in or renew your session.');
      throw new GcsError(
          `GCS download authorization error (${res.status}). ${detail}`,
          'download', 'unauthorized',
          {bucket, status: res.status, authReason, accountEmail});
    }
    throw new GcsError(
        `GCS download failed (${res.status}).`, 'download',
        failureForStatus(res.status), {bucket, status: res.status});
  }

  const contentLengthHeader = res.headers.get('Content-Length');
  const totalBytes = contentLengthHeader ? parseInt(contentLengthHeader, 10) :
                                           metadata.size || 0;

  let completeData: Uint8Array;
  if (res.body) {
    completeData = await readStreamBytes(
        res.body,
        onProgress ? (loaded) => onProgress(loaded, totalBytes) : undefined);
  } else {
    completeData = new Uint8Array(await res.arrayBuffer());
    onProgress?.(completeData.length, completeData.length);
  }

  const filename = getExpectedArchiveFilename(normalizedUrl, metadata.md5Hash);
  const archive: CachedGcsArchive = {
    url: normalizedUrl,
    filename,
    md5Hash: metadata.md5Hash,
    size: completeData.length,
    data: completeData,
    downloadedAt: Date.now(),
  };

  const isTransientApkBundle = /\.apks?$/i.test(objectName);
  if (!isTransientApkBundle) {
    await setCachedGcsArchive(archive);
  }
  return archive;
}

/**
 * Uploads a `.tar.gz` Crossbench results archive to a GCS bucket via the GCS
 * JSON Upload API.
 *
 * TODO(security): Malware scanning / CDR is not performed client-side because
 * the uploaded tarball is generated locally in-browser from Crossbench's
 * MEMFS output directory and sent directly to the user's own GCS bucket.
 */
export async function uploadGcsArchive(
    targetUrl: string,
    archiveFilename: string,
    bytes: Uint8Array,
    token: string,
    ): Promise<string> {
  if (!token || !token.trim()) {
    throw new GcsError(
        'Uploading to Google Cloud Storage requires an active OAuth session ' +
            'with write access.',
        'upload', 'unauthorized');
  }
  if (bytes.byteLength === 0) {
    throw new Error('Cannot upload an empty results archive.');
  }
  if (bytes.byteLength > MAX_UPLOAD_ARCHIVE_BYTES) {
    throw new Error(
        `Results archive (${(bytes.byteLength / 1024 / 1024).toFixed(1)} MB) ` +
        `exceeds maximum upload limit (${
            MAX_UPLOAD_ARCHIVE_BYTES / 1024 / 1024} MB).`);
  }

  // Verify gzip magic bytes (0x1f 0x8b) when uploading a .tar.gz archive.
  if ((archiveFilename.endsWith('.tar.gz') ||
       archiveFilename.endsWith('.tgz')) &&
      (bytes.byteLength < 2 || bytes[0] !== 0x1f || bytes[1] !== 0x8b)) {
    throw new Error('Archive failed gzip header validation.');
  }

  const {bucket, objectName, canonicalGsUrl} =
      resolveGcsUploadDestination(targetUrl, archiveFilename);
  const uploadEndpoint =
      `https://storage.googleapis.com/upload/storage/v1/b/${bucket}/o` +
      `?uploadType=media&name=${encodeURIComponent(objectName)}`;

  const contentType =
      archiveFilename.endsWith('.zip') ? 'application/zip' : 'application/gzip';
  const payloadCopy = new Uint8Array(bytes.byteLength);
  payloadCopy.set(bytes);

  const res = await fetchGcsEndpoint(uploadEndpoint, token, {
    method: 'POST',
    headers: {
      'Content-Type': contentType,
    },
    body: payloadCopy,
  });

  if (!res.ok) {
    if (res.status === 401 || res.status === 403) {
      throw new GcsError(
          `GCS upload permission denied (${res.status}). Ensure your Google ` +
              `account has write access to gs://${bucket}/ and read/write ` +
              'OAuth scope is granted.',
          'upload', 'unauthorized', {
            bucket,
            status: res.status,
            authReason: res.status === 401 ? 'unauthenticated' : 'forbidden',
          });
    }
    throw new GcsError(
        `GCS upload failed (${res.status} ${res.statusText}).`, 'upload',
        failureForStatus(res.status), {bucket, status: res.status});
  }

  return canonicalGsUrl;
}
