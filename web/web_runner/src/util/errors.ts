// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Describes anything that was thrown. Caught values are `unknown`: code can
 * throw strings and plain objects as well as `Error`s.
 */
export function errorMessage(error: unknown): string {
  if (error instanceof Error) {
    // An Error without a message still has a telling name.
    return error.message || error.name;
  }
  return String(error);
}
