// Dependency-free DOM contract checks, not a browser layout substitute.
import test from 'node:test';
import assert from 'node:assert/strict';
import { REPORTS, reportsForVideo, mountReports } from '../frontend/js/reports.js';
import { videoCard, folderAppearance, fillFolderSelect } from '../frontend/js/components.js';

import { Node, environment } from './dom_v06.mjs';
import { closeFolderPicker } from '../frontend/js/folder-picker.js';

function buttonNamed(root, name) { return root.querySelectorAll('button').find(button => button.textContent === name); }

const urls = ['https://www.youtube.com/watch?v=k2OVPycHNfA', 'https://vimeo.com/20351423'];
test('registry matches the two normalized saved URLs, never coincidental bookmark IDs', () => {
  assert.equal(REPORTS.length, 2);
  urls.forEach(url => assert.equal(reportsForVideo({ url })[0].videoUrl, url));
  assert.deepEqual(reportsForVideo({ id: 1, url: 'https://vimeo.com/12345678' }), []);
  assert.deepEqual(reportsForVideo(null), []);
  assert.equal(new Set(REPORTS.map(report => report.id)).size, 2);
});
test('one source may have multiple report versions, newest first without mutating registry', () => {
  const latest = { ...REPORTS[0], id: 'youtube-direction-v2', version: 2 };
  const registry = [...REPORTS, latest];
  assert.deepEqual(reportsForVideo(urls[0], registry).map(report => report.id), [latest.id, REPORTS[0].id]);
  assert.equal(registry[0].id, REPORTS[0].id);
});
test('report grid opens both readers and returns to the list', () => {
  const host = environment(); const dispose = mountReports(host);
  for (const report of REPORTS) {
    assert.equal(host.dataset.reportLevel, 'list');
    assert.equal(host.querySelectorAll('.report-card').length, 2);
    host.querySelectorAll('.report-card').find(card => card.dataset.reportId === report.id).querySelector('.report-card-cover').click();
    assert.equal(host.dataset.reportLevel, 'reader');
    assert.equal(host.querySelector('.report-shell').dataset.reportId, report.id);
    assert.equal(host.querySelectorAll('.report-time-segment').length, 3);
    assert.equal(host.querySelectorAll('.report-figure').length, 3);
    assert.equal(host.querySelectorAll('.report-concept-hint').length, 1);
    buttonNamed(host, '返回报告列表').click();
  }
  dispose(); assert.equal(host.children.length, 0);
  assert.equal(document.body.classList.contains('report-print-ready'), false);
});
test('list and reader library callbacks identify the correct source; original links remain safe', () => {
  const host = environment(); const opened = [];
  const dispose = mountReports(host, { onOpenVideo: url => opened.push(url) });
  for (const report of REPORTS) {
    const card = host.querySelectorAll('.report-card').find(card => card.dataset.reportId === report.id);
    buttonNamed(card, '关联收藏').click();
    card.querySelector('.report-card-title').click();
    buttonNamed(host, '查看关联收藏').click();
    const source = host.querySelectorAll('a').find(link => link.href === report.videoUrl);
    assert.ok(source); assert.equal(source.rel, 'noopener noreferrer');
    buttonNamed(host, '返回报告列表').click();
  }
  assert.deepEqual(opened, [urls[0], urls[0], urls[1], urls[1]]); dispose();
});
test('library initial report routing, timestamp focus and print wiring execute', () => {
  const host = environment(); const report = REPORTS[1];
  const dispose = mountReports(host, { initialReportId: report.id });
  assert.equal(host.dataset.reportLevel, 'reader');
  host.querySelectorAll('.report-time-segment')[1].click();
  assert.equal(document.activeElement.id, `${report.id}-${report.chapters[1].id}`);
  buttonNamed(host, '打印 / 另存 PDF').click(); assert.equal(window.printed, true);
  dispose();
});
test('invalid report ID safely falls back to list', () => {
  const host = environment(); const dispose = mountReports(host, { initialReportId: '<script>' });
  assert.equal(host.dataset.reportLevel, 'list'); dispose();
});
function buildCard(extra = {}, extraOptions = {}) {
  const video = { id: 1, url: urls[0], source: 'youtube', title: '离线样本', folder_id: 4, notes: '笔记', tags: ['构图'], ...extra };
  const folders = [{ id: 4, name: '电影研究', color: 'green', icon: 'film' }, { id: 5, name: '灵感', color: 'pink', icon: 'star' }];
  const calls = { move: [], detail: [], analysis: [] };
  const card = videoCard(video, { library: true, folders, report: reportsForVideo(video)[0], onMove: (...args) => calls.move.push(args), onDetail: (...args) => calls.detail.push(args), onAnalyze: (...args) => calls.analysis.push(args), onDownload() {}, onSave() {}, ...extraOptions });
  return { card, calls, video, folders };
}
test('card footer utility contains accessible folder picker and exactly three primary actions', () => {
  environment(); const { card, folders } = buildCard();
  const button = card.querySelector('.card-folder-button');
  assert.ok(card.querySelector('.card-utilities').children.includes(button));
  assert.equal(card.querySelector('.video-cover').querySelector('.card-folder-button'), null);
  assert.equal(button.querySelector('.card-folder-name').textContent, folders[0].name);
  assert.equal(card.dataset.folderColor, 'green'); assert.equal(button.value, '4');
  assert.equal(button.getAttribute('aria-label'), '所属收藏夹：离线样本');
  assert.equal(button.getAttribute('aria-haspopup'), 'listbox'); assert.equal(button.disabled, false);
  assert.equal(card.querySelector('select'), null);
  const actions = card.querySelector('.card-actions').children;
  assert.equal(actions.length, 3); assert.equal(actions[2].textContent, '查看报告');
});
test('folder option calls the shared move callback without opening video', () => {
  environment(); const { card, calls, video } = buildCard(); document.body.append(card);
  const button = card.querySelector('.card-folder-button'); let stopped = 0;
  button.fire('click', { stopPropagation() { stopped++; } });
  let menu = document.body.querySelector('.folder-picker-menu');
  assert.deepEqual(menu.children.map(option => option.textContent), ['未分类', '电影研究', '灵感']);
  menu.children[2].fire('click', { stopPropagation() { stopped++; } });
  assert.equal(stopped, 2); assert.equal(calls.detail.length, 0);
  assert.deepEqual(calls.move[0], [video, 5, button]);
  button.click(); document.body.querySelector('.folder-picker-menu').children[0].click();
  assert.equal(calls.move[1][1], null); closeFolderPicker();
});
test('unclassified and unknown folder attributes remain neutral or whitelist defaults; user text stays text', () => {
  environment();
  const { card } = buildCard({ folder_id: null });
  assert.equal(card.dataset.folderColor, 'neutral');
  assert.equal(card.querySelector('.card-folder-name').textContent, '未分类');
  assert.deepEqual(folderAppearance({ color: 'red; background:url(x)', icon: '<script>' }), { color: 'blue', icon: 'folder' });
  const select = new Node('select'); fillFolderSelect(select, [{ id: 5, name: '<img onerror=alert(1)>' }], 999);
  assert.equal(select.value, ''); assert.equal(select.children[1].textContent, '<img onerror=alert(1)>');
});
test('unrelated video retains unavailable analysis entry and unsaved folder picker is disabled', () => {
  environment(); const { card } = buildCard({ url: 'https://vimeo.com/12345678' });
  assert.equal(card.querySelector('.card-actions').children[2].textContent, '开始分析');
  const unsaved = buildCard({ id: undefined }, { library: false }).card;
  assert.equal(unsaved.querySelector('.card-folder-button').disabled, true);
});
