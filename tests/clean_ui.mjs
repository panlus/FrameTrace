import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { createRequire } from 'node:module';
import vm from 'node:vm';
const require = createRequire(new URL('../react-ui/package.json', import.meta.url));
const { transformSync } = require('esbuild');
const root = new URL('../react-ui/src/', import.meta.url);
const read = name => readFileSync(new URL(name, root), 'utf8');
const files = readdirSync(new URL('clean/', root));
test('clean presentation contains no CSS sources, inline styles, visual utilities or legacy adapters', () => {
  const existingTokens = {
    'CleanControls.tsx': ['rounded-[inherit]'],
    'CleanDiscover.tsx': ['bg-card', 'dark:bg-card'],
  };
  for (const name of files) {
    assert.match(name, /\.tsx?$/);
    const source = read(`clean/${name}`);
    assert.doesNotMatch(source, /<style\b|\bstyle\s*=|\.style\.|setProperty\(|HaloControls|@radix-ui\/themes|(?:styles|halo-theme|design-tokens|library|reports|settings)\.css/);
    // Card composition may use existing semantic tokens, never a new palette/effect.
    const layout = (name === 'CleanCard.tsx' ? source.replace(/(?:data-highlighted:bg-accent|bg-secondary|hover:bg-destructive\/10)/g, '') : source).replace(/\[&(?:>div|_button)\]:(?:h-full|w-full|min-h-0|px-2|py-0|size-full|box-border|p-0)/g, '');
    const checked = layout.replace(/className="([^"]*)"/g, (_, classes) =>
      `className="${classes.split(/\s+/).filter(token => !existingTokens[name]?.includes(token)).join(' ')}"`);
    assert.doesNotMatch(checked, /className="[^"]*(?:bg-|text-(?:white|black|cyan|slate)|shadow|gradient|blur-|animate-|transition-|\[)/);
  }
});

function cardHarness() {
  const states = []; let cursor = 0;
  const code = transformSync(read('clean/CleanCard.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code;
  const context = { module: { exports: {} }, require: name => {
    if (name === 'react') return { useEffect() {}, useId: () => 'auth-test', useRef: () => ({ current: null }), useState: value => { const i = cursor++; if (!(i in states)) states[i] = value; return [states[i], next => { states[i] = typeof next === 'function' ? next(states[i]) : next; }]; } };
    if (name === 'react/jsx-runtime') return require(name);
    if (name === 'motion/react') return { motion: { div: 'MotionDiv' }, MotionConfig: 'MotionConfig' };
    if (name === 'radix-ui') return { DropdownMenu: Object.fromEntries(['Root', 'Trigger', 'Portal', 'Content', 'Item'].map(key => [key, `Menu${key}`])) };
    if (name === '../thumbnails') return { cardThumbnail: () => null, safeThumbnailUrl: () => null };
    if (name === '../api') return { safeExternalUrl: url => url };
    if (name === './CleanControls') {
      const providers = [
        { value: 'youtube', label: 'YouTube' }, { value: 'bilibili', label: 'Bilibili' },
        { value: 'vimeo', label: 'Vimeo' }, { value: 'instagram', label: 'Instagram' },
        { value: 'tiktok', label: 'TikTok' }, { value: 'x', label: 'X / Twitter' },
        { value: 'pinterest', label: 'Pinterest' }, { value: 'reddit', label: 'Reddit' },
        { value: 'douyin', label: '抖音' }, { value: 'xiaohongshu', label: '小红书' },
      ];
      return new Proxy({ providers }, { get: (target, key) => key in target ? target[key] : String(key) });
    }
    return new Proxy({}, { get: (_, key) => String(key) });
  } };
  vm.runInNewContext(code, context);
  return { ...context.module.exports, CleanCard: props => { cursor = 0; return context.module.exports.CleanCard(props); } };
}
function descendants(node) {
  if (!node || typeof node !== 'object') return [];
  if (Array.isArray(node)) return node.flatMap(descendants);
  return [node, ...descendants(node.props?.children)];
}
function words(node) {
  if (node == null || typeof node === 'boolean') return '';
  if (Array.isArray(node)) return node.map(words).join('');
  return typeof node === 'object' ? words(node.props?.children) : String(node);
}
function guideHarness() {
  const api = { URL, module: { exports: {} } };
  vm.runInNewContext(transformSync(read('api.ts'), { loader: 'ts', format: 'cjs' }).code, api);
  const context = { URL, module: { exports: {} }, require: name => {
    if (name === '../api') return api.module.exports;
    if (name === 'react/jsx-runtime') return require(name);
    if (name === 'react') return { useState: value => [value, () => {}], useRef: current => ({ current }) };
    return new Proxy({}, { get: (_, key) => String(key) });
  } };
  vm.runInNewContext(transformSync(read('clean/PlatformGuide.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code, context);
  return context.module.exports;
}
test('Discover submits only links or share copy and never offers external search', async () => {
  const calls = [], states = [];
  let cursor = 0;
  const context = { module: { exports: {} }, AbortController, require: name => {
    if (name === 'react/jsx-runtime') return require(name);
    if (name === 'react') return {
      useEffect() {}, useMemo: fn => fn(), useRef: current => ({ current }),
      useState: value => {
        const i = cursor++;
        if (!(i in states)) states[i] = value;
        return [states[i], next => { states[i] = next; }];
      },
    };
    if (name === '../api') return { safeExternalUrl: url => url, api: { discover: async term => {
      calls.push(term);
      return { status: 'external', external_url: 'https://example.org/search', items: [], message: '' };
    } } };
    if (name === '../librarySort') return { sortBookmarks: () => [] };
    if (name === './PlatformGuide') return guideHarness();
    return new Proxy({}, { get: (_, key) => String(key) });
  } };
  vm.runInNewContext(transformSync(read('clean/CleanDiscover.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code, context);
  function render() {
    cursor = 0;
    const nodes = descendants(context.module.exports.CleanDiscover({ active: true, bookmarks: [], folders: [], tasks: [] }));
    const submit = nodes.find(node => node.props.type === 'submit');
    assert.equal(words(submit), '解析链接');
    assert.ok(!submit.props.loadingText);
    return nodes;
  }
  for (const term of ['光影', 'camera lighting', 'ytsearch8:TD', 'https://youtu.be/dQw4w9WgXcQ',
    '4.17 原创短片 https://v.douyin.com/36ZhxPptzIA/ 复制此链接，打开抖音搜索！']) {
    const field = render().find(node => node.type === 'SearchField');
    assert.match(field.props.placeholder, /视频链接.*分享文案/);
    field.props.onChange({ target: { value: term } });
    render().find(node => node.type === 'form').props.onSubmit({ preventDefault() {} });
    await new Promise(resolve => setImmediate(resolve));
    const nodes = render();
    if (term.includes('https://')) assert.deepEqual(calls.splice(0), [term]);
    else {
      assert.equal(calls.length, 0);
      assert.match(words(nodes.find(node => node.props.role === 'alert')), /请粘贴视频链接.*Ctrl \+ K/);
    }
    assert.ok(!nodes.some(node => node.props.href === 'https://example.org/search'));
  }
});

test('platform help follows all eleven sources and distinguishes note links from short links', () => {
  const { guideSource, isNoteShort, PlatformGuide } = guideHarness();
  for (const [source, domain] of Object.entries({
    youtube: 'youtu.be', bilibili: 'b23.tv', vimeo: 'vimeo.com', douyin: 'v.douyin.com',
    xiaohongshu: 'www.xiaohongshu.com', mana: 'manamana.net', instagram: 'instagram.com',
    tiktok: 'www.tiktok.com', x: 'twitter.com', pinterest: 'pinterest.com', reddit: 'v.redd.it',
  })) {
    assert.equal(guideSource('分享 https://' + domain + '/example 作品'), source);
    const tree = PlatformGuide({ request: { source }, health: null });
    assert.match(words(tree), /收藏/);
    if (source === 'xiaohongshu') assert.match(words(tree), /直接粘贴分享链接或浏览器地址栏/);
    if (['bilibili', 'vimeo'].includes(source)) assert.match(words(tree), /Chrome、Edge 或 Firefox/);
  }
  let retries = 0;
  const request = { source: 'douyin', url: 'https://www.douyin.com/video/7351234567891234567',
    operation: '下载', retry: () => { retries++; } };
  const tree = PlatformGuide({ request, health: null, close() {} });
  const link = descendants(tree).find(node => node.type === 'a');
  assert.equal(link.props.href, request.url);
  const retry = descendants(tree).find(node => node.type === 'Button' && words(node).includes('重试'));
  retry.props.onClick(); retry.props.onClick();
  assert.equal(retries, 1);
  const bad = PlatformGuide({ request: { ...request, url: 'https://www.douyin.com.invalid/video/7351234567891234567' }, health: null });
  assert.equal(descendants(bad).some(node => node.type === 'a'), false);
  assert.equal(isNoteShort('https://xhslink.com/a/demo'), true);
  for (const url of ['https://www.xiaohongshu.com/explore/abc?from=xhslink.com', 'https://xhslink.com.example/a', 'https://name@xhslink.com/', 'javascript:invalid']) {
    assert.equal(isNoteShort(url), false);
  }
});

test('platform guide highlights short phrases and independently reports tool availability for all sources', () => {
  const { PlatformGuide } = guideHarness();
  const sources = ['youtube', 'bilibili', 'vimeo', 'douyin', 'xiaohongshu', 'mana', 'instagram', 'tiktok', 'x', 'pinterest', 'reddit'];
  for (const source of sources) {
    const overseas = ['vimeo', 'instagram', 'tiktok', 'x', 'pinterest', 'reddit'].includes(source);
    for (const ready of [true, false]) {
      const capabilities = { yt_dlp: ready, ffmpeg: !ready, cobalt: ready };
      const tree = PlatformGuide({ request: { source }, health: { capabilities } });
      const nodes = descendants(tree);
      const tone = (text, token) => assert.ok(nodes.some(node => node.type === 'span' && words(node) === text
        && node.props.className.includes(token)), source + ' ' + text);
      tone('收藏', 'dark:text-primary');
      tone('视频链接', 'dark:text-primary');
      assert.doesNotMatch(words(tree), /搜关键词|只搜 YouTube|原站搜索|搜索和下载/);
      tone('不代表能下载', 'dark:text-amber-400');
      assert.ok(words(tree).includes('图标仅表示可识别链接。请粘贴视频链接或含链接的分享文案。能收藏或获取信息不代表能下载。'));
      assert.equal(nodes.some(n => n.type === 'summary' && words(n) === '本机组件与失败处理'), true);
      const tools = nodes.filter(n => n.type === 'span' && n.props.className === 'inline-block');
      const expected = [];
      if (!['mana', 'douyin'].includes(source)) expected.push(['yt-dlp', ready]);
      if (overseas) expected.push(['Cobalt', ready]);
      expected.push(['FFmpeg', !ready]);
      assert.equal(tools.length, expected.length);
      for (const [i, [name, ok]] of expected.entries()) {
        const status = name === 'Cobalt' ? (ok ? '已启动' : '未启动') : (ok ? '已检测到' : '未检测到');
        assert.equal(words(tools[i]), name + ' ' + status);
        const value = descendants(tools[i]).find(n => words(n) === status);
        assert.match(value.props.className, ok ? /dark:text-emerald-400/ : /dark:text-amber-400/);
      }
      assert.ok(nodes.every(n => !n.props?.className?.includes('text-destructive')));
    }
  }
});

test('Only the bundled Mac guide directs users to the app instead of the source setup script', () => {
  const { PlatformGuide } = guideHarness();
  for (const source of ['douyin', 'vimeo', 'youtube']) {
    for (const mac_app of [true, false]) {
      const health = { capabilities: { mac_app, system: 'darwin', douyin_state: 'missing', cobalt: false, yt_dlp: false } };
      const tree = PlatformGuide({ request: { source }, health });
      const local = descendants(tree).find(n => typeof n.type === 'function');
      const text = words(source === 'douyin' ? local.type(local.props) : tree);
      assert.equal(text.includes('FrameTrace.app'), mac_app);
      assert.equal(text.includes('setup-macos.command'), !mac_app);
    }
  }
});

test('Douyin guide distinguishes missing settings, successful detection and actual errors', () => {
  const { PlatformGuide } = guideHarness();
  for (const [code, state, text, token] of [
    ['cookie_missing', 'started', '未配置本机授权', 'amber-400'],
    ['cookie_invalid', 'started', '已有配置可能失效', 'amber-400'],
    ['network_error', 'started', '网络请求失败', 'destructive'],
    [undefined, 'started', '抖音组件已启动', 'emerald-400'],
    [undefined, 'missing', '未安装抖音组件', 'amber-400'],
    [undefined, 'failed', '组件未能运行', 'destructive'],
  ]) {
    const health = { capabilities: { douyin_api: state === 'started', douyin_state: state } };
    const tree = PlatformGuide({ request: { source: 'douyin', code }, health });
    const local = descendants(tree).find(n => typeof n.type === 'function');
    const message = local.type(local.props);
    assert.ok(descendants(message).some(n => n.type === 'span' && words(n) === text && n.props.className.includes(token)), text);
  }
});

const fixture = { id: 7, title: 'Unique title', author: 'Entertainment', url: 'https://example.com/video', source: 'youtube', verified: true, duration: 166, created_at: '2026-10-31', description_snippet: 'Short summary', tags: ['tag'], notes: '' };
test('library duration formatting covers unknown, minutes and hours', () => {
  const { durationLabel } = cardHarness();
  for (const [value, expected] of [[166, '2:46'], [3600, '01:00:00'], [3661.9, '01:01:01'], [0, '0:00'], [null, null], [undefined, null], [NaN, null], [Infinity, null], [-1, null]]) assert.equal(durationLabel(value), expected);
});
test('library card uses overlay, compact folder/tools, two primary actions and no empty details', () => {
  const { CleanCard } = cardHarness(); const calls = [];
  const tree = CleanCard({ library: true, item: fixture, folders: [], actions: {}, onFolder: id => calls.push(id), onEdit() {}, onDelete() {}, onResolve() {} });
  const nodes = descendants(tree);
  assert.ok(nodes.some(node => node.props?.className?.includes('absolute right-2 bottom-2') && words(node) === '2:46'));
  assert.ok(nodes.some(node => node.props?.className?.includes('clean-card-organize')));
  const folder = nodes.find(node => node.type === 'FolderChoice'); assert.equal(folder.props.compact, true); assert.equal(folder.props.cardLayout, true); assert.equal(folder.props.neutral, true); folder.props.onChange(null); assert.deepEqual(calls, [null]);
  assert.equal(descendants(nodes.find(node => node.props?.['aria-label'] === '主要操作')).filter(node => node.type === 'Button').length, 2);
  assert.equal(nodes.filter(node => node.type === 'details').length, 0);
  assert.equal(words(tree).split('Unique title').length - 1, 1);
  assert.equal(words(tree).split('Short summary').length - 1, 1);
  assert.doesNotMatch(words(tree), /166s/);
  assert.doesNotMatch(words(tree), /已收藏/);
  assert.match(read('clean/CleanLibrary.tsx'), /<CleanCard library item=/);
  assert.doesNotMatch(read('clean/CleanDiscover.tsx'), /<CleanCard library/);
});
test('completed menu keeps server task ids and every callback; active and failed tasks override stale completion', () => {
  const { CleanCard } = cardHarness(); const calls = []; const task = { id: 'a'.repeat(32), status: 'completed' };
  const actions = { openDownload: (...args) => calls.push(args), retryDownload: item => calls.push(item), analyze() {} };
  const render = taskOverride => CleanCard({ library: true, item: { ...fixture, download: task }, folders: [], task: taskOverride, actions });
  const menu = descendants(render(undefined)).filter(node => node.type === 'MenuItem');
  assert.equal(menu.length, 3); menu.forEach(node => node.props.onSelect());
  assert.deepEqual(calls.slice(0, 2), [[task.id, 'file'], [task.id, 'folder']]); assert.equal(calls[2].id, fixture.id);
  for (const status of ['queued', 'running', 'failed', 'missing']) {
    const tree = render({ id: 'b'.repeat(32), status, message: 'task status' });
    assert.equal(descendants(tree).filter(node => node.type === 'MenuItem').length, 0);
    assert.doesNotMatch(words(tree), /已下载/);
    if (status === 'queued' || status === 'running') assert.ok(descendants(tree).find(node => node.props?.['aria-busy'] === true).props.disabled);
  }
});
test('library active progress distinguishes queue, track percentage and post-processing', () => {
  const { CleanCard } = cardHarness();
  const render = task => {
    const nodes = descendants(CleanCard({ library: true, item: fixture, folders: [], actions: {}, task }));
    const button = nodes.find(node => node.props?.['aria-busy'] === true);
    assert.ok(button.props.disabled);
    assert.equal(words(button), task.status === 'queued' ? '排队中' : '下载中');
    return nodes.find(node => node.type === 'HaloProgress').props;
  };
  for (const [status, phase, label] of [
    ['queued', 'downloading', '排队中，等待开始下载'],
    ['running', 'processing', '正在处理…'],
    ['running', 'merging', '正在处理媒体…'],
    ['running', 'finalizing', '正在校验并保存…'],
    ['running', null, '正在处理…'],
    ['running', 'future-phase', '正在处理…'],
  ]) {
    const progress = render({ status, phase, percent: 100 });
    assert.equal(progress.label, label);
    assert.equal(progress.value, null);
    assert.ok(!progress.showValue);
  }
  const download = { status: 'running', phase: 'downloading' };
  for (const percent of [undefined, null, NaN, Infinity, -1, 101]) {
    const progress = render({ ...download, percent });
    assert.equal(progress.value, null);
    assert.ok(!progress.showValue);
    assert.equal(progress.label, '进度未知 · 速度未知');
  }
  for (const percent of [0, 42.3, 100]) {
    for (const is_estimate of [false, true]) {
      const progress = render({ ...download, percent, is_estimate });
      assert.equal(progress.value, percent);
      assert.equal(progress.label, `当前分轨 ${is_estimate ? '约 ' : ''}${percent.toFixed(1)}% · 速度未知`);
    }
  }
});

test('track speed is independent of totals and uses binary units with a real zero', () => {
  const { progressPresentation } = cardHarness();
  for (const [speed_bps, expected] of [[0, '0 B/s'], [512, '512 B/s'], [2048, '2.0 KiB/s'],
    [1572864, '1.5 MiB/s'], [null, '速度未知'], [-1, '速度未知'], [Infinity, '速度未知']]) {
    assert.equal(progressPresentation({ status: 'running', phase: 'downloading', speed_bps }).label, `进度未知 · ${expected}`);
  }
});

test('library omits details and supplemental text while Discover preserves them', () => {
  const { CleanCard } = cardHarness();
  const tree = CleanCard({ library: true, item: { ...fixture, description_snippet: 'long '.repeat(50), notes: 'Full notes', published_at: '2025-01-01' }, folders: [], actions: {} });
  const details = descendants(tree).find(node => node.type === 'details');
  assert.equal(details, undefined); assert.doesNotMatch(words(tree), /Full notes/);
  const discover = descendants(CleanCard({ item: { ...fixture, notes: 'Full notes' }, folders: [], actions: {} })).find(node => node.type === 'details');
  assert.ok(discover); assert.match(words(discover), /Full notes/);
});

test('publication is optional, valid, adjacent to unchanged saved date and independent of metadata dates', () => {
  const { CleanCard } = cardHarness();
  for (const published of [null, undefined, '', 'invalid', '2025-02-30', '2025-13-01', '2025', '2024-02-29', '2025-01-02T03:04:05Z']) {
    const valid = published === '2024-02-29' || published === '2025-01-02T03:04:05Z';
    const nodes = descendants(CleanCard({ library: true, item: { ...fixture, published_at: published, metadata_resolved_at: '2020-01-01', updated_at: '2021-01-01' }, folders: [], actions: {} }));
    const times = nodes.filter(node => node.type === 'time');
    assert.equal(times.length, valid ? 2 : 1); assert.equal(times[0].props.dateTime, fixture.created_at); assert.equal(words(times[0]), fixture.created_at);
    if (valid) { assert.equal(times[1].props.dateTime, published); assert.equal(words(times[1]), published.slice(0, 10)); }
    const row = nodes.find(node => node.props?.className === 'flex flex-wrap gap-x-2 text-xs text-muted-foreground');
    assert.equal(descendants(row).filter(node => node.type === 'time').length, times.length);
    assert.equal(words(row).includes('视频发布'), valid);
  }
});

for (const source of ['bilibili', 'vimeo']) test(`library split download defaults to anonymous and supports ${source} browser callbacks`, () => {
  const { CleanCard } = cardHarness(); const calls = [];
  const props = { library: true, item: { ...fixture, source }, folders: [], actions: { download: (...args) => calls.push(args), analyze() {} } };
  const render = extra => descendants(CleanCard({ ...props, ...extra }));
  const nodes = render();
  assert.equal(calls.length, 0);
  const primary = nodes.find(node => node.type === 'Button' && node.props['aria-busy'] === false);
  primary.props.onClick(); assert.equal(calls[0].length, 1); assert.equal(calls[0][0], props.item);
  const menu = nodes.filter(node => node.type === 'MenuItem'); assert.equal(menu.length, 3);
  menu.forEach((node, i) => { node.props.onSelect(); assert.equal(calls.at(-1)[0], props.item); assert.equal(calls.at(-1)[1].browser_cookies, ['chrome', 'edge', 'firefox'][i]); });
  const trigger = nodes.find(node => node.type === 'MenuTrigger');
  assert.equal(trigger.props.asChild, true); assert.equal(trigger.props.children.type, 'Button');
  assert.equal(trigger.props.children.props.type, 'button'); assert.ok(trigger.props.children.props['aria-label']);
  assert.equal(descendants(trigger).filter(node => node.type === 'Button').length, 1);
  assert.ok(nodes.some(node => node.type === 'MenuContent' && node.props.collisionPadding === 12));
  assert.ok(!nodes.some(node => node.type === 'Choice' || node.props?.['aria-expanded'] !== undefined));
  const row = nodes.find(node => node.props?.['aria-label'] === '\u4e3b\u8981\u64cd\u4f5c');
  assert.equal(descendants(row).filter(node => node.type === 'Button' && !node.props.className?.includes('data-highlighted')).length, 3);
  for (const extra of [{ busy: true }, { task: { status: 'queued' } }, { task: { status: 'running' } }]) {
    const active = render(extra);
    assert.equal(active.find(node => node.type === 'MenuTrigger').props.children.props.disabled, true);
    assert.equal(active.find(node => node.type === 'Button' && node.props['aria-busy'] !== undefined).props.disabled, true);
    assert.ok(active.filter(node => node.type === 'MenuItem').every(node => node.props.disabled));
  }
  for (const otherSource of ['youtube', 'douyin', 'xiaohongshu']) {
    const other = render({ item: { ...fixture, source: otherSource } });
    assert.equal(other.filter(node => node.type === 'MenuItem' || node.type === 'MenuTrigger').length, 0);
    const otherRow = other.find(node => node.props?.['aria-label'] === '\u4e3b\u8981\u64cd\u4f5c');
    assert.equal(descendants(otherRow).filter(node => node.type === 'Button').length, 2);
  }
  const done = render({ item: { ...props.item, download: { status: 'completed', id: 'server-id' } } });
  assert.equal(done.filter(node => node.type === 'MenuItem').length, 3);
  assert.match(done.find(node => node.type === 'Check').props.className, /text-emerald-400/);
});

test('Vimeo details require explicit confirmation and default to anonymous', () => {
  const { CleanCard } = cardHarness();
  const calls = [];
  const render = () => descendants(CleanCard({ item: { ...fixture, source: 'vimeo' }, folders: [], actions: { download: (...args) => calls.push(args) } }));
  const button = label => render().find(node => node.type === 'Button' && words(node) === label);
  button('登录下载选项').props.onClick();
  for (const browser of ['none', 'chrome', 'edge', 'firefox']) {
    const choice = render().find(node => node.type === 'Choice' && node.props.label === '本次下载登录来源');
    assert.equal(choice.props.value, 'none');
    choice.props.onChange(browser);
    const count = calls.length;
    button('确认并下载').props.onClick();
    assert.equal(calls.length, count + 1);
    assert.equal(calls.at(-1)[1].browser_cookies, browser === 'none' ? null : browser);
  }
});

test('card action row owns layout projection and both menu types preserve document scrolling', () => {
  const { CleanCard } = cardHarness();
  for (const task of [undefined, { id: 'done', status: 'completed' }]) {
    const tree = CleanCard({ library: true, item: { ...fixture, source: 'bilibili' }, task, actions: {} });
    const row = descendants(tree).find(node => node.props?.['aria-label'] === '主要操作');
    assert.equal(row.type, 'MotionDiv');
    assert.equal(row.props.layoutRoot, true);
    const nodes = descendants(row);
    assert.ok(!nodes.some(node => node.type === 'MotionConfig' && node.props.reducedMotion === 'always'));
    const menu = nodes.find(node => node.type === 'MenuRoot');
    assert.equal(menu.props.modal, false);
    assert.ok(nodes.some(node => node.type === 'MenuTrigger' && node.props.children.props['aria-label'] ===
      (task ? '已下载视频操作' : '浏览器登录下载选项')));
  }
});

test('every clean visual component import resolves to existing installed ui source', () => {
  let count = 0;
  for (const name of files) for (const match of read(`clean/${name}`).matchAll(/from ['"]\.\.\/components\/ui\/([^'"]+)['"]/g)) {
    assert.ok(existsSync(new URL(`components/ui/${match[1]}.tsx`, root))); count++;
  }
  assert.ok(count >= 20);
});
test('clean and legacy entrypoints isolate style imports and preserve old App', () => {
  const main = read('main.tsx');
  assert.match(main, /URLSearchParams.*get\('ui'\) \?\? 'clean'\) === 'clean'/);
  assert.match(main, /import\('\.\/clean\/entry'\)/); assert.match(main, /import\('\.\/legacy-entry'\)/);
  assert.deepEqual([...main.matchAll(/^import ['"]([^'"]+)['"]/gm)].map(match => match[1]), ['./cult-tailwind.css']);
  assert.doesNotMatch(read('clean/entry.tsx'), /\.css/);
  assert.match(read('legacy-entry.tsx'), /<App\s*\/>/);
});
test('filters preserve the full keyed card tree and cannot initiate API reads', () => {
  const library = read('clean/CleanLibrary.tsx'); const app = read('clean/CleanApp.tsx');
  assert.match(library, /gallery\.map\(item => <div key=\{item.id\} hidden=\{!matchesFilters\(item, filters\)\}/);
  assert.doesNotMatch(library, /api\.(library|folders|tags)\(/);
  assert.match(app, /api\.library\(\{\}, controller.signal\)/);
  assert.doesNotMatch(app, /Promise\.all/);
  assert.match(app, /\}, \[revision\]\)/);
});
test('thumbnail failure keeps image mounted and retry restores same primary URL', () => {
  const card = read('clean/CleanCard.tsx');
  assert.match(card, /primary && <img/); assert.doesNotMatch(card, /hidden=|display\s*[:=]|Date\.now\(\)|\?retry/);
  assert.match(card, /image.current.src = primary/); assert.match(card, /safeThumbnailUrl/);
});
test('selection handlers ignore unchanged values and prevent focus scroll', () => {
  assert.match(read('clean/CleanControls.tsx'), /next !== value/);
  assert.match(read('clean/CleanControls.tsx'), /focus\(\{ preventScroll: true \}\); return false/);
  const library = read('clean/CleanLibrary.tsx');
  assert.match(library, /Object.entries\(patch\).every/); assert.match(library, /useLayoutEffect/);
  assert.doesNotMatch(library, /href=|scrollIntoView/);
});
test('filter matching and scroll correction run the actual application helper', () => {
  const code = transformSync(read('clean/filtering.ts'), { loader: 'ts', format: 'cjs' }).code;
  const calls = []; const context = { module: { exports: {} }, window: { scrollY: 1200, scrollTo: options => calls.push(options) } };
  vm.runInNewContext(code, context);
  const { matchesFilters, restoreFilterContext } = context.module.exports;
  const item = { source: 'youtube', title: '中文 Lens', author: 'A', notes: '研究', tags: ['色彩'], folder_id: 7 };
  const filter = { source: 'all', folder: 'all', tag: '', query: '' };
  assert.equal(matchesFilters(item, filter), true);
  assert.equal(matchesFilters(item, { ...filter, source: 'vimeo' }), false);
  assert.equal(matchesFilters(item, { ...filter, folder: '7', query: 'lens', tag: '色彩' }), true);
  assert.equal(matchesFilters(item, { ...filter, folder: 'unclassified' }), false);
  restoreFilterContext({ getBoundingClientRect: () => ({ top: -800 }) }, 1200);
  assert.equal(calls[0].top, 376);
  restoreFilterContext({ getBoundingClientRect: () => ({ top: -800 }) }, 100);
  assert.equal(calls[1].top, 100);
});
test('all business mutations route through existing API with original ids', () => {
  const library = read('clean/CleanLibrary.tsx');
  for (const method of ['resolveBookmark', 'updateBookmark', 'deleteBookmark', 'createFolder', 'updateFolder', 'deleteFolder']) assert.ok(library.includes(`api.${method}(`));
  assert.match(library, /api.updateBookmark\(dialog.item.id/); assert.match(library, /api.deleteFolder\(dialog.folder.id\)/);
  const app = read('clean/CleanApp.tsx');
  for (const method of ['download', 'openDownload', 'analyze']) assert.ok(app.includes(`api.${method}(`));
  assert.match(read('clean/CleanDiscover.tsx'), /api.saveBookmark\(item\)/);
  assert.match(read('clean/CleanSettings.tsx'), /api.updateSettings\(patch\)/);
});

test('removal only lists present assets and makes video deletion opt-in', () => {
  const text = read('clean/CleanLibrary.tsx');
  const source = text.slice(text.indexOf('function removalMessage'), text.indexOf('export function CleanLibrary'));
  const context = { React: require('react'), storageSize: n => n + ' B' };
  vm.runInNewContext(transformSync(source, { loader: 'tsx' }).code, context);
  assert.equal(words(context.removalMessage({reports: 3, images: 2, cache_bytes: 56})), '保留 3 份研究报告和 2 张配图（含封面）。清理约 56 B 冗余分析缓存。');
  assert.equal(words(context.removalMessage({cache_bytes: 56})), '清理约 56 B 冗余分析缓存。');
  assert.equal(words(context.removalMessage({})), '');
  assert.match(text, /removeFile: false/);
  assert.match(text, /dialog.removeFile \? dialog.usage.video\?\.token : undefined/);
});

test('report deletion warns only for the final report of a removed bookmark', () => {
  const text = read('clean/CleanReports.tsx');
  const source = text.slice(text.indexOf('function reportDeletionMessage'), text.indexOf('export function matchTranscriptSegment'));
  const context = { React: require('react') };
  vm.runInNewContext(transformSync(source, { loader: 'tsx' }).code, context);
  const message = (...args) => words(context.reportDeletionMessage(...args));
  assert.match(message(false, 1), /视频收藏和可复用的分析缓存/);
  assert.match(message(true, 3), /保留其余 2 份报告及其配图/);
  assert.match(message(true, 1), /已移出收藏.*最后一份报告.*清理剩余分析数据/);
});

test('repeated resolve while pending replaces one bookmark without invalidating the library', async () => {
  const calls = [], replacements = [], refreshes = [];
  let finish;
  const response = new Promise(resolve => { finish = resolve; });
  const libraryCode = transformSync(read('clean/CleanLibrary.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code;
  const context = { module: { exports: {} }, require: name => {
    if (name === 'react/jsx-runtime') return require(name);
    if (name === 'react') return { useRef: current => ({ current }), useState: value => [value, () => {}], useLayoutEffect() {}, useImperativeHandle() {} };
    if (name === '../api') return { api: { resolveBookmark: id => { calls.push(id); return response; } } };
    if (name === '../librarySort') return { sortBookmarks: items => items };
    if (name === './filtering') return { matchesFilters: () => true };
    if (name === '../taskPresentation') return { taskForUrl: () => undefined };
    if (name === './CleanControls') return { providers: [] };
    return new Proxy({}, { get: (_, key) => String(key) });
  } };
  vm.runInNewContext(libraryCode, context);
  const tree = context.module.exports.CleanLibrary({
    items: [fixture, { ...fixture, id: 8 }], folders: [], tags: [], tasks: [], actions: {},
    replaceItem: item => replacements.push(item), changed: () => refreshes.push(true), notify() {},
  });
  const target = descendants(tree).find(node => node.type === 'CleanCard' && node.props.item.id === 8);
  target.props.onResolve();
  target.props.onResolve();
  const updated = { ...fixture, id: 8, author: 'Updated' };
  finish({ item: updated });
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls, [8]);
  assert.deepEqual(replacements, [updated]);
  assert.deepEqual(refreshes, []);
});

 test('library visual hierarchy preserves analysis/delete callbacks and restrained card components', () => {
  const { CleanCard } = cardHarness(); const calls = [];
  const props = { item: fixture, folders: [], actions: { analyze: item => calls.push(item.id) }, onDelete: () => calls.push('delete') };
  const nodes = descendants(CleanCard({ ...props, library: true }));
  const badge = nodes.find(node => node.type === 'Badge'); assert.equal(words(badge), 'YouTube');
  const analyze = nodes.find(node => node.type === 'Button' && descendants(node).some(child => child.type === 'Sparkles'));
  assert.ok(analyze); analyze.props.onClick();
  const remove = nodes.find(node => node.props?.title === '\u79fb\u9664\u6536\u85cf');
  assert.match(remove.props.className, /text-destructive/); remove.props.onClick(); assert.deepEqual(calls, [7, 'delete']);
  const discover = descendants(CleanCard(props));
  assert.ok(discover.some(node => node.type === 'Badge' && words(node) === 'YouTube'));
  assert.equal(discover.filter(node => node.type === 'HaloButton').length, 0);
  assert.equal(discover.filter(node => node.type === 'HaloBadge').length, 0);
});

test('card folder layout is opt-in and passes sizing and accessible single-line labels to installed slots', () => {
  const code = transformSync(read('clean/CleanControls.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code;
  const context = { module: { exports: {} }, require: name => name === 'react' ? { ...require(name), useRef: () => ({ current: null }) } : name === 'react/jsx-runtime' ? require(name) : new Proxy({}, { get: (_, key) => String(key) }) };
  vm.runInNewContext(code, context);
  const { Choice, FolderChoice } = context.module.exports;
  const folder = FolderChoice({ folders: [{ id: 9, name: '????????'.repeat(10) }], value: null, onChange() {}, cardLayout: true });
  const nodes = descendants(Choice(folder.props));
  assert.match(nodes.find(node => node.type === 'HaloSelect').props.className, /w-full/);
  assert.match(nodes.find(node => node.type === 'HaloSelectTrigger').props.className, /w-full min-w-0/);
  assert.equal(nodes.find(node => node.type === 'HaloSelectTrigger').props.title, '\u672a\u5206\u7c7b');
  assert.match(nodes.find(node => node.type === 'HaloSelectContent').props.className, /min-w-52.*available-width/);
  for (const item of nodes.filter(node => node.type === 'HaloSelectItem')) {
    const identity = item.props.children;
    assert.equal(identity.type, 'FolderIdentity');
    const label = identity.props.folder?.name ?? identity.props.fallback;
    assert.equal(item.props.title, label);
    assert.equal(item.props['aria-label'], label);
  }
  const defaults = descendants(Choice({ ...folder.props, cardLayout: undefined }));
  assert.equal(defaults.find(node => node.type === 'HaloSelect').props.className, undefined);
  assert.equal(defaults.find(node => node.type === 'HaloSelectContent').props.className, undefined);
});

test('discover and library render the same track progress and processing state', () => {
  const { CleanCard } = cardHarness();
  for (const task of [
    { status: 'running', phase: 'downloading', percent: 24.5, is_estimate: true },
    { status: 'running', phase: 'merging', percent: 100 },
    { status: 'queued', percent: 100 },
  ]) {
    const progress = library => descendants(CleanCard({ library, item: fixture, folders: [], actions: {}, task }))
      .find(node => node.type === 'HaloProgress').props;
    assert.deepEqual(progress(false), progress(true));
  }
});

test('report usage preserves totals and only identifies reasoning from explicit fields', () => {
  const text = read('clean/CleanReports.tsx');
  const source = text.slice(text.indexOf('function formatTokenCount'), text.indexOf('function ReaderPrefsBar'));
  const context = {};
  vm.runInNewContext(transformSync(source, { loader: 'ts' }).code, context);
  const summary = context.formatUsageSummary;
  const usage = { total_tokens: 51117, prompt_tokens: 37090, completion_tokens: 4393 };
  assert.equal(summary(usage), '总计 51,117 · 输入 37,090 · 输出 4,393');
  assert.equal(summary({ total_tokens: 10 }), '总计 10');
  assert.equal(summary({ reasoning_tokens: 3 }), '思考 3（计入口径未注明）');
  assert.equal(summary({}), null);
  for (const included of [false, true]) {
    const result = summary({ ...usage, reasoning_tokens: 500, reasoning_in_output: included });
    assert.ok(result.startsWith('总计 51,117 · '));
    assert.ok(result.endsWith(included ? '思考 500（已计入输出）' : '思考 500（未计入输出）'));
  }
});

test('report reader and report index remove demo placeholders and stay safe against raw HTML', () => {
  const reports = read('clean/CleanReports.tsx');
  const analyzeDialog = read('clean/CleanAnalyzeDialog.tsx');
  assert.doesNotMatch(reports, /DEMO_REPORTS|SampleFrame|UI 演示/);
  assert.doesNotMatch(analyzeDialog, /demoReports|UI 设计推演示例报告/);
  assert.match(reports, /node\?\.focus\(\{ preventScroll: true \}\)/);
  assert.doesNotMatch(reports, /dangerouslySetInnerHTML/);
});

test('folder identity safely renders all persistent icon/color pairs and unknown legacy values', () => {
  function loadSource(path, imports) {
    const code = transformSync(read(path), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code;
    const context = { module: { exports: {} }, require: name => imports[name] ?? require(name) };
    vm.runInNewContext(code, context);
    return context.module.exports;
  }
  const palette = loadSource('folderPalette.ts', {});
  const { FolderIdentity } = loadSource('clean/FolderIdentity.tsx', { '../folderPalette': palette });
  const glyphs = new Set();
  for (const [icon] of palette.folderIcons) {
    for (const [color] of palette.folderColors) {
      const identity = FolderIdentity({ folder: { name: '资料', icon, color } });
      const glyph = identity.props.children[0];
      assert.equal(glyph.props['data-color'], color);
      assert.equal(words(identity), '资料');
      glyphs.add(glyph.type);
    }
  }
  assert.equal(glyphs.size, 8);
  const legacy = FolderIdentity({ folder: { name: '旧数据', icon: 'unknown', color: 'unknown' } });
  assert.equal(legacy.props.children[0].type, require('lucide-react').Folder);
  assert.equal(legacy.props.children[0].props['data-color'], 'cyan');
  const empty = FolderIdentity({});
  assert.equal(words(empty), '未分类');
  assert.equal(empty.props.children[0].props['data-color'], undefined);
});


test('library card highlights as a group and tag filtering never dispatches download', () => {
  const { CleanCard } = cardHarness();
  const events = [];
  const tree = CleanCard({ library: true, item: fixture, folders: [],
    actions: { download: () => events.push('download') }, onTag: tag => events.push(tag) });
  assert.equal(tree.type, 'MediaCard');
  assert.equal(tree.props.onClick, undefined);
  const chip = descendants(tree).find(node => node.type === 'TagChip');
  chip.props.onClick();
  assert.deepEqual(events, ['tag']);
});

test('library card Decision 1A highlights existing report count on bottom-right action and opens latest report', () => {
  const { CleanCard } = cardHarness();
  const opened = [];
  const analyzed = [];
  const withReports = CleanCard({
    library: true,
    item: { ...fixture, report_count: 2, latest_report_id: 42 },
    folders: [],
    actions: { analyze: item => analyzed.push(item.id) },
    onOpenReport: id => opened.push(id),
  });
  const nodes = descendants(withReports);
  assert.ok(!nodes.some(node => node.props?.className?.includes('clean-card-report-link')));
  const reportBtn = nodes.find(node => node.type === 'Button' && words(node).includes('已有 2 份报告'));
  assert.ok(reportBtn);
  assert.match(reportBtn.props.className, /clean-report-ready-btn/);
  reportBtn.props.onClick();
  assert.deepEqual(opened, ['r-42']);
  assert.deepEqual(analyzed, []);
});

test('formatTime converts UTC ISO strings into local timezone consistently', () => {
  const code = transformSync(read('clean/formatTime.ts'), { loader: 'ts', format: 'cjs' }).code;
  const context = { module: { exports: {} } };
  vm.runInNewContext(code, context);
  const { formatLocalShortTime, formatLocalFullTime } = context.module.exports;
  const iso = '2026-12-05T18:30:05+00:00';
  const expected = new Date(iso);
  const p = v => String(v).padStart(2, '0');
  const expectedShort = `${p(expected.getMonth() + 1)}-${p(expected.getDate())} ${p(expected.getHours())}:${p(expected.getMinutes())}`;
  const expectedFull = `${expected.getFullYear()}-${p(expected.getMonth() + 1)}-${p(expected.getDate())} ${p(expected.getHours())}:${p(expected.getMinutes())}:${p(expected.getSeconds())}`;
  assert.equal(formatLocalShortTime(iso), expectedShort);
  assert.equal(formatLocalFullTime(iso), expectedFull);
  // Naive UTC without Z suffix matches explicit UTC
  assert.equal(formatLocalShortTime('2026-12-05T18:30:05'), expectedShort);
});

test('interleaveChapterFigures inserts figures beneath first citing paragraph, defers headings and appends uncited frames', () => {
  const code = transformSync(read('clean/reportFigures.ts'), { loader: 'ts', format: 'cjs' }).code;
  const context = { module: { exports: {} } };
  vm.runInNewContext(code, context);
  const { interleaveChapterFigures } = context.module.exports;
  const frames = [1, 2, 3, 4].map(figureNo => ({ figureNo }));
  const md = [
    '### 空间调度（见图 1）',
    '开场通过冷暖光比建立几何参照系。',
    '```js',
    '// 图 4 in code fence must not trigger early insertion',
    '```',
    '进入中段后，对比 **图 2（00:17）** 与 **图 3** 可以看到景别骤然收紧。',
    '结尾再次回望图 1 的构图支点。',
  ].join('\n\n');
  const segments = interleaveChapterFigures(md, frames);
  assert.deepEqual(
    Array.from(segments, seg => seg.kind === 'figures' ? ['figures', Array.from(seg.frames, f => f.figureNo)] : ['markdown']),
    [
      ['markdown'],
      ['figures', [1]],
      ['markdown'],
      ['figures', [2, 3]],
      ['markdown'],
      ['figures', [4]],
    ],
  );
  assert.match(segments[0].text, /### 空间调度/);
  assert.match(segments[0].text, /几何参照系/);
  assert.match(segments[2].text, /```js/);
});

test('buildReportGroups groups multi-version reports by bookmark, orders latest first, and auto-selects search-matched history', () => {
  const code = transformSync(read('clean/reportGrouping.ts'), { loader: 'ts', format: 'cjs' }).code;
  const context = { module: { exports: {} } };
  vm.runInNewContext(code, context);
  const { buildReportGroups, computeVersionMap } = context.module.exports;
  const reports = [
    { id: 1, bookmark_id: 10, bookmark_title: 'Opus 50', title: '初版视觉拆解', category: '动态图形', model: 'MiniMax-M4', provider_name: 'MiniMax', abstract: '网格与脉冲', created_at: '2026-12-08T10:00:00Z' },
    { id: 2, bookmark_id: 10, bookmark_title: 'Opus 50', title: '二版节奏分析', category: '动态图形', model: 'models/gemini-4-carbon', provider_name: 'Google Gemini', abstract: '原生视频流分析', created_at: '2026-12-09T12:00:00Z' },
    { id: 3, bookmark_id: 20, bookmark_title: 'Octane 材质', title: 'Octane 节点复盘', category: '技术管线', model: 'gpt-6.2-astra', provider_name: 'OpenAI', abstract: '金属粗糙度', created_at: '2026-12-09T09:00:00Z' },
  ];
  const vMap = computeVersionMap(reports);
  assert.deepEqual({ ...vMap.get(1) }, { version: 1, total: 2 });
  assert.deepEqual({ ...vMap.get(2) }, { version: 2, total: 2 });
  assert.deepEqual({ ...vMap.get(3) }, { version: 1, total: 1 });

  const allGroups = buildReportGroups(reports, '');
  assert.equal(allGroups.length, 2);
  assert.equal(allGroups[0].bookmarkId, 10);
  assert.equal(allGroups[0].defaultReportId, 2);
  assert.deepEqual(Array.from(allGroups[0].versions, v => [v.report.id, v.version]), [[2, 2], [1, 1]]);
  assert.equal(allGroups[1].bookmarkId, 20);

  const matchedHistory = buildReportGroups(reports, 'MiniMax');
  assert.equal(matchedHistory.length, 1);
  assert.equal(matchedHistory[0].bookmarkId, 10);
  assert.equal(matchedHistory[0].defaultReportId, 1);
  assert.deepEqual(Array.from(matchedHistory[0].matchedIds), [1]);
  assert.equal(matchedHistory[0].versions.length, 2);

  // M6 server FTS5 body match promotes an older version even when summary fields do not contain the keyword.
  const matchedBody = buildReportGroups(reports, '仅在正文中出现的术语', new Set([1]));
  assert.equal(matchedBody.length, 1);
  assert.equal(matchedBody[0].defaultReportId, 1);
});

test('exportReportFile sanitizes filenames, honors native Save As picker cancellation, and writes blob on confirmation', async () => {
  const code = transformSync(read('clean/reportExport.ts'), { loader: 'ts', format: 'cjs' }).code;
  let fetchCalls = 0;
  let written = null;
  let pickerMode = 'cancel';
  const context = {
    module: { exports: {} },
    DOMException,
    URL,
    fetch: async url => {
      fetchCalls++;
      return { ok: true, status: 200, blob: async () => new Blob([`payload:${url}`]) };
    },
    window: {
      setTimeout,
      showSaveFilePicker: async opts => {
        if (pickerMode === 'cancel') throw new DOMException('cancelled', 'AbortError');
        return {
          name: opts.suggestedName,
          createWritable: async () => ({
            write: async blob => { written = await blob.text(); },
            close: async () => {},
          }),
        };
      },
    },
    require: name => {
      if (name === '../api') {
        return {
          ApiError: class ApiError extends Error {},
          api: { reportExportUrl: (id, fmt, tr) => `/api/reports/${id}/export?format=${fmt}&include_transcript=${tr ? 1 : 0}` },
        };
      }
      return {};
    },
  };
  vm.runInNewContext(code, context);
  const { safeExportFilename, exportReportFile } = context.module.exports;
  assert.equal(safeExportFilename('镜头/光影:拆解*?', 12, 'pdf'), '镜头 光影 拆解-r12.pdf');
  assert.equal(safeExportFilename('报告', 5, 'md_zip'), '报告-r5.zip');

  const cancelled = await exportReportFile({ id: 12, title: '测试报告' }, 'pdf');
  assert.equal(cancelled.saved, false);
  assert.equal(cancelled.cancelled, true);
  assert.equal(fetchCalls, 0);

  pickerMode = 'save';
  const saved = await exportReportFile({ id: 12, title: '测试报告' }, 'md_zip');
  assert.equal(saved.saved, true);
  assert.equal(saved.method, 'picker');
  assert.equal(fetchCalls, 1);
  assert.equal(written, 'payload:/api/reports/12/export?format=md_zip&include_transcript=1');
});

test('library card missing_download exposes relink and retry download actions without claiming downloaded', () => {
  const { CleanCard } = cardHarness();
  const relinks = [];
  const retries = [];
  const actions = {
    openDownload() { throw new Error('should not open missing file'); },
    relinkDownload: item => relinks.push(item),
    retryDownload: item => retries.push(item),
    analyze() {},
  };
  const missingItem = {
    ...fixture,
    downloaded: false,
    download: null,
    missing_download: {
      task_id: 'a'.repeat(32),
      files: ['Unique title - Entertainment.mp4'],
      directory: 'E:\\FrameTrace_Videos',
      completed_at: '2026-12-14T10:00:00+00:00',
    },
  };
  const tree = CleanCard({ library: true, item: missingItem, folders: [], actions });
  assert.match(words(tree), /文件已移走/);
  const menu = descendants(tree).filter(node => node.type === 'MenuItem');
  assert.equal(menu.length, 2);
  menu.forEach(node => node.props.onSelect());
  assert.equal(relinks.length, 1);
  assert.equal(relinks[0].id, fixture.id);
  assert.equal(retries.length, 1);
  assert.equal(retries[0].id, fixture.id);
});

test('snapshot transcript hits select the exact or nearest line, including adjacent seconds', () => {
  const text = read('clean/CleanReports.tsx');
  const source = text.slice(text.indexOf('function matchTranscriptSegment'), text.indexOf('export function CleanReports'));
  const context = {};
  vm.runInNewContext(transformSync(source, { loader: 'ts' }).code, context);
  const rows = [{ id: 1, start_seconds: 0 }, { id: 2, start_seconds: 1 }];
  const match = context.matchTranscriptSegment;
  assert.equal(match(rows, null, 1), rows[1]);
  assert.equal(match(rows, null, 0.8), rows[1]);
  assert.equal(match(rows, 2, 0), rows[1]);
  assert.equal(match(rows, 9, 0), rows[0]);
  assert.equal(match(rows, null, 20), undefined);
});

test('analysis dock maps backend streaming phase names and Clean CSS scopes user-select safely', () => {
  const dock = read('clean/CleanAnalysisDock.tsx');
  const source = dock.slice(dock.indexOf('function phaseLabel'), dock.indexOf('type AnalysisDockProps'));
  const context = {};
  vm.runInNewContext(transformSync(source, { loader: 'ts' }).code, context);
  const label = context.phaseLabel;
  assert.equal(label({ status: 'running', phase: 'preprocessing' }), '镜头切分与关键帧抽样');
  assert.equal(label({ status: 'running', phase: 'transcribing' }), '本地语音 / 歌词转录');
  assert.equal(label({ status: 'running', phase: 'synthesizing' }), '主模型撰写研究报告');
  assert.equal(label({ status: 'running', phase: 'vision' }), '视觉模型读取画面');
  const css = read('cult-tailwind.css');
  assert.match(css, /\.clean-shell,\s*\.clean-dialog\s*\{\s*-webkit-user-select:\s*none;\s*user-select:\s*none;/);
  assert.match(css, /\.clean-paper[\s\S]*user-select:\s*text;/);
});

test('local AI and pipeline poll loops self-reschedule independent of percent or message changes', () => {
  const settings = read('clean/CleanSettings.tsx');
  assert.match(settings, /const activeTaskId = activeTask\?\.id \?\? null;/);
  assert.match(settings, /if \(!cancelled\) timer = window\.setTimeout\(\(\) => \{ void poll\(\); \}, 900\);/);
  assert.match(settings, /\}, \[activeTaskId\]\);/);
  assert.doesNotMatch(settings, /activeTask\?\.percent/);

  const app = read('clean/CleanApp.tsx');
  assert.match(app, /const hasRunningPipelines = runningPipelines\.length > 0;/);
  assert.match(app, /const seq = \+\+pipelinePollSeq\.current;/);
  assert.match(app, /if \(seq === pipelinePollSeq\.current\)/);
  assert.match(app, /if \(!cancelled && keepPolling\) timer = window\.setTimeout\(\(\) => \{ void poll\(\); \}, 900\);/);
  assert.match(app, /\}, \[hasRunningPipelines\]\);/);
  assert.doesNotMatch(app, /const runningSignature =/);
});
