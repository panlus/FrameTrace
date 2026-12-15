// Minimal executable DOM fixture; geometry below is controlled, not browser layout evidence.
export class Node {
  constructor(tag = 'div', text = '') {
    this.tagName = tag; this._text = text; this.children = []; this.dataset = {}; this.style = {};
    this.attrs = {}; this.listeners = {}; this.className = ''; this.value = ''; this.disabled = false; this.parentNode = null;
    this.rect = { left: 100, right: 240, top: 100, bottom: 134, width: 140, height: 34 };
    this.classList = {
      add: (...values) => { this.className = [...new Set([...this.className.split(/\s+/).filter(Boolean), ...values])].join(' '); },
      remove: (...values) => { this.className = this.className.split(/\s+/).filter(value => !values.includes(value)).join(' '); },
      contains: value => this.className.split(/\s+/).includes(value),
      toggle: (value, force) => { const on = force ?? !this.classList.contains(value); this.classList[on ? 'add' : 'remove'](value); return on; },
    };
  }
  set textContent(text) { this._text = String(text); this.replaceChildren(); }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  set innerHTML(html) { this.html = html; }
  get innerHTML() { return this.html || ''; }
  get lastChild() { return this.children.at(-1); }
  get selectedIndex() { return this.children.findIndex(option => option.value === this.value); }
  get isConnected() { return this === document.body || Boolean(this.parentNode?.isConnected); }
  append(...nodes) { for (const node of nodes) { node.parentNode = this; this.children.push(node); } }
  prepend(...nodes) { for (const node of nodes) node.parentNode = this; this.children.unshift(...nodes); }
  replaceChildren(...nodes) { for (const node of this.children) node.parentNode = null; this.children = []; this.append(...nodes); }
  remove() { if (this.parentNode) { this.parentNode.children = this.parentNode.children.filter(node => node !== this); this.parentNode = null; } }
  contains(node) { return node === this || this.children.some(child => child.contains(node)); }
  setAttribute(name, value) { this.attrs[name] = String(value); if (name === 'class') this.className = String(value); if (name === 'id') this.id = String(value); }
  getAttribute(name) { return this.attrs[name] ?? null; }
  removeAttribute(name) { delete this.attrs[name]; }
  addEventListener(type, fn) { (this.listeners[type] ||= new Set()).add(fn); }
  removeEventListener(type, fn) { this.listeners[type]?.delete(fn); }
  fire(type, event = {}) { event.type = type; event.target ||= this; event.stopPropagation ||= () => {}; event.preventDefault ||= () => {}; for (const listener of this.listeners[type] || []) listener(event); }
  click() { if (!this.disabled) this.fire('click'); }
  focus() { document.activeElement = this; }
  scrollIntoView() { this.scrolled = true; }
  getBoundingClientRect() { return this.classList.contains('folder-picker-menu') ? { height: 144 } : this.rect; }
  querySelectorAll(selector) {
    const matches = node => {
      if (selector.startsWith('.')) return node.classList.contains(selector.slice(1));
      if (selector === '[data-report-heading]') return Object.hasOwn(node.dataset, 'reportHeading');
      if (selector.startsWith('#')) return node.id === selector.slice(1);
      return node.tagName === selector;
    };
    return this.children.flatMap(child => [...(matches(child) ? [child] : []), ...child.querySelectorAll(selector)]);
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
export function environment() {
  globalThis.document = new Node('#document');
  Object.assign(document, { createElement: tag => new Node(tag), createElementNS: (_, tag) => new Node(tag), createTextNode: text => new Node('#text', text), body: new Node('body'), documentElement: new Node('html') });
  globalThis.window = new Node('#window');
  Object.assign(window, { innerWidth: 1024, innerHeight: 768, print() { window.printed = true; } });
  globalThis.matchMedia = () => ({ matches: true });
  return new Node();
}
export function key(node, value) { let prevented = false; node.fire('keydown', { key: value, preventDefault() { prevented = true; } }); return prevented; }
