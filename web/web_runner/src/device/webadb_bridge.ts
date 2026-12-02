// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The connection to an Android device over WebUSB, and what can be done with
 * the device through it.
 */

import {Adb, type AdbCredentialStore} from '@yume-chan/adb';
import {type AdbDaemonWebUsbConnection, type AdbDaemonWebUsbDevice} from '@yume-chan/adb-daemon-webusb';

import {pullFile, pushFile, runShell, spawnDeviceProcess, toDomReadable, toDomWritable} from './adb_commands';
import {DeviceProcessRegistry, type ProcessLog} from './device_process_registry';
import {DEFAULT_DEVTOOLS_SOCKET, type DevToolsSocketStream, type DevToolsVersionInfo, findDevToolsSocket, parseDevToolsVersion, WebAdbSocketStream} from './devtools_discovery';
import {httpGetOverStream, type SocketHttpResponse} from './socket_http';
import {WebAdbCredentialStore} from './webadb_crypto';
import {authenticateUsbConnection, closeFailedUsbAttempt, type ConnectOptions, formatWebUsbConnectError, listKnownUsbDevices, requestUsbDevice} from './webusb_connection';

export {formatWebUsbConnectError};

export class WebAdbBridge {
  private adbInstance: Adb|null = null;
  private device: AdbDaemonWebUsbDevice|null = null;
  private readonly credentialStore: AdbCredentialStore;
  private readonly processes = new DeviceProcessRegistry();

  /**
   * Called when the connection ends without `disconnect()` having been
   * called, for example because the cable was unplugged.
   */
  onUnexpectedDisconnect: (() => void)|null = null;

  constructor(credentialStore?: AdbCredentialStore) {
    this.credentialStore = credentialStore || new WebAdbCredentialStore();
  }

  get isConnected(): boolean {
    return this.adbInstance !== null;
  }

  get serial(): string|null {
    return this.adbInstance?.serial ?? null;
  }

  /** Human-readable device model/product name (e.g. `Pixel 9 Pro`). */
  get deviceName(): string|null {
    const bannerModel = this.adbInstance?.banner.model?.trim();
    if (bannerModel) {
      return bannerModel;
    }
    // Typed as a string, but it is the USB product name, which a device
    // need not have.
    return this.device?.name?.trim() || null;
  }

  async requestDevice(): Promise<AdbDaemonWebUsbDevice|null> {
    const device = await requestUsbDevice();
    if (!device) {
      return null;
    }
    this.device = device;
    return device;
  }

  /**
   * The ADB devices this site has been granted access to. They can be
   * connected without the chooser dialog. Does not open or claim any device.
   */
  async listKnownDevices(): Promise<AdbDaemonWebUsbDevice[]> {
    return listKnownUsbDevices();
  }

  async connect(device?: AdbDaemonWebUsbDevice, options: ConnectOptions = {}):
      Promise<void> {
    const activeDevice = device || this.device;
    if (!activeDevice) {
      throw new Error('No USB device provided or selected.');
    }
    this.device = activeDevice;
    let connection: AdbDaemonWebUsbConnection|null = null;
    try {
      connection = await activeDevice.connect();
      const transport = await authenticateUsbConnection(
          activeDevice, connection, this.credentialStore, options);
      const adb = new Adb(transport);
      this.adbInstance = adb;
      const onClosed = () => this.handleTransportClosed(adb);
      void adb.disconnected.then(onClosed, onClosed);
    } catch (err) {
      this.adbInstance = null;
      this.device = null;
      await closeFailedUsbAttempt(activeDevice, connection);
      throw new Error(formatWebUsbConnectError(err));
    }
  }

  async disconnect(): Promise<void> {
    const adb = this.adbInstance;
    // Forgotten first, so that the transport closing below is not mistaken
    // for the device going away.
    this.adbInstance = null;
    this.device = null;
    try {
      await this.processes.killAll();
    } finally {
      if (adb) {
        await adb.close();
      }
    }
  }

  async shell(cmd: string, input?: string): Promise<Uint8Array> {
    return runShell(this.requireAdb(), cmd, input);
  }

  async push(remotePath: string, data: Uint8Array): Promise<void> {
    return pushFile(this.requireAdb(), remotePath, data);
  }

  async pull(remotePath: string): Promise<Uint8Array> {
    return pullFile(this.requireAdb(), remotePath);
  }

  /** Starts a long-running process. Returns the id to refer to it by. */
  async spawnProcess(cmd: string): Promise<number> {
    return this.processes.add(await spawnDeviceProcess(this.requireAdb(), cmd));
  }

  async writeProcessStdin(procId: number, data: string): Promise<void> {
    return this.processes.writeStdin(procId, data);
  }

  async closeProcessStdin(procId: number): Promise<void> {
    return this.processes.closeStdin(procId);
  }

  readProcessLog(procId: number, offset: number): ProcessLog {
    return this.processes.readLog(procId, offset);
  }

  async killProcess(procId: number): Promise<void> {
    return this.processes.kill(procId);
  }

  async createDevToolsSocket(socketName: string = DEFAULT_DEVTOOLS_SOCKET):
      Promise<DevToolsSocketStream> {
    const socket = await this.requireAdb().createSocket(socketName);
    return new WebAdbSocketStream(
        toDomReadable(socket.readable), toDomWritable(socket.writable),
        async () => {
          await socket.close();
        });
  }

  async httpGetOverSocket(
      socketSpec: string, pathAndQuery: string, hostHeader = 'localhost',
      timeoutMs = 2000): Promise<SocketHttpResponse> {
    const stream = await this.createDevToolsSocket(socketSpec);
    return httpGetOverStream(
        stream, {socketSpec, pathAndQuery, hostHeader, timeoutMs});
  }

  async getDevToolsVersion(socketName: string = DEFAULT_DEVTOOLS_SOCKET):
      Promise<DevToolsVersionInfo> {
    const {text} = await this.httpGetOverSocket(
        socketName, '/json/version', 'localhost', 1500);
    return parseDevToolsVersion(text, socketName);
  }

  async discoverDevToolsSocket(): Promise<string> {
    const unixSockets = await this.shell('cat /proc/net/unix');
    return findDevToolsSocket(new TextDecoder().decode(unixSockets));
  }

  private handleTransportClosed(adb: Adb): void {
    // A deliberate disconnect() has already forgotten this connection.
    if (this.adbInstance !== adb) {
      return;
    }
    this.adbInstance = null;
    this.device = null;
    this.processes.clear();
    this.onUnexpectedDisconnect?.();
  }

  private requireAdb(): Adb {
    if (!this.adbInstance) {
      throw new Error('ADB device is not connected. Call connect() first.');
    }
    return this.adbInstance;
  }
}
