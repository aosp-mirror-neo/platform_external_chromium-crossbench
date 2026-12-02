# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Stand-ins for third-party packages that Pyodide does not provide.

Each module replaces one package and registers itself in `sys.modules` from
its `install()` function. They cover what Crossbench uses, not the whole
package. `module_stubs` is what they register with, and it stands in for the
packages that Crossbench imports but the Web Runner never uses.

Nothing here imports from the rest of `cb_web_runner`: what a stand-in needs
from the page is handed to its `install()` function.
"""
