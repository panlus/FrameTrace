import { mountParsedPreview, previewVisible } from './demo-preview.js';
import { closeFolderPicker } from './folder-picker.js';
import { api } from './api.js';
import { parseTags, tagKey, renderTagSuggestions } from './tags.js';
import { mountReports, reportsForVideo, REPORTS } from './reports.js';
import { mountSettings, loadAppearance } from './settings.js';
import { platforms, el, icon, cover, videoCard, emptyState, skeletons, safeWebUrl, folderColors, folderIcons, folderAppearance, fillFolderSelect } from './components.js';

const $ = selector => document.querySelector(selector);
const state = { view: 'discover', source: 'youtube', librarySource: 'all', folder: 'all', tag: '', tags: [], query: '', items: [], total: 0, folders: [], unclassified: 0, saved: new Map(), tasks: new Map(), capabilities: null, controller: null, generation: 0, detail: null, detailGeneration: 0, busy: false, taskTimer: null, taskCollapsed: true, taskRefreshing: false };
const results = $('#results');
function updateParsedPreview() { $('#parsed-preview').classList.toggle('hidden', !previewVisible(state)); }
let viewCleanup = null;
let detailBusy = false;
function setDetailBusy(busy) {
  detailBusy = busy;
  for (const id of ['save-detail', 'save-detail-folder', 'delete-bookmark', 'detail-close']) $('#' + id).disabled = busy || (id === 'save-detail-folder' && !state.detail?.id);
}

function setActionBusy(button, busy) {
  button.disabled = busy; button.classList.toggle('is-busy', busy);
  button.setAttribute('aria-busy', String(busy)); button.setAttribute('aria-disabled', String(busy));
}

function updateReportBadge() {
  const count = REPORTS.length; const explanation = `演示 ${count} / 真实 0；当前展示的是 UI 演示报告`;
  $('#report-count').textContent = count; $('#report-count').title = explanation;
  $('#report-count').setAttribute('aria-label', explanation);
  $('[data-view="reports"]').title = explanation;
}

function renderTagFilters() {
  const active = $('#active-tag-filter'); active.replaceChildren(); active.classList.toggle('hidden', !state.tag);
  if (state.tag) {
    active.append(el('span', 'active-tag-chip', `标签：${state.tag}`));
    const clear = el('button', 'clear-tag-filter', '清除标签'); clear.type = 'button';
    clear.setAttribute('aria-label', `清除标签筛选：${state.tag}`);
    clear.addEventListener('click', () => { state.tag = ''; renderTagFilters(); search(); }); active.append(clear);
  }
  const list = $('#tag-quick-list'); list.replaceChildren();
  $('#tag-vocabulary').classList.toggle('hidden', !state.tags.length);
  $('#tag-vocabulary-summary').textContent = `历史标签 · ${state.tags.length}`;
  state.tags.forEach(({ name, count }) => {
    const chip = el('button', 'tag tag-filter-button', name); chip.type = 'button';
    chip.setAttribute('aria-pressed', String(tagKey(name) === tagKey(state.tag)));
    chip.title = `全部收藏中 ${count} 条使用；与当前收藏夹、平台和关键词组合筛选`;
    chip.addEventListener('click', () => toggleTagFilter(name)); list.append(chip);
  });
}
function renderDetailTags() { renderTagSuggestions($('#detail-tag-suggestions'), state.tags, $('#detail-tags')); }
async function refreshTags() {
  const data = await api.tags(); state.tags = data.tags || []; renderTagFilters();
  if ($('#detail-dialog').open) renderDetailTags();
}
async function toggleTagFilter(name) {
  state.tag = tagKey(state.tag) === tagKey(name) ? '' : name;
  renderTagFilters();
  if (state.view === 'library') await search(); else await changeView('library');
}

function toast(message, type = 'success') {
  const node = el('div', `toast toast-${type}`); node.append(el('span', 'toast-symbol', type === 'error' ? '!' : '✓'), el('span', '', message));
  const close = el('button', 'toast-close', '×'); close.setAttribute('aria-label', '关闭提示'); close.addEventListener('click', () => node.remove()); node.append(close);
  $('#toasts').append(node); setTimeout(() => node.remove(), type === 'error' ? 12000 : 5500);
}

function notice(message = '', externalUrl = null, type = '') {
  const node = $('#notice'); node.replaceChildren(); node.className = `notice ${type}`;
  if (!message && !externalUrl) { node.classList.add('hidden'); return; }
  const copy = el('div', 'notice-copy'); copy.append(el('span', 'notice-mark', 'i'), el('span', '', message)); node.append(copy);
  const url = safeWebUrl(externalUrl);
  if (url) { const link = el('a', 'external-search-link', /^https?:\/\//i.test(state.query) ? '在原平台打开 ↗' : '前往平台搜索 ↗'); link.href = url; link.target = '_blank'; link.rel = 'noopener noreferrer'; node.append(link); }
}

function updateCount(total) { if (Number.isFinite(total)) { state.total = total; $('#nav-count').textContent = total; } }
function remember(video) { if (Number.isInteger(video?.id)) state.saved.set(video.url, { ...video, saved: true, bookmark_id: video.id }); }
function decorated(video) {
  const saved = state.saved.get(video.url);
  const task = state.tasks.get(video.url);
  const item = { ...video, ...(saved || {}) };
  // A fresh server response revalidates files even if saved metadata was cached.
  if (typeof video.downloaded === 'boolean') { item.downloaded = video.downloaded; item.download = video.download; }
  if (task) item.download_status = task.status;
  return item;
}
function currentFolder() { return state.folders.find(folder => String(folder.id) === state.folder); }
function folderName() { return state.folder === 'all' ? '全部收藏' : state.folder === 'unclassified' ? '未分类' : currentFolder()?.name || '收藏夹'; }

async function refreshLibraryCache() {
  const data = await api.library(); updateCount(data.total); state.saved.clear(); (data.items || []).forEach(remember);
  return data;
}

function renderFolders() {
  const focusedFolder = document.activeElement?.dataset.folder;
  const list = $('#folder-list'); list.replaceChildren();
  const choices = [{ id: 'all', name: '全部收藏', count: state.total }, { id: 'unclassified', name: '未分类', count: state.unclassified }, ...state.folders];
  choices.forEach(folder => {
    const selected = String(folder.id) === state.folder;
    const button = el('button', `folder-button ${selected ? 'selected' : ''}`); button.type = 'button'; button.dataset.folder = folder.id; button.setAttribute('aria-pressed', String(selected)); button.setAttribute('aria-label', `${folder.name}，${folder.count} 条收藏`);
    const appearance = folderAppearance(Number.isInteger(folder.id) ? folder : null); button.dataset.folderColor = appearance.color;
    button.append(icon(appearance.icon), el('span', 'folder-name', folder.name), el('span', 'folder-count', folder.count));
    button.addEventListener('click', () => { state.folder = String(folder.id); renderFolders(); search(); }); list.append(button);
  });
  if (focusedFolder) [...list.children].find(button => button.dataset.folder === focusedFolder)?.focus({ preventScroll: true });
  $('#current-folder-name').textContent = folderName();
  $('#rename-folder').disabled = !currentFolder(); $('#delete-folder').disabled = !currentFolder();
  $('#rename-folder').classList.toggle('hidden', !currentFolder()); $('#delete-folder').classList.toggle('hidden', !currentFolder());
  $('#rename-folder').title = currentFolder() ? '编辑当前收藏夹的名称、颜色和图标' : '选择一个自建收藏夹后可编辑';
  $('#delete-folder').title = currentFolder() ? '删除收藏夹，视频移入未分类' : '全部收藏和未分类不能删除';
}

async function refreshFolders() {
  const data = await api.folders(); state.folders = data.items || []; state.unclassified = data.unclassified || 0; updateCount(data.total);
  if (!['all', 'unclassified'].includes(state.folder) && !currentFolder()) state.folder = 'unclassified';
  renderFolders();
}

function fillDetailFolders(value = null) {
  fillFolderSelect($('#edit-folder'), state.folders, value);
}

function renderPlatforms() {
  const focusedSource = document.activeElement?.dataset.source;
  const container = $('#platform-chips'); container.replaceChildren();
  const choices = state.view === 'library' ? { all: { label: '全部平台', short: '' }, ...platforms } : platforms;
  const current = state.view === 'library' ? state.librarySource : state.source;
  Object.entries(choices).forEach(([key, platform]) => {
    const button = el('button', `platform-chip ${current === key ? 'selected' : ''}`); button.type = 'button'; button.dataset.source = key; button.setAttribute('aria-pressed', String(current === key));
    if (key !== 'all') button.append(el('span', `platform-dot platform-${key}`)); button.append(el('span', '', platform.label));
    button.addEventListener('click', () => { if (state.view === 'library') state.librarySource = key; else state.source = key; renderPlatforms(); if (state.view === 'library' || $('#search-input').value.trim()) search(); });
    container.append(button);
  });
  if (focusedSource) [...container.children].find(button => button.dataset.source === focusedSource)?.focus({ preventScroll: true });
}

function setLoading(loading) {
  state.busy = loading; results.setAttribute('aria-busy', String(loading));
  $('#search-submit').disabled = loading; $('#search-submit span').textContent = loading ? '正在查找' : state.view === 'library' ? '搜索资料库' : '搜索视频';
  $('#search-submit').classList.toggle('loading', loading);
}

function renderCards(items) {
  closeFolderPicker();
  const focused = document.activeElement;
  const focusUrl = focused?.closest('.video-card')?.dataset.videoUrl; const focusAction = focused?.dataset.action;
  const grid = el('div', 'cards-grid');
  items.forEach(video => {
    const item = decorated(video); item.folder_name = state.folders.find(folder => folder.id === item.folder_id)?.name || '未分类'; const card = videoCard(item, { library: state.view === 'library', onSave: saveVideo, onDownload: downloadVideo, onAnalyze: showAnalysis, onDetail: openDetail, onMove: moveBookmarkFolder, onTag: toggleTagFilter, activeTag: state.tag, folders: state.folders, report: reportsForVideo(item)[0] });
    card.classList.toggle('is-selected', $('#detail-dialog').open && state.detail?.url === item.url); grid.append(card);
  });
  results.replaceChildren(grid);
  if (focusUrl && focusAction) {
    const card = [...grid.children].find(node => node.dataset.videoUrl === focusUrl);
    const target = card?.querySelector(`[data-action="${focusAction}"]`);
    (target?.disabled ? card.querySelector('[data-action="detail"]') : target)?.focus({ preventScroll: true });
  }
}

function initialDiscover() {
  updateParsedPreview();
  state.items = []; results.replaceChildren(emptyState()); $('#result-count').textContent = ''; $('#results-title').textContent = '添加视频参考'; $('#results-caption').textContent = '收藏链接，整理笔记和标签';
}

function externalEmpty(data) {
  const box = el('div', 'external-state'); const symbol = el('div', 'external-state-icon'); symbol.append(icon('external'));
  box.append(symbol, el('h3', '', '前往平台搜索视频'), el('p', '', '当前没有获取到平台内的视频列表。\n打开平台搜索后，将需要的视频链接粘贴回来即可收藏。'));
  const url = safeWebUrl(data.external_url);
  if (url) { const link = el('a', 'secondary-button', `在 ${platforms[state.source]?.label || '原平台'} 搜索 ↗`); link.href = url; link.target = '_blank'; link.rel = 'noopener noreferrer'; box.append(link); }
  results.replaceChildren(box);
}

async function search() {
  if (!['discover', 'library'].includes(state.view)) return;
  const query = $('#search-input').value.trim();
  state.controller?.abort(); const controller = new AbortController(); state.controller = controller; const generation = ++state.generation;
  state.query = query; closeFolderPicker(); updateParsedPreview();
  if (state.view === 'discover' && !query) { setLoading(false); initialDiscover(); notice(); return; }
  setLoading(true); notice(); results.replaceChildren(skeletons());
  try {
    if (state.view === 'library') {
      const data = await api.library(query, state.librarySource, controller.signal, state.folder, state.tag); if (generation !== state.generation) return;
      updateCount(data.total); state.items = data.items || []; state.items.forEach(remember);
      $('#results-title').textContent = query || state.tag ? '筛选结果' : folderName(); $('#result-count').textContent = `${data.filtered ?? state.items.length} 条`; $('#results-caption').textContent = '点击卡片右下角的收藏夹快速归类';
      if (state.items.length) renderCards(state.items); else results.replaceChildren(emptyState({ kind: !state.total ? 'library' : 'search', query: query || state.tag || (state.librarySource !== 'all' ? platforms[state.librarySource]?.label : '') || folderName() }));
    } else {
      const data = await api.discover(query, state.source, controller.signal); if (generation !== state.generation) return;
      state.items = data.items || [];
      // Discovery carries authoritative saved IDs; local records keep notes intact after rerenders.
      state.items.forEach(item => { if (item.saved === false) state.saved.delete(item.url); });
      $('#results-title').textContent = /^https?:\/\//i.test(query) ? '链接预览' : '搜索结果'; $('#result-count').textContent = state.items.length ? `${state.items.length} 条` : ''; $('#results-caption').textContent = state.items.length ? '选择收藏、下载或查看详情' : '可前往平台搜索后粘贴链接';
      notice(data.message, data.external_url, data.status === 'error' ? 'notice-warning' : '');
      if (state.items.length) renderCards(state.items); else if (data.external_url) externalEmpty(data); else results.replaceChildren(emptyState({ kind: 'search', query }));
    }
  } catch (error) {
    if (error.name === 'AbortError' || generation !== state.generation) return;
    notice(error.message, null, 'notice-error');
    const box = el('div', 'request-error'); box.append(el('span', 'error-symbol', '!'), el('h3', '', '这次没有完成查找'), el('p', '', '请检查输入内容，修改后重新搜索。')); results.replaceChildren(box);
    $('#result-count').textContent = ''; state.items = [];
  } finally { if (generation === state.generation) setLoading(false); }
}

async function changeView(view, carriedQuery = '', initialReportId = null) {
  viewCleanup?.(); viewCleanup = null; state.detailGeneration++;
  state.controller?.abort(); state.generation++; state.view = view; state.query = carriedQuery; $('#search-input').value = carriedQuery; notice();
  document.querySelectorAll('[data-view]').forEach(button => { const selected = button.dataset.view === view; button.classList.toggle('active', selected); if (selected) button.setAttribute('aria-current', 'page'); else button.removeAttribute('aria-current'); });
  $('#breadcrumb-current').textContent = { discover: '发现', library: '我的资料库', reports: '分析报告', settings: '设置' }[view];
  closeFolderPicker(); updateParsedPreview();
  const collectionView = ['discover', 'library'].includes(view);
  for (const selector of ['.intro', '.search-section', '.results-section', '.main-footer']) $(selector).classList.toggle('hidden', !collectionView);
  $('#reports-view').classList.toggle('hidden', view !== 'reports');
  $('#settings-view').classList.toggle('hidden', view !== 'settings');
  $('#workflow').classList.toggle('hidden', view !== 'discover');
  $('#folder-toolbar').classList.toggle('hidden', view !== 'library');
  $('#tag-toolbar').classList.toggle('hidden', view !== 'library'); renderTagFilters();
  setLoading(false);
  if (view === 'reports') { viewCleanup = mountReports($('#reports-view'), { initialReportId, onOpenVideo: openReportVideo }); window.scrollTo(0, 0); return; }
  if (view === 'settings') { viewCleanup = mountSettings($('#settings-view'), { onError: error => toast(error.message, 'error') }); window.scrollTo(0, 0); return; }
  if (view === 'library') $('#page-title').textContent = '我的资料库';
  else $('#page-title').textContent = '今天要找些什么？';
  $('#page-description').textContent = view === 'library' ? '按收藏夹、标签和平台组合查找视频，随时编辑笔记与标签。' : '搜索或粘贴视频链接，整理你的影像参考。';
  $('#page-eyebrow').replaceChildren(el('span'), document.createTextNode(view === 'library' ? ' YOUR PERSONAL VIDEO LIBRARY.' : ' FIND. SAVE. ORGANIZE.'));
  $('#search-input').placeholder = view === 'library' ? '搜索标题、作者、笔记、标签或链接…' : '粘贴视频链接，或输入关键词…';
  $('label[for="search-input"]').textContent = view === 'library' ? '搜索资料库中的标题、作者、笔记、标签或链接' : '粘贴视频链接或输入关键词';
  $('#search-hint').textContent = view === 'library' ? '收藏夹与标签可独立组合筛选' : '支持链接收藏 · 按 Enter 搜索';
  $('#workflow').classList.toggle('hidden', view === 'library'); $('#folder-toolbar').classList.toggle('hidden', view !== 'library'); renderPlatforms(); setLoading(false);
  if (view === 'library') { try { await refreshFolders(); } catch (error) { toast(error.message, 'error'); } }
  if (state.view !== view) return;
  if (view === 'library' || carriedQuery) await search(); else initialDiscover();
}

async function saveVideo(video, button) {
  setActionBusy(button, true);
  try {
    const data = await api.save(video); remember(data.item); state.items = state.items.map(item => item.url === data.item.url ? { ...item, ...data.item, saved: true, bookmark_id: data.item.id } : item);
    renderCards(state.items); toast(data.created ? '已收藏。点击卡片右下角的收藏夹即可归类。' : '这条视频已收藏，点击「已收藏」打开详情。');
    await Promise.all([refreshFolders(), refreshTags()]);
  } catch (error) { toast(error.message, 'error'); }
  finally { setActionBusy(button, false); }
}

function showAnalysis(video) {
  const report = reportsForVideo(video)[0];
  if (report) return changeView('reports', '', report.id);
  if (!$('#info-dialog').open) $('#info-dialog').showModal();
}
async function openReportVideo(url) {
  const generation = state.generation;
  try {
    await refreshLibraryCache();
    if (state.view !== 'reports' || generation !== state.generation) return;
    const item = state.saved.get(url);
    if (!item) { toast('对应视频已不在资料库中，可通过报告中的原视频链接查看。', 'error'); return; }
    state.folder = 'all'; state.librarySource = 'all'; state.tag = '';
    await changeView('library');
    if (state.view === 'library') await openDetail(item);
  } catch (error) { toast(error.message, 'error'); }
}

async function openDetail(video) {
  if (detailBusy) return;
  const generation = ++state.detailGeneration;
  try {
    let item = decorated(video); const id = item.bookmark_id || item.id;
    if (Number.isInteger(id)) item = (await api.bookmark(id)).item;
    await Promise.all([refreshFolders(), refreshTags()]); if (generation !== state.detailGeneration) return;
    remember(item); state.detail = item;
    $('#detail-title').textContent = item.title || '视频链接'; $('#detail-source').textContent = `${platforms[item.source]?.label || item.source} · ${item.author || '作者未知'}`;
    $('#detail-cover').replaceChildren(cover(item, 'drawer-cover')); const url = safeWebUrl(item.url); if (url) $('#detail-link').href = url; else $('#detail-link').removeAttribute('href');
    $('#detail-verification').textContent = item.verified ? '视频信息已从原平台获取。' : '信息未验证：当前仅保留原始链接，标题与作者可能尚未获取。你可以添加自己的标题。';
    $('#detail-name').value = item.title || item.url; $('#detail-tags').value = (item.tags || []).join('，'); $('#detail-notes').value = item.notes || ''; $('#notes-count').textContent = `${(item.notes || '').length} 字`; fillDetailFolders(item.folder_id); renderDetailTags();
    $('#delete-bookmark').classList.toggle('hidden', !item.id); $('#delete-bookmark').textContent = '移除收藏'; $('#delete-bookmark').dataset.confirm = '';
    $('#save-detail').textContent = item.id ? '保存修改' : '收藏并保存笔记';
    $('#save-detail-folder').disabled = !item.id;
    $('#detail-folder-status').textContent = item.id ? '只修改归属，不会覆盖正在编辑的笔记与标签。' : '选择收藏夹后，点击下方「收藏并保存笔记」。';
    if (!$('#detail-dialog').open) $('#detail-dialog').showModal();
    document.querySelectorAll('.video-card').forEach(card => card.classList.toggle('is-selected', card.dataset.videoUrl === item.url));
  } catch (error) { if (generation === state.detailGeneration) toast(error.message, 'error'); }
}

async function afterBookmarkChange() {
  try { await Promise.all([refreshLibraryCache(), refreshFolders(), refreshTags()]); }
  catch (error) { toast(`内容已保存，但列表更新失败：${error.message}`, 'error'); }
  if (state.view === 'library') await search(); else if (state.view === 'discover' && state.items.length) renderCards(state.items);
}

async function saveDetail(event) {
  event.preventDefault(); const video = state.detail; if (!video || detailBusy) return;
  const title = $('#detail-name').value.trim(); if (!title) { $('#detail-name').focus(); return; }
  const tags = parseTags($('#detail-tags').value);
  if (tags.length > 30 || tags.some(tag => tag.length > 50)) { toast('最多添加 30 个标签，每个标签不超过 50 字。', 'error'); return; }
  const values = { title, tags, notes: $('#detail-notes').value, folder_id: $('#edit-folder').value ? Number($('#edit-folder').value) : null }; setDetailBusy(true);
  try {
    const data = video.id ? await api.update(video.id, values) : await api.save({ ...video, ...values }); remember(data.item); state.detail = data.item;
    state.items = state.items.map(item => item.url === data.item.url ? { ...item, ...data.item, saved: true, bookmark_id: data.item.id } : item);
    $('#detail-dialog').close(); toast(!video.id && data.created === false ? '视频已收藏，原有笔记与标签已保留。可重新打开详情修改。' : '收藏夹、标题、笔记和标签已保存。'); await afterBookmarkChange();
  } catch (error) { toast(error.message, 'error'); }
  finally { setDetailBusy(false); }
}

async function deleteBookmark() {
  const button = $('#delete-bookmark'); if (!state.detail?.id || detailBusy) return;
  if (button.dataset.confirm !== 'yes') { button.dataset.confirm = 'yes'; button.textContent = '再次点击确认移除'; return; }
  setDetailBusy(true); const video = state.detail;
  try {
    await api.remove(video.id); state.saved.delete(video.url);
    state.items = state.items.map(item => { if (item.url !== video.url) return item; const next = { ...item, saved: false, bookmark_id: null, folder_id: null, notes: '', tags: [] }; delete next.id; return next; });
    $('#detail-dialog').close(); toast('已移除收藏，下载文件保留。'); await afterBookmarkChange();
  } catch (error) { toast(error.message, 'error'); }
  finally { setDetailBusy(false); }
}

async function downloadVideo(video, button) {
  setActionBusy(button, true);
  try {
    if (video.downloaded) {
      state.taskCollapsed = false; await refreshTasks();
      const task = state.tasks.get(video.url);
      toast(task?.status === 'completed' ? '文件已确认存在。下载记录中可查看本地保存路径。' : '原下载文件已不可用，可再次点击「下载视频」。', task?.status === 'completed' ? 'success' : 'error');
      return;
    }
    const data = await api.download(video.url); toast(data.task?.message || '已提交下载任务，视频不会自动加入资料库。'); state.taskCollapsed = false; await refreshTasks();
  } catch (error) { toast(error.message, 'error'); }
  finally { setActionBusy(button, false); }
}

async function refreshTasks() {
  if (state.taskRefreshing) return;
  state.taskRefreshing = true; clearTimeout(state.taskTimer);
  try {
    const data = await api.tasks(); const tasks = data.tasks || []; state.tasks.clear();
    tasks.forEach(task => { if (!state.tasks.has(task.url)) state.tasks.set(task.url, task); });
    const applyStatus = item => {
      const task = state.tasks.get(item.url); const downloaded = task?.status === 'completed' && Array.isArray(task.files) && task.files.length > 0;
      return { ...item, downloaded: Boolean(downloaded), download: downloaded ? task : null, download_status: task?.status || null };
    };
    state.items = state.items.map(applyStatus); state.saved.forEach((item, url) => state.saved.set(url, applyStatus(item)));
    if (['library', 'discover'].includes(state.view) && state.items.length && !state.busy) renderCards(state.items);
    $('#download-count').textContent = tasks.length; $('#download-panel').classList.toggle('hidden', !tasks.length || state.taskCollapsed); $('#download-reopen').classList.toggle('hidden', !tasks.length || !state.taskCollapsed);
    const container = $('#download-tasks'); container.replaceChildren();
    tasks.slice(0, 8).forEach(task => {
      const row = el('div', `download-task task-${task.status}`); const heading = el('div', 'task-title');
      const labels = { queued: '等待下载', running: '正在下载', completed: '已下载', missing: '文件已不可用', failed: '下载失败' };
      heading.append(el('span', '', labels[task.status] || '状态未知'), el('span', 'task-state-dot')); row.append(heading, el('p', 'task-url', task.url || ''), el('p', 'task-message', task.message || '正在处理…'));
      if (task.status === 'completed') (task.files || []).forEach(path => row.append(el('p', 'task-file', `data/downloads/${path.replaceAll('\\', '/')}`)));
      container.append(row);
    });
    if (tasks.some(task => ['queued', 'running'].includes(task.status))) state.taskTimer = setTimeout(refreshTasks, 1600);
  } catch (error) { toast(`下载状态读取失败：${error.message}`, 'error'); state.taskTimer = setTimeout(refreshTasks, 5000); }
  finally { state.taskRefreshing = false; }
}


// The folder-only PATCH preserves notes, tags, and unsaved text in the drawer.
async function saveDetailFolder() {
  const video = state.detail; if (!video?.id || detailBusy) return;
  const generation = state.detailGeneration; setDetailBusy(true);
  try {
    const data = await patchBookmarkFolder(video, $('#edit-folder').value ? Number($('#edit-folder').value) : null); if (generation === state.detailGeneration && state.detail?.id === video.id) state.detail = data.item;
    $('#detail-folder-status').textContent = '所属收藏夹已保存。笔记与标签保持原样。';
    toast('所属收藏夹已保存。'); await afterBookmarkChange();
  } catch (error) { $('#detail-folder-status').textContent = error.message; toast(error.message, 'error'); }
  finally { setDetailBusy(false); }
}

// Thumbnail and drawer share the existing folder-only PATCH and refresh path.
async function patchBookmarkFolder(video, folderId) {
  const item = decorated(video); const id = item.bookmark_id || item.id;
  if (!Number.isInteger(id)) throw new Error('请先收藏视频。');
  const data = await api.update(id, { folder_id: folderId });
  remember(data.item);
  state.items = state.items.map(item => item.url === data.item.url ? { ...item, ...data.item } : item);
  return data;
}
async function moveBookmarkFolder(video, folderId, control) {
  let failed = false;
  setActionBusy(control, true);
  try {
    const data = await patchBookmarkFolder(video, folderId);
    const name = state.folders.find(folder => folder.id === data.item.folder_id)?.name || '未分类';
    toast(`已移入「${name}」。`); await afterBookmarkChange();
    if (!['discover', 'library'].includes(state.view)) return;
    const card = [...document.querySelectorAll('.video-card')].find(node => node.dataset.videoUrl === data.item.url);
    if (card) card.querySelector('[data-action="move"]')?.focus({ preventScroll: true });
    else if (state.view === 'library') { $('#results-title').tabIndex = -1; $('#results-title').focus({ preventScroll: true }); }
  } catch (error) {
    failed = true;
    control.value = video.folder_id == null ? '' : String(video.folder_id);
    toast(error.message, 'error');
  } finally {
    setActionBusy(control, false);
    if (failed && control.isConnected && document.activeElement === document.body) control.focus({ preventScroll: true });
  }
}
$('#save-detail-folder').addEventListener('click', saveDetailFolder);

const folderDialog = el('dialog', 'info-dialog folder-dialog'); folderDialog.id = 'folder-dialog'; folderDialog.setAttribute('aria-labelledby', 'folder-dialog-title');
const folderForm = el('form'); folderForm.id = 'folder-form';
const folderTitle = el('h2'); folderTitle.id = 'folder-dialog-title';
const folderDescription = el('p'); const folderLabel = el('label', '', '收藏夹名称'); folderLabel.htmlFor = 'folder-name-input';
const folderInput = el('input'); folderInput.id = 'folder-name-input'; folderInput.maxLength = 80; folderInput.required = true; folderInput.autocomplete = 'off';
const folderStyleOptions = el('div', 'folder-style-options');
let selectedFolderColor = 'blue', selectedFolderIcon = 'folder';
function folderChoices(title, choices, kind) {
  const group = el('fieldset', `folder-${kind}-choices`); group.append(el('legend', '', title));
  const options = el('div', 'folder-choice-grid');
  Object.entries(choices).forEach(([value, label]) => {
    const button = el('button', `folder-choice folder-choice-${kind}`); button.type = 'button';
    button.dataset[kind] = value; button.setAttribute('aria-label', label); button.title = label;
    if (kind === 'color') { button.dataset.folderColor = value; button.append(icon('check')); }
    else button.append(icon(value));
    button.addEventListener('click', () => { if (kind === 'color') selectedFolderColor = value; else selectedFolderIcon = value; renderFolderChoices(); });
    options.append(button);
  });
  group.append(options); return group;
}
function renderFolderChoices() {
  folderStyleOptions.querySelectorAll('[data-color]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.color === selectedFolderColor)));
  folderStyleOptions.querySelectorAll('[data-icon]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.icon === selectedFolderIcon)));
}
folderStyleOptions.append(folderChoices('颜色', folderColors, 'color'), folderChoices('图标', folderIcons, 'icon'));
const folderError = el('p', 'folder-error'); folderError.setAttribute('role', 'alert');
const folderActions = el('div', 'folder-dialog-actions'); const folderCancel = el('button', 'secondary-button', '取消'); folderCancel.type = 'button'; const folderSubmit = el('button', 'primary-button', '创建收藏夹'); folderSubmit.type = 'submit'; folderActions.append(folderCancel, folderSubmit);
folderForm.append(folderTitle, folderDescription, folderLabel, folderInput, folderStyleOptions, folderError, folderActions); folderDialog.append(folderForm); document.body.append(folderDialog);
let folderOperation = null;
function openFolderDialog(mode) {
  const folder = currentFolder(); if (mode !== 'create' && !folder) return;
  folderOperation = { mode, folder }; folderError.textContent = ''; folderInput.value = mode === 'rename' ? folder.name : ''; folderInput.required = mode !== 'delete'; folderInput.hidden = mode === 'delete'; folderLabel.hidden = mode === 'delete';
  folderStyleOptions.hidden = mode === 'delete';
  const appearance = folderAppearance(mode === 'rename' ? folder : { color: 'blue', icon: 'folder' });
  selectedFolderColor = appearance.color; selectedFolderIcon = appearance.icon; renderFolderChoices();
  folderTitle.textContent = mode === 'create' ? '新建收藏夹' : mode === 'rename' ? '编辑收藏夹' : '删除收藏夹';
  folderDescription.textContent = mode === 'delete' ? `删除「${folder.name}」后，其中 ${folder.count} 条收藏会移入「未分类」。视频、笔记、标签和下载文件都会保留。` : '每条收藏可分配到一个收藏夹；笔记和标签独立保留。';
  folderSubmit.textContent = mode === 'create' ? '创建收藏夹' : mode === 'rename' ? '保存修改' : '删除并移入未分类';
  folderDialog.showModal(); (mode === 'delete' ? folderCancel : folderInput).focus();
}
folderCancel.addEventListener('click', () => folderDialog.close());
folderDialog.addEventListener('cancel', event => { if (folderSubmit.disabled) event.preventDefault(); });
folderForm.addEventListener('submit', async event => {
  event.preventDefault(); const operation = folderOperation; if (!operation || folderSubmit.disabled) return;
  const name = folderInput.value.trim(); if (operation.mode !== 'delete' && !name) { folderError.textContent = '请输入收藏夹名称。'; folderInput.focus(); return; }
  folderSubmit.disabled = true; folderCancel.disabled = true; folderError.textContent = '';
  try {
    if (operation.mode === 'create') { const data = await api.createFolder(name, { color: selectedFolderColor, icon: selectedFolderIcon }); state.folder = String(data.folder.id); }
    else if (operation.mode === 'rename') await api.renameFolder(operation.folder.id, name, { color: selectedFolderColor, icon: selectedFolderIcon });
    else { await api.deleteFolder(operation.folder.id); state.folder = 'unclassified'; }
    folderDialog.close(); toast(operation.mode === 'delete' ? '收藏夹已删除，收藏已移入未分类。' : operation.mode === 'create' ? '收藏夹已创建。切换到全部收藏，用卡片右下角的收藏夹归类。' : '收藏夹已更新。');
    await Promise.all([refreshFolders(), refreshLibraryCache()]); if (state.view === 'library') await search();
  } catch (error) { if (folderDialog.open) folderError.textContent = error.message; else toast(error.message, 'error'); }
  finally { folderSubmit.disabled = false; folderCancel.disabled = false; }
});

$('#new-folder').addEventListener('click', () => openFolderDialog('create'));
$('#rename-folder').addEventListener('click', () => openFolderDialog('rename'));
$('#delete-folder').addEventListener('click', () => openFolderDialog('delete'));
$('#search-form').addEventListener('submit', event => { event.preventDefault(); search(); });
$('#search-input').addEventListener('search', () => { if (!$('#search-input').value) search(); });
let libraryDebounce;
$('#search-input').addEventListener('input', () => { clearTimeout(libraryDebounce); if (state.view === 'library') libraryDebounce = setTimeout(search, 300); });
document.querySelectorAll('[data-view]').forEach(button => button.addEventListener('click', () => { clearTimeout(libraryDebounce); changeView(button.dataset.view); }));
$('#detail-dialog').addEventListener('cancel', event => { if (detailBusy) event.preventDefault(); });
$('#detail-close').addEventListener('click', () => $('#detail-dialog').close());
$('#detail-dialog').addEventListener('close', () => { state.detailGeneration++; document.querySelectorAll('.video-card.is-selected').forEach(card => card.classList.remove('is-selected')); });
$('#info-close').addEventListener('click', () => $('#info-dialog').close());
$('#detail-form').addEventListener('submit', saveDetail);
$('#detail-tags').addEventListener('input', renderDetailTags);
$('#detail-notes').addEventListener('input', () => { $('#notes-count').textContent = `${$('#detail-notes').value.length} 字`; });
$('#delete-bookmark').addEventListener('click', deleteBookmark);
$('#download-collapse').addEventListener('click', () => { state.taskCollapsed = true; $('#download-panel').classList.add('hidden'); $('#download-reopen').classList.remove('hidden'); $('#download-reopen').focus(); });
$('#download-reopen').addEventListener('click', () => { state.taskCollapsed = false; $('#download-panel').classList.remove('hidden'); $('#download-reopen').classList.add('hidden'); $('#download-collapse').focus(); refreshTasks(); });
for (const dialog of [$('#detail-dialog'), $('#info-dialog'), folderDialog]) dialog.addEventListener('click', event => { if (event.target === dialog && !(dialog.id === 'detail-dialog' && detailBusy) && !(dialog === folderDialog && folderSubmit.disabled)) { const rect = dialog.getBoundingClientRect(); if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close(); } });

async function init() {
  mountParsedPreview($('#parsed-preview-content'));
  renderPlatforms(); initialDiscover(); setLoading(false); renderFolders(); renderTagFilters(); updateReportBadge();
  const responses = await Promise.allSettled([api.health(), refreshLibraryCache(), refreshFolders(), loadAppearance(), refreshTags()]);
  if (responses[0].status === 'fulfilled') { state.capabilities = responses[0].value.capabilities; $('#connection-text').textContent = '本地资料库已连接'; $('#connection-dot').classList.add('connected'); }
  else { $('#connection-text').textContent = '本地服务未连接'; $('#connection-dot').classList.add('disconnected'); notice(responses[0].reason.message, null, 'notice-error'); }
  responses.slice(1).forEach(result => { if (result.status === 'rejected') toast(result.reason.message, 'error'); });
  renderFolders(); if (responses[0].status === 'fulfilled') await refreshTasks();
}
init();
