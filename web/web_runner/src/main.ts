// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {WebRunnerApp} from './app/web_runner_app';

if (typeof window !== 'undefined' && typeof document !== 'undefined') {
  const start = () => {
    const app = new WebRunnerApp();
    void app.init();
  };

  if (document.readyState === 'complete' ||
      document.readyState === 'interactive') {
    start();
  } else {
    window.addEventListener('DOMContentLoaded', start);
  }
}
