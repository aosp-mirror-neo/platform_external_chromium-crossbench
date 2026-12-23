// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The run configuration: the benchmark catalog, and what the next run is made
 * of, namely the benchmark, the browser, the stories and the CLI flags. It
 * is remembered between visits. Nothing here touches the page; the views
 * subscribe to the model and draw what it holds.
 */

import {cliGsArchives, requiredArchives, usesLiveNetwork} from './archive_selection';
import {defaultWebPowerVersion, isSelectableWebPowerVersion, resolveWebPowerVersion, WEB_POWER_BENCHMARK, WEB_POWER_VERSION_FLAG} from './benchmark_groups';
import {ALLOW_BROWSER_VERSION_DOWNLOAD, browserArgRequiresGcsDownload, buildBrowserSpec, DEFAULT_BROWSER, parseBrowserSpec, supportsVersionDownload} from './browser_spec';
import {type BenchmarkArchiveRef, type BenchmarkDescriptor} from './catalog';
import {type ConfigStorage, loadSavedConfig, saveConfig, type SavedRunnerConfig} from './config_store';
import {adoptBareOptionalFlags, type FlagControlValue, parseCommandLineToState, type RunnerCommandState, serializeStateToCommandLine, serializeStateToTokens} from './flag_sync';
import {resolveStorySelection, storyFlagValue, type StorySelection, toggleStory} from './story_selection';

/**
 * Benchmarks that have a recorded copy, as the inline `--network` config that
 * replays it with WPR on the device. A recording is preferred over the hosted
 * site: the run does not depend on the network or on the site changing. These
 * are the same recordings the LoadLine web runner uses.
 */
const RECORDED_NETWORK_CONFIGS: Readonly<Record<string, string>> = {
  'speedometer_3.1': JSON.stringify({
    type: 'wpr',
    url: 'gs://chrome-partner-loadline/archive_speedometer_3.1_20261113.wprgo',
    persist_server: true,
    run_on_device: true,
  }),
};

// TODO: Add a "From file" mode that installs a local .apk / .apks picked by
// the user over WebUSB before the run. Open points: whether Crossbench's
// `--browser` accepts a local APK path on Android or the page must install
// it and run the installed package; signing-key mismatches with the build
// already on the device; and upload progress for large bundles.
export type BrowserVersionMode = 'installed'|'latest'|'specific';

/** What a change to the run configuration involved. */
export interface RunConfigChange {
  /**
   * True when the catalog was replaced or a benchmark was selected, even if
   * that is the benchmark that was active already.
   */
  benchmarkChanged: boolean;
}

export type RunConfigListener = (change: RunConfigChange) => void;

/** The stories of the active benchmark and which of them will run. */
export interface StoryChoice {
  stories: readonly string[];
  defaultStories: readonly string[];
  /** What the story flag selects. */
  selection: StorySelection;
  /** What the picker shows as selected: nothing once `cleared`. */
  selected: ReadonlySet<string>;
  /**
   * True after every story was deselected. No flag expresses that, and
   * Crossbench then runs the default set.
   */
  cleared: boolean;
}

type FlagValues = Record<string, FlagControlValue>;

function flagValuesEqual(a: FlagValues, b: FlagValues): boolean {
  const normalise = (values: FlagValues) =>
      JSON.stringify(Object.entries(values).sort(
          ([flagA], [flagB]) => flagA.localeCompare(flagB)));
  return normalise(a) === normalise(b);
}

function storyFlagOf(bench: BenchmarkDescriptor): string|undefined {
  return bench.flags
      .find(
          (f) => f.primaryFlag === '--stories' || f.primaryFlag === '--story' ||
              f.primaryFlag === '--site')
      ?.primaryFlag;
}

function hasFlag(bench: BenchmarkDescriptor, name: string): boolean {
  return bench.flags.some((flag) => flag.primaryFlag === name);
}

/**
 * Drops a saved `--web-power-version` when the catalog declares choices and the
 * value was retired, malformed, or now resolves to the catalog default.
 */
function shouldKeepSavedFlag(
    bench: BenchmarkDescriptor|null, flag: string,
    value: FlagControlValue): boolean {
  if (flag !== WEB_POWER_VERSION_FLAG || bench?.name !== WEB_POWER_BENCHMARK) {
    return true;
  }
  const desc = bench.flags.find((f) => f.primaryFlag === flag);
  if (!desc?.choices || desc.choices.length === 0) {
    return true;
  }
  if (!isSelectableWebPowerVersion(bench, value) || typeof value !== 'string') {
    return false;
  }
  return resolveWebPowerVersion(bench, value) !== defaultWebPowerVersion(bench);
}

/** The flags a benchmark starts with, before the user changes anything. */
function defaultFlagValuesFor(bench: BenchmarkDescriptor|null): FlagValues {
  const values: FlagValues = {};
  if (!bench) {
    return values;
  }
  // "prompt", Crossbench's default, stops the run to ask a question in the
  // console, which is easy to miss while watching the device.
  if (bench.family === 'web-power' || hasFlag(bench, '--env-validation')) {
    values['--env-validation'] = 'warn';
  }
  if (hasFlag(bench, '--network') &&
      Object.hasOwn(RECORDED_NETWORK_CONFIGS, bench.name)) {
    values['--network'] = RECORDED_NETWORK_CONFIGS[bench.name];
  } else if (bench.hostedUrlFlag) {
    values[bench.hostedUrlFlag] = true;
  }
  return values;
}

export class RunConfigModel {
  private benchmarks: BenchmarkDescriptor[] = [];
  private state: RunnerCommandState = {
    benchmarkName: 'loadline2-phone',
    browser: DEFAULT_BROWSER,
    flagValues: {},
    extraTokens: [],
  };
  // True while "Specific version" is chosen but no version is typed yet,
  // which the browser spec alone cannot express.
  private wantsSpecificVersion = false;

  private storiesCleared = false;
  // The benchmark that `storiesCleared` is about.
  private storiesBenchmarkName = '';

  private readonly savedConfig: SavedRunnerConfig;
  private hasRestoredConfig = false;

  private readonly listeners = new Set<RunConfigListener>();

  /**
   * `storage` is where the configuration is remembered: by default the
   * browser's localStorage, or nowhere when null.
   */
  constructor(private readonly storage?: ConfigStorage|null) {
    this.savedConfig = loadSavedConfig(this.storage);
  }

  /**
   * Calls `listener` after every change. Returns a function that stops
   * that.
   */
  subscribe(listener: RunConfigListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  // The catalog and the active benchmark.

  getBenchmarks(): readonly BenchmarkDescriptor[] {
    return this.benchmarks;
  }

  getActiveBenchmark(): BenchmarkDescriptor|null {
    return this.findBenchmark(this.state.benchmarkName);
  }

  setCatalog(benchmarks: BenchmarkDescriptor[]): void {
    this.benchmarks = benchmarks;
    const isFirstCatalog = benchmarks.length > 0 && !this.hasRestoredConfig;
    const restoredSaved =
        benchmarks.length > 0 && this.restoreSavedConfigOnce();
    if (isFirstCatalog && !restoredSaved) {
      this.applyDefaultsIfUntouched();
    }
    if (!this.getActiveBenchmark() && benchmarks.length > 0) {
      const preferred = benchmarks.find((b) => b.name === 'loadline2-phone') ??
          benchmarks.find((b) => b.name === 'web-power') ?? benchmarks[0];
      this.state.benchmarkName = preferred.name;
      this.state.flagValues = defaultFlagValuesFor(preferred);
    }
    this.commit({benchmarkChanged: true});
  }

  /**
   * Switches to a benchmark, with the flags remembered for it, optionally
   * updating individual flags in the same commit.
   */
  selectBenchmark(
      benchmarkName: string,
      flagOverrides?: Readonly<Record<string, FlagControlValue|undefined>>):
      void {
    this.state = this.stateForBenchmark(
        benchmarkName, this.state.browser || 'cdp:chrome');
    if (flagOverrides) {
      for (const [flag, value] of Object.entries(flagOverrides)) {
        this.storeFlagValue(flag, value);
      }
    }
    this.commit({benchmarkChanged: true});
  }

  /**
   * Returns the active value of `primaryFlag` when `benchmarkName` is selected,
   * or the last remembered value for it otherwise.
   */
  getFlagValueForBenchmark(benchmarkName: string, primaryFlag: string):
      FlagControlValue|undefined {
    if (this.getActiveBenchmark()?.name === benchmarkName) {
      return this.state.flagValues[primaryFlag];
    }
    if (!Object.hasOwn(this.savedConfig.benchmarks, benchmarkName)) {
      return undefined;
    }
    const value =
        this.savedConfig.benchmarks[benchmarkName].flagValues[primaryFlag];
    if (value === undefined) {
      return undefined;
    }
    return shouldKeepSavedFlag(
               this.findBenchmark(benchmarkName), primaryFlag, value) ?
        value :
        undefined;
  }

  // The command line.

  getState(): Readonly<RunnerCommandState> {
    return this.state;
  }

  /** The configuration as the arguments of `cb.py`, in one line. */
  getCommandLine(): string {
    return serializeStateToCommandLine(this.state, this.getActiveBenchmark());
  }

  /** `browserOverride` replaces the selected browser for this call only. */
  getBenchmarkArgs(browserOverride?: string): string[] {
    const state = browserOverride ? {...this.state, browser: browserOverride} :
                                    this.state;
    return serializeStateToTokens(state, this.getActiveBenchmark());
  }

  /** Replaces the whole configuration with what a command line says. */
  applyCommandLine(commandLine: string): void {
    const previousBenchmark = this.state.benchmarkName;
    this.storiesCleared = false;
    this.wantsSpecificVersion = false;
    this.state = parseCommandLineToState(
        commandLine, this.benchmarks, this.getActiveBenchmark());
    if (!ALLOW_BROWSER_VERSION_DOWNLOAD &&
        browserArgRequiresGcsDownload(this.state.browser)) {
      this.state.browser = parseBrowserSpec(this.state.browser).baseBrowserArg;
    }
    this.commit(
        {benchmarkChanged: this.state.benchmarkName !== previousBenchmark});
  }

  /** Archives needed by the current benchmark, story subset, and CLI flags. */
  getRequiredArchives(): BenchmarkArchiveRef[] {
    const args = this.getBenchmarkArgs();
    if (usesLiveNetwork(args)) {
      return [];
    }
    const merged = [...this.archivesOfSelectedStories()];
    for (const extra of cliGsArchives(args)) {
      if (!merged.some((a) => a.url === extra.url)) {
        merged.push(extra);
      }
    }
    return merged;
  }

  // The browser.

  /**
   * Whether the run uses the browser on the device, or installs the newest
   * or a named version first.
   */
  getBrowserVersionMode(): BrowserVersionMode {
    const parsed = parseBrowserSpec(this.state.browser);
    if (!supportsVersionDownload(parsed.baseBrowserArg)) {
      return 'installed';
    }
    if (parsed.version === 'latest') {
      return 'latest';
    }
    if (!parsed.version && !this.wantsSpecificVersion) {
      return 'installed';
    }
    return 'specific';
  }

  /**
   * Selects a browser. `specificVersion` is used in 'specific' mode only,
   * and may be empty while the version is still being typed. Browsers that
   * cannot be downloaded always run as installed.
   */
  setBrowser(
      baseBrowserArg: string, mode: BrowserVersionMode,
      specificVersion: string): void {
    const effectiveMode =
        supportsVersionDownload(baseBrowserArg) ? mode : 'installed';
    this.wantsSpecificVersion = effectiveMode === 'specific';
    let version = '';
    if (effectiveMode === 'latest') {
      version = 'latest';
    } else if (effectiveMode === 'specific') {
      version = specificVersion;
    }
    this.state.browser = buildBrowserSpec(baseBrowserArg, version);
    this.commit();
  }

  /**
   * A run wipes the data of the browser it runs on, whichever that is. True
   * until the user says to stop asking about that.
   */
  needsRunConfirmation(): boolean {
    return !this.savedConfig.runWarningDismissed;
  }

  /** Stops asking before runs, on any browser and on later visits too. */
  stopAskingBeforeRuns(): void {
    this.savedConfig.runWarningDismissed = true;
    saveConfig(this.savedConfig, this.storage);
  }

  // Flags.

  /** Sets a flag, or removes it when the value is empty. */
  setFlagValue(primaryFlag: string, value: FlagControlValue|undefined): void {
    this.storeFlagValue(primaryFlag, value);
    this.commit();
  }

  /**
   * The flags whose value differs from the active benchmark's own defaults,
   * including defaults that were removed. These are what a reset undoes.
   */
  getModifiedFlags(): Set<string> {
    const defaults = defaultFlagValuesFor(this.getActiveBenchmark());
    const current = this.state.flagValues;
    const modified = new Set<string>();
    for (const flag of new Set(
             [...Object.keys(defaults), ...Object.keys(current)])) {
      if (JSON.stringify(current[flag]) !== JSON.stringify(defaults[flag])) {
        modified.add(flag);
      }
    }
    return modified;
  }

  /** True when a reset would change anything the user sees. */
  canResetToDefaults(): boolean {
    const bench = this.getActiveBenchmark();
    return bench !== null && (this.storiesCleared || !this.isAtDefaults(bench));
  }

  /** Puts the active benchmark's flags and stories back to its defaults. */
  resetToDefaults(): void {
    this.state.flagValues = defaultFlagValuesFor(this.getActiveBenchmark());
    this.state.extraTokens = [];
    this.storiesCleared = false;
    this.commit();
  }

  // Stories.

  /** Null when the active benchmark has no stories to choose from. */
  getStoryChoice(): StoryChoice|null {
    const bench = this.getActiveBenchmark();
    const storyFlag = bench ? storyFlagOf(bench) : undefined;
    if (!bench || !storyFlag || bench.stories.length === 0) {
      return null;
    }
    const selection = resolveStorySelection(
        this.state.flagValues[storyFlag], bench.stories, bench.defaultStories);
    return {
      stories: bench.stories,
      defaultStories: bench.defaultStories,
      selection,
      selected: this.storiesCleared ? new Set<string>() : selection.selected,
      cleared: this.storiesCleared,
    };
  }

  /** Runs exactly `stories`; none of them means the default set runs. */
  selectStories(stories: ReadonlySet<string>): void {
    const bench = this.getActiveBenchmark();
    const storyFlag = bench ? storyFlagOf(bench) : undefined;
    if (!bench || !storyFlag) {
      return;
    }
    const value = storyFlagValue(stories, bench.stories, bench.defaultStories);
    this.storiesCleared = stories.size === 0;
    this.storeFlagValue(storyFlag, value ?? undefined);
    this.commit();
  }

  selectDefaultStories(): void {
    const bench = this.getActiveBenchmark();
    if (bench) {
      this.selectStories(new Set(bench.defaultStories));
    }
  }

  selectAllStories(): void {
    const bench = this.getActiveBenchmark();
    if (bench) {
      this.selectStories(new Set(bench.stories));
    }
  }

  /** Adds `story` to the selection, or removes it. */
  toggleStory(story: string): void {
    const choice = this.getStoryChoice();
    if (choice) {
      this.selectStories(toggleStory(choice.selected, story));
    }
  }

  private findBenchmark(name: string): BenchmarkDescriptor|null {
    return this.benchmarks.find(
               (b) => b.name === name || b.aliases.includes(name)) ??
        null;
  }

  private storeFlagValue(
      primaryFlag: string, value: FlagControlValue|undefined): void {
    if (value === undefined || value === '' ||
        (Array.isArray(value) && value.length === 0)) {
      delete this.state.flagValues[primaryFlag];
    } else {
      this.state.flagValues[primaryFlag] = value;
    }
  }

  private archivesOfSelectedStories(): BenchmarkArchiveRef[] {
    const bench = this.getActiveBenchmark();
    if (!bench) {
      return [];
    }
    const storyFlag = storyFlagOf(bench);
    const selection = resolveStorySelection(
        storyFlag ? this.state.flagValues[storyFlag] : undefined, bench.stories,
        bench.defaultStories);
    return requiredArchives(
        bench.archives,
        selection.kind === 'custom' ? null : selection.selected);
  }

  private stateForBenchmark(benchmarkName: string, browser: string):
      RunnerCommandState {
    const bench = this.findBenchmark(benchmarkName);
    const saved =
        bench && Object.hasOwn(this.savedConfig.benchmarks, bench.name) ?
        this.savedConfig.benchmarks[bench.name] :
        null;
    if (!bench || !saved) {
      return {
        benchmarkName,
        browser,
        flagValues: defaultFlagValuesFor(bench),
        extraTokens: [],
      };
    }
    const knownFlags = new Set(bench.flags.map((flag) => flag.primaryFlag));
    const flagValues: FlagValues = {};
    for (const [flag, value] of Object.entries(saved.flagValues)) {
      if ((knownFlags.size === 0 || knownFlags.has(flag)) &&
          shouldKeepSavedFlag(bench, flag, value)) {
        flagValues[flag] = value;
      }
    }
    const state: RunnerCommandState = {
      benchmarkName,
      browser,
      flagValues,
      extraTokens: [...saved.extraTokens],
    };
    adoptBareOptionalFlags(state, bench);
    return state;
  }

  /** Returns true if a saved configuration was restored by this call. */
  private restoreSavedConfigOnce(): boolean {
    if (this.hasRestoredConfig) {
      return false;
    }
    this.hasRestoredConfig = true;
    const bench = this.findBenchmark(this.savedConfig.lastBenchmark);
    if (!bench) {
      return false;
    }
    // Only the channel is remembered. Every visit starts by running the
    // installed browser, since installing a version does not work yet.
    const browser = this.savedConfig.browser ?
        parseBrowserSpec(this.savedConfig.browser).baseBrowserArg :
        this.state.browser;
    this.state = this.stateForBenchmark(bench.name, browser);
    return true;
  }

  private applyDefaultsIfUntouched(): void {
    const bench = this.getActiveBenchmark();
    if (bench && Object.keys(this.state.flagValues).length === 0 &&
        this.state.extraTokens.length === 0) {
      this.state.flagValues = defaultFlagValuesFor(bench);
    }
  }

  private isAtDefaults(bench: BenchmarkDescriptor): boolean {
    return this.state.extraTokens.length === 0 &&
        flagValuesEqual(this.state.flagValues, defaultFlagValuesFor(bench));
  }

  /**
   * Forgets that the stories were cleared once that no longer holds: after
   * a switch to another benchmark that has stories, or when the story flag
   * names stories again.
   */
  private syncStoriesCleared(): void {
    const bench = this.getActiveBenchmark();
    const storyFlag = bench ? storyFlagOf(bench) : undefined;
    if (!bench || !storyFlag || bench.stories.length === 0) {
      return;
    }
    if (this.storiesBenchmarkName !== bench.name) {
      this.storiesBenchmarkName = bench.name;
      this.storiesCleared = false;
    }
    const value = this.state.flagValues[storyFlag];
    if (typeof value === 'string' && value) {
      this.storiesCleared = false;
    }
  }

  private persist(): void {
    if (!this.hasRestoredConfig) {
      return;
    }
    const bench = this.getActiveBenchmark();
    if (!bench) {
      return;
    }
    this.savedConfig.lastBenchmark = bench.name;
    this.savedConfig.browser = this.state.browser;
    if (this.isAtDefaults(bench)) {
      delete this.savedConfig.benchmarks[bench.name];
    } else {
      this.savedConfig.benchmarks[bench.name] = {
        flagValues: {...this.state.flagValues},
        extraTokens: [...this.state.extraTokens],
      };
    }
    saveConfig(this.savedConfig, this.storage);
  }

  /** Completes a change: remembers it, then tells the subscribers. */
  private commit(change: RunConfigChange = {benchmarkChanged: false}): void {
    this.syncStoriesCleared();
    this.persist();
    for (const listener of [...this.listeners]) {
      listener(change);
    }
  }
}
