// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Manages the WebUSB Android device connection, cross-tab device locks,
 * one-click reconnect buttons, installed-browser discovery, and Step 1 UI.
 */

import {type AdbDaemonWebUsbDevice} from '@yume-chan/adb-daemon-webusb';

import {allDevicesHeldElsewhere, deviceInUseMessage, type DeviceLockRegistry} from '../device/device_locks';
import {loadLastDeviceSerial, reconnectCandidates, saveLastDeviceSerial} from '../device/device_picker';
import {type WebAdbBridge} from '../device/webadb_bridge';
import {discoverInstalledBrowsers, type InstalledBrowserInfo} from '../model/installed_browsers';
import {formatDeviceIdentity} from '../model/results_format';
import {type LogHandler} from '../protocol/worker_protocol';
import {btn, el, requireElement, setBanner, setStatusBadge, setVisible} from '../ui/dom';
import {errorMessage} from '../util/errors';

const DEVICE_BUSY_POLL_INTERVAL_MS = 3000;

interface NavigatorWithUsb {
  readonly usb?: EventTarget;
}

export function decodeShellBytes(raw: Uint8Array|string): string {
  return typeof raw === 'string' ? raw : new TextDecoder().decode(raw);
}

export async function queryDeviceModel(webAdbBridge: WebAdbBridge):
    Promise<string|null> {
  if (!webAdbBridge.isConnected) {
    return null;
  }
  try {
    const out =
        decodeShellBytes(await webAdbBridge.shell('getprop ro.product.model'))
            .trim();
    if (out) {
      return out;
    }
  } catch {
    // Fall back to banner or USB product name.
  }
  return webAdbBridge.deviceName;
}

export interface DeviceSessionOptions {
  webAdb: WebAdbBridge;
  deviceLocks: DeviceLockRegistry;
  log: LogHandler;
  isBenchmarkRunning: () => boolean;
  onDisconnected: () => void;
  onStateChanged: () => void;
  onBrowsersChanged?:
      (connected: boolean,
       browsers: readonly InstalledBrowserInfo[]|null) => void;
}

export class DeviceSession {
  private readonly connectionBadge: HTMLSpanElement;
  private readonly deviceInfo: HTMLParagraphElement;
  private readonly connectButton: HTMLButtonElement;
  private readonly disconnectButton: HTMLButtonElement;
  private readonly reconnectContainer: HTMLSpanElement;
  private readonly usbHint: HTMLParagraphElement;
  private readonly errorBanner: HTMLDivElement;
  private readonly busyWarningBanner: HTMLDivElement;

  private connectedModel: string|null = null;
  private browsers: readonly InstalledBrowserInfo[]|null = null;
  private hasReconnectCandidates = false;
  private shownReconnectSerials = '';
  private busyRefreshSeq = 0;
  private readonly teardowns: Array<() => void> = [];

  constructor(private readonly options: DeviceSessionOptions) {
    this.connectionBadge = requireElement('connection-status', HTMLSpanElement);
    this.deviceInfo = requireElement('device-info', HTMLParagraphElement);
    this.connectButton = requireElement('btn-connect', HTMLButtonElement);
    this.disconnectButton = requireElement('btn-disconnect', HTMLButtonElement);
    this.reconnectContainer =
        requireElement('reconnect-buttons', HTMLSpanElement);
    this.usbHint = requireElement('device-usb-hint', HTMLParagraphElement);
    this.errorBanner = requireElement('device-error', HTMLDivElement);
    this.busyWarningBanner =
        requireElement('device-busy-warning', HTMLDivElement);
  }

  get connectedDeviceName(): string|null {
    return this.connectedModel || this.options.webAdb.deviceName;
  }

  get isConnected(): boolean {
    return this.options.webAdb.isConnected;
  }

  get serial(): string|null {
    return this.options.webAdb.serial;
  }

  get installedBrowsers(): readonly InstalledBrowserInfo[]|null {
    return this.browsers;
  }

  bindDom(): void {
    this.connectButton.addEventListener('click', () => {
      void this.connectDevice(() => this.options.webAdb.requestDevice());
    });

    this.disconnectButton.addEventListener('click', async () => {
      try {
        await this.options.webAdb.disconnect();
        this.options.log('Disconnected USB device.', 'info', 'system');
      } finally {
        this.handleDisconnected();
      }
    });

    this.options.webAdb.onUnexpectedDisconnect = () => {
      this.options.log(
          'The Android device was disconnected. Check the USB cable, then ' +
              'reconnect.',
          'warn', 'system');
      this.handleDisconnected();
    };
  }

  watchDevicesHeldByOtherTabs(): Promise<void> {
    const refresh = () => {
      void this.refreshBusyWarning();
    };
    const firstRefresh = this.refreshBusyWarning();
    const timer = window.setInterval(refresh, DEVICE_BUSY_POLL_INTERVAL_MS);
    this.teardowns.push(() => window.clearInterval(timer));
    this.listen(window, 'focus', refresh);
    const usb = (navigator as unknown as NavigatorWithUsb).usb;
    if (usb && typeof usb.addEventListener === 'function') {
      this.listen(usb, 'connect', refresh);
      this.listen(usb, 'disconnect', refresh);
    }
    return firstRefresh;
  }

  updateUi(): void {
    const connected = this.options.webAdb.isConnected;
    const running = this.options.isBenchmarkRunning();
    setStatusBadge(
        this.connectionBadge,
        connected ? 'Device: connected' : 'Device: disconnected',
        connected ? 'connected' : '');
    this.renderDeviceIdentity(connected);
    setVisible(this.connectButton, !connected);
    setVisible(this.usbHint, !connected && !this.hasReconnectCandidates);
    setVisible(this.disconnectButton, connected);
    this.disconnectButton.disabled = running;
  }

  dispose(): void {
    for (const teardown of this.teardowns.splice(0)) {
      teardown();
    }
  }

  private renderDeviceIdentity(connected: boolean): void {
    if (!connected) {
      this.deviceInfo.textContent = 'No Android device connected.';
      return;
    }
    const name = (this.connectedDeviceName || '').trim();
    const serial = (this.options.webAdb.serial || '').trim();
    if (name && serial && name.toLowerCase() !== serial.toLowerCase()) {
      this.deviceInfo.replaceChildren(
          el('span', {className: 'device-title-strong', text: name}),
          ' ',
          el('span', {className: 'device-serial-mono', text: `(${serial})`}),
      );
      return;
    }
    const display = formatDeviceIdentity(name, serial).display;
    this.deviceInfo.replaceChildren(
        el('span', {className: 'device-title-strong', text: display}));
  }

  private listen(
      target: EventTarget, type: string,
      listener: (event: Event) => void): void {
    target.addEventListener(type, listener);
    this.teardowns.push(() => target.removeEventListener(type, listener));
  }

  private handleDisconnected(): void {
    this.connectedModel = null;
    this.browsers = null;
    this.options.deviceLocks.releaseAll();
    this.options.onBrowsersChanged?.(false, null);
    this.options.onDisconnected();
    this.updateUi();
    this.options.onStateChanged();
    void this.refreshBusyWarning();
  }

  private async connectDevice(
      pickDevice: () => Promise<AdbDaemonWebUsbDevice|null>): Promise<void> {
    setBanner(this.errorBanner, '');
    try {
      const dev = await pickDevice();
      if (!dev) {
        return;
      }
      this.setConnectButtonsDisabled(true);
      const serial = dev.serial;
      if (!(await this.options.deviceLocks.acquire(serial))) {
        throw new Error(deviceInUseMessage([serial]));
      }
      try {
        await this.options.webAdb.connect(dev, {
          onAuthPrompt: () => {
            this.options.log(
                'Waiting for USB debugging authorization on the phone — ' +
                    'unlock the screen and tap "Allow" if prompted.',
                'warn', 'system');
          },
        });
      } catch (error) {
        this.options.deviceLocks.release(serial);
        throw error;
      }
      saveLastDeviceSerial(serial);
      const [model, discovered] = await Promise.all([
        queryDeviceModel(this.options.webAdb),
        discoverInstalledBrowsers((cmd) => this.options.webAdb.shell(cmd)),
      ]);
      this.connectedModel = model;
      this.browsers = discovered;
      this.options.onBrowsersChanged?.(true, discovered);
      const devDisplay =
          formatDeviceIdentity(model, this.options.webAdb.serial).display;
      this.options.log(
          `Connected to Android device (${devDisplay}).`, 'success', 'system');
    } catch (error) {
      const msg = errorMessage(error);
      this.options.log(`USB connection error: ${msg}`, 'error', 'system');
      setBanner(this.errorBanner, msg);
    } finally {
      this.setConnectButtonsDisabled(false);
      this.updateUi();
      this.options.onStateChanged();
      void this.refreshBusyWarning();
    }
  }

  private reconnectKnownDevice(serial: string): Promise<void> {
    return this.connectDevice(async () => {
      const devices = await this.options.webAdb.listKnownDevices();
      const device = devices.find((candidate) => candidate.serial === serial);
      if (!device) {
        throw new Error(
            `Device ${serial} is no longer available. Check the USB cable, ` +
            'or choose a device again.');
      }
      return device;
    });
  }

  private setConnectButtonsDisabled(disabled: boolean): void {
    this.connectButton.disabled = disabled;
    for (const button of Array.from(
             this.reconnectContainer.querySelectorAll('button'))) {
      button.disabled = disabled;
    }
  }

  private renderReconnectButtons(serials: string[]): void {
    const hasReconnect = serials.length > 0;
    this.hasReconnectCandidates = hasReconnect;
    setVisible(this.usbHint, !this.options.webAdb.isConnected && !hasReconnect);

    const key = serials.join('\n');
    if (key === this.shownReconnectSerials &&
        this.reconnectContainer.childElementCount === serials.length) {
      return;
    }
    this.shownReconnectSerials = key;

    this.reconnectContainer.replaceChildren(...serials.map(
        (serial) =>
            btn(`Reconnect ${serial}`, () => this.reconnectKnownDevice(serial),
                'btn btn-sm', {dataset: {serial}})));

    this.connectButton.classList.toggle('btn-secondary', hasReconnect);
    this.connectButton.textContent = hasReconnect ?
        'Choose another device…' :
        'Connect Android Device (WebUSB)';
  }

  private async refreshBusyWarning(): Promise<void> {
    const refreshSeq = ++this.busyRefreshSeq;
    let message = '';
    let reconnectSerials: string[] = [];
    if (!this.options.webAdb.isConnected) {
      const [knownDevices, heldElsewhere] = await Promise.all([
        this.options.webAdb.listKnownDevices(),
        this.options.deviceLocks.serialsHeldElsewhere(),
      ]);
      const knownSerials = knownDevices.map((device) => device.serial);
      if (allDevicesHeldElsewhere(knownSerials, heldElsewhere)) {
        message = deviceInUseMessage(knownSerials);
      }
      reconnectSerials = reconnectCandidates(
          knownSerials, heldElsewhere, loadLastDeviceSerial());
    }
    if (refreshSeq !== this.busyRefreshSeq) {
      return;
    }
    if (this.options.webAdb.isConnected) {
      message = '';
      reconnectSerials = [];
    }
    this.renderReconnectButtons(reconnectSerials);
    if (message && this.busyWarningBanner.textContent !== message) {
      this.options.log(message, 'warn', 'system');
    }
    setBanner(this.busyWarningBanner, message);
  }
}
