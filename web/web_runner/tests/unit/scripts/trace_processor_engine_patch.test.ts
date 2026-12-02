// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it} from 'vitest';

import {buildEngineModule, patchTraceProcessorEngine, wrapEngineAsModule} from '../../../scripts/patch_trace_processor_engine.mjs';

// A miniature stand-in with the same shapes as Perfetto's engine bundle.
const FAKE_BUNDLE = [
  '(function() {',
  'function memory64Supported() { return true; }',
  'var $ENVIRONMENT_IS_WEB$$ = !!globalThis.window;',
  'var $ENVIRONMENT_IS_NODE$$ = globalThis.$g$?.$versions$?.node;',
  'var $ENVIRONMENT_IS_WORKER$$ = !!globalThis.WorkerGlobalScope;',
  'function WasmBridge() {',
  '  this.env = [memory64Supported(), $ENVIRONMENT_IS_WEB$$,',
  '      $ENVIRONMENT_IS_NODE$$, $ENVIRONMENT_IS_WORKER$$];',
  '  this.href = location.href;',
  '}',
  'var wasmBridge = new WasmBridge();',
  '})();',
  '//# sourceMappingURL=engine_bundle.js.map',
].join('\n');

interface PatchedScope {
  wasmBridge?: {env: boolean[]; href: string};
}

describe('patchTraceProcessorEngine', () => {
  it('applies every substitution', () => {
    const patched = patchTraceProcessorEngine(FAKE_BUNDLE);
    expect(patched).toContain('function memory64Supported() { return false;');
    expect(patched).toContain('self.wasmBridge = new WasmBridge();');
    expect(patched).toContain('$ENVIRONMENT_IS_WEB$$ = false');
    expect(patched).toContain('$ENVIRONMENT_IS_NODE$$ = false');
    expect(patched).toContain('$ENVIRONMENT_IS_WORKER$$ = true');
  });

  it('fails loudly when the bundle changes shape', () => {
    const changed = FAKE_BUNDLE.replace('new WasmBridge()', 'makeBridge()');
    expect(() => patchTraceProcessorEngine(changed)).toThrow(/'wasmBridge'/);
  });
});

describe('buildEngineModule', () => {
  it('produces a module whose entry binds the bridge to the scope',
     async () => {
       const moduleCode = buildEngineModule(FAKE_BUNDLE);
       const moduleUrl = 'data:text/javascript;base64,' +
           Buffer.from(moduleCode, 'utf-8').toString('base64');
       const engineModule = (await import(/* @vite-ignore */ moduleUrl)) as {
         default:
           (scope: PatchedScope, loc: {href: string}) => void;
       };
       const scope: PatchedScope = {};
       engineModule.default(scope, {href: 'http://host.example/'});
       expect(scope.wasmBridge?.env).toEqual([false, false, false, true]);
       expect(scope.wasmBridge?.href).toBe('http://host.example/');
     });

  it('survives a bundle that ends in a line comment', () => {
    expect(wrapEngineAsModule('// trailing comment').trimEnd().endsWith('}'))
        .toBe(true);
  });
});
