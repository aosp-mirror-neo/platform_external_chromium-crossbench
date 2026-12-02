// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

export declare const ENGINE_SOURCE_FILENAME: string;
export declare const ENGINE_MODULE_FILENAME: string;

export declare function patchTraceProcessorEngine(code: string): string;
export declare function wrapEngineAsModule(patchedCode: string): string;
export declare function buildEngineModule(code: string): string;
