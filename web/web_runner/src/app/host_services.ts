// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The page's implementation of the host API: what the engine worker needs
 * from the device, from Cloud Storage and from the user while it runs
 * Crossbench.
 */

import {fetchGcsMetadata, getCachedGcsArchive, isGcsAuthError, isGcsNotFoundError, sliceArchiveChunk} from '../cloud/gcs_client';
import {getEffectiveAccessToken} from '../cloud/gis_auth';
import {CdpClient} from '../device/cdp_client';
import {getBrowserUpgradePath} from '../device/devtools_discovery';
import {type WebAdbBridge} from '../device/webadb_bridge';
import {type AsyncHostApi, type CdpReply, type GcsObjectInfo, type HttpReply, type ProcessLogChunk, type StdinReply} from '../protocol/host_api';
import {type JsonObject, type JsonValue} from '../protocol/sync_channel';
import {type LogHandler} from '../protocol/worker_protocol';
import {errorMessage} from '../util/errors';

// Chrome opens its DevTools socket a moment after it starts.
const DEVTOOLS_CONNECT_ATTEMPTS = 20;
const DEVTOOLS_RETRY_DELAY_MS = 500;

const LOOPBACK_HOSTS: ReadonlySet<string> = new Set(['127.0.0.1', 'localhost']);

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * Fetches a public HTTPS URL on behalf of Crossbench. Google APIs must be
 * readable, as Crossbench parses their replies. Other URLs are benchmark sites
 * that Crossbench only checks for reachability and that the device, not this
 * page, loads. The page's CSP and COEP block fetching most of them, so a
 * failed fetch is reported as unverified instead of as an unreachable site.
 */
export async function fetchPublicHttps(url: URL, fetchFn: typeof fetch = fetch):
    Promise<HttpReply&{verified: boolean}> {
  try {
    const response = await fetchFn(url.href);
    return {
      status: response.status,
      text: await response.text(),
      verified: true,
    };
  } catch (error) {
    if (url.hostname.endsWith('.googleapis.com')) {
      throw error;
    }
    return {status: 200, text: '', verified: false};
  }
}

/**
 * Serves a file in pieces. The file is loaded when its first piece is asked
 * for, kept until its last piece was handed out, and then forgotten.
 */
class ChunkedFileReader {
  private readonly loaded = new Map<string, Uint8Array>();

  async read(
      key: string, offset: number, length: number,
      load: () => Promise<Uint8Array>): Promise<Uint8Array> {
    let data = offset > 0 ? this.loaded.get(key) : undefined;
    if (!data) {
      data = await load();
      this.loaded.set(key, data);
    }
    const chunk = sliceArchiveChunk(data, offset, length);
    if (offset + chunk.length >= data.length) {
      this.loaded.delete(key);
    }
    return chunk;
  }
}

export interface HostServicesOptions {
  adb: WebAdbBridge;
  /** Returns a Cloud Storage object, downloading it if it is not cached. */
  loadGcsObject(url: string): Promise<Uint8Array>;
  readStdin(prompt: string, timeoutMs: number): Promise<StdinReply>;
  log: LogHandler;
}

export class HostServices implements AsyncHostApi {
  private readonly adb: WebAdbBridge;
  private readonly loadGcsObject: (url: string) => Promise<Uint8Array>;
  private readonly promptForStdin:
      (prompt: string, timeoutMs: number) => Promise<StdinReply>;
  private readonly log: LogHandler;
  private readonly transfers = new ChunkedFileReader();
  private cdp: CdpClient|null = null;

  constructor(options: HostServicesOptions) {
    this.adb = options.adb;
    this.loadGcsObject = options.loadGcsObject;
    this.promptForStdin = options.readStdin;
    this.log = options.log;
  }

  private connectedAdb(purpose: string): WebAdbBridge {
    if (!this.adb.isConnected) {
      throw new Error(`ADB device is not connected. ${purpose}`.trimEnd());
    }
    return this.adb;
  }

  private connectedCdp(purpose = ''): CdpClient {
    if (!this.cdp?.isConnected) {
      const suffix = purpose ? ` for ${purpose}` : '';
      throw new Error(`DevTools is not connected${suffix}.`);
    }
    return this.cdp;
  }

  shell(command: string, stdin?: string): Promise<Uint8Array> {
    return this.connectedAdb(`Cannot run: ${command}`).shell(command, stdin);
  }

  async pushFile(devicePath: string, data: Uint8Array): Promise<void> {
    await this.connectedAdb(`Cannot push to ${devicePath}`)
        .push(devicePath, data);
  }

  pullFileChunk(devicePath: string, offset: number, length: number):
      Promise<Uint8Array> {
    return this.transfers.read(
        `pull:${devicePath}`, offset, length,
        () => this.connectedAdb(`Cannot pull ${devicePath}`).pull(devicePath));
  }

  async startDevTools(): Promise<void> {
    const adb = this.connectedAdb('');
    await this.stopDevTools();
    let lastError: unknown = null;
    for (let attempt = 1; attempt <= DEVTOOLS_CONNECT_ATTEMPTS; attempt++) {
      try {
        this.cdp = await this.connectDevTools(adb);
        return;
      } catch (error) {
        lastError = error;
        if (attempt < DEVTOOLS_CONNECT_ATTEMPTS) {
          await sleep(DEVTOOLS_RETRY_DELAY_MS);
        }
      }
    }
    throw new Error(
        `Failed to connect to Chrome DevTools: ${errorMessage(lastError)}`);
  }

  private async connectDevTools(adb: WebAdbBridge): Promise<CdpClient> {
    const socketName = await adb.discoverDevToolsSocket();
    const upgradePath =
        getBrowserUpgradePath(await adb.getDevToolsVersion(socketName));
    const stream = await adb.createDevToolsSocket(socketName);
    const client = new CdpClient(stream);
    try {
      await client.connect(upgradePath);
      await client.initBrowserSession();
      return client;
    } catch (error) {
      // Do not leave the socket of a failed attempt open.
      await client.disconnect().catch(() => {});
      throw error;
    }
  }

  async stopDevTools(): Promise<void> {
    const cdp = this.cdp;
    this.cdp = null;
    // The connection may already be gone, which is what was asked for.
    await cdp?.disconnect().catch(() => {});
  }

  switchTab(url: string): Promise<string> {
    return this.connectedCdp().switchTab(url);
  }

  async sendCdpCommand(method: string, params: JsonObject): Promise<CdpReply> {
    const cdp = this.connectedCdp(method);
    try {
      // DevTools results are JSON by definition of the protocol.
      const result = await cdp.send<JsonValue|undefined>(method, params);
      return {result: result ?? {}};
    } catch (error) {
      // Crossbench inspects DevTools errors, so they are data, not failures.
      return {error: errorMessage(error)};
    }
  }

  spawnProcess(command: string): Promise<number> {
    return this.adb.spawnProcess(command);
  }

  writeProcessStdin(processId: number, data: string): Promise<void> {
    return this.adb.writeProcessStdin(processId, data);
  }

  closeProcessStdin(processId: number): Promise<void> {
    return this.adb.closeProcessStdin(processId);
  }

  async readProcessLog(processId: number, offset: number):
      Promise<ProcessLogChunk> {
    return this.adb.readProcessLog(processId, offset);
  }

  killProcess(processId: number): Promise<void> {
    return this.adb.killProcess(processId);
  }

  async gcsGetMetadata(url: string): Promise<GcsObjectInfo|null> {
    const cached = await getCachedGcsArchive(url);
    if (cached) {
      return {
        name: cached.filename,
        md5Hash: cached.md5Hash,
        size: cached.size,
      };
    }
    try {
      const {name, md5Hash, size} =
          await fetchGcsMetadata(url, getEffectiveAccessToken());
      return {name, md5Hash, size};
    } catch (error) {
      if (isGcsNotFoundError(error)) {
        return null;
      }
      if (!isGcsAuthError(error)) {
        throw error;
      }
      // Sign in and cache on demand when an archive was not pre-fetched.
      await this.loadGcsObject(url);
      const downloaded = await getCachedGcsArchive(url);
      if (downloaded) {
        return {
          name: downloaded.filename,
          md5Hash: downloaded.md5Hash,
          size: downloaded.size,
        };
      }
      const {name, md5Hash, size} =
          await fetchGcsMetadata(url, getEffectiveAccessToken());
      return {name, md5Hash, size};
    }
  }

  gcsDownloadChunk(url: string, offset: number, length: number):
      Promise<Uint8Array> {
    return this.transfers.read(
        `gcs:${url}`, offset, length, () => this.loadGcsObject(url));
  }

  async httpGet(rawUrl: string): Promise<HttpReply> {
    const url = new URL(rawUrl);
    if (LOOPBACK_HOSTS.has(url.hostname)) {
      return this.httpGetOnDevice(url);
    }
    if (url.protocol !== 'https:') {
      throw new Error(`Disallowed HTTP GET protocol: ${rawUrl}`);
    }
    const {status, text, verified} = await fetchPublicHttps(url);
    if (!verified) {
      this.log(
          `Could not check ${url.origin} from this page; ` +
              'the device will load it directly.',
          'info', 'system');
    }
    return {status, text};
  }

  /** Loopback addresses are the device's: Crossbench talks to servers there. */
  private httpGetOnDevice(url: URL): Promise<HttpReply> {
    if (url.protocol !== 'http:') {
      throw new Error(`Unsupported device loopback protocol: ${url.protocol}`);
    }
    const port = Number(url.port) || 80;
    return this.connectedAdb(`Cannot GET ${url.href}`)
        .httpGetOverSocket(
            `tcp:${port}`, `${url.pathname}${url.search}`, url.host);
  }

  readStdin(prompt: string, timeoutMs: number): Promise<StdinReply> {
    return this.promptForStdin(prompt, timeoutMs);
  }
}
