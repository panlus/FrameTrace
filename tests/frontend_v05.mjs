// Executable DOM/API contracts; visual layout is checked separately in a browser.
import test from 'node:test';
import assert from 'node:assert/strict';
import { videoCard } from '../frontend/js/components.js';
import { parseTags, toggleTag, renderTagSuggestions } from '../frontend/js/tags.js';
import { api } from '../frontend/js/api.js';

class Node {
  constructor(tag = 'div', text = '') {
    this.tagName = tag; this._text = text; this.children = []; this.dataset = {};
    this.attrs = {}; this.listeners = {}; this.className = ''; this.value = ''; this.disabled = false;
    this.classList = {
      add: (...values) => { this.className = [...new Set([...this.className.split(/\s+/).filter(Boolean), ...values])].join(' '); },
      remove: (...values) => { this.className = this.className.split(/\s+/).filter(value => !values.includes(value)).join(' '); },
      contains: value => this.className.split(/\s+/).includes(value),
      toggle: (value, force) => { const on = force ?? !this.classList.contains(value); this.classList[on ? 'add' : 'remove'](value); return on; },
    };
  }
  set textContent(text) { this._text = String(text); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  set innerHTML(html) { this.html = html; }
  get innerHTML() { return this.html || ''; }
  get lastChild() { return this.children.at(-1); }
  get selectedIndex() { return this.children.findIndex(option => option.value === this.value); }
  append(...nodes) { this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  replaceChildren(...nodes) { this._text = ''; this.children = [...nodes]; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return this.attrs[name] ?? null; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  fire(type, event = { stopPropagation() {} }) { for (const listener of this.listeners[type] || []) listener(event); }
  click() { if (!this.disabled) this.fire('click'); }
  focus() { globalThis.document.activeElement = this; }
  scrollIntoView() { this.scrolled = true; }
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
function environment() {
  globalThis.document = { createElement: tag => new Node(tag), createElementNS: (_, tag) => new Node(tag), createTextNode: text => new Node('#text', text), body: new Node('body'), documentElement: new Node('html') };
  globalThis.window = { print() { window.printed = true; } };
  globalThis.matchMedia = () => ({ matches: true });
  return new Node();
}
function buttonNamed(root, name) { return root.querySelectorAll('button').find(button => button.textContent === name); }


const sample = { id: 7, saved: true, url: 'https://www.bilibili.com/video/BV1testfixture', source: 'bilibili', title: '离线样本', tags: ['构图', '测试'], notes: '原笔记' };
function cardFor(video = sample, options = {}) {
  const detail = [], tags = [];
  const card = videoCard(video, { onDetail: item => detail.push(item), onTag: tag => tags.push(tag), onMove() {}, onSave() {}, onDownload() {}, onAnalyze() {}, ...options });
  return { card, detail, tags };
}

test('saved tagged cards always expose pencil editing in both library and discovery', () => {
  environment();
  for (const library of [true, false]) {
    const { card, detail } = cardFor(sample, { library });
    const edit = card.querySelector('.card-edit-notes');
    assert.equal(edit.textContent, '编辑笔记 / 标签'); assert.equal(edit.dataset.action, 'edit');
    assert.ok(edit.querySelector('svg')); assert.equal(edit.getAttribute('aria-haspopup'), 'dialog');
    edit.click(); edit.click(); assert.deepEqual(detail, [sample, sample]);
  }
});

test('editing remains available after replacing/removing every tag and note', () => {
  environment();
  for (const changed of [{ tags: ['新标签'], notes: '替换笔记' }, { tags: [], notes: '' }]) {
    const video = { ...sample, ...changed }; const { card, detail } = cardFor(video, { library: true });
    card.querySelector('.card-edit-notes').click(); assert.equal(detail[0], video);
    assert.equal(card.querySelectorAll('.card-edit-notes').length, 1);
    assert.equal(card.querySelectorAll('.card-notes').length, changed.notes ? 1 : 0);
  }
});

test('all saved card tags are safe clickable independent filter actions', () => {
  environment(); const video = { ...sample, tags: ['构图', '测试', 'Lighting', '<img onerror=alert(1)>'] };
  const { card, detail, tags } = cardFor(video, { activeTag: '构图' });
  const chips = card.querySelectorAll('.tag-filter-button'); assert.equal(chips.length, 4);
  assert.equal(chips[0].getAttribute('aria-pressed'), 'true');
  let stopped = false; chips[3].fire('click', { stopPropagation() { stopped = true; } });
  assert.deepEqual(tags, ['<img onerror=alert(1)>']); assert.equal(chips[3].children.length, 0);
  assert.equal(detail.length, 0); assert.equal(stopped, true);
});

test('unsaved actions are neutral and never inherit saved/download/report classes', () => {
  environment(); const { card } = cardFor({ ...sample, id: undefined, saved: false, tags: [], downloaded: false });
  const actions = card.querySelector('.card-actions').children;
  assert.deepEqual(actions.map(button => button.textContent), ['仅收藏', '下载视频', '开始分析']);
  for (const button of actions) {
    assert.equal(button.getAttribute('aria-pressed'), 'false');
    assert.equal(button.classList.contains('is-saved') || button.classList.contains('is-downloaded') || button.classList.contains('is-report-ready'), false);
  }
  assert.equal(card.querySelector('.card-edit-notes'), null);
});

test('saved/downloaded/linked report actions have three distinct affirmative states', () => {
  environment(); const { card } = cardFor({ ...sample, downloaded: true }, { report: { id: 'ui-demo' } });
  const actions = card.querySelector('.card-actions').children;
  assert.deepEqual(actions.map(button => button.textContent), ['已收藏', '已下载', '查看报告']);
  ['is-saved', 'is-downloaded', 'is-report-ready'].forEach((name, i) => {
    assert.equal(actions[i].classList.contains(name), true); assert.equal(actions[i].getAttribute('aria-pressed'), 'true');
  });
  assert.match(actions[2].title, /UI 演示/);
});

test('queued/running downloads stay busy and cannot show success from stale metadata', () => {
  environment();
  for (const download_status of ['queued', 'running']) {
    const { card } = cardFor({ ...sample, downloaded: true, download_status });
    const button = card.querySelector('.card-actions').children[1];
    assert.equal(button.disabled, true); assert.equal(button.getAttribute('aria-busy'), 'true');
    assert.equal(button.getAttribute('aria-disabled'), 'true'); assert.equal(button.classList.contains('is-busy'), true);
    assert.equal(button.classList.contains('is-downloaded'), false); assert.notEqual(button.textContent, '已下载');
  }
});

test('comma tag input accepts arbitrary text and toggles existing spelling without duplicates', () => {
  assert.deepEqual(parseTags(' 构图，Lighting,lighting,测试 , '), ['构图', 'Lighting', '测试']);
  assert.equal(toggleTag('构图，Lighting', 'lighting'), '构图');
  assert.equal(toggleTag('构图', '测试'), '构图，测试');
  assert.equal(toggleTag('构图，测试', '构图'), '测试');
  assert.equal(toggleTag('Straße', 'STRASSE'), '');
});

test('historical suggestions toggle membership and retain zero-usage vocabulary safely', () => {
  environment(); const host = new Node(), input = new Node('input'); input.value = '构图';
  const catalog = [{ name: '构图', count: 2 }, { name: '测试', count: 0 }, { name: '<b>任意</b>', count: 0 }];
  renderTagSuggestions(host, catalog, input);
  assert.equal(host.children[0].getAttribute('aria-pressed'), 'true');
  host.children[1].click(); assert.equal(input.value, '构图，测试');
  assert.equal(host.children[1].getAttribute('aria-pressed'), 'true');
  host.children[0].click(); assert.equal(input.value, '测试');
  host.children[2].click(); assert.equal(input.value, '测试，<b>任意</b>');
  assert.equal(host.children[2].children.length, 0); assert.equal(host.children.length, 3);
  input.value = ''; renderTagSuggestions(host, catalog, input);
  assert.equal(host.children.length, 3); assert.equal(host.children[1].getAttribute('aria-pressed'), 'false');
});

test('tag API requests preserve independent query/source/folder and URL-encode exact tag', async () => {
  const previous = globalThis.fetch; const calls = [];
  globalThis.fetch = async (url, options) => { calls.push({ url, options }); return { ok: true, json: async () => ({ tags: [], items: [] }) }; };
  try {
    await api.tags(); await api.library('note', 'bilibili', undefined, 'all', '构图 & Light');
    await api.library('', 'all', undefined, '9', '测试');
    assert.equal(calls[0].url, '/api/tags');
    const first = new URL(calls[1].url, 'http://localhost');
    assert.equal(first.searchParams.get('q'), 'note'); assert.equal(first.searchParams.get('source'), 'bilibili');
    assert.equal(first.searchParams.get('folder'), 'all'); assert.equal(first.searchParams.get('tag'), '构图 & Light');
    const second = new URL(calls[2].url, 'http://localhost'); assert.equal(second.searchParams.get('folder'), '9'); assert.equal(second.searchParams.get('tag'), '测试');
  } finally { globalThis.fetch = previous; }
});
