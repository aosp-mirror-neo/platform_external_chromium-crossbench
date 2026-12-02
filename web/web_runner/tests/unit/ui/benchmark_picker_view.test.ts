// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';

import {RunConfigModel} from '../../../src/model/run_config';
import {BenchmarkPickerView, SHOW_UNVETTED_STORAGE_KEY} from '../../../src/ui/benchmark_picker_view';
import {loadIndexHtmlBody, makeBenchmarkDescriptor} from '../../support/app_harness';
import {commandInput, mountRunConfigPage, renameElementId} from '../../support/run_config_page';

const makeBenchmark = (name: string) => makeBenchmarkDescriptor(name);

describe('BenchmarkPickerView', () => {
  beforeEach(() => {
    // The run configuration is remembered between page loads.
    localStorage.clear();
  });

  const tabs = () => document.getElementById('benchmark-suite-tabs')!;
  const menuItems = () =>
      Array.from(tabs().querySelectorAll<HTMLElement>('.suite-menu-item'))
          .map((item) => item.dataset.benchmark);
  const click = (selector: string) =>
      tabs().querySelector<HTMLElement>(selector)!.click();
  /** The benchmarks in the popover of `suiteId`, which this opens. */
  const menuOrder = (suiteId: string) => {
    click(`[data-suite-menu="${suiteId}"]`);
    const order = menuItems().map((name) => name ?? '');
    click(`[data-suite-menu="${suiteId}"]`);
    return order;
  };

  const unvettedButton = (show: boolean) => document.querySelector<HTMLElement>(
      `#debug-show-unvetted [data-show-unvetted="${show}"]`)!;
  /** Whether the Debug card's switch reads "Shown". */
  const isShowingUnvetted = () =>
      unvettedButton(true).getAttribute('aria-checked') === 'true' &&
      unvettedButton(false).getAttribute('aria-checked') === 'false';
  const suiteIds = () =>
      Array.from(tabs().querySelectorAll<HTMLElement>('.suite-split-wrap'))
          .map((wrap) => wrap.dataset.groupId);

  /** Clicks "Shown" or "Hidden" in the Debug card's unvetted switch. */
  function setShowUnvetted(show: boolean): void {
    unvettedButton(show).click();
  }

  /**
   * Loads the page with a catalog of `names`. Most tests here are about all
   * the tabs, so the catch-all one is shown unless `showUnvetted` is false.
   */
  function mount(names: string[], showUnvetted = true): RunConfigModel {
    const model = mountRunConfigPage();
    model.setCatalog(names.map(makeBenchmark));
    if (showUnvetted) {
      setShowUnvetted(true);
    }
    return model;
  }

  it('switches benchmarks in one click, opens variant popovers via ▾, and ' +
         'remembers each suite variant',
     () => {
       const model = mount([
         'loadline2-phone',
         'loadline2-tablet',
         'web-power',
         'speedometer_2.1',
         'speedometer_3.1',
         'webxprt5',
       ]);

       const activeName = () => model.getState().benchmarkName;
       expect(document.getElementById('benchmark-filter-input')).toBeNull();

       const suiteIds = () =>
           Array.from(tabs().querySelectorAll<HTMLElement>('.suite-split-wrap'))
               .map((w) => w.dataset.groupId);

       expect(suiteIds()).toEqual([
         'speedometer',
         'loadline',
         'web-power',
         'other',
       ]);
       expect(activeName()).toBe('loadline2-phone');
       expect(
           tabs()
               .querySelector(
                   '[data-group-id="loadline"] .suite-split-sub')!.textContent)
           .toBe('2-phone');

       // Clicking Speedometer's main label immediately activates 3.1.
       click('[data-suite-select="speedometer"]');
       expect(activeName()).toBe('speedometer_3.1');
       expect(commandInput().value).toContain('speedometer_3.1');

       // Opening LoadLine's ▾ menu and choosing tablet remembers 2-tablet when
       // switching away and clicking LoadLine again.
       click('[data-suite-menu="loadline"]');
       expect(menuItems()).toEqual(['loadline2-phone', 'loadline2-tablet']);
       click('[data-benchmark="loadline2-tablet"]');
       expect(activeName()).toBe('loadline2-tablet');
       expect(tabs().querySelector('.suite-variant-menu')).toBeNull();

       click('[data-suite-select="web-power"]');
       expect(activeName()).toBe('web-power');
       click('[data-suite-select="loadline"]');
       expect(activeName()).toBe('loadline2-tablet');

       // Clicking Other before choosing one opens its menu instead of guessing;
       // once chosen, Other remembers it for one-click reselection.
       click('[data-suite-select="other"]');
       expect(menuItems()).toEqual(['webxprt5']);
       expect(activeName()).toBe('loadline2-tablet');
       click('[data-benchmark="webxprt5"]');
       expect(activeName()).toBe('webxprt5');

       click('[data-suite-select="speedometer"]');
       expect(activeName()).toBe('speedometer_3.1');
       click('[data-suite-select="other"]');
       expect(activeName()).toBe('webxprt5');
     });

  it('lists every variant in the popover, and closes on Escape or outside ' +
         'click',
     () => {
       mount([
         'loadline2-phone',
         'speedometer_2.1',
         'speedometer_3.1',
         'speedometer_main',
       ]);

       click('[data-suite-menu="speedometer"]');
       expect(menuItems()).toEqual([
         'speedometer_2.1',
         'speedometer_3.1',
         'speedometer_main',
       ]);

       // Escape closes the open popover.
       document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
       expect(tabs().querySelector('.suite-variant-menu')).toBeNull();

       // Outside click also closes the open popover.
       click('[data-suite-menu="speedometer"]');
       expect(tabs().querySelector('.suite-variant-menu')).not.toBeNull();
       document.body.click();
       expect(tabs().querySelector('.suite-variant-menu')).toBeNull();
     });

  it('lists every version when a non-recommended one is selected', () => {
    const model = mount(['speedometer_2.1', 'speedometer_3.1']);
    model.selectBenchmark('speedometer_2.1');
    click('[data-suite-menu="speedometer"]');
    expect(menuItems()).toEqual(['speedometer_2.1', 'speedometer_3.1']);
  });

  it('renders Web Power with its 1.1 version badge and no menu unless a ' +
         'subset variant is selected via CLI',
     () => {
       const model = mount([
         'loadline2-phone',
         'web-power',
         'web-power-idle',
         'web-power-scroll',
       ]);

       // Sole-benchmark suites omit the ▾ caret while showing Web Power's
       // version badge.
       expect(tabs().querySelector('[data-suite-menu="web-power"]')).toBeNull();
       expect(
           tabs()
               .querySelector(
                   '[data-group-id="web-power"] .suite-split-sub')!.textContent)
           .toBe('1.1');

       // If a subset variant is selected via CLI, the sub-badge updates and ▾
       // appears so the user can see it and switch back to web-power.
       model.selectBenchmark('web-power-idle');
       expect(
           tabs()
               .querySelector(
                   '[data-group-id="web-power"] .suite-split-sub')!.textContent)
           .toBe('idle');
       click('[data-suite-menu="web-power"]');
       expect(menuItems()).toEqual(['web-power', 'web-power-idle']);
     });

  it('lists every suite up front in a fixed order', () => {
    mount([
      'webxprt5',
      'motionmark_1.3',
      'jetstream_3.0',
      'web-power',
      'loadline-phone',
      'loadline2-phone',
      'speedometer_3.1',
    ]);
    expect(Array
               .from(
                   tabs().querySelectorAll<HTMLElement>(
                       '.suite-split-main > span:first-child'))
               .map((el) => el.textContent))
        .toEqual([
          'Speedometer',
          'LoadLine',
          'Web Power',
          'JetStream',
          'MotionMark',
          'Other',
        ]);
  });

  it('offers only LoadLine 2 for phone and tablet, plus a variant that the ' +
         'command line chose',
     () => {
       const model = mount([
         'loadline-phone',
         'loadline-tablet-debug',
         'loadline2-phone',
         'loadline2-phone-debug',
         'loadline2-tablet',
         'loadline2-webapi-phone',
         'speedometer_3.1',
       ]);
       click('[data-suite-menu="loadline"]');
       expect(menuItems()).toEqual(['loadline2-phone', 'loadline2-tablet']);
       document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));

       // The others can still be run from the command line, and the tab
       // then shows the one that is active.
       model.applyCommandLine('loadline-tablet-debug --browser cdp:chrome');
       expect(
           tabs()
               .querySelector(
                   '[data-group-id="loadline"] .suite-split-sub')!.textContent)
           .toBe('tablet-debug');
       click('[data-suite-menu="loadline"]');
       expect(menuItems()).toEqual([
         'loadline-tablet-debug',
         'loadline2-phone',
         'loadline2-tablet',
       ]);
     });

  it('marks the active suite, the open popover and the selected variant',
     () => {
       mount(['loadline2-phone', 'speedometer_2.1', 'speedometer_3.1']);
       const pressed = (suite: string) =>
           tabs().querySelector(`[data-suite-select="${suite}"]`)!.getAttribute(
               'aria-pressed');
       expect(pressed('loadline')).toBe('true');
       expect(pressed('speedometer')).toBe('false');
       expect(document.getElementById('benchmark-suite-desc')!.textContent)
           .not.toBe('');

       click('[data-suite-select="speedometer"]');
       expect(pressed('speedometer')).toBe('true');
       const caret = () =>
           tabs().querySelector('[data-suite-menu="speedometer"]')!;
       expect(caret().getAttribute('aria-label')).toBe('Speedometer variants');
       expect(caret().getAttribute('aria-expanded')).toBe('false');

       click('[data-suite-menu="speedometer"]');
       expect(caret().getAttribute('aria-expanded')).toBe('true');
       expect(tabs().querySelector('.suite-variant-menu')!.getAttribute('role'))
           .toBe('menu');
       const checked = Array.from(tabs().querySelectorAll('.suite-menu-item'))
                           .map((item) => item.getAttribute('aria-checked'));
       expect(checked).toEqual(['false', 'true']);

       // Clicking the active suite again only closes its popover.
       click('[data-suite-select="speedometer"]');
       expect(tabs().querySelector('.suite-variant-menu')).toBeNull();
     });

  it('follows a benchmark typed into the command line', () => {
    const model = mount(['loadline2-phone', 'speedometer_3.1']);
    model.applyCommandLine('speedometer_3.1 --browser cdp:chrome');
    expect(
        tabs().querySelector(
                  '.suite-split-btn.active')!.parentElement!.dataset.groupId)
        .toBe('speedometer');
  });

  it('gives every tab a title, a badge for its variant, and a tooltip', () => {
    const model = mount(['loadline2-phone', 'multiwindow-memory-stress']);
    const main = (suite: string) =>
        tabs().querySelector<HTMLElement>(`[data-suite-select="${suite}"]`)!;
    const parts = (suite: string) =>
        Array.from(main(suite).children)
            .map((part) => `${part.className}: ${part.textContent}`);

    expect(parts('loadline')).toEqual([
      'suite-split-title: LoadLine',
      'suite-split-sub: 2-phone',
    ]);
    // A tab may cut a long badge short, so the tooltip has the full name.
    expect(main('loadline').title).toBe('loadline2-phone');

    // The catch-all tab has neither until one of its benchmarks is chosen.
    expect(parts('other')).toEqual(['suite-split-title: Other']);
    expect(main('other').title).toBe('');
    model.selectBenchmark('multiwindow-memory-stress');
    expect(parts('other')).toEqual([
      'suite-split-title: Other',
      'suite-split-sub: multiwindow-memory-stress',
    ]);
    expect(main('other').title).toBe('multiwindow-memory-stress');
  });

  describe('the slide when another benchmark is selected', () => {
    // Which way each slide went, in order.
    let slides: string[] = [];

    beforeEach(() => {
      slides = [];
      // jsdom does not animate, so this stands in for the browser. Like
      // the browser, it draws the new contents after it was called.
      vi.stubGlobal('matchMedia', () => ({matches: false}));
      Object.defineProperty(document, 'startViewTransition', {
        configurable: true,
        value: (update: () => void) => {
          const root = document.documentElement;
          expect(root.classList.contains('benchmark-sliding')).toBe(true);
          slides.push(
              root.classList.contains('benchmark-sliding-back') ? 'back' :
                                                                  'forward');
          update();
          return {finished: Promise.resolve()};
        },
      });
    });
    afterEach(() => {
      Reflect.deleteProperty(document, 'startViewTransition');
      document.documentElement.className = '';
      vi.unstubAllGlobals();
    });

    const NAMES = ['speedometer_3.1', 'speedometer_3.0', 'jetstream_3.0'];
    const active = (model: RunConfigModel) => model.getActiveBenchmark()?.name;

    it('slides forward to a later tab and back to an earlier one', () => {
      const model = mount(NAMES);
      // The first benchmark shown is not a change.
      expect(slides).toEqual([]);

      click('[data-suite-select="jetstream"]');
      expect(active(model)).toBe('jetstream_3.0');
      click('[data-suite-select="speedometer"]');
      expect(active(model)).toBe('speedometer_3.1');
      expect(slides).toEqual(['forward', 'back']);
    });

    it('slides between variants in the order of their popover', () => {
      const model = mount(NAMES);
      const order = menuOrder('speedometer');
      expect(order.length).toBe(2);
      const other = order.find((name) => name !== active(model))!;
      const expected = order.indexOf(other) > order.indexOf(active(model)!) ?
          'forward' :
          'back';

      click('[data-suite-menu="speedometer"]');
      click(`[data-benchmark="${other}"]`);
      expect(active(model)).toBe(other);
      expect(slides).toEqual([expected]);
    });

    it('does not slide when the benchmark stays the same', () => {
      const model = mount(NAMES);
      click('[data-suite-menu="speedometer"]');
      click('[data-suite-select="speedometer"]');
      model.setFlagValue('--repeat', '3');
      // Typing a benchmark into the command line is not animated either.
      model.applyCommandLine('jetstream_3.0');
      expect(active(model)).toBe('jetstream_3.0');
      expect(slides).toEqual([]);
    });

    it('takes its classes off the page once the slide is over', async () => {
      mount(NAMES);
      click('[data-suite-select="jetstream"]');
      await Promise.resolve();
      expect(document.documentElement.className).toBe('');
    });

    it('selects at once when the system asks for reduced motion', () => {
      vi.stubGlobal('matchMedia', () => ({matches: true}));
      const model = mount(NAMES);
      click('[data-suite-select="jetstream"]');
      expect(active(model)).toBe('jetstream_3.0');
      expect(slides).toEqual([]);
    });
  });

  describe('the catch-all tab', () => {
    const NAMES = ['loadline2-phone', 'speedometer_3.1', 'webxprt5', 'loading'];
    const VETTED_SUITES = ['speedometer', 'loadline'];

    it('is hidden until unvetted benchmarks are switched to "Shown"', () => {
      mount(NAMES, false);
      expect(isShowingUnvetted()).toBe(false);
      expect(suiteIds()).toEqual(VETTED_SUITES);

      setShowUnvetted(true);
      expect(suiteIds()).toEqual([...VETTED_SUITES, 'other']);

      setShowUnvetted(false);
      expect(suiteIds()).toEqual(VETTED_SUITES);
    });

    it('goes back to the benchmark used before, when hidden again', () => {
      const model = mount(NAMES, false);
      const activeName = () => model.getState().benchmarkName;
      click('[data-suite-select="speedometer"]');
      expect(activeName()).toBe('speedometer_3.1');

      setShowUnvetted(true);
      click('[data-suite-menu="other"]');
      click('[data-benchmark="webxprt5"]');
      click('[data-suite-menu="other"]');
      click('[data-benchmark="loading"]');
      expect(activeName()).toBe('loading');

      setShowUnvetted(false);
      expect(activeName()).toBe('speedometer_3.1');
      expect(commandInput().value).toContain('speedometer_3.1');
      expect(suiteIds()).toEqual(VETTED_SUITES);
      expect(
          tabs().querySelector(
                    '.suite-split-btn.active')!.parentElement!.dataset.groupId)
          .toBe('speedometer');
      expect(tabs().querySelector('.suite-variant-menu')).toBeNull();
    });

    it('keeps the active benchmark when hidden while another tab is active',
       () => {
         const model = mount(NAMES);
         click('[data-suite-menu="other"]');
         click('[data-benchmark="webxprt5"]');
         click('[data-suite-select="loadline"]');

         setShowUnvetted(false);
         expect(model.getState().benchmarkName).toBe('loadline2-phone');
         expect(suiteIds()).toEqual(VETTED_SUITES);
       });

    it('shows while the command line made one of its benchmarks active', () => {
      const model = mount(NAMES, false);
      model.applyCommandLine('webxprt5 --browser cdp:chrome');
      expect(isShowingUnvetted()).toBe(false);
      expect(suiteIds()).toEqual([...VETTED_SUITES, 'other']);

      // Leaving it by another tab hides it again.
      click('[data-suite-select="loadline"]');
      expect(suiteIds()).toEqual(VETTED_SUITES);
    });

    it('remembers the choice between visits', () => {
      mount(NAMES, false);
      setShowUnvetted(true);
      expect(localStorage.getItem(SHOW_UNVETTED_STORAGE_KEY)).toBe('1');

      mount(NAMES, false);
      expect(isShowingUnvetted()).toBe(true);
      expect(suiteIds()).toEqual([...VETTED_SUITES, 'other']);
    });

    it('goes to the first suite if no other benchmark was used this visit',
       () => {
         mount(NAMES, false).applyCommandLine('webxprt5 --browser cdp:chrome');
         // The next visit starts on the remembered catch-all benchmark.
         const model = mount(NAMES, false);
         expect(model.getState().benchmarkName).toBe('webxprt5');

         setShowUnvetted(true);
         setShowUnvetted(false);
         expect(model.getState().benchmarkName).toBe('speedometer_3.1');
         expect(suiteIds()).toEqual(VETTED_SUITES);
       });
  });

  it('draws its part of the page without the other views', () => {
    loadIndexHtmlBody();
    const model = new RunConfigModel(null);
    new BenchmarkPickerView(model);
    model.setCatalog(['loadline2-phone', 'speedometer_3.1'].map(makeBenchmark));

    click('[data-suite-select="speedometer"]');
    expect(model.getState().benchmarkName).toBe('speedometer_3.1');
    // The command bar belongs to another view.
    expect(commandInput().value).toBe('');
  });

  it('fails loudly when an element it needs was renamed', () => {
    loadIndexHtmlBody();
    renameElementId('benchmark-suite-tabs');
    expect(() => new BenchmarkPickerView(new RunConfigModel(null)))
        .toThrow('benchmark-suite-tabs');
  });
});
