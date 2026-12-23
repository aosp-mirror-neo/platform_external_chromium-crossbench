// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * The benchmark picker: one tab per suite, each with a popover that lists
 * the suite's variants, and the description of the active suite.
 */

import {allVariantLabelsInOrder, type BenchmarkGroup, defaultSuiteVariant, defaultWebPowerVersion, formatBenchmarkVariantName, groupBenchmarks, resolveWebPowerVersion, suiteForBenchmark, type SuiteVariantOption, suiteVariantOptions, variantSubLabel, WEB_POWER_BENCHMARK, WEB_POWER_VERSION_FLAG} from '../model/benchmark_groups';
import {type BenchmarkDescriptor} from '../model/catalog';
import {type RunConfigModel} from '../model/run_config';

import {el, requireElement} from './dom';
import {slideContents} from './motion';

// The suite of the benchmarks that belong to no other. Nobody has vetted
// that they work in the Web Runner.
const CATCH_ALL_SUITE_ID = 'other';

type ToggleStorage = Pick<Storage, 'getItem'|'setItem'>;

export const SHOW_UNVETTED_STORAGE_KEY =
    'crossbench_web_runner_show_unvetted_v1';

function defaultStorage(): ToggleStorage|null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    // Accessing localStorage can throw, e.g. when cookies are blocked.
    return null;
  }
}

function loadShowUnvetted(storage: ToggleStorage|null): boolean {
  try {
    return storage?.getItem(SHOW_UNVETTED_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

function saveShowUnvetted(show: boolean, storage: ToggleStorage|null): void {
  try {
    storage?.setItem(SHOW_UNVETTED_STORAGE_KEY, show ? '1' : '0');
  } catch {
    // Storage is full or unavailable: the choice lasts for this visit only.
  }
}

/**
 * Index of `bench` (at `version`) in `order`, falling back to `bench`'s default
 * variant label when `version` is unrecognized (e.g. typed into the CLI).
 */
function variantOrderIndex(
    order: readonly string[], bench: BenchmarkDescriptor|null|undefined,
    version: string|undefined): number {
  const exact = order.indexOf(formatBenchmarkVariantName(bench, version));
  return exact !== -1 ? exact :
                        order.indexOf(formatBenchmarkVariantName(bench));
}

export class BenchmarkPickerView {
  private readonly tabs: HTMLDivElement;
  private readonly description: HTMLParagraphElement;
  // The Debug card's switch that shows the catch-all suite.
  // The Hidden and Shown buttons of the Debug card's unvetted switch.
  private readonly unvettedButtons: HTMLButtonElement[];
  private showUnvetted: boolean;

  // The suite whose variant popover is open, or '' if none is.
  private openMenuSuiteId = '';
  // The variant last used in each suite, which its tab selects again.
  private readonly lastVariantBySuite = new Map<string, string>();
  // The benchmark that was last active outside the catch-all suite.
  private lastVettedBenchmark = '';
  // The --web-power-version value reflected in the last rendered Web Power tab.
  private lastWebPowerVersion: string|undefined = undefined;
  private stopWatchingOutside: (() => void)|null = null;

  constructor(
      private readonly model: RunConfigModel,
      private readonly storage: ToggleStorage|null = defaultStorage()) {
    this.tabs = requireElement('benchmark-suite-tabs', HTMLDivElement);
    this.description =
        requireElement('benchmark-suite-desc', HTMLParagraphElement);
    this.unvettedButtons =
        Array.from(requireElement('debug-show-unvetted', HTMLDivElement)
                       .querySelectorAll('button'));
    this.showUnvetted = loadShowUnvetted(this.storage);
    this.syncUnvettedButtons();
    for (const button of this.unvettedButtons) {
      button.addEventListener('click', () => {
        this.onUnvettedToggled(button.dataset.showUnvetted === 'true');
      });
    }
    this.model.subscribe((change) => {
      if (change.benchmarkChanged ||
          this.currentWebPowerVersion() !== this.lastWebPowerVersion) {
        this.render();
      }
    });
    this.render();
  }

  private currentWebPowerVersion(): string|undefined {
    const value = this.model.getFlagValueForBenchmark(
        WEB_POWER_BENCHMARK, WEB_POWER_VERSION_FLAG);
    return typeof value === 'string' ? value : undefined;
  }

  private render(): void {
    this.syncOutsideListeners();
    this.lastWebPowerVersion = this.currentWebPowerVersion();
    const activeBench = this.model.getActiveBenchmark();
    const activeName = activeBench?.name ?? this.model.getState().benchmarkName;
    const activeVersion = resolveWebPowerVersion(
        activeBench ?? undefined, this.lastWebPowerVersion);
    const activeSuite = suiteForBenchmark(activeBench);
    if (activeBench) {
      this.lastVariantBySuite.set(activeSuite.id, activeBench.name);
      if (activeSuite.id !== CATCH_ALL_SUITE_ID) {
        this.lastVettedBenchmark = activeBench.name;
      }
    }

    const allGroups = groupBenchmarks(this.model.getBenchmarks());
    const activeGroup =
        allGroups.find((g) => g.id === activeSuite.id) ?? allGroups[0];
    this.description.textContent = activeGroup?.description ?? '';
    // The catch-all suite has a tab only when asked for. It also has one
    // while a benchmark of it is active, which the command line can cause.
    const shownGroups = allGroups.filter(
        (group) => group.id !== CATCH_ALL_SUITE_ID || this.showUnvetted ||
            activeSuite.id === CATCH_ALL_SUITE_ID);
    this.tabs.replaceChildren(...shownGroups.map(
        (group) => this.buildSuiteItem(
            group, activeSuite.id, activeName, activeVersion)));
  }

  private syncUnvettedButtons(): void {
    for (const button of this.unvettedButtons) {
      const isChosen =
          (button.dataset.showUnvetted === 'true') === this.showUnvetted;
      button.setAttribute('aria-checked', String(isChosen));
    }
  }

  /**
   * Selects `benchmarkName` (and optionally a `--web-power-version` choice)
   * and slides its contents in: from the right if it comes after the active
   * variant in the order of the tabs and of their popovers, and from the left
   * if it comes before.
   */
  private select(benchmarkName: string, version?: string): void {
    const benchmarks = this.model.getBenchmarks();
    const order = allVariantLabelsInOrder(benchmarks);
    const currentVersion = this.currentWebPowerVersion();
    const fromBench = this.model.getActiveBenchmark();
    const targetBench =
        benchmarks.find((bench) => bench.name === benchmarkName);
    const from = variantOrderIndex(order, fromBench, currentVersion);
    const to = variantOrderIndex(order, targetBench, version ?? currentVersion);
    const isBack = from !== -1 && to !== -1 && to < from;
    const flagOverrides = version === undefined ? undefined : {
      [WEB_POWER_VERSION_FLAG]:
          version === defaultWebPowerVersion(targetBench) ? undefined : version,
    };
    slideContents(isBack ? 'back' : 'forward', () => {
      this.model.selectBenchmark(benchmarkName, flagOverrides);
    });
  }

  private onUnvettedToggled(show: boolean): void {
    if (show === this.showUnvetted) {
      return;
    }
    this.showUnvetted = show;
    this.syncUnvettedButtons();
    saveShowUnvetted(show, this.storage);
    if (!show) {
      if (this.openMenuSuiteId === CATCH_ALL_SUITE_ID) {
        this.openMenuSuiteId = '';
      }
      if (this.leaveCatchAllSuite()) {
        // Selecting a benchmark draws the tabs again.
        return;
      }
    }
    this.render();
  }

  /**
   * If a benchmark of the catch-all suite is active, selects the one that
   * was active before it instead. Returns whether it selected one.
   */
  private leaveCatchAllSuite(): boolean {
    const active = this.model.getActiveBenchmark();
    if (!active || suiteForBenchmark(active).id !== CATCH_ALL_SUITE_ID) {
      return false;
    }
    const target = this.vettedBenchmarkToReturnTo();
    if (!target) {
      return false;
    }
    this.select(target);
    return true;
  }

  /**
   * The benchmark that was last active outside the catch-all suite. If there
   * was none in this visit, the one that the first suite starts on.
   */
  private vettedBenchmarkToReturnTo(): string|null {
    const benchmarks = this.model.getBenchmarks();
    if (benchmarks.some((bench) => bench.name === this.lastVettedBenchmark)) {
      return this.lastVettedBenchmark;
    }
    for (const group of groupBenchmarks(benchmarks)) {
      if (group.id === CATCH_ALL_SUITE_ID) {
        continue;
      }
      const variant =
          defaultSuiteVariant(group, this.lastVariantBySuite.get(group.id));
      if (variant) {
        return variant;
      }
    }
    return null;
  }

  private toggleMenu(suiteId: string): void {
    this.openMenuSuiteId = this.openMenuSuiteId === suiteId ? '' : suiteId;
    this.render();
  }

  private closeMenu(): void {
    this.openMenuSuiteId = '';
    this.render();
  }

  /** Selects `benchmarkName`, closing the popover. */
  private choose(benchmarkName: string, activeName: string): void {
    this.openMenuSuiteId = '';
    if (benchmarkName === activeName) {
      this.render();
      return;
    }
    this.select(benchmarkName);
  }

  /**
   * While a popover is open, a click outside it or Escape closes it. The
   * document is only listened to for that long.
   */
  private syncOutsideListeners(): void {
    if (!this.openMenuSuiteId) {
      this.stopWatchingOutside?.();
      this.stopWatchingOutside = null;
      return;
    }
    if (this.stopWatchingOutside) {
      return;
    }
    const onDocClick = (event: MouseEvent) => {
      if (!this.tabs.isConnected) {
        this.openMenuSuiteId = '';
        this.syncOutsideListeners();
        return;
      }
      const target = event.target;
      if (!(target instanceof Element) ||
          !target.closest('.suite-split-wrap')) {
        this.closeMenu();
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        this.closeMenu();
      }
    };
    document.addEventListener('click', onDocClick);
    document.addEventListener('keydown', onKeyDown);
    this.stopWatchingOutside = () => {
      document.removeEventListener('click', onDocClick);
      document.removeEventListener('keydown', onKeyDown);
    };
  }

  private buildSuiteItem(
      group: BenchmarkGroup, activeSuiteId: string, activeName: string,
      activeVersion: string): HTMLElement {
    const isSuiteActive = group.id === activeSuiteId;
    const remembered =
        isSuiteActive ? activeName : this.lastVariantBySuite.get(group.id);
    const options = suiteVariantOptions(group, remembered ?? '');
    const targetVariant = defaultSuiteVariant(group, remembered);
    const targetBench = targetVariant ?
        group.benchmarks.find((b) => b.name === targetVariant) :
        undefined;
    const subLabel = targetVariant ?
        variantSubLabel(
            group.id, targetVariant, targetBench, this.lastWebPowerVersion) :
        '';
    const title = targetBench ?
        formatBenchmarkVariantName(targetBench, this.lastWebPowerVersion) :
        (targetVariant ?? undefined);
    const hasMenu = group.id === 'other' || options.length > 1;
    const isMenuOpen = hasMenu && this.openMenuSuiteId === group.id;

    const mainBtn = el(
        'button',
        {
          type: 'button',
          className: 'suite-split-main',
          // The tabs are of one width, so a long badge may be cut short.
          title,
          dataset: {suiteSelect: group.id},
          attrs: {'aria-pressed': String(isSuiteActive)},
          onClick: () => {
            if (!targetVariant) {
              this.toggleMenu(group.id);
              return;
            }
            this.choose(targetVariant, activeName);
          },
        },
        el('span', {className: 'suite-split-title', text: group.title}),
        subLabel ? el('span', {className: 'suite-split-sub', text: subLabel}) :
                   null,
    );

    const btnClasses = 'suite-split-btn' + (isSuiteActive ? ' active' : '') +
        (isMenuOpen ? ' menu-open' : '');
    return el(
        'div',
        {className: 'suite-split-wrap', dataset: {groupId: group.id}},
        el('div', {className: btnClasses}, mainBtn,
           hasMenu ? this.buildCaret(group, isMenuOpen) : null),
        isMenuOpen ? this.buildVariantMenu(options, activeName, activeVersion) :
                     null,
    );
  }

  private buildCaret(group: BenchmarkGroup, isMenuOpen: boolean):
      HTMLButtonElement {
    return el('button', {
      type: 'button',
      className: 'suite-split-caret',
      text: '▾',
      dataset: {suiteMenu: group.id},
      attrs: {
        'aria-haspopup': 'menu',
        'aria-expanded': String(isMenuOpen),
        'aria-label': `${group.title} variants`,
      },
      onClick: (event) => {
        event.stopPropagation();
        this.toggleMenu(group.id);
      },
    });
  }

  private buildVariantMenu(
      options: SuiteVariantOption[], activeName: string,
      activeVersion: string): HTMLElement {
    const items = options.map((option) => {
      const isSelected = option.benchmarkName === activeName &&
          (option.version === undefined || option.version === activeVersion);
      return el(
          'button',
          {
            type: 'button',
            className: 'suite-menu-item' + (isSelected ? ' selected' : ''),
            dataset: {benchmark: option.label},
            title: option.title,
            attrs: {
              role: 'menuitemradio',
              'aria-checked': String(isSelected),
            },
            onClick: () => {
              if (isSelected) {
                this.closeMenu();
                return;
              }
              this.openMenuSuiteId = '';
              this.select(option.benchmarkName, option.version);
            },
          },
          el('span', {text: option.label}),
          isSelected ? el('span', {text: '✓', attrs: {'aria-hidden': 'true'}}) :
                       null,
      );
    });
    return el(
        'div', {className: 'suite-variant-menu', attrs: {role: 'menu'}}, items);
  }
}
