# Copyright 2026 The Chromium Authors
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""The Python half of the Crossbench Web Runner.

The page writes this package into the Pyodide file system and calls into it
to prepare the interpreter, run the Crossbench CLI and export its results.
`cli_catalog` also runs on the host, where the build uses it to describe the
CLI ahead of time.
"""
