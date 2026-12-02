// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

import {describe, expect, it, vi} from 'vitest';

import {btn, el, requireChild, requireElement, setBanner, setVisible} from '../../../src/ui/dom';
import {loadIndexHtmlBody} from '../../support/app_harness';

describe('Declarative DOM Helpers', () => {
  it('renders elements, nested children, dataset, and literal text safely',
     () => {
       const onClick = vi.fn();
       const payload = '<img src=x onerror=alert(1)>';
       const card =
           el('div', {
             id: 'card-1',
             className: 'card',
             dataset: {role: 'summary'},
             attrs: {'aria-live': 'polite'},
           },
              null, false, [el('span', undefined, payload, 42)],
              btn('Act', onClick, 'btn-primary'));

       expect(card.id).toBe('card-1');
       expect(card.dataset.role).toBe('summary');
       expect(card.getAttribute('aria-live')).toBe('polite');
       expect(card.querySelector('img')).toBeNull();
       expect(card.querySelector('span')?.textContent).toBe(`${payload}42`);

       const actionBtn = card.querySelector('button')!;
       expect(actionBtn.type).toBe('button');
       expect(actionBtn.className).toBe('btn-primary');
       actionBtn.click();
       expect(onClick).toHaveBeenCalledTimes(1);
     });

  it('toggles banner visibility and clears content when empty', () => {
    const banner = el('div');
    setBanner(banner, 'Upload failed');
    expect(banner.hidden).toBe(false);
    expect(banner.textContent).toBe('Upload failed');

    setBanner(banner, '');
    expect(banner.hidden).toBe(true);
    expect(banner.textContent).toBe('');
  });

  it('keeps markup in text, titles and attributes literal', () => {
    const payload = '"><script>alert(1)</script>';
    const node = el('a', {
      text: payload,
      title: payload,
      attrs: {href: payload, 'data-note': payload},
    });
    expect(node.children.length).toBe(0);
    expect(node.textContent).toBe(payload);
    expect(node.title).toBe(payload);
    expect(node.getAttribute('data-note')).toBe(payload);
  });

  it('sets element properties and leaves unset ones alone', () => {
    const input = el('input', {
      type: 'checkbox',
      checked: true,
      disabled: false,
      attrs: {'aria-label': 'Pick', hidden: false, required: true},
    });
    expect(input.type).toBe('checkbox');
    expect(input.checked).toBe(true);
    expect(input.disabled).toBe(false);
    expect(input.hasAttribute('hidden')).toBe(false);
    expect(input.getAttribute('required')).toBe('');
    expect(input.placeholder).toBe('');

    const option = el('option', {value: 'a', text: 'A', selected: true});
    expect(option.value).toBe('a');
    expect(option.selected).toBe(true);
    expect(el('div', {hidden: true}).hidden).toBe(true);
    expect(el('label', {htmlFor: 'field'}).htmlFor).toBe('field');
  });

  it('passes the element to its event handlers', () => {
    const seen: string[] = [];
    const input = el('input', {
      type: 'text',
      onInput: (_, elem) => seen.push(`input:${elem.value}`),
      onChange: (_, elem) => seen.push(`change:${elem.value}`),
    });
    input.value = 'x';
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('change'));
    expect(seen).toEqual(['input:x', 'change:x']);
  });

  it('shows and hides through the hidden attribute only', () => {
    const box = el('div', {className: 'flex-row'});
    setVisible(box, false);
    expect(box.hasAttribute('hidden')).toBe(true);
    expect(box.getAttribute('style')).toBeNull();
    setVisible(box, true);
    expect(box.hasAttribute('hidden')).toBe(false);
    expect(box.getAttribute('style')).toBeNull();
    expect(() => setVisible(null, true)).not.toThrow();
  });
});

describe('requireElement', () => {
  it('returns the element, typed as asked for', () => {
    loadIndexHtmlBody();
    const button = requireElement('btn-run-benchmark', HTMLButtonElement);
    expect(button.disabled).toBe(true);
    expect(requireElement('cli-command-input', HTMLInputElement).type)
        .toBe('text');
    // Any element is an HTMLElement.
    expect(requireElement('story-card', HTMLElement).id).toBe('story-card');
  });

  it('throws when the page has no element with that id', () => {
    loadIndexHtmlBody();
    expect(() => requireElement('no-such-id', HTMLButtonElement))
        .toThrow('The page has no element with id "no-such-id".');
  });

  it('throws when the element is of another type', () => {
    loadIndexHtmlBody();
    expect(() => requireElement('cli-command-input', HTMLButtonElement))
        .toThrow(
            'Element #cli-command-input is a <input>, not a ' +
            'HTMLButtonElement.');
  });
});

describe('requireChild', () => {
  const parent = () =>
      el('div', null, el('span', {className: 'label', text: 'Name'}),
         el('input', {className: 'field'}));

  it('returns the first matching descendant, typed as asked for', () => {
    expect(requireChild(parent(), '.field', HTMLInputElement).value).toBe('');
    expect(requireChild(parent(), '.label', HTMLSpanElement).textContent)
        .toBe('Name');
  });

  it('throws when nothing matches or the match is of another type', () => {
    expect(() => requireChild(parent(), '.missing', HTMLInputElement))
        .toThrow('No element matches ".missing".');
    expect(() => requireChild(parent(), '.label', HTMLInputElement))
        .toThrow('Element ".label" is a <span>, not a HTMLInputElement.');
  });
});
