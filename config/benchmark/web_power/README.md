# Web Power Benchmark

![Web Power logo](web_power_logo.png)

The "Web Power" benchmark measures the power consumption of Web workloads.

Currently supported scenarios:

- **Idle:** Static, fully-loaded page (or as close to it as possible, since
  pages can load arbitrary new content at any time).
- **Scroll:** Actively scrolling up and down (with pauses for workload realism).
- **Page-Load:** The initial page-loading phase.
- **Media-Playback:** The steady-state of playing back video and audio.

The canonical sites used for power measurements are **Al Jazeera** (`ajnews`),
**CNN** (`cnn`), and **MSN** (`msn`). For the `media-playback` scenario, the
canonical site is **YouTube**.

We support other sites (like `yahoo`), but they aren't canonical - usually
because their metrics are too noisy, or they aren't representative of the
broader Web.

A story consists of a combination of a scenario and a site (for example,
`idle-cnn` or `scroll-msn`). The site may be implied if only one is supported
(e.g., media playback currently only uses YouTube).

Power measurement is supported through various means. These include:

- **ODPM (On Device Power Monitor):** Hardware sensors built into many modern
  devices (like Pixel phones) that report precise power consumption for various
  system rails (e.g., CPU, GPU, Display).
- **External Dedicated Hardware:** Hardware like Kibble, paired with matching
  software like Bits, can be used for high-fidelity, external power profiling.

## Setup

### Getting the Code

The "Web Power" benchmark is part of the open-source
[Crossbench](http://chromium.googlesource.com/) project. Instructions are
available [here](https://chromium.googlesource.com/crossbench). We strongly
recommend following the guidance on using
[depot_tools](https://chromium.googlesource.com/chromium/tools/depot_tools/+/HEAD/README.md).

If you're a Googler, after checking out Crossbench, open your `.gclient` file.
It should contain a section named `"crossbench"`. Add the following
entry in its `"custom_vars"` section:

```python
      "checkout_crossbench_internal": True,
```

Thereafter, the file should look roughly as follows:

```python
solutions = [
  {
    "name": "crossbench",
    "url": "https://chromium.googlesource.com/crossbench.git",
    "deps_file": "DEPS",
    "custom_deps": {},
    "custom_vars": {
      "checkout_crossbench_internal": True,
    },
  },
]
```

After setting this for the first time, run `gclient sync` once to fetch
the `crossbench-internal` submodule.

### Obtaining Access to WPR Recordings

To ensure consistent results, we use WPR (Web Page Replay) archives stored in
the `chrome-partner-loadline` cloud bucket. Request access to this
bucket [here](https://docs.google.com/forms/d/e/1FAIpQLSdCb1LYPlDEKuOd1lP21yZ9YDEvjq-9W0a5X9k7QxM_YjskzA/viewform).

After obtaining access, run this once:

```bash
gcloud auth application-default login --disable-quota-project
```

If you run into issues, refer to the
[relevant section](https://chromium.googlesource.com/crossbench/+/refs/heads/main/config/benchmark/loadline2/#cloud-bucket-access) of the LoadLine 2 guide. (Both benchmarks use the same
cloud bucket.)

## Running the Benchmark

### Canonical Configuration Runs

A canonical run currently consists of 10 stories, 5 repetitions of each, and a
set cool-down period in between. Run it with:

```bash
./cb.py web-power --browser=adb:chrome
```

For official score-collecting runs, do NOT deviate from the defaults.
For example, tweaking the interval between runs might affect the thermal
state of the device, change the frequency of thermal throttling, and therefore
impact the scores.

### Screen Brightness and Device Configuration

On Android, Web Power disables auto-brightness (`screen_brightness_mode: 0`) and
sets `screen_brightness` to the 200-nit integer value for the connected device
model using regex mappings (`model_regex -> {"200": <setting>}`) from
`config/benchmark/web_power/brightness_mapping.hjson`. Conflicting overlapping
regexes raise an error, and unmapped models log a warning and fall back to
`screen_brightness: 1`. On multi-display and foldable models, see the comments
in `brightness_mapping.hjson` for which screen is mapped by default.

**Watch out:** do not push mappings for unreleased hardware to the open-source
repo. Keep them gated in a private repo like `crossbench-internal` (see
[Getting the Code](#getting-the-code)).

To override the brightness value manually for a run (on both mapped and
unmapped Android models), pass `--screen-brightness=<INT>` (the raw
`settings.system.screen_brightness` non-negative integer: `0-255` on standard
Android/Pixel builds, or larger on OEM builds with extended brightness scales),
or pass `--required-device-config-mode=warn` to keep the device's current
configuration without modifying settings.

### Running on iOS

The idle (`web-power-idle`) and scroll (`web-power-scroll`) scenarios can also
be run on iOS.

#### Prerequisites

* Follow the [Safari on iOS](../../../README.md#safari-on-ios) instructions.
* For **scroll (`web-power-scroll`)**: Touch scrolling on iOS requires
  [WebDriverAgent](https://github.com/appium/WebDriverAgent) (WDA) to simulate
  physical touch gestures. Crossbench will automatically launch
  `WebDriverAgentRunner` if its `.xctestrun` bundle has been built in Xcode or
  with `xcodebuild` (deposited in `~/Library/Developer/Xcode/DerivedData/`),
  or if
  `--bin-override wda-xctestrun=/path/to/WebDriverAgentRunner*.xctestrun` is
  passed. Alternatively, launch `WebDriverAgentRunner` on the device
  beforehand so it listens on port 8100.
* For **running with WPR**: Follow the
  [WPR over Ethernet Prerequisites](../../../README.md#prerequisites)
  instructions.

#### Running the benchmark

##### Running with WPR

* Follow the
  [Starting WPR over Ethernet](../../../README.md#starting-the-network)
  instructions.
* Run the benchmark:

  ```bash
  ./cb.py web-power-idle --browser=ios:safari
  ```

  To collect an Xcode Instruments trace during the run, pass the
  `xcode_instruments` probe:

  ```bash
  ./cb.py web-power-idle \
    --browser=ios:safari \
    --probe=xcode_instruments:path/to/package.instrpkg
  ```

##### Running against the live network

To skip WPR and load a live URL directly:

```bash
./cb.py web-power-idle --browser=ios:safari --url=https://www.cnn.com
```

Or target a specific device using its UDID:

```bash
./cb.py web-power-idle --browser=<UDID>:safari --url=https://www.cnn.com
```

#### Recording and Replaying Human Touch Scrolls on iOS

Instead of uniform synthetic swipes, you can record a person's touch-scrolling
session once and replay the recorded strokes on a repeatable device-clock
schedule across benchmark runs. Closely spaced strokes may be packed into
2-finger XCTest records or shifted by the inter-record gap (default 100 ms) to
respect XCTest's single-active-gesture limit.

1. Apply the scheduled-gesture extension patch to your `WebDriverAgent` checkout
   before building `WebDriverAgentRunner` (upstream `appium/WebDriverAgent`
   development has moved to `appium/appium-ios`, though the patch is currently
   verified against `appium/WebDriverAgent`):

   ```bash
   git -C /path/to/WebDriverAgent apply \
     /path/to/crossbench/crossbench/benchmarks/web_power/touch_replay/wda_scheduled_gestures.patch
   ```

2. Record a touch session on the device (the iPhone must be able to reach the
   macOS host over Wi-Fi or LAN; pass `--host=<LAN_IP>` if the host has
   multiple network interfaces):

   ```bash
   ./cb.py record-scroll --output=scroll.json
   ```

3. Replay the recorded touch gestures on Web Power stories:

   ```bash
   ./cb.py web-power-scroll \
     --replay-scroll=config/benchmark/web_power/scroll.json \
     --browser=ios:safari
   ```

### Results

Like any Crossbench benchmark, a results directory is produced at the end of
the run.

The main metric of the Web Power benchmark is power consumption. As mentioned
earlier, there are two ways to collect this data: ODPM or dedicated hardware.

By default, a Perfetto probe will be used to collect ODPM metrics.
Users with access to Bits may use that instead by specifying
`--bits-path=path/to/bits/binary`.

Because Perfetto trace collection impacts performance and power, the collection
methods are mutually exclusive by default. If you know what you are doing and
want _both_ metrics simultaneously, pass both `--bits-path` and
`--probe=perfetto:config/benchmark/web_power/perfetto_basic.txtpb`.

#### ODPM

When using ODPM, Crossbench pulls Perfetto traces with power rail data. After
the run, it auto-processes them and outputs:

- **Logs and traces:** Saved in the aforementioned results directory. These
  include a raw Perfetto trace for each iteration (under
  `runs/*/perfetto.trace.pb.gz`) that you can open in
  [Perfetto UI](https://ui.perfetto.dev).
- **Console Summary:** High-level results printed straight to `stdout`.

As power rails are hardware-specific, we need custom Trace Processor SQL queries
to analyse the data. Crossbench determines the device model and runs the
matching SQL query.

**Watch out:** power rail queries expose hardware details. Do not push queries
for unreleased hardware to the open-source repo. Keep them gated in a private
repo like `crossbench-internal` (see [Getting the Code](#getting-the-code)).

#### Kibble/Bits

Dedicated power-measuring hardware and matching software can be used.
Crossbench currently supports one such HW/SW pair - Kibble/Bits. It is used
by specifying `--bits-path=<PATH_TO_BITS_BINARY>`. (Different users will have
installed Bits to different paths.)

Bits captures high-fidelity power data throughout the run and writes data to a
sub-directory of the dedicated Bits output directory. This is controlled using
`--bits-out=<SUB_DIRECTORY_NAME>`. (Note that the name of the sub-directory is
expected, not the full path.) If the flag is omitted, the sub-directory name
defaults to the current timestamp in the format `YYYYMMDD_HHMMSS`.

Additional supported Bits configuration includes:

- `--bits-device`: The device identifier passed to the Bits tool. (This is
  typically NOT the ADB serial number of the device.)
- `--bits-duration`: How long Bits records. Unused by default; instead,
  an unbounded recording is used, then terminated when the benchmark completes.
- `--bits-port`: The Bits service port. This can normally be omitted.

To view the Bits power data alongside a Perfetto trace from the device, run
both probes (`--bits-path` plus `--probe=perfetto:...`, see above) and
afterwards:

```bash
./cb.py bits-merge path/to/results/dir path/to/output/dir
```

For each run, this writes an archive into the output directory (which must
be empty or not exist yet), combining the Bits trace with the device's trace
on a common timeline. Archives are named `<browser>_<story>_<repetition>.zip`,
e.g. `android.5B221FDDV0000K.1_0_web-power-idle-cnn_0.zip`. Open an archive
in [Perfetto UI](https://ui.perfetto.dev).

#### Other Hardware

To use other power-measurement hardware and software, see
[Using Your Own Power-Measurement Tools with Web Power](custom_power_measurement.md).

#### Uploading Results

To share results with colleagues, you can upload them to a GCS bucket (Google
Cloud Storage) or to a Google Drive folder. You can either:
- Elect to upload the results automatically after the benchmark finishes.
  This is done by specifying `--upload-results` when running Crossbench.
  Googlers should use `--upload-results=gs://web-power-crossbench-export/`,
  and other users can use `gdrive` or their own GCS bucket.
- Manually trigger an upload of previously collected results. This is done
  using `./cb.py upload-results path/to/results/dir <target-url>`.

The target URL can be one of:
- A GCS bucket path: `gs://<bucket>/<path>`.
- The keyword `gdrive`, which uploads into a `crossbench-results` folder at
  the top level of your Google Drive ("My Drive"), creating it if needed.

If you upload results often, you may save yourself some typing by setting the
`CROSSBENCH_RESULT_UPLOAD_TARGET` environment variable to the target URL to
which you normally upload. Uploads will then default to that target when an
explicit value is omitted.

For example, as a Googler, you could add this to your `.bashrc` file:
```bash
CROSSBENCH_RESULT_UPLOAD_TARGET="gs://web-power-crossbench-export/"
```
If you do so, you can then specify `--upload-results` without an explicit URL,
or run `./cb.py upload-results results/latest`.

## Versioning

### Reading the Version

The version of Crossbench itself can be read using the `--version` flag:

```bash
./cb.py --version
```

The version of the benchmark can be read using the `--benchmark-version` flag.
Naturally, the benchmark itself must be specified (in this case, `web-power`).
It lists every selectable Web Power version and marks the default:

```bash
./cb.py web-power --benchmark-version
```

You will typically only care about the latter (the Web Power version).

### Selecting the Version

All Web Power commands accept `--web-power-version` to choose which version's
workloads to run. When omitted, it defaults to the current default version
(`1.1`, marked `(default)` in `--benchmark-version`). It takes the `A.B`
version, or just `A` for the latest selectable `A.x`. The full `A.B.C` version
is not accepted, since `C` changes with score-neutral fixes:

```bash
./cb.py web-power --web-power-version=1.1
./cb.py web-power --web-power-version=2
```

The selected version is shown in the startup banner, logged at the start of the
run and in the scores summary, and recorded in the default results directory
name (e.g. `results/<date>_web-power-1.1.17`, unless `--label` or `--out-dir` is
passed) and in `cb.results.json`.

### Interpreting the Version String

The Web Power version follows the format `A.B.C`, where:

- **A** is expected to be incremented roughly every year, with `1` being the
  first entry launched in 2026. Different values of `A` are associated with such
  different workloads and scores that they might be considered distinct
  benchmarks.
- **B** is the major version within a given year. It will be incremented when
  significant changes are made that can affect the score.
- **C** is the minor version within a given `A.B` version. It is typically
  incremented following minor changes that have no significant impact on the
  scores themselves, but which might affect the ease with which the benchmarks
  are executed or scores are collected.
