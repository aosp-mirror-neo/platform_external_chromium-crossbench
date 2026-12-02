// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import * as fs from 'node:fs';
import * as path from 'node:path';
import {describe, expect, it} from 'vitest';

import {parseHjsonObject} from '../../../src/engine/hjson_parser';

/** The value at `keys` inside the nested objects of `root`. */
function valueAt(root: unknown, ...keys: string[]): unknown {
  let value = root;
  for (const key of keys) {
    if (typeof value !== 'object' || value === null) {
      throw new Error(`Nothing to look "${key}" up in.`);
    }
    value = (value as Record<string, unknown>)[key];
  }
  return value;
}

describe('HJSON Parser', () => {
  it('parses real Crossbench Web Power device_config.hjson and LoadLine ' +
         'configs',
     () => {
       const repoRoot = path.resolve(__dirname, '../../../../..');
       const webPowerCfgText = fs.readFileSync(
           path.join(
               repoRoot, 'config/benchmark/web_power/device_config.hjson'),
           'utf-8');
       const parsed = parseHjsonObject(webPowerCfgText);
       const settings = (...keys: string[]) =>
           valueAt(parsed, 'android', 'settings', ...keys);
       expect(settings('secure', 'location_mode')).toBe(0);
       expect(settings('global', 'stay_on_while_plugged_in')).toBe(15);
       expect(settings('system', 'screen_off_timeout', '$min')).toBe(1800000);

       const loadlineCfgText = fs.readFileSync(
           path.join(
               repoRoot,
               'config/benchmark/loadline2/network_config_phone.hjson'),
           'utf-8');
       const llParsed = parseHjsonObject(loadlineCfgText);
       expect(valueAt(llParsed, 'type')).toBe('wpr');
       expect(valueAt(llParsed, 'url'))
           .toContain('gs://chrome-partner-loadline/');
     });

  it('supports multiline strings, comments, unquoted keys, and quoteless ' +
         'values',
     () => {
       const raw = `
      {
        # Hash comment
        // Slash comment
        /* Block comment */
        unquoted_key: hello world
        count: 42
        enabled: true
        multiline:
          '''
          SELECT *
          FROM slice
          '''
      }
    `;
       const obj = parseHjsonObject(raw);
       expect(valueAt(obj, 'unquoted_key')).toBe('hello world');
       expect(valueAt(obj, 'count')).toBe(42);
       expect(valueAt(obj, 'enabled')).toBe(true);
       expect(valueAt(obj, 'multiline')).toBe('SELECT *\nFROM slice');
     });
});
