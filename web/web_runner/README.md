# Crossbench Web Runner

**Crossbench Web Runner** (`web/web_runner`) is a zero-install, client-side web
application that runs [Crossbench](https://chromium.googlesource.com/crossbench/)
benchmarks—including **LoadLine 2**, **Web Power**, **Speedometer**,
**JetStream**, **MotionMark**, and any other registered Crossbench benchmark—
directly inside modern Chromium browsers over WebUSB.

---

## End-User Usage (Zero Host Installation)

End users do **not** need to install Python, Node.js, `adb`, or `gcloud` on
their machine:

1. Open the hosted Crossbench Web Runner URL in desktop Google Chrome.
2. Pick a benchmark from the tabs at the top (grouped by suite; your last
   choice and each benchmark's flags are remembered).
3. In **Device & Run**, enable **USB debugging** on an arm64 Android
   device, connect it (if a desktop `adb` server is running, stop it with
   `adb kill-server` first), and pick one of the detected installed browsers.
4. Benchmarks that replay recorded pages need their `.wprgo` archives. While
   one is missing, **Device & Run** shows a sign-in notice: click **Sign in &
   Download**, and the archives download and cache in IndexedDB.
5. Click **Clear Data and Run Benchmark**, and keep the page open until the
   run finishes.
6. Watch live `stdout` / `stderr` in the live console, and **download**
   (`.zip` / `.tar.gz`) or optionally **upload** (`<uuid>.tar.gz`) results to
   `gs://...` in **Results**.

The page opens in **Basic** mode, which shows only the above. Switch to
**Advanced** at the top of the page to choose stories, repetitions, recordings,
or any CLI flag in the **Story Configuration** card. In that mode, Google
sign-in lives in the card's **Cloud Storage Auth & Custom WPR Archives**
drawer.

---

## Architecture & Directory Layout

- `python/cb_web_runner/`: Real Python package mounted into Pyodide (`ruff`-checked),
  providing CLI introspection (`cli_catalog.py`), CLI execution (`cli_runner.py`),
  result summaries/archives (`results.py`), Crossbench Pyodide adaptations
  (`crossbench_patches.py`), and lightweight module shims (`shims/`).
- `src/protocol/`: Typed worker/host RPC contracts (`worker_protocol.ts`,
  `host_api.ts`, `sync_channel.ts`, `interrupt_signal.ts`).
- `src/engine/`: Pyodide WebAssembly engine (`pyodide_engine.ts`, `worker.ts`),
  `js.webadb` bridge (`webadb_facade.ts`), and Perfetto WASM TraceProcessor
  (`trace_processor_wasm.ts`, `trace_processor_codec.ts`).
- `src/device/`: WebUSB ADB transport, DevTools socket discovery, RFC 6455
  WebSocket framing, CDP client, and cross-tab Web Locks (`device_locks.ts`).
- `src/cloud/`: Google Identity Services OAuth 2.0 (`gis_auth.ts`) and Cloud
  Storage IndexedDB archive cache & resumable upload (`gcs_client.ts`).
- `src/model/`: DOM-free state models and pure formatters (`run_config.ts`,
  `recordings.ts`, `results_history.ts`, `log_buffer.ts`, `flag_sync.ts`,
  `story_selection.ts`, `archive_selection.ts`, `browser_spec.ts`).
- `src/ui/`: Views and UI controllers built over strict `requireElement` DOM
  bindings and `hidden`-attribute visibility (`dom.ts`, `*_view.ts`,
  `console_ui.ts`, `results_ui.ts`, `recordings_ui.ts`, `gis_auth_ui.ts`).
- `src/app/`: Page composition root (`web_runner_app.ts`), `HostServices`,
  `EngineClient`, `EngineLoader`, `DeviceSession`, `RunProgressTracker`, and
  `BenchmarkRunner`.
- `src/styles/`: Modular CSS stylesheets imported by `index.html` and `auth.html`.

---

## Key Capabilities

- **All Crossbench Benchmarks**: Dynamically introspects `CrossBenchCLI` via
  `python/cb_web_runner/cli_catalog.py` (pre-built at `public/bin/cli_catalog.json`
  and available inside Pyodide) to discover every registered benchmark, its
  stories/sites, WPR archive URLs (including `#generation` pins), and
  `CBArgumentParser` flags.
- **Web Power + LoadLine 2 First-Class Support**:
  - Multi-archive WPR preflight caching with `#generation` support.
  - WASM-backed `TraceProcessor` and `BatchTraceProcessor` for Perfetto SQL
    metrics and ODPM power rail queries.
- **Installed Browsers**: Runs the browsers installed on the device
  (`cdp:chrome`, Beta, Dev, Canary, Chromium).
- **Official Chrome Version Download & Install (currently disabled)**:
  Downloading and installing official Chrome channel/milestone/exact builds
  (e.g. `cdp:chrome-latest-canary`, `m156`, `canary-157.0.8103.0`) from
  `gs://chrome-signed` directly over WebUSB (`pm install-create` split `.apks`
  streaming) is implemented, but switched off by
  `ALLOW_BROWSER_VERSION_DOWNLOAD` in `src/model/browser_spec.ts` until
  signed-in accounts can read that bucket.
- **Programmatic "Webby" Flag Tweaker (`src/model/run_config.ts`,
  `src/model/flag_sync.ts`, `src/ui/*_view.ts`)**: Auto-generates grouped
  toggles, dropdowns, story chips, and typed inputs from `CBArgumentParser`,
  synced two-way with an editable CLI command bar.
- **First-Class `stdout` / `stderr` Observability (`src/ui/console_ui.ts`,
  `src/model/log_buffer.ts`)**: Always-visible live console with stream filter
  pills (`stdout`, `stderr`, `system`), text search, auto-scroll lock, copy,
  and `.log` download.
- **Post-Run Results History & GCS Upload (`src/ui/results_ui.ts`,
  `src/model/results_history.ts`, `src/cloud/gcs_client.ts`)**: Retains current
  and past benchmark batches and supports downloading (`.zip` / `.tar.gz`) or
  uploading (`<uuid>.tar.gz` via `crossbench.uploader.results_uploader`) whole
  batches or individual stories directly to `gs://` via browser OAuth 2.0.

---

## Local Development & Testing

### Prerequisites

`npm run dev`, `npm test` and the builds first run
`scripts/fetch_binaries.mjs`, which needs:

- A full Crossbench checkout synced via `gclient sync`. It provides
  `third_party/webpagereplay` with its Go compiler, `third_party/protoc`, and
  the pinned **Node.js** / **npm** toolchain under `third_party/node/`.
- `third_party/node/bin` (`third_party/node` on Windows) prepended to `PATH`
  before running `node` / `npm` / `npx`, so that you use the pinned Node.js
  version instead of a system `node`:
  ```bash
  export PATH="$PWD/third_party/node/bin:$PATH"
  ```
- `vpython3` on `PATH`, which `scripts/build_wpr.mjs` and
  `scripts/generate_cli_catalog.mjs` invoke.

### Commands

```bash
cd web/web_runner
npm install

# Start local dev server on http://127.0.0.1:5173
npm run dev

# Run all tests
npm test

# Type-check
npx tsc --noEmit
```

The tests under `tests/` are organized into three suites (plus shared helpers in
`tests/support/`):

- **Unit tests** (`tests/unit/{app,cloud,device,engine,model,protocol,scripts,ui,util}/`):
  fast isolated tests of individual modules and views.
- **Page tests** (`tests/page/`): the real `index.html` and `WebRunnerApp`,
  driven through their buttons with `FakeEngineWorker` and `createFakeWebAdb`
  (`tests/support/app_harness.ts`).
- **Engine tests** (`tests/engine/{pyodide_engine,crossbench_run}.test.ts`):
  the real Crossbench CLI inside real Pyodide WebAssembly, running benchmarks
  against a scripted Android device (`tests/support/mock_android_device.ts`).

---

## Production Build & Firebase Hosting Deployment

Crossbench Web Runner is deployed as a static Single Page Application (SPA) to
**Firebase Hosting** under the `crossbench-web` GCP/Firebase project
(`.firebaserc`), mirroring `loadline-web`.

### 1. One-Time Project Provisioning (`crossbench-web`)

1. **Provision `crossbench-web` via Latchkey** (cloning the `loadline-web`
   project definition under folder `975880762998` with admin group
   `woa-performance-team@twosync.google.com`, billing, and
   `firebase.googleapis.com` / `firebasehosting.googleapis.com` enabled).
2. **Attach Firebase to `crossbench-web`**:
   Open <https://console.firebase.google.com/>, click **Add project**, and
   select `crossbench-web`.
3. **OAuth 2.0 Web Client ID (`crossbench-web`)**:
   The client ID is `DEFAULT_OAUTH_CLIENT_ID` in `src/cloud/gis_auth.ts`
   (override with `VITE_OAUTH_CLIENT_ID=<client-id>` when building). Manage
   Authorized JavaScript origins at
   <https://console.cloud.google.com/auth/clients?project=crossbench-web>:
   - `http://localhost:5173`
   - `http://127.0.0.1:5173`
   - `http://localhost:4173`
   - `http://127.0.0.1:4173`
   - `https://crossbench-web.web.app`
   - `https://crossbench-web.firebaseapp.com`
   - `https://remote.browserben.ch`

### 2. Deploying Builds

- **Staging / preview build from an in-progress branch**:
  ```bash
  npm run deploy:staging
  ```
- **Production deploy (enforces clean `main` branch submitted to
  `origin/main`)**:
  ```bash
  npm run deploy
  ```

### 3. Custom Domain (`remote.browserben.ch`)

`remote.browserben.ch` is attached to the `crossbench-web` Hosting site;
Firebase provisions and renews its TLS certificate. Site ownership for Google
Search Console is proven by `public/google6f77b7e1b43f992e.html`.

### 4. Caching

- `index.html` is revalidated on every load, and `/assets/*` carry content
  hashes in their names, so a deploy takes effect on the next page load.
- Files under `/bin` (Perfetto, `wpr`, `cli_catalog.json`) are cached for a
  year as immutable. The build appends a content hash to their URLs
  (`src/util/bin_assets.ts`, `vite.config.ts`), so always request them through
  `binAssetUrl()`.
