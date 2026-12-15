// Offline real component/API behavior; no browser or live video requests.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { resolve, dirname } from 'node:path';
import vm from 'node:vm';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const require = createRequire(resolve(root, 'react-ui/package.json'));
const {Button, DropdownMenu, Theme}=require('@radix-ui/themes');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { build } = require('esbuild');
const bundle = await build({
  stdin: { contents: `export { VideoCard } from './components/VideoCard'; export { Library } from './views/Library'; export { Discover } from './views/Discover'; export { api, ApiError, errorMessage } from './api'; export { refreshDraftTitle } from './metadata';`, resolveDir: resolve(root, 'react-ui/src'), loader: 'tsx' },
  bundle: true, write: false, platform: 'node', format: 'cjs', packages: 'external', loader: { '.css': 'empty' },
});
function load(react = React, fetch = () => { throw Error('Unexpected network'); }) {
  const module = { exports: {} };
  vm.runInNewContext(bundle.outputFiles[0].text, { module, exports: module.exports, require: name => name === 'react' ? react : require(name), URL, URLSearchParams, AbortController, fetch, console });
  return module.exports;
}
const ui = load();
const item = { id: 7, url: 'https://vimeo.com/123456789', source: 'vimeo', title: '待核实的 Vimeo 链接', author: '', duration: null, thumbnail_url: null, verified: false, notes: 'saved note', tags: ['saved'], folder_id: 2, created_at: 'created', updated_at: 'edited' };
const refreshed = { ...item, title: 'Real title', author: 'Creator', thumbnail_url: 'https://i.vimeocdn.com/video/123.jpg', duration: 61, verified: true, published_at: '2026-10-27', description_snippet: 'Extracted brief description.', metadata_resolved_at: '2026-10-27T00:00:00+00:00' };
const noop = () => {};
function nodes(tree) {
  if (!tree || typeof tree !== 'object') return [];
  if (Array.isArray(tree)) return tree.flatMap(nodes);
  return [tree, ...nodes(tree.props?.children)];
}
const byClass = (tree, name) => nodes(tree).find(node => node.props?.className?.split(' ').includes(name));
const render = (Component, props) => renderToStaticMarkup(React.createElement(Component, props));
const flush = () => new Promise(resolve => setImmediate(resolve));

test('verified cards show extracted date, description, duration and retain personal notes', () => {
  const html = render(ui.VideoCard, { item: refreshed, onReparse: noop });
  for (const value of ['2026-10-27', 'Extracted brief description.', 'saved note', 'Creator', '1:01', '补全信息', '仅元数据']) assert.ok(html.includes(value));
  const unverified = render(ui.VideoCard, { item: { ...refreshed, verified: false } });
  assert.doesNotMatch(unverified, /2026-10-27|Extracted brief description/);
  assert.match(unverified, /未验证/);
});

test('reparse is separate from three footer actions, busy is visible, demos cannot reparse', () => {
  let called = 0;
  const tree = ui.VideoCard({ item, onReparse: () => { called++; }, reparsing: true, folders: [{ id: 2, name: 'Purple', color: 'purple', icon: 'star' }] });
  assert.match(byClass(tree, 'ft-video-card').props.className, /folder-color-purple/);
  const footer=nodes(byClass(tree,'ft-card-actions'));
  assert.ok(byClass(tree,'ft-saved-status'));
  assert.ok(footer.some(n=>n.props?.className?.includes('ft-download-state')));
  assert.ok(footer.some(n=>n.props?.['aria-label']==='分析视频'));
  assert.equal(footer.some(n=>n.props?.className==='ft-metadata-refresh'),false);
  const button = byClass(tree, 'ft-metadata-refresh');
  assert.equal(button.props.disabled, true);
  assert.equal(button.props['aria-busy'], true);
  assert.ok(nodes(tree).includes(button));
  assert.match(render(ui.VideoCard, { item, onReparse: noop, reparsing: true }), /正在解析/);
  const demo = ui.VideoCard({ item: refreshed, demo: 'rich', onReparse: () => { called++; } });
  assert.equal(byClass(demo, 'ft-metadata-refresh'), undefined);
  assert.equal(called, 0);
});

test('broken cover exposes existing placeholder and a changed URL resets image identity', () => {
  const tree = ui.VideoCard({ item: refreshed });
  const image = nodes(tree).find(node => node.type === 'img');
  assert.ok(byClass(tree, 'ft-cover-placeholder'));
  const target = { hidden: false, dataset: {} };
  image.props.onError({ currentTarget: target });
  assert.equal(target.hidden, false);
  assert.equal(target.src, refreshed.thumbnail_url);
  image.props.onError({ currentTarget: target });
  assert.equal(target.hidden, true);
  assert.equal(image.props.src, '/api/library/7/thumbnail');
  assert.ok(image.key.includes(refreshed.thumbnail_url));
  const changed = nodes(ui.VideoCard({ item: { ...refreshed, thumbnail_url: 'https://i.vimeocdn.com/video/456.jpg' } })).find(node => node.type === 'img');
  assert.notEqual(changed.key, image.key);
});

test('resolve API sends only stored bookmark ID, no client URL or user edits', async () => {
  const calls = [];
  const apiUi = load(React, async (path, options) => { calls.push({ path, options }); return { ok: true, status: 200, json: async () => ({ item: refreshed }) }; });
  assert.equal((await apiUi.api.resolveBookmark(7)).item.id, 7);
  assert.equal(calls[0].path, '/api/library/7/resolve');
  assert.equal(calls[0].options.method, 'POST');
  assert.equal(calls[0].options.body, '{}');
});

test('saved cover requests only bookmark ID while discovery uses safe HTTPS CDN', () => {
  const cover = data => nodes(ui.VideoCard({ item: data })).find(node => node.type === 'img');
  const bili = { ...refreshed, source: 'bilibili', thumbnail_url: 'http://i0.hdslb.com/bfs/archive/cover.jpg' };
  assert.equal(cover(bili).props.src, '/api/library/7/thumbnail');
  assert.equal(cover({ ...bili, id: undefined, bookmark_id: 8 }).props.src, '/api/library/8/thumbnail');
  assert.equal(cover({ ...bili, id: undefined }).props.src, 'https://i0.hdslb.com/bfs/archive/cover.jpg');
  assert.equal(cover({ ...bili, thumbnail_url: null }), undefined);
});

test('cards reject unsafe thumbnail URLs and retry image identity after metadata refresh', () => {
  const cover = data => nodes(ui.VideoCard({ item: data })).find(node => node.type === 'img');
  for (const thumbnail_url of ['http://127.0.0.1/private', 'https://evil.test/a.jpg', 'https://i0.hdslb.com.evil.test/a.jpg', 'https://user:pass@i0.hdslb.com/a.jpg', 'https://i0.hdslb.com:444/a.jpg', 'javascript:alert(1)', 'data:image/svg+xml,<svg/>']) {
    assert.equal(cover({ ...refreshed, thumbnail_url }), undefined);
  }
  const first = cover(refreshed);
  const retry = cover({ ...refreshed, metadata_resolved_at: '2026-10-28T00:00:00+00:00' });
  assert.equal(retry.props.src, first.props.src);
  assert.notEqual(retry.key, first.key);
});

test('missing tool response supplies actionable setup instructions and stays an error', async () => {
  const apiUi = load(React, async () => ({ ok: false, status: 503, json: async () => ({ error: { code: 'tool_missing', message: 'Missing tool' } }) }));
  await assert.rejects(apiUi.api.resolveBookmark(7), error => {
    assert.equal(error.status, 503);
    assert.match(apiUi.errorMessage(error), /setup-yt-dlp\.cmd/);
    assert.match(apiUi.errorMessage(error), /重启/);
    return true;
  });
});

function harness(Component) {
  let cursor = 0;
  const cells = [], effects = [];
  const react = { ...React,
    useState(initial) { const index = cursor++; if (!(index in cells)) cells[index] = typeof initial === 'function' ? initial() : initial; return [cells[index], value => { cells[index] = typeof value === 'function' ? value(cells[index]) : value; }]; },
    useRef(initial) { const index = cursor++; return cells[index] ?? (cells[index] = { current: initial }); },
    useEffect(callback, deps) { const index = cursor++; const key = JSON.stringify(deps); if (effects[index]?.key === key) return; effects[index]?.cleanup?.(); effects[index] = { key, cleanup: callback() }; },
  };
  const module = load(react);
  const notifications = [];
  let changed = 0;
  const props = { revision: 0, onChanged: () => { changed++; }, notify: (...args) => notifications.push(args), onAnalyze: noop, tasks: [], onDownload: async () => {}, settings: null, bookmarks: [item], folders: [] };
  module.api.library = async () => ({ items: [item], total: 1, filtered: 1 });
  module.api.folders = async () => ({ items: [], total: 1, unclassified: 0 });
  module.api.tags = async () => ({ tags: [{ name: 'saved', count: 1 }] });
  return { module, props, notifications, changed: () => changed, render() { cursor = 0; return module[Component](props); }, close() { effects.forEach(effect => effect?.cleanup?.()); } };
}

test('Library editor refresh preserves unsaved title, notes, tags and folder selection', async () => {
  const h = harness('Library');
  try {
    h.render(); await flush();
    let tree = h.render();
    const card = nodes(tree).find(node => node.type === h.module.VideoCard);
    card.props.onEdit(); tree = h.render();
    nodes(tree).find(node => node.props?.id === 'bookmark-title').props.onChange({ target: { value: 'Unsaved custom title' } });
    nodes(tree).find(node => node.props?.id === 'bookmark-notes').props.onChange({ target: { value: 'Unsaved research' } });
    nodes(tree).find(node => typeof node.type === 'function' && node.type.name === 'TagInput').props.onChange(['unsaved']);
    const form = nodes(tree).find(node => node.type === 'form' && node.props.className === 'ft-editor-form');
    nodes(form).find(node => typeof node.type === 'function' && node.type.name === 'FolderPicker').props.onChange(99);
    let release;
    h.module.api.resolveBookmark = async id => { assert.equal(id, 7); return await new Promise(resolve => { release = resolve; }); };
    tree = h.render();
    byClass(byClass(tree, 'ft-editor-metadata'), 'ft-reparse-button').props.onClick();
    assert.equal(byClass(byClass(h.render(), 'ft-editor-metadata'), 'ft-reparse-button').props['aria-busy'], true);
    release({ item: refreshed }); await flush(); tree = h.render();
    assert.equal(nodes(tree).find(node => node.props?.id === 'bookmark-title').props.value, 'Unsaved custom title');
    assert.equal(nodes(tree).find(node => node.props?.id === 'bookmark-notes').props.value, 'Unsaved research');
    assert.equal(nodes(tree).find(node => typeof node.type === 'function' && node.type.name === 'TagInput').props.value[0], 'unsaved');
    const afterForm = nodes(tree).find(node => node.type === 'form' && node.props.className === 'ft-editor-form');
    assert.equal(nodes(afterForm).find(node => typeof node.type === 'function' && node.type.name === 'FolderPicker').props.value, 99);
    assert.equal(nodes(tree).find(node => node.type === h.module.VideoCard).props.item.author, 'Creator');
    assert.equal(h.changed(), 1);
    assert.equal(h.notifications[0][1], 'success');
  } finally { h.close(); }
});

test('unchanged placeholder title adopts extraction while personal draft fields retain identity', () => {
  const draft = { title: item.title, notes: 'draft', tags: ['draft'], folder_id: 5 };
  const next = ui.refreshDraftTitle(draft, item.title, refreshed.title);
  assert.equal(next.title, refreshed.title); assert.equal(next.notes, draft.notes); assert.equal(next.tags, draft.tags); assert.equal(next.folder_id, draft.folder_id);
});

test('failed reparse leaves Library card unchanged and shows an error without success notification', async () => {
  const h = harness('Library');
  try {
    h.render(); await flush();
    h.module.api.resolveBookmark = async () => { throw new h.module.ApiError('Missing', 503, 'tool_missing'); };
    nodes(h.render()).find(node => node.type === h.module.VideoCard).props.onReparse(); await flush();
    const card = nodes(h.render()).find(node => node.type === h.module.VideoCard);
    assert.equal(card.props.item, item); assert.equal(card.props.reparsing, false); assert.equal(h.changed(), 0);
    assert.equal(h.notifications.length, 1); assert.equal(h.notifications[0][1], 'error'); assert.match(h.notifications[0][0], /setup-yt-dlp\.cmd/);
  } finally { h.close(); }
});

test('duplicate discovery enrichment requires explicit action and handles expired confirmation honestly', async () => {
  const h = harness('Discover');
  try {
    h.module.api.discover = async () => ({ status: 'resolved', items: [refreshed], message: 'Resolved' });
    let saved = 0;
    h.module.api.saveBookmark = async incoming => { saved++; assert.equal(incoming.verified, true); return { item, created: false, enriched: false }; };
    let tree = h.render();
    nodes(tree).find(node => typeof node.type === 'function' && node.type.name === 'SearchBox').props.onChange(item.url);
    tree = h.render(); nodes(tree).find(node => typeof node.type === 'function' && node.type.name === 'SearchBox').props.onSubmit(); await flush();
    tree = h.render(); const card = nodes(tree).find(node => node.type === h.module.VideoCard);
    assert.equal(saved, 0); assert.equal(card.props.reparseLabel, '更新已存元数据');
    card.props.onReparse(); await flush();
    assert.equal(saved, 1); assert.equal(h.notifications[0][1], 'info'); assert.match(h.notifications[0][0], /未补全信息/);
  } finally { h.close(); }
});
