// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

/**
 * Declarative, XSS-safe DOM construction and browser UI helpers.
 * All text is bound via `textContent` / `createTextNode` (never `innerHTML`).
 */

type DomChild =
    Node|string|number|boolean|null|undefined|ReadonlyArray<DomChild>;

/**
 * Element properties that `el()` assigns as they are. Not every element has
 * every one of them; setting one that an element lacks has no effect.
 */
interface DomPropertyProps {
  type?: string;
  value?: string;
  placeholder?: string;
  checked?: boolean;
  selected?: boolean;
  disabled?: boolean;
  hidden?: boolean;
  autocomplete?: string;
  spellcheck?: boolean;
  open?: boolean;
  label?: string;
  htmlFor?: string;
}

const DOM_PROPERTY_KEYS: ReadonlyArray<keyof DomPropertyProps> = [
  'type',
  'value',
  'placeholder',
  'checked',
  'selected',
  'disabled',
  'hidden',
  'autocomplete',
  'spellcheck',
  'open',
  'label',
  'htmlFor',
];

interface DomProps<E extends HTMLElement = HTMLElement> extends
    DomPropertyProps {
  id?: string;
  className?: string;
  text?: string;
  title?: string;
  dataset?: Record<string, string|undefined>;
  attrs?: Record<string, string|boolean|undefined>;
  onClick?: (event: MouseEvent, elem: E) => unknown;
  onInput?: (event: Event, elem: E) => unknown;
  onChange?: (event: Event, elem: E) => unknown;
}

function describeElement(elem: Element): string {
  return `<${elem.tagName.toLowerCase()}>`;
}

/**
 * Returns the element with the given id, which must be an instance of
 * `ctor`. Throws when the page has no such element or it is of another type,
 * so that a renamed id fails loudly instead of doing nothing.
 */
export function requireElement<T extends HTMLElement>(
    id: string, ctor: new () => T): T {
  const elem = document.getElementById(id);
  if (!elem) {
    throw new Error(`The page has no element with id "${id}".`);
  }
  if (!(elem instanceof ctor)) {
    throw new Error(
        `Element #${id} is a ${describeElement(elem)}, not a ${ctor.name}.`);
  }
  return elem;
}

/**
 * Returns the first descendant of `parent` that matches `selector`, which
 * must be an instance of `ctor`. Throws like `requireElement` otherwise.
 */
export function requireChild<T extends HTMLElement>(
    parent: ParentNode, selector: string, ctor: new () => T): T {
  const elem = parent.querySelector(selector);
  if (!elem) {
    throw new Error(`No element matches "${selector}".`);
  }
  if (!(elem instanceof ctor)) {
    throw new Error(
        `Element "${selector}" is a ${describeElement(elem)}, ` +
        `not a ${ctor.name}.`);
  }
  return elem;
}

function appendChildren(parent: Node, children: ReadonlyArray<DomChild>): void {
  for (const child of children) {
    if (child === null || child === undefined || typeof child === 'boolean') {
      continue;
    }
    if (Array.isArray(child)) {
      appendChildren(parent, child);
    } else if (child instanceof Node) {
      parent.appendChild(child);
    } else {
      parent.appendChild(document.createTextNode(String(child)));
    }
  }
}

function applyDataset(
    node: HTMLElement, dataset: Record<string, string|undefined>): void {
  for (const [key, value] of Object.entries(dataset)) {
    if (value !== undefined) {
      node.dataset[key] = value;
    }
  }
}

function applyAttributes(
    node: HTMLElement, attrs: Record<string, string|boolean|undefined>): void {
  for (const [name, value] of Object.entries(attrs)) {
    if (value === undefined || value === false) {
      continue;
    }
    node.setAttribute(name, value === true ? '' : value);
  }
}

/** The properties of `props` that are set, to be assigned to an element. */
function definedProperties(props: DomPropertyProps):
    Partial<Record<keyof DomPropertyProps, string|boolean>> {
  const defined: Partial<Record<keyof DomPropertyProps, string|boolean>> = {};
  for (const key of DOM_PROPERTY_KEYS) {
    const value = props[key];
    if (value !== undefined) {
      defined[key] = value;
    }
  }
  return defined;
}

function addListeners<E extends HTMLElement>(
    node: E, props: DomProps<E>): void {
  const {onClick, onInput, onChange} = props;
  if (onClick) {
    node.addEventListener('click', (event) => {
      void onClick(event, node);
    });
  }
  if (onInput) {
    node.addEventListener('input', (event) => {
      void onInput(event, node);
    });
  }
  if (onChange) {
    node.addEventListener('change', (event) => {
      void onChange(event, node);
    });
  }
}

function applyProps<E extends HTMLElement>(node: E, props: DomProps<E>): void {
  if (props.id !== undefined) {
    node.id = props.id;
  }
  if (props.className !== undefined) {
    node.className = props.className;
  }
  if (props.text !== undefined) {
    node.textContent = props.text;
  }
  if (props.title !== undefined) {
    node.title = props.title;
  }
  if (props.dataset) {
    applyDataset(node, props.dataset);
  }
  if (props.attrs) {
    applyAttributes(node, props.attrs);
  }
  Object.assign(node, definedProperties(props));
  addListeners(node, props);
}

export function el<K extends keyof HTMLElementTagNameMap>(
    tag: K, props?: DomProps<HTMLElementTagNameMap[K]>|null,
    ...children: DomChild[]): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (props) {
    applyProps(node, props);
  }
  if (children.length > 0) {
    appendChildren(node, children);
  }
  return node;
}

export function btn(
    label: string,
    onClick: (event: MouseEvent, elem: HTMLButtonElement) => unknown,
    className = 'btn btn-secondary btn-sm',
    extra?: DomProps<HTMLButtonElement>,
    ): HTMLButtonElement {
  return el('button', {
    ...extra,
    type: 'button',
    className,
    text: label,
    onClick,
  });
}

/**
 * Shows or hides an element through its `hidden` attribute. A shown element
 * is laid out as its stylesheet says.
 */
export function setVisible(elem: HTMLElement|null, visible: boolean): void {
  elem?.toggleAttribute('hidden', !visible);
}

/** Shows `message` in a banner, or hides the banner when it is empty. */
export function setBanner(elem: HTMLElement|null, message: string): void {
  if (!elem) {
    return;
  }
  elem.textContent = message;
  setVisible(elem, message !== '');
}

/** Hides an element and removes everything in it. */
export function clearAndHide(elem: HTMLElement): void {
  setVisible(elem, false);
  elem.replaceChildren();
}

const BADGE_VARIANTS =
    ['connected', 'info', 'warning', 'attention', 'expired'] as const;

export function setStatusBadge(
    elem: HTMLElement|null, text: string,
    variant: ''|(typeof BADGE_VARIANTS)[number] = ''): void {
  if (!elem) {
    return;
  }
  elem.textContent = text;
  elem.classList.add('status-badge');
  elem.classList.remove(...BADGE_VARIANTS);
  if (variant) {
    elem.classList.add(variant);
  }
}

export async function copyWithFeedback(
    button: HTMLButtonElement, text: string, feedbackMs = 1200): Promise<void> {
  if (!navigator.clipboard?.writeText) {
    return;
  }
  await navigator.clipboard.writeText(text);
  const previous = button.textContent;
  button.textContent = 'Copied!';
  setTimeout(() => {
    button.textContent = previous;
  }, feedbackMs);
}

export function downloadBlob(
    content: Uint8Array|string, filename: string, mimeType: string): void {
  const part: BlobPart = typeof content === 'string' ?
      content :
      new Uint8Array(content);  // Ensure non-SharedArrayBuffer backing.
  const blob = new Blob([part], {type: mimeType});
  const url = URL.createObjectURL(blob);
  const link = el('a', {attrs: {href: url, download: filename}});
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
