// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The part of Emscripten's file system API that the engine uses. Pyodide
 * exposes its file system as `pyodide.FS` without useful types.
 */

/** An open file, as returned by `open()`. */
export type FsStream = object;

export interface EmscriptenFs {
  analyzePath(path: string): {exists: boolean};
  stat(path: string): {mode: number};
  isFile(mode: number): boolean;
  isDir(mode: number): boolean;
  /** Reads a whole file as bytes. */
  readFile(path: string): Uint8Array;
  writeFile(path: string, data: Uint8Array|string): void;
  /** Creates a directory and its missing ancestors. */
  mkdirTree(path: string): void;
  open(path: string, flags: string): FsStream;
  /** Writes `length` bytes of `buffer` from `offset` at `position`. */
  write(
      stream: FsStream, buffer: Uint8Array, offset: number, length: number,
      position: number): number;
  close(stream: FsStream): void;
  unlink(path: string): void;
}

/** Ensures that the directory which is to hold `filePath` exists. */
export function ensureParentDir(
    fs: Pick<EmscriptenFs, 'analyzePath'|'mkdirTree'>, filePath: string): void {
  const dir = filePath.substring(0, filePath.lastIndexOf('/'));
  if (!dir || fs.analyzePath(dir).exists) {
    return;
  }
  fs.mkdirTree(dir);
}
