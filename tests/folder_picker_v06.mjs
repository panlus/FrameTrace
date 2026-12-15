import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { videoCard, metadataDate } from '../frontend/js/components.js';
import { closeFolderPicker } from '../frontend/js/folder-picker.js';
import { DEMO_VIDEO, mountParsedPreview, previewVisible } from '../frontend/js/demo-preview.js';
import { Node, environment, key } from './dom_v06.mjs';

const folders = [{ id: 4, name: '紫色研究', color: 'purple', icon: 'film' }, { id: 5, name: '蓝色参考', color: 'blue', icon: 'image' }];
function fixture(extra = {}) {
  closeFolderPicker(); environment(); const calls = [];
  const card = videoCard({ id: 1, title: 'Metadata test', url: 'https://vimeo.com/12345678', source: 'vimeo', folder_id: 4, tags: ['构图'], notes: 'Existing note', ...extra }, { library:true, folders, onMove: (...args) => calls.push(args), onDetail() {}, onSave() {}, onAnalyze() {}, onDownload() {} });
  document.body.append(card); const button = card.querySelector('.card-folder-button');
  return { card, button, calls, open() { button.click(); return document.body.querySelector('.folder-picker-menu'); } };
}

test('keyboard opens selected purple listbox, arrow navigation commits one existing folder move', () => {
  const { button, calls } = fixture(); assert.equal(key(button, 'ArrowDown'), true);
  const menu = document.body.querySelector('.folder-picker-menu');
  assert.equal(document.activeElement, menu); assert.equal(button.getAttribute('aria-expanded'), 'true');
  assert.equal(menu.dataset.folderColor, 'purple');
  assert.equal(menu.children[1].getAttribute('aria-selected'), 'true');
  assert.equal(menu.children[2].dataset.folderColor, 'blue');
  assert.equal(menu.getAttribute('aria-activedescendant'), menu.children[1].id);
  key(menu, 'ArrowDown'); assert.equal(menu.getAttribute('aria-activedescendant'), menu.children[2].id);
  key(menu, 'Enter'); assert.equal(calls.length, 1); assert.equal(calls[0][1], 5); assert.equal(calls[0][2], button);
  assert.equal(button.value, '4'); assert.equal(document.activeElement, button);
  assert.equal(button.getAttribute('aria-expanded'), 'false'); assert.equal(document.body.querySelector('.folder-picker-menu'), null);
});

test('ArrowUp wraps, Home/End work, Escape cancels without changing shared data', () => {
  const { button, calls, open } = fixture(); const menu = open();
  key(menu, 'Home'); key(menu, 'ArrowUp'); assert.equal(menu.getAttribute('aria-activedescendant'), menu.children[2].id);
  key(menu, 'ArrowDown'); assert.equal(menu.getAttribute('aria-activedescendant'), menu.children[0].id);
  key(menu, 'End'); key(menu, 'Escape');
  assert.deepEqual(calls, []); assert.equal(document.activeElement, button);
  assert.equal(button.getAttribute('aria-controls'), null);
  assert.equal([...document.listeners.pointerdown].length, 0); assert.equal([...window.listeners.resize].length, 0);
});

test('pointer option and unclassified call the existing handler; selected option is a no-op', () => {
  const { open, calls } = fixture(); open().children[1].click(); assert.equal(calls.length, 0);
  open().children[0].click(); assert.equal(calls.length, 1); assert.equal(calls[0][1], null);
});

test('outside pointer, focus departure and Tab dismiss menu; cleanup removes listeners', () => {
  const { open, button, calls } = fixture(); open();
  document.fire('pointerdown', { target: new Node('button') }); assert.equal(button.getAttribute('aria-expanded'), 'false');
  open(); document.fire('focusin', { target: new Node('input') }); assert.equal(button.getAttribute('aria-expanded'), 'false');
  key(open(), 'Tab'); assert.equal(document.activeElement, button); assert.deepEqual(calls, []);
  open(); closeFolderPicker(); assert.equal(document.body.querySelector('.folder-picker-menu'), null);
  assert.equal([...document.listeners.scroll].length, 0);
});

test('menu mounts outside clipped card and clamps at right, bottom and narrow viewports', () => {
  const { open, button, card } = fixture(); window.innerWidth = 320; window.innerHeight = 400;
  button.rect = { left:250, right:315, top:350, bottom:384 }; const menu = open();
  assert.equal(menu.parentNode, document.body); assert.equal(card.contains(menu), false);
  assert.equal(menu.style.width, '300px'); assert.equal(menu.style.left, '12px');
  assert.equal(menu.style.top, '200px'); assert.equal(menu.style.maxHeight, '320px');
  window.innerWidth = 240; window.fire('resize'); assert.equal(menu.style.width, '224px'); assert.equal(menu.style.left, '8px');
  closeFolderPicker();
});

test('native popover path and disconnected anchor cleanup retain body fallback behavior', () => {
  const { button } = fixture(); const create = document.createElement;
  document.createElement = tag => { const node = create(tag); node.showPopover = () => { node.shown = true; }; return node; };
  button.click(); const menu = document.body.querySelector('.folder-picker-menu');
  assert.equal(menu.getAttribute('popover'), 'manual'); assert.equal(menu.shown, true);
  button.remove(); window.fire('resize'); assert.equal(document.body.querySelector('.folder-picker-menu'), null);
});

test('card utilities follow all title/tag content above equal 3-column primary action row', () => {
  const { card } = fixture({ tags:['构图','空间设计','长标签'.repeat(30)], notes:'A note' });
  const body = card.querySelector('.card-body'); const utilities = card.querySelector('.card-utilities');
  assert.equal(body.lastChild, utilities); assert.equal(utilities.children.length, 2);
  assert.equal(card.lastChild, card.querySelector('.card-actions')); assert.equal(card.lastChild.children.length, 3);
  assert.ok(body.children.indexOf(card.querySelector('.card-tags')) < body.children.indexOf(utilities));
  assert.equal(card.querySelector('.video-cover').querySelector('.card-folder-button'), null);
  const css = readFileSync(new URL('../frontend/organization.css', import.meta.url), 'utf8');
  assert.match(css, /\.cards-grid\s*\{[^}]*grid-auto-rows:1fr/);
  assert.match(css, /\.video-card\s*\{[^}]*display:flex; flex-direction:column/);
  assert.match(css, /\.video-card \.card-body\s*\{[^}]*flex:1/);
  assert.match(css, /\.card-utilities\s*\{[^}]*justify-content:flex-end[^}]*margin-top:auto/);
  assert.match(css, /\.video-card \.card-actions\s*\{[^}]*var\(--card-gutter\)[^}]*repeat\(3,minmax\(0,1fr\)\)/);
  assert.match(css, /\.video-card \.card-actions \.card-action\s*\{[^}]*margin:0[^}]*border:0; border-radius:5px/);
});

test('future parser fields accept valid publish/upload dates and leave absent/invalid metadata absent', () => {
  assert.equal(metadataDate({ upload_date:'20260918' }), '2026-09-18');
  assert.equal(metadataDate({ publish_date:'2026-09-18' }), '2026-09-18');
  for (const value of ['20260230','2026-13-01','<script>','2026-09-18<script>','']) assert.equal(metadataDate({ publish_date:value }), null);
  assert.equal(metadataDate({}), null); assert.equal(metadataDate({ publish_date:20260918 }), null);
  const { card } = fixture({ upload_date:'20260918', source_domain:'<img onerror=alert(1)>', author:'Author', duration:522 });
  assert.equal(card.querySelector('time').getAttribute('datetime'), '2026-09-18');
  assert.equal(card.querySelector('.card-source-domain').textContent, '<img onerror=alert(1)>');
  assert.equal(card.querySelector('.card-source-domain').children.length, 0); assert.equal(card.querySelector('.duration').textContent, '08:42');
  assert.equal(fixture().card.querySelector('time'), null);
});

test('one fictional preview uses local SVG and metadata; mounting never invokes persistence or controls', () => {
  closeFolderPicker(); environment(); const host = new Node('section'); document.body.append(host);
  globalThis.fetch = () => { throw new Error('Preview must not make network or persistence requests'); };
  mountParsedPreview(host); mountParsedPreview(host);
  const cards = host.querySelectorAll('.video-card'); assert.equal(cards.length, 1);
  const card = cards[0]; assert.equal(card.dataset.preview, 'true'); assert.equal(card.dataset.videoUrl, undefined);
  assert.equal(card.querySelector('.card-title').textContent, DEMO_VIDEO.title); assert.equal(card.querySelector('.card-title').tagName, 'h3');
  assert.match(card.textContent, /Studio Example/); assert.match(card.textContent, /虚构/); assert.match(card.textContent, /video.example.invalid/);
  assert.equal(card.querySelector('.duration').textContent, '08:42'); assert.equal(card.querySelector('time').getAttribute('datetime'), '2026-09-18');
  assert.equal(card.querySelectorAll('.demo-illustration').length, 1); assert.equal(card.querySelector('.cover-placeholder').hidden, true);
  assert.equal(card.querySelectorAll('a').length, 0); assert.equal(card.querySelectorAll('img').length, 0);
  assert.deepEqual(card.querySelectorAll('.tag').map(node => node.textContent), ['空间设计','程序化动画']);
  for (const button of card.querySelectorAll('button')) { assert.equal(button.disabled, true); assert.equal(button.getAttribute('aria-disabled'), 'true'); assert.equal(button.listeners.click, undefined); }
  assert.equal(card.querySelector('.card-folder-button'), null); assert.equal(card.querySelector('.card-edit-notes'), null);
});

test('preview mode cannot inherit fake saved/download/report states or actionable metadata', () => {
  environment(); const call = () => { throw new Error('inert preview handler'); };
  const card = videoCard({ ...DEMO_VIDEO, id:9, bookmark_id:9, saved:true, downloaded:true, download_status:'running', verified:true }, { preview:true, library:true, report:{id:'fake'}, onSave:call,onDownload:call,onAnalyze:call,onDetail:call,onMove:call,onTag:call });
  for (const className of ['is-saved','is-downloaded','is-report-ready','is-busy','tag-filter-button']) assert.equal(card.querySelectorAll('.'+className).length, 0);
  for (const button of card.querySelectorAll('button')) { button.click(); assert.equal(button.getAttribute('aria-pressed'), 'false'); assert.equal(button.getAttribute('aria-busy'), 'false'); }
  assert.equal(card.querySelector('.verified-badge'), null); assert.equal(card.querySelector('a'), null);
});

test('demo visibility excludes searches, real filters, reports and settings', () => {
  assert.equal(previewVisible({ view:'discover' }), true); assert.equal(previewVisible({ view:'library' }), true);
  for (const state of [{view:'discover',query:'city'},{view:'library',query:'city'},{view:'library',tag:'空间设计'},{view:'library',folder:'4'},{view:'library',librarySource:'bilibili'},{view:'reports'},{view:'settings'}]) assert.equal(previewVisible(state), false);
  const module = readFileSync(new URL('../frontend/js/demo-preview.js', import.meta.url), 'utf8');
  assert.doesNotMatch(module, /import.*api|fetch\(|bookmark_id|folder_id/);
});


test('failed shared PATCH restores folder value, reenables control and returns only lost focus', async () => {
  const source = readFileSync(new URL('../frontend/js/app.js', import.meta.url), 'utf8');
  const start = source.indexOf('async function moveBookmarkFolder(');
  const end = source.indexOf("$('#save-detail-folder').addEventListener", start);
  assert.ok(start >= 0 && end > start);
  const busy = source.match(/function setActionBusy\(button, busy\) \{[\s\S]*?\n\}/)?.[0];
  assert.ok(busy);
  for (const focusTarget of ['body', 'other', 'detached']) {
    environment(); const control = new Node('button'); const other = new Node('input');
    document.body.append(control, other); control.value = '5';
    const notifications = []; let attempts = 0;
    const patch = async (video, folderId) => {
      attempts++; assert.equal(video.folder_id, 4); assert.equal(folderId, 5);
      assert.equal(control.disabled, true); assert.equal(control.getAttribute('aria-busy'), 'true');
      await Promise.resolve();
      if (focusTarget === 'detached') control.remove();
      document.activeElement = focusTarget === 'other' ? other : document.body;
      throw new Error('isolated PATCH rejection');
    };
    const move = new Function('patchBookmarkFolder', 'toast', `${busy}\n${source.slice(start, end)}\nreturn moveBookmarkFolder;`)(patch, (...args) => notifications.push(args));
    await move({ folder_id:4 }, 5, control);
    assert.equal(attempts, 1); assert.equal(control.value, '4'); assert.equal(control.disabled, false);
    assert.equal(control.getAttribute('aria-busy'), 'false'); assert.equal(control.getAttribute('aria-disabled'), 'false');
    assert.deepEqual(notifications, [['isolated PATCH rejection', 'error']]);
    assert.equal(document.activeElement, focusTarget === 'body' ? control : focusTarget === 'other' ? other : document.body);
  }
});
