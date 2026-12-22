// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

// Rewrites Brightcove video preview thumbnail URLs on AJNews so replay matches
// the assets stored in the WPR archive. The archive was recorded on a Pixel 10
// Pro XL (DPR=2.4375), which only fetched vertical preview thumbnails at
// 1734x975 and two player posters at 1920x1080. Devices with other DPR values
// request different dimensions that are missing from the archive (404).
//
// TODO: Move these recording-specific values closer to the recording itself:
// mid-term alongside the archive entry in _CANONICAL_SITES
// (crossbench/benchmarks/web_power/base.py), and longer-term into the .wprgo
// archive itself (e.g. via archive metadata or embedded rules).
(() => {
  'use strict';
  // Account ID and image dimensions captured in the WPR recording; replay
  // requests must match these exact values.
  const RECORDED_BRIGHTCOVE_ACCOUNT_ID = '665003303001';
  const RECORDED_POSTER_DIMENSIONS = '1920x1080';
  const RECORDED_PREVIEW_DIMENSIONS = '1734x975';

  const PREVIEW_URL_RE = new RegExp(
      '^(https://cf-images\\.eu-west-1\\.prod\\.boltdns\\.net' +
      `/v1/static/${RECORDED_BRIGHTCOVE_ACCOUNT_ID}/[^/]+/[^/]+)` +
      `/(?!${RECORDED_POSTER_DIMENSIONS}/)\\d+x\\d+(/match/image\\.jpg)$`);
  const rewrite = (url) => typeof url === 'string' ?
      url.replace(PREVIEW_URL_RE, `$1/${RECORDED_PREVIEW_DIMENSIONS}$2`) :
      url;

  const origSetAttr = Element.prototype.setAttribute;
  Element.prototype.setAttribute = function(name, value) {
    if (this instanceof HTMLImageElement &&
        String(name).toLowerCase() === 'src') {
      value = rewrite(value);
    }
    return origSetAttr.call(this, name, value);
  };

  const desc =
      Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src');
  if (desc && desc.set) {
    Object.defineProperty(HTMLImageElement.prototype, 'src', {
      configurable: desc.configurable,
      enumerable: desc.enumerable,
      get: desc.get,
      set(value) {
        return desc.set.call(this, rewrite(value));
      },
    });
  }
})();
