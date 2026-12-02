// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Motion that script has to start, because the page's contents are
 * replaced and nothing in the styles changes that could be animated.
 */

/** Which way the contents move: `forward` is towards the left. */
export type SlideDirection = 'forward'|'back';

/**
 * On the root element while contents slide. The stylesheet names what
 * takes part in the slide only while this is set.
 */
export const SLIDING_CLASS = 'benchmark-sliding';
/** With `SLIDING_CLASS`, when the contents slide towards the right. */
export const SLIDING_BACK_CLASS = 'benchmark-sliding-back';

// The slide under way, if any. A later slide replaces an earlier one.
let slideUnderWay: ViewTransition|null = null;

function prefersReducedMotion(): boolean {
  return typeof matchMedia === 'function' &&
      matchMedia('(prefers-reduced-motion: reduce)').matches;
}

/**
 * Runs `update`, which replaces what the page shows of the benchmark, and
 * slides the old contents out and the new ones in. The browser takes a
 * picture of the old contents and moves that, so `update` only has to draw
 * the new ones.
 *
 * Where the browser animates, `update` runs a moment later, not before
 * this returns. Without animation it runs at once: in browsers that cannot
 * do this, in unit tests, and when the system asks for reduced motion.
 */
export function slideContents(
    direction: SlideDirection, update: () => void): void {
  if (typeof document.startViewTransition !== 'function' ||
      prefersReducedMotion()) {
    update();
    return;
  }
  const root = document.documentElement;
  root.classList.add(SLIDING_CLASS);
  root.classList.toggle(SLIDING_BACK_CLASS, direction === 'back');
  const slide = document.startViewTransition(update);
  slideUnderWay = slide;
  const tidyUp = (): void => {
    if (slideUnderWay !== slide) {
      // A later slide has started, and the classes are now its own.
      return;
    }
    slideUnderWay = null;
    root.classList.remove(SLIDING_CLASS, SLIDING_BACK_CLASS);
  };
  // `finished` settles either way; a failed `update` is reported by it.
  slide.finished.then(tidyUp, tidyUp);
}
