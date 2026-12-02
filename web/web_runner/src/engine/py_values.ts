// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Conversion of values that arrive from Python. A Python object reaches
 * JavaScript as a proxy, which holds on to the object until it is destroyed.
 */

import {type PyProxy} from 'pyodide/ffi';

export function isPyProxy(value: unknown): value is PyProxy {
  if (value === null ||
      (typeof value !== 'object' && typeof value !== 'function')) {
    return false;
  }
  return typeof Reflect.get(value, 'toJs') === 'function' &&
      typeof Reflect.get(value, 'destroy') === 'function';
}

/** Converts a value to JS, destroying it if it is a Python proxy. */
export function consumePyValue(
    raw: unknown, options?: Parameters<PyProxy['toJs']>[0]): unknown {
  if (!isPyProxy(raw)) {
    return raw;
  }
  try {
    return raw.toJs(options);
  } finally {
    raw.destroy();
  }
}

/** Converts Python `bytes` to JS, destroying the proxy that carried them. */
export function pyValueToBytes(raw: unknown): Uint8Array {
  const value = consumePyValue(raw);
  if (value instanceof Uint8Array) {
    return value;
  }
  if (value instanceof ArrayBuffer || Array.isArray(value)) {
    return new Uint8Array(value);
  }
  return new Uint8Array(0);
}
