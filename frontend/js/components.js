import { createFolderPicker } from './folder-picker.js';

﻿export const platforms = {

  youtube: { label: 'YouTube', short: 'YT', color: '#de8a86' },

  bilibili: { label: 'Bilibili', short: 'BL', color: '#89b7d0' },

  vimeo: { label: 'Vimeo', short: 'VI', color: '#96b9c7' },

  douyin: { label: '抖音', short: 'DY', color: '#c3b2ca' },

  xiaohongshu: { label: '小红书', short: 'RED', color: '#d697a1' },

};



export function el(tag, className = '', text) {

  const node = document.createElement(tag);

  if (className) node.className = className;

  if (text !== undefined) node.textContent = text;

  return node;

}



export function safeWebUrl(value) {

  try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : null; }

  catch { return null; }

}



export function icon(name) {

  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');

  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');

  const paths = {

    bookmark: 'M6 4h12v16l-6-4-6 4V4Z',

    download: 'M12 3v12m-5-5 5 5 5-5M5 17v4h14v-4',

    analyze: 'm12 3 2.3 6.7L21 12l-6.7 2.3L12 21l-2.3-6.7L3 12l6.7-2.3L12 3Z',

    external: 'M14 4h6v6m0-6L9 15M10 4H4v16h16v-6',

    film: 'M4 5h16v14H4V5Zm4 0v14M16 5v14M4 9h4m-4 6h4m8-6h4m-4 6h4',

    check: 'm5 12 4 4L19 6',

    folder: 'M3 7V5h6l2 2h10v13H3V7Z',
    star: 'm12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9L12 3Z',
    book: 'M12 5v16M12 5C9 3 5 3 3 4v15c3-1 6-1 9 2 3-3 6-3 9-2V4c-2-1-6-1-9 1Z',
    lightbulb: 'M9 18h6m-5 3h4M8 14a6 6 0 1 1 8 0l-1 2H9l-1-2Z',
    image: 'M3 3h18v18H3V3Zm0 13 5-5 4 4 3-3 6 6M8 7h.01',
    layers: 'm12 3 10 5-10 5L2 8l10-5ZM2 12l10 5 10-5M2 16l10 5 10-5',
    chevron: 'm8 10 4 4 4-4',
    pencil: 'm15 4 5 5M4 20l5-1L20 8a2 2 0 0 0-5-5L4 14v6Z',

  };

  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path'); path.setAttribute('d', paths[name] || paths.film); svg.append(path); return svg;

}



// Enum values are shared with the server contract. Only these tokens reach CSS.
export const folderColors = { cyan: '青色', blue: '蓝色', purple: '紫色', pink: '粉色', amber: '琥珀', green: '绿色' };
export const folderIcons = { folder: '文件夹', bookmark: '书签', star: '星标', film: '胶片', book: '书本', lightbulb: '灵感', image: '画面', layers: '图层' };
export function folderAppearance(folder) {
  return {
    color: folder ? (Object.hasOwn(folderColors, folder.color) ? folder.color : 'blue') : 'neutral',
    icon: folder && Object.hasOwn(folderIcons, folder.icon) ? folder.icon : 'folder',
  };
}
export function fillFolderSelect(select, folders, value = null) {
  select.replaceChildren();
  const none = el('option', '', '未分类'); none.value = ''; select.append(none);
  folders.forEach(folder => { const option = el('option', '', folder.name); option.value = String(folder.id); select.append(option); });
  select.value = value == null ? '' : String(value);
  if (select.selectedIndex < 0) select.value = '';
}

export function cover(video, className = 'video-cover') {

  const node = el('div', className);

  const fallback = el('div', 'cover-placeholder');

  fallback.append(icon('film'), el('span', '', '暂无封面'));

  node.append(fallback);

  const url = safeWebUrl(video.thumbnail_url);

  if (url) {

    const image = new Image(); image.alt = ''; image.loading = 'lazy'; image.decoding = 'async'; image.referrerPolicy = 'no-referrer';

    image.addEventListener('load', () => { image.classList.add('loaded'); fallback.hidden = true; });

    image.addEventListener('error', () => image.remove(), { once: true });

    image.src = url; node.append(image);

  }

  if (Number.isFinite(video.duration) && video.duration > 0) {

    const duration = Math.floor(video.duration); const minutes = Math.floor(duration / 60); const seconds = String(duration % 60).padStart(2, '0');

    node.append(el('span', 'duration', `${String(minutes).padStart(2, '0')}:${seconds}`));

  }

  return node;

}



// Metadata fields are optional: absent parser data stays absent, never synthesized.
export function metadataDate(video) {
  const value = video.publish_date || video.upload_date;
  if (typeof value !== 'string') return null;
  const match = /^(\d{4})-?(\d{2})-?(\d{2})$/.exec(value);
  if (!match) return null;
  const iso = `${match[1]}-${match[2]}-${match[3]}`;
  const date = new Date(`${iso}T00:00:00Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === iso ? iso : null;
}

export function videoCard(video, { library = false, preview = false, previewArtwork = null, onSave, onDownload, onAnalyze, onDetail, onMove, onTag, activeTag = '', folders = [], report = null }) {
  const platform = platforms[video.source] || { label: video.source || '视频', short: 'VIDEO' };
  const card = el('article', 'video-card');
  if (preview) { card.dataset.preview = 'true'; card.classList.add('video-card-preview'); }
  else card.dataset.videoUrl = video.url;
  const saved = !preview && (library || video.saved === true || Number.isInteger(video.bookmark_id) || Number.isInteger(video.id));
  const folder = folders.find(item => item.id === video.folder_id);
  card.dataset.folderColor = preview ? 'neutral' : folderAppearance(folder).color;
  const thumbnail = cover(preview ? { ...video, thumbnail_url: null } : video);
  if (preview && previewArtwork) { thumbnail.querySelector('.cover-placeholder').hidden = true; thumbnail.append(previewArtwork); }
  const url = safeWebUrl(video.url);
  if (url && !preview) {
    const original = el('a', 'original-link'); original.href = url; original.target = '_blank'; original.rel = 'noopener noreferrer';
    original.title = '在原平台打开视频'; original.setAttribute('aria-label', original.title); original.append(icon('external')); thumbnail.append(original);
  }
  const source = el('span', `source-badge source-${video.source}`);
  source.append(el('span', 'source-dot'), document.createTextNode(platform.label)); thumbnail.append(source);
  if (preview) thumbnail.append(el('span', 'preview-label', '虚构示例 · UI 预览'));
  const body = el('div', 'card-body');
  const meta = el('div', 'card-meta');
  meta.append(el('span', '', video.author || '作者未知'), el('span', preview ? 'preview-status' : video.verified ? 'verified-badge' : 'unverified-badge', preview ? '虚构元数据' : video.verified ? '已获取信息' : '信息未验证'));
  body.append(meta);
  const title = el(preview ? 'h3' : 'button', 'card-title', video.title || video.url); title.title = video.title || video.url;
  if (!preview) { title.type = 'button'; title.dataset.action = 'detail'; title.setAttribute('aria-label', `打开详情：${video.title || video.url}`); title.addEventListener('click', () => onDetail(video)); }
  body.append(title);
  const date = metadataDate(video);
  if (date) { const published = el('time', 'card-published', `发布于 ${date}`); published.setAttribute('datetime', date); body.append(published); }
  const domain = typeof video.source_domain === 'string' ? video.source_domain : (() => { try { return new URL(video.url).hostname; } catch { return ''; } })();
  if (domain) body.append(el('p', 'card-source-domain', domain));
  if (library && video.notes) body.append(el('p', 'card-notes', video.notes));
  else if (!preview) body.append(el('p', 'card-url', (() => { try { const parsed = new URL(video.url); return parsed.hostname + parsed.pathname; } catch { return video.url; } })()));
  const tags = el('div', 'card-tags');
  if (video.tags?.length) video.tags.forEach(tag => {
    const chip = el(saved ? 'button' : 'span', saved ? 'tag tag-filter-button' : 'tag', tag);
    if (saved) { chip.type = 'button'; chip.setAttribute('aria-pressed', String(activeTag === tag)); chip.title = `按标签「${tag}」筛选`; chip.addEventListener('click', event => { event.stopPropagation(); onTag?.(tag); }); }
    tags.append(chip);
  });
  else if (!saved && !preview) tags.append(el('span', 'no-tags', '收藏链接后可添加笔记与标签'));
  body.append(tags);
  const utilities = el('div', 'card-utilities');
  if (preview) utilities.append(el('span', 'preview-utility-note', '仅排版预览 · 不写入资料库'));
  else {
    utilities.append(createFolderPicker({ folders, value: video.folder_id, disabled: !saved, label: `所属收藏夹：${video.title || video.url}`, onChange: (id, control) => onMove(video, id, control) }, { el, icon, folderAppearance }));
    if (saved) {
      const edit = el('button', 'card-edit-notes'); edit.type = 'button'; edit.dataset.action = 'edit'; edit.append(icon('pencil'), el('span', '', '编辑笔记 / 标签'));
      edit.setAttribute('aria-label', `编辑笔记 / 标签：${video.title || video.url}`); edit.setAttribute('aria-haspopup', 'dialog');
      edit.addEventListener('click', () => onDetail(video)); utilities.append(edit);
    }
  }
  body.append(utilities);
  const actions = el('div', 'card-actions');
  const downloading = !preview && ['queued', 'running'].includes(video.download_status);
  const downloaded = !preview && video.downloaded === true && !downloading;
  const linkedReport = !preview && report;
  const downloadLabel = downloading ? (video.download_status === 'queued' ? '等待下载' : '正在下载') : downloaded ? '已下载' : '下载视频';
  [['bookmark', saved ? '已收藏' : '仅收藏', saved ? onDetail : onSave], ['download', downloadLabel, onDownload], ['analyze', linkedReport ? '查看报告' : '开始分析', onAnalyze]].forEach(([symbol, label, handler]) => {
    const button = el('button', `card-action status-button ${symbol === 'bookmark' ? 'save-action' : ''}`); button.type = 'button'; button.dataset.action = symbol;
    button.append(icon(symbol === 'download' && downloaded ? 'check' : symbol), el('span', '', label));
    button.setAttribute('aria-busy', 'false'); button.setAttribute('aria-disabled', String(preview)); button.setAttribute('aria-pressed', 'false');
    if (symbol === 'bookmark') { button.setAttribute('aria-pressed', String(saved)); if (saved) { button.title = '已收藏，点击整理详情'; button.classList.add('is-saved'); button.setAttribute('aria-label', `已收藏，打开详情：${video.title || video.url}`); } }
    if (symbol === 'download') { button.classList.toggle('is-downloaded', downloaded); button.classList.toggle('is-busy', downloading); button.disabled = downloading; button.setAttribute('aria-pressed', String(downloaded)); button.setAttribute('aria-busy', String(downloading)); button.setAttribute('aria-disabled', String(downloading)); button.title = downloaded ? '文件已确认存在，点击查看下载记录' : downloading ? '下载任务正在处理中' : '下载到本地，不自动收藏'; }
    if (symbol === 'analyze') { button.classList.toggle('is-report-ready', Boolean(linkedReport)); button.setAttribute('aria-pressed', String(Boolean(linkedReport))); button.title = linkedReport ? '打开关联的 UI 演示报告；并非实际分析结果' : '分析尚未就绪，查看功能说明'; if (!linkedReport && !preview) button.setAttribute('aria-haspopup', 'dialog'); }
    if (preview) { button.disabled = true; button.setAttribute('aria-disabled', 'true'); button.title = '虚构排版预览，不能执行操作'; }
    else button.addEventListener('click', () => handler(video, button));
    actions.append(button);
  });
  card.append(thumbnail, body, actions); return card;
}

export function emptyState({ kind = 'discover', query = '' } = {}) {

  const box = el('div', `empty-state empty-${kind}`);

  const artwork = el('div', 'empty-artwork'); artwork.setAttribute('aria-hidden', 'true');

  artwork.append(el('span', 'art-cross art-cross-left', '+'), el('div', 'art-frame art-frame-back'), el('div', 'art-frame art-frame-mid'));

  const frame = el('div', 'art-frame art-frame-front'); frame.append(icon(kind === 'library' ? 'bookmark' : 'film')); artwork.append(frame, el('span', 'art-cross art-cross-right', '+'));

  const text = el('div', 'empty-copy');

  const headline = kind === 'discover' ? '搜索视频，或直接粘贴链接' : kind === 'library' ? '资料库中还没有收藏' : '没有符合条件的视频';

  const description = kind === 'discover' ? '支持 YouTube、Bilibili 等平台的视频链接。\n找到需要的视频后，选择收藏或下载。' : kind === 'library' ? '在「发现」中粘贴视频链接，点击「仅收藏」。\n收藏后可分配收藏夹，编辑笔记和标签。' : `没有找到与「${query}」匹配的内容。\n可以修改关键词，或切换平台、收藏夹。`;

  text.append(el('h3', '', headline), el('p', '', description)); box.append(artwork, text);

  if (kind === 'discover') box.append(el('span', 'empty-footnote', '收藏链接不会下载视频。'));

  return box;

}



export function skeletons() {

  const grid = el('div', 'cards-grid skeleton-grid'); grid.setAttribute('aria-label', '正在获取视频信息');

  for (let i = 0; i < 3; i++) { const card = el('div', 'skeleton-card'); card.append(el('div', 'skeleton skeleton-cover'), el('div', 'skeleton skeleton-line'), el('div', 'skeleton skeleton-line short')); grid.append(card); }

  return grid;

}

