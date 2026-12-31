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
const apiContext = { module: { exports: {} } };
vm.runInNewContext(transformSync(read('api.ts'), { loader: 'ts', format: 'cjs' }).code, apiContext);
const { ApiError } = apiContext.module.exports;
// Exercise the real translation store with isolated browser storage.
function languageHarness(saveLanguage) {
  const storage = new Map();
  function load() {
    const analysis = { module: { exports: {} } };
    vm.runInNewContext(transformSync(read('clean/analysisMessages.ts'), { loader: 'ts', format: 'cjs' }).code, analysis);
    const context = {
      module: { exports: {} }, window: { localStorage: { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value), removeItem: key => storage.delete(key) } },
      require: name => name === '../api' ? { ...apiContext.module.exports, api: { saveLanguage } } : name === './analysisMessages' ? analysis.module.exports : name === 'react' ? { useSyncExternalStore: (_, snapshot) => snapshot() } : require(name),
    };
    vm.runInNewContext(transformSync(read('clean/i18n.ts'), { loader: 'ts', format: 'cjs' }).code, context);
    return context.module.exports;
  }
  return { load, storage };
}
const language = languageHarness().load();
test('language survives reload and renders the same discovery result without changing content', () => {
  const store = languageHarness();
  const zh = store.load();
  assert.equal(zh.useLanguage(), 'zh');
  zh.setLanguage('en');
  const en = store.load();
  assert.equal(en.useLanguage(), 'en');
  en.setLanguage('invalid');
  const input = { source: 'x', title: '光影习作', notes: '保留这段笔记', verified: false };
  const result = { status: 'unverified', error_code: 'timed_out', items: [input], message: '解析超时，请稍后重试。' };
  assert.match(en.discoveryMessage(result), /too long.*bookmark.*download/i);
  assert.doesNotMatch(en.discoveryMessage({ ...result, can_download: false }), /try downloading/i);
  assert.match(en.discoveryMessage({ ...result, status: 'resolved', can_download: false }), /tools are unavailable/i);
  assert.equal(en.videoTitle(input), '光影习作');
  assert.equal(en.videoTitle({ ...input, title: '待核实的 X / Twitter 链接' }), 'Unverified X / Twitter link');
  for (const [code, expected] of Object.entries({
    images_only: /only images/, text_only: /text-only/, invalid_media_index: /position/,
    deleted: /deleted/, login_required: /sign-in/, protected_account: /protected/, restricted: /restricted/,
    quoted_video: /quoted post/,
  })) {
    const message = en.discoveryMessage({ status: 'unavailable', error_code: code, items: [], message: '未核实' });
    assert.match(message, expected);
    assert.doesNotMatch(message, /bookmark|download/i);
  }
  en.setLanguage('zh');
  assert.equal(store.load().discoveryMessage(result), result.message);
  assert.equal(input.notes, '保留这段笔记');
  assert.match(read('clean/CleanApp.tsx'), /clean-rail-footer[\s\S]*语言 \/ Language/);
});
test('system default stays automatic until a deliberate selection (including the active option)', async () => {
  const sent = [];
  const { load, storage } = languageHarness(async patch => { sent.push({ ...patch }); });
  for (const language of ['en', 'zh']) {
    const view = load();
    await view.initializeLanguage({ system_language: language, settings: {} });
    assert.equal(view.useLanguage(), language);
    assert.equal(storage.size, 0);
  }
  assert.deepEqual(sent, []);
  const view = load();
  await view.initializeLanguage({ system_language: 'en', settings: {} });
  await view.setLanguage('en');
  assert.deepEqual(sent, [{ language: 'en' }]);
  assert.ok(!storage.has('ft_language'));
  assert.match(read('clean/CleanApp.tsx'), /ariaLabel="语言 \/ Language"[^>]*allowReselect/);
});

test('1.2.0 imports only valid choices once and never replaces the workspace setting', async () => {
  for (const old of ['zh', 'en', 'xx']) {
    const sent = [];
    const { load, storage } = languageHarness(async patch => {
      sent.push({ ...patch });
      return { settings: { language: patch.migrate_language } };
    });
    storage.set('ft_language', old);
    const view = load();
    const initial = { system_language: old === 'en' ? 'zh' : 'en', settings: {} };
    await view.initializeLanguage(initial);
    await view.initializeLanguage(initial);
    assert.equal(view.useLanguage(), old === 'zh' ? 'zh' : 'en');
    assert.deepEqual(sent, old === 'xx' ? [] : [{ migrate_language: old }]);
    if (old !== 'xx') assert.ok(!storage.has('ft_language'));
    storage.set('ft_language', 'zh');
    const anotherPort = load();
    await anotherPort.initializeLanguage({ system_language: 'zh', settings: { language: 'en' } });
    assert.equal(anotherPort.useLanguage(), 'en');
    assert.ok(!storage.has('ft_language'));
    assert.equal(sent.length, old === 'xx' ? 0 : 1);
  }
});

test('late imports never roll back a click, failed imports keep the old selection for retry', async () => {
  let release;
  const { load, storage } = languageHarness(async patch => {
    if (patch.migrate_language) return new Promise(resolve => { release = resolve; });
  });
  storage.set('ft_language', 'en');
  const view = load();
  const pending = view.initializeLanguage({ system_language: 'zh', settings: {} });
  assert.equal(view.useLanguage(), 'en');
  await view.setLanguage('zh');
  release({ settings: { language: 'en' } });
  await pending;
  assert.equal(view.useLanguage(), 'zh');
  const failed = languageHarness(async () => { throw Error('read-only'); });
  failed.storage.set('ft_language', 'en');
  const retry = failed.load();
  await assert.rejects(retry.initializeLanguage({ system_language: 'zh', settings: {} }), /read-only/);
  assert.equal(failed.storage.get('ft_language'), 'en');
  assert.equal(retry.useLanguage(), 'en');
});

test('a choice made during a settings read retry beats a stale GET', async () => {
  const writes = [];
  const { load, storage } = languageHarness(async patch => { writes.push({ ...patch }); });
  const view = load();
  await view.initializeLanguage(null);
  await view.setLanguage('en');
  await view.initializeLanguage({ system_language: 'zh', settings: { language: 'zh' } });
  assert.equal(view.useLanguage(), 'en');
  assert.deepEqual(writes, [{ language: 'en' }]);
  assert.ok(!storage.has('ft_language'));
});

test('rapid language clicks are committed in order, failed changes restore the last saved value', async () => {
  let release;
  const sent = [];
  const { load } = languageHarness(async patch => {
    sent.push(patch.language);
    if (sent.length === 1) return new Promise(resolve => { release = resolve; });
    if (sent.length === 3) throw Error('write denied');
  });
  const view = load();
  await view.initializeLanguage({ system_language: 'zh', settings: { language: 'en' } });
  const first = view.setLanguage('zh');
  const latest = view.setLanguage('en');
  await Promise.resolve();
  assert.equal(view.useLanguage(), 'en');
  assert.deepEqual(sent, ['zh']);
  release();
  await Promise.all([first, latest]);
  assert.deepEqual(sent, ['zh', 'en']);
  await assert.rejects(view.setLanguage('zh'), /write denied/);
  assert.equal(view.useLanguage(), 'en');
});

test('analysis submits the current UI language independently of speech, reuse and skipped transcription', async () => {
  const view = languageHarness(async () => {}).load();
  await view.initializeLanguage({ system_language: 'en', settings: {} });
  const dialog = read('clean/CleanAnalyzeDialog.tsx');
  const source = dialog.slice(dialog.indexOf('async function handleSubmit'), dialog.indexOf('async function handleCancel'));
  const { code } = transformSync(source, { loader: 'tsx' });
  const sent = [];
  async function submit(transcribeLanguage, transcribeMode = 'speech', hasLocalAssets = false) {
    const form = {
      language: view.useLanguage(), bookmark: { id: 7 }, selectedProvider: { id: 'fixture' }, effectiveModelId: 'model',
      submitting: false, formLocked: false, setSubmitting() {}, template: 'auto', resolvedVisionMode: 'auto',
      temperature: '0.3', thinkingActive: false, reasoningEffort: 'off', maxTokens: 'auto', MAX_TIER_FRAMES: 64,
      detector: 'auto', requestedInterval: 10, requestedWidth: 1280, showVisionEyePicker: false, webSearch: false,
      hasLocalAssets, editingLocalAssets: false, forcePreprocess: false, forceTranscribe: false,
      transcribeLanguage, transcribeMode, promptFocus: '', onStart: (_, payload) => sent.push(payload),
      uiError: error => error, notify: error => { throw error; },
    };
    vm.runInNewContext(code, form);
    await form.handleSubmit({ preventDefault() {} });
  }
  await submit('zh');
  await view.setLanguage('zh');
  await submit('en');
  await submit('en', 'speech', true);
  await view.setLanguage('en');
  await submit('zh', 'none');
  assert.deepEqual(sent.map(p => [p.report_language, p.transcribe_mode, p.transcribe_language]), [
    ['en', 'speech', 'zh'], ['zh', 'speech', 'en'], ['zh', 'auto', undefined], ['en', 'none', undefined],
  ]);
});

test('local AI setup messages follow language switches without rewriting paths or diagnostics', async () => {
  const ui = languageHarness().load();
  const en = '步骤 1/4：Create the local AI environment (tools/analysis/.venv) ...';
  const zh = '步骤 1/4：创建本地 AI 镜头切分与语音转录虚拟环境 (tools/analysis/.venv) ...';
  const detail = 'OSError: D:/素材库/工具/python.exe';
  const failed = '初始化未完成（退出码 -1）：' + detail;
  const zhRetry = '初始化未完成（退出码 2）：请检查网络连接后，在安装目录运行 setup-local-ai.cmd 补装。';
  const macRetry = '初始化未完成（退出码 1）：Reinstall local AI from the menu bar.';
  assert.equal(ui.localizedMessage(macRetry), '初始化未完成（退出码 1）：请从菜单栏重新安装本地 AI。');
  assert.equal(ui.localizedMessage('初始化未完成（退出码 1）：退出码 1'), '初始化未完成（退出码 1）');
  assert.equal(ui.localizedMessage(en), zh);
  await ui.setLanguage('en');
  for (const step of [zh, en]) {
    assert.equal(ui.localizedMessage(step), 'Step 1/4 · Create the local AI environment (tools/analysis/.venv) ...');
  }
  assert.equal(ui.localizedMessage('步骤 2/4：升级虚拟环境 pip'), 'Step 2/4 · Update pip in the virtual environment');
  assert.equal(ui.localizedMessage('步骤 3/5：修复人声分离的 audioread 音频读取组件 ...'),
    'Step 3/5 · Repair audioread for vocal separation ...');
  assert.equal(ui.localizedMessage('步骤 3/4：Installing D:/素材库/torch'), 'Step 3/4 · Installing D:/素材库/torch');
  assert.equal(ui.localizedMessage(zhRetry),
    'Local AI setup failed (exit code 2): Check your network connection and run setup-local-ai.cmd in the installation directory.');
  assert.equal(ui.localizedMessage(failed), 'Local AI setup failed (exit code -1): ' + detail);
  assert.equal(ui.localizedMessage('初始化未完成（退出码 1）：退出码 1'), 'Local AI setup failed (exit code 1)');
  assert.equal(ui.localizedMessage('初始化启动失败：' + detail), 'Could not start local AI setup: ' + detail);
  await ui.setLanguage('zh');
  assert.equal(ui.localizedMessage(en), zh);
  assert.equal(ui.localizedMessage(failed), failed);
  assert.equal(ui.localizedMessage('步骤 3/4：Installing D:/素材库/torch'), '步骤 3/4：Installing D:/素材库/torch');
  assert.equal(ui.localizedMessage('Install PyTorch'), 'Install PyTorch');
});

test('reader uses one intrinsic label column and keeps both full-width switches inside their cells', () => {
  const css = read('cult-tailwind.css');
  assert.match(css, /\.clean-outline-prefs-body\s*\{[^}]*grid-template-columns:\s*minmax\(2\.5rem,\s*max-content\)\s+minmax\(0,\s*1fr\)/);
  assert.match(css, /\.clean-reader-pref-row\s*\{[^}]*grid-column:\s*1\s*\/\s*-1;[^}]*grid-template-columns:\s*subgrid/);
  const controls = read('clean/CleanReports.tsx').split('function ReaderPrefsBar')[1].split('function ChapterFigureGroup')[0];
  assert.match(controls, /'字号', 'Text size'/);
  assert.match(controls, /'重点', 'Emphasis'/);
  assert.equal(controls.match(/fullWidth className="box-border"/g)?.length, 2);
});

test('existing notices and errors follow language changes without translating user data', () => {
  const ui = languageHarness().load();
  const notice = ui.msg('已将「你好」加入原视频。', 'Added “你好” to the video.');
  const errors = [
    ['invalid_input', '同名收藏夹已存在。', /folder.*already exists/i],
    ['invalid_input', '标题不能为空。', /title/i],
    ['invalid_input', '原片已变化或未找到，未移除收藏。请重新确认。', /original file/i],
    ['invalid_input', '同名模型配置已存在，请更换名称。', /provider.*already exists/i],
    ['download_unavailable', '已有 2 个下载任务正在运行，请稍后再试。', /two downloads/i],
    ['auth_failed', '接口拒绝访问。', /API key/i],
    ['pdf_timeout', '导出失败。', /timed out/i],
    ['export_failed', '导出失败 (503)', /export failed.*503/i],
    ['request_failed', '请求失败 (429)', /request failed.*429/i],
    ['tool_missing', '未检测到可用的 yt-dlp。', /setup-yt-dlp\.cmd/],
    ['images_only', '只有图片。', /only images/i],
  ].map(([code, message, match]) => [ui.uiError(new ApiError(message, 400, code)), match]);
  const saved = ui.uiError(new ApiError('短链', 422, 'unsupported_url', {error_code: 'short_link'}));
  assert.match(ui.localizedMessage(notice), /已将/);
  ui.setLanguage('en');
  for (const [pair, match] of errors) assert.match(ui.localizedMessage(pair), match);
  assert.match(ui.localizedMessage(saved), /short link/i);
  assert.equal(ui.localizedMessage(notice), 'Added “你好” to the video.');
  assert.equal(ui.localizedMessage('正在下载，完成后文件会保存到 D:/资料/测试。'), 'Downloading to D:/资料/测试');
  for (const space of ['', ' ', '  ']) assert.match(ui.localizedMessage('暂不支持此网站。请使用' + space + '受支持平台的公开视频链接。'), /Unsupported site/);
  assert.equal(ui.localizedMessage('用户内容不翻译'), '用户内容不翻译');
  assert.equal(ui.plural(1, 'image'), 'image');
  assert.equal(ui.plural(0, 'image'), 'images');
  assert.equal(ui.plural(2, 'match', 'matches'), 'matches');
  ui.setLanguage('zh');
  for (const [pair] of errors) assert.equal(ui.localizedMessage(pair), pair.zh);
  assert.match(ui.localizedMessage(notice), /已将/);
});
test('clean presentation restricts inline styles to virtual geometry and drag stacking, with no new palette or legacy adapters', () => {
  const existingTokens = {
    'CleanControls.tsx': ['rounded-[inherit]'],
    'CleanDiscover.tsx': ['bg-card', 'dark:bg-card'],
    'LibraryDragPanel.tsx': ['bg-card', 'bg-input', 'bg-primary', 'grid-cols-[6em_minmax(0,1fr)_5em]', '@xl:grid-cols-[1fr_auto]'],
    'VirtualLibraryGrid.tsx': ['bg-card'],
  };
  for (const name of files) {
    assert.match(name, /\.tsx?$/);
    const source = read(`clean/${name}`);
    // Only the windowed grid needs measured positions and the returning card's layer.
    const checkedStyles = name === 'VirtualLibraryGrid.tsx' ? source
      .replace('style={{ top, left, width: step - gap, minHeight: height }}', '')
      .replace("style={{ height: Math.max(0, count * (rowHeight + gap) - gap), overflowAnchor: 'none' }}", '')
      .replace(/node\.style\.zIndex = '(?:1)?';/g, '') : source;
    assert.doesNotMatch(checkedStyles, /<style\b|\bstyle\s*=|\.style\.|setProperty\(|HaloControls|@radix-ui\/themes|(?:styles|halo-theme|design-tokens|library|reports|settings)\.css/, name);
    // Card composition may use existing semantic tokens, never a new palette/effect.
    const layout = (name === 'CleanCard.tsx' ? source.replace(/(?:data-highlighted:bg-accent|bg-secondary|hover:bg-destructive\/10)/g, '') : source).replace(/\[&(?:>div|_button)\]:(?:h-full|w-full|min-h-0|px-2|py-0|size-full|box-border|p-0)/g, '');
    const checked = layout.replace(/className="([^"]*)"/g, (_, classes) =>
      `className="${classes.split(/\s+/).filter(token => !existingTokens[name]?.includes(token)).join(' ')}"`);
    assert.doesNotMatch(checked, /className="[^"]*(?:bg-|text-(?:white|black|cyan|slate)|shadow|gradient|blur-|animate-|transition-|\[)/);
  }
});

const thumbnailModule = { module: { exports: {} }, URL };
vm.runInNewContext(transformSync(read('thumbnails.ts'), { loader: 'ts', format: 'cjs' }).code, thumbnailModule);
function cardHarness() {
  const states = []; let cursor = 0;
  const code = transformSync(read('clean/CleanCard.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code;
  const context = { module: { exports: {} }, require: name => {
    if (name === './i18n') return language;
    if (name === 'react') return { useEffect() {}, useId: () => 'auth-test', useRef: () => ({ current: null }), useState: value => { const i = cursor++; if (!(i in states)) states[i] = value; return [states[i], next => { states[i] = typeof next === 'function' ? next(states[i]) : next; }]; } };
    if (name === 'react/jsx-runtime') return require(name);
    if (name === 'motion/react') return { motion: { div: 'MotionDiv' }, MotionConfig: 'MotionConfig' };
    if (name === 'radix-ui') return { DropdownMenu: Object.fromEntries(['Root', 'Trigger', 'Portal', 'Content', 'Item'].map(key => [key, `Menu${key}`])) };
    if (name === '../thumbnails') return thumbnailModule.module.exports;
    if (name === '../api') return { safeExternalUrl: url => url };
    if (name === './PlatformGuide') return guideHarness();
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
    if (name === './i18n') return language;
    if (name === '../api') return api.module.exports;
    if (name === 'react/jsx-runtime') return require(name);
    if (name === 'react') return { useState: value => [value, () => {}], useRef: current => ({ current }) };
    return new Proxy({}, { get: (_, key) => String(key) });
  } };
  vm.runInNewContext(transformSync(read('clean/PlatformGuide.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code, context);
  return context.module.exports;
}
function discoverHarness(api, props = {}) {
  const metadata = { module: { exports: {} }, require: () => thumbnailModule.module.exports };
  vm.runInNewContext(transformSync(read('metadata.ts'), { loader: 'ts', format: 'cjs' }).code, metadata);
  const states = [];
  let cursor = 0;
  const context = { module: { exports: {} }, AbortController, require: name => {
    if (name === './i18n') return language;
    if (name === 'react/jsx-runtime') return require(name);
    if (name === 'react') return {
      useEffect() {}, useMemo: fn => fn(), useRef: current => states[cursor++] ??= { current },
      useState: value => {
        const i = cursor++;
        if (!(i in states)) states[i] = value;
        return [states[i], next => { states[i] = typeof next === 'function' ? next(states[i]) : next; }];
      },
    };
    if (name === '../api') return { ApiError, safeExternalUrl: url => url, isAbort: () => false, api };
    if (name === '../metadata') return metadata.module.exports;
    if (name === '../taskPresentation') return { taskForUrl: () => undefined };
    if (name === '../librarySort') return { sortBookmarks: () => [] };
    if (name === './PlatformGuide') return guideHarness();
    return new Proxy({}, { get: (_, key) => String(key) });
  } };
  vm.runInNewContext(transformSync(read('clean/CleanDiscover.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code, context);
  return () => {
    cursor = 0;
    return descendants(context.module.exports.CleanDiscover({ active: true, bookmarks: [], folders: [], tasks: [], ...props }));
  };
}
test('Discover submits only links or share copy and never offers external search', async () => {
  const calls = [];
  const view = discoverHarness({ discover: async term => {
    calls.push(term);
    return { status: 'external', external_url: 'https://example.org/search', items: [], message: '' };
  } });
  function render() {
    const nodes = view();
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
    assert.equal(words(button), task.status === 'queued' ? '排队中' : task.phase === 'downloading' ? '下载中' : '处理中');
    return nodes.find(node => node.type === 'HaloProgress').props;
  };
  for (const [status, phase, label] of [
    ['queued', 'downloading', '排队中，等待开始下载'],
    ['running', 'processing', '正在处理媒体…'],
    ['running', 'merging', '正在合并音视频…'],
    ['running', 'remuxing', '正在封装…'],
    ['running', 'transcoding', '正在转码…'],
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
test('drag controls start with the approved values and reset the live tuning', () => {
  const context = { module: { exports: {} }, require: name => {
    if (name === './i18n') return language;
    if (name === 'react/jsx-runtime') return require(name);
    if (name === 'react') return { useId: () => 'controls', useState: value => [value, () => {}] };
    if (name === 'radix-ui') return { Slider: { Root: 'Slider', Track: 'Track', Range: 'Range', Thumb: 'Thumb' } };
    return new Proxy({}, { get: (_, key) => String(key) });
  } };
  vm.runInNewContext(transformSync(read('clean/LibraryDragPanel.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code, context);
  const { defaultTuning, LibraryDragPanel } = context.module.exports;
  const expected = { holdMs: 50, scale: 1.05, liftMs: 30, shiftMs: 150, bounce: 0.3, mask: 0.7, fadeInMs: 150, fadeOutMs: 300 };
  const tuning = { current: defaultTuning };
  assert.deepEqual({ ...tuning.current }, expected);
  const nodes = descendants(LibraryDragPanel({ tuning, reduced: false }));
  assert.deepEqual(nodes.filter(n => n.type === 'Thumb').map(n => n.props['aria-valuetext']),
    ['50 ms', '1.050 倍', '30 ms', '150 ms', '30%', '70%', '150 ms', '300 ms']);
  nodes.find(n => n.type === 'Slider').props.onValueChange([200]);
  assert.equal(tuning.current.holdMs, 200);
  nodes.find(n => n.type === 'Button' && words(n) === '恢复默认参数').props.onClick();
  assert.deepEqual({ ...tuning.current }, expected);
});

test('filters project the current order into the virtual grid by bookmark ID without new API reads', () => {
  const library = read('clean/CleanLibrary.tsx'); const app = read('clean/CleanApp.tsx');
  const grid = read('clean/VirtualLibraryGrid.tsx');
  assert.match(grid, /useWindowVirtualizer\(/);
  assert.match(grid, /rows\.getVirtualItems\(\)/);
  assert.match(grid, /<VirtualCard key=\{cell\.id\}/);
  const orders = { all: { ids: [7, 8, 9], can_undo: false } };
  const writes = [];
  const render = libraryHarness([fixture, { ...fixture, id: 8, source: 'bilibili' }, { ...fixture, id: 9 }], {}, {
    orders, reorder(folder, ids) {
      writes.push([folder, ids]);
      orders[folder] = { ids, can_undo: true };
    },
  });
  const ids = view => Array.from(view.grid.cells, cell => cell.id);
  const initial = render();
  assert.equal(initial.grid.disabled, false);
  initial.grid.onDrop([9, 8, 7]);
  const arranged = render();
  assert.deepEqual(ids(arranged), [9, 8, 7]);
  arranged.platform.onValueChange('youtube');
  const filtered = render();
  assert.deepEqual(ids(filtered), [9, 7]);
  assert.equal(filtered.grid.disabled, true);
  filtered.grid.onDrop([7, 9]);
  assert.deepEqual(writes, [['all', [9, 8, 7]]]);
  filtered.platform.onValueChange('all');
  const cleared = render();
  assert.deepEqual(ids(cleared), [9, 8, 7]);
  assert.equal(cleared.grid.disabled, false);
  assert.doesNotMatch(library, /api\.(library|folders|tags)\(/);
  assert.doesNotMatch(grid, /api\.(library|folders|tags)\(/);
  assert.match(app, /api\.library\(\{\}, controller.signal\)/);
  assert.doesNotMatch(app, /Promise\.all/);
  assert.match(app, /\}, \[revision, load, notify\]\)/);
});
test('time sorting is a read-only view and Custom returns to the same manual arrangement', () => {
  const items = [7, 8, 9].map(id => ({ ...fixture, id, created_at: '2026-12-0' + (id - 6) }));
  const orders = { all: { ids: [8, 7, 9] } };
  const render = libraryHarness(items, {}, { orders, reorder: () => assert.fail('view change wrote an order') });
  const ids = () => Array.from(render().grid.cells, cell => cell.id);
  assert.equal(render().sort.value, 'custom');
  for (const [mode, expected] of [['newest', [9, 8, 7]], ['oldest', [7, 8, 9]], ['newest', [9, 8, 7]]]) {
    render().sort.onChange(mode);
    assert.equal(render().grid.disabled, true);
    render().grid.onDrop([7, 9, 8]);
    assert.deepEqual(ids(), expected);
  }
  render().sort.onChange('custom');
  assert.deepEqual(ids(), [8, 7, 9]);
  assert.equal(render().grid.disabled, false);
  assert.doesNotMatch(read('clean/CleanLibrary.tsx'), /撤销排序|Undo reorder/);
});
test('large simultaneous saves share a keepalive budget and release it on failure', async () => {
  const pending = [];
  const context = { module: { exports: {} }, fetch: (url, options) => new Promise((resolve, reject) => {
    pending.push({ url, options, resolve, reject });
  }) };
  vm.runInNewContext(transformSync(read('api.ts'), { loader: 'ts', format: 'cjs' }).code, context);
  const { api } = context.module.exports;
  const ids = Array.from({ length: 5000 }, (_, i) => 10000 + i);
  const target = [...ids].reverse();
  const first = api.reorder('all', ids, target, 2);
  const parallel = api.reorder('6', ids, target, 3);
  assert.equal(pending[0].options.keepalive, true);
  assert.equal(pending[1].options.keepalive, false);
  assert.deepEqual(JSON.parse(pending[1].options.body), { folder: '6', previous: ids, ids: target, revision: 3 });
  pending[0].reject(new Error('offline'));
  await assert.rejects(first, /offline/);
  const retry = api.reorder('all', ids, target, 2);
  assert.equal(pending[2].options.keepalive, true);
  for (const req of pending.slice(1)) req.resolve({ ok: true, json: async () => ({ ids: target }) });
  await Promise.all([parallel, retry]);
  const more = Array.from({ length: 6000 }, (_, i) => 10000 + i);
  const huge = api.reorder('all', more, [...more].reverse(), 4);
  assert.equal(pending[3].options.keepalive, false);
  pending[3].resolve({ ok: true, json: async () => ({ ids: more }) });
  await huge;
});
function collectionHarness(locks) {
  const states = [];
  let cursor = 0;
  const hooks = {
    useRef: current => states[cursor++] ??= { current },
    useState(value) {
      const i = cursor++;
      if (!(i in states)) states[i] = value;
      return [states[i], next => { states[i] = typeof next === 'function' ? next(states[i]) : next; }];
    },
    useCallback: fn => fn,
  };
  const writes = [], errors = [];
  const api = { reorder: (folder, previous, ids, revision) => new Promise((resolve, reject) => {
    writes.push({ folder, previous, ids, revision, resolve, reject });
  }) };
  const recovery = new Map();
  const localStorage = { getItem: key => recovery.get(key) ?? null, setItem: (key, value) => recovery.set(key, value), removeItem: key => recovery.delete(key) };
  const window = Object.assign(new EventTarget(), { localStorage, navigator: { locks } });
  const context = { module: { exports: {} }, window, require: name => {
    if (name === 'react') return hooks;
    if (name === './i18n') return language;
    if (name === '../api') return { api, ApiError: Error };
    throw new Error(name);
  } };
  vm.runInNewContext(transformSync(read('clean/useLibraryCollection.ts'), { loader: 'ts', format: 'cjs' }).code, context);
  let refreshes = 0;
  const render = () => {
    cursor = 0;
    return context.module.exports.useLibraryCollection(() => refreshes++, message => errors.push(message));
  };
  const items = [1, 2, 3].map(id => ({ id, folder_id: 6 }));
  const saved = (ids, revision = 0) => ({ ids, revision });
  const original = { items, data_id: 'sample', orders: { all: saved([3, 2, 1]), '6': saved([1, 2, 3]) } };
  const wait = () => new Promise(resolve => setImmediate(resolve));
  const { signal } = new AbortController();
  return { render, original, writes, errors, recovery, signal, wait, states, saved, window, refreshes: () => refreshes };
}
test('fetch rejection after pagehide during reload preserves the last drop for recovery', async () => {
  const { window, render, original, signal, writes, errors, states, wait, recovery } = collectionHarness();
  await render().load(async () => original, signal);
  render().reorder('6', [2, 1, 3]);
  render().reorder('6', [2, 3, 1]);
  window.dispatchEvent(new Event('pagehide'));
  writes[0].reject(new TypeError('Failed to fetch'));
  await wait();
  assert.equal(errors.length, 0);
  states.length = 0;
  original.orders['6'] = { ids: [2, 1, 3], revision: 1 };
  await render().load(async () => original, signal);
  assert.deepEqual(Array.from(writes[1].ids), [2, 3, 1]);
  writes[1].resolve({ ids: [2, 3, 1], revision: 2 });
  await wait();
  assert.equal(recovery.size, 0);
});
test('a second tab does not take a draft from the active writer', async () => {
  const key = 'ft_order_pending:sample:6';
  const locks = { request: async (name, options, run) => {
    assert.equal(name, key);
    assert.equal(options.ifAvailable, true);
    return run(null);
  } };
  const { render, original, writes, signal, recovery, errors, wait } = collectionHarness(locks);
  const sent = [3, 1, 2];
  recovery.set(key, JSON.stringify({ previous: [1, 2, 3], sent, target: sent, updatedAt: Date.now(), revision: 0 }));
  await render().load(async () => original, signal);
  await wait();
  assert.equal(writes.length, 0);
  assert.deepEqual(errors, []);
  assert.equal(recovery.size, 1);
});
test('member changes during a pending save project the previous and final orders together', async () => {
  for (const moveFirst of [true, false]) {
    const { render, original, writes, signal, wait, recovery, errors } = collectionHarness();
    await render().load(async () => original, signal);
    render().reorder('6', [3, 1, 2]);
    render().replaceItem({ id: 2, folder_id: 7 });
    render().reorder('6', [1, 3]);
    if (moveFirst) writes[0].reject(Object.assign(new Error('moved first'), { status: 409 }));
    else writes[0].resolve({ ids: [3, 1, 2], revision: 1 });
    await wait();
    assert.deepEqual(Array.from(writes[1].previous), moveFirst ? [1, 3] : [3, 1]);
    assert.deepEqual(writes[1].ids, [1, 3]);
    assert.equal(writes[1].revision, moveFirst ? 0 : 1);
    writes[1].resolve({ ids: [1, 3], revision: moveFirst ? 1 : 2 });
    await wait();
    assert.deepEqual(render().orders['6'].ids, [1, 3]);
    assert.deepEqual(Array.from(render().orders['7'].ids), [2]);
    assert.deepEqual(render().orders.all.ids, [3, 2, 1]);
    assert.equal(recovery.size, 0);
    assert.deepEqual(errors, []);
  }
});
test('adding a bookmark while saving keeps the new member through success and HTTP errors', async () => {
  for (const status of [200, 400, 409, 413]) {
    const { render, original, writes, signal, wait, recovery } = collectionHarness();
    await render().load(async () => original, signal);
    render().reorder('all', [1, 3, 2]);
    render().replaceItem({ id: 4, folder_id: 6 });
    render().reorder('all', [1, 4, 3, 2]);
    writes[0].resolve({ ids: [1, 3, 2], revision: 1 });
    await wait();
    assert.deepEqual(Array.from(writes[1].previous), [4, 1, 3, 2]);
    assert.deepEqual(writes[1].ids, [1, 4, 3, 2]);
    if (status === 200) writes[1].resolve({ ids: writes[1].ids, revision: 2 });
    else writes[1].reject(Object.assign(new Error('refused'), { status }));
    await wait();
    assert.deepEqual(Array.from(render().orders.all.ids), status === 200 ? [1, 4, 3, 2] : [4, 1, 3, 2]);
    assert.equal(recovery.size, 0);
  }
});
test('expired drafts and later edits that return to the same order cannot overwrite saved data', async () => {
  for (const expired of [true, false]) {
    const { render, original, writes, signal, recovery } = collectionHarness();
    const previous = [1, 2, 3], sent = [3, 2, 1];
    recovery.set('ft_order_pending:sample:6', JSON.stringify({
      previous, sent, target: sent, revision: 0, updatedAt: expired ? 1 : Date.now(),
    }));
    original.orders['6'].revision = expired ? 0 : 2;
    await render().load(async () => original, signal);
    assert.equal(writes.length, 0);
    assert.deepEqual(render().orders['6'].ids, previous);
    assert.equal(recovery.size, 0);
  }
});
test('dropping back at the original position fences off a late commit after reopening', async () => {
  const { render, original, writes, signal, recovery, wait } = collectionHarness();
  const previous = [1, 2, 3], sent = [3, 2, 1];
  recovery.set('ft_order_pending:sample:6', JSON.stringify({
    previous, sent, target: previous, revision: 0, updatedAt: Date.now(),
  }));
  await render().load(async () => original, signal);
  assert.deepEqual(Array.from(writes[0].ids), previous);
  assert.equal(writes[0].revision, 0);
  writes[0].reject(Object.assign(new Error('late'), { status: 409 }));
  await wait();
  assert.deepEqual(Array.from(writes[1].previous), sent);
  assert.equal(writes[1].revision, 1);
  writes[1].resolve({ ids: previous, revision: 2 });
  await wait();
  assert.equal(recovery.size, 0);
  assert.equal(render().orders['6'].revision, 2);
});
test('a second close during recovery keeps the intermediate drop from the first tab', async () => {
  const { render, original, writes, signal, recovery, states, wait } = collectionHarness();
  const previous = [1, 2, 3], sent = [3, 2, 1], target = [1, 3, 2];
  recovery.set('ft_order_pending:sample:6', JSON.stringify({ previous, sent, target, revision: 0, updatedAt: Date.now() }));
  await render().load(async () => original, signal);
  assert.equal(writes.length, 1);
  states.length = 0; // Recovery POST interrupted. Only the first tab committed.
  original.orders['6'] = { ids: sent, revision: 1 };
  await render().load(async () => original, signal);
  assert.equal(writes.length, 2);
  assert.deepEqual(Array.from(writes[1].previous), sent);
  assert.deepEqual(Array.from(writes[1].ids), target);
  writes[1].resolve({ ids: target, revision: 2 });
  await wait();
  assert.equal(recovery.size, 0);
});
test('a draft from 3B waits for explicit retry on an untouched scope', async () => {
  const { render, original, writes, signal, recovery } = collectionHarness();
  const previous = [1, 2, 3], sent = [3, 2, 1];
  recovery.set('ft_order_pending:sample:6', JSON.stringify({ previous, sent, target: sent }));
  await render().load(async () => original, signal);
  assert.equal(writes.length, 0);
  assert.ok(render().orders['6'].failed);
  render().refresh();
  await render().load(async () => original, signal);
  assert.equal(writes[0].revision, 0);
  assert.deepEqual(Array.from(writes[0].ids), sent);
});
test('a partial order never hides or duplicates visible cards', () => {
  const orders = { all: { ids: [8, 8, 92, 7] } };
  const render = libraryHarness([7, 8, 9].map(id => ({ ...fixture, id })), {}, { orders });
  assert.deepEqual(Array.from(render().grid.cells, cell => cell.id), [8, 7, 9]);
});
test('library order saves rapid drops in sequence, rejects stale reads and keeps folder membership separate', async () => {
  const { render, original, writes, errors, recovery, signal, wait, states, saved, refreshes } = collectionHarness();
  await render().load(async () => original, signal);
  let reads = 0;
  const pending = render().load(async () => ++reads === 1 ? original : {
    ...original, orders: { ...original.orders, '6': saved([2, 3, 1]) },
  }, signal);
  render().reorder('6', [2, 1, 3]);
  render().reorder('6', [2, 3, 1]);
  assert.equal(writes.length, 1);
  assert.deepEqual(JSON.parse([...recovery.values()][0]).target, [2, 3, 1]);
  assert.deepEqual(render().orders['6'].ids, [2, 3, 1]);
  writes[0].resolve(saved([2, 1, 3]));
  await wait();
  assert.deepEqual(writes[1].previous, [2, 1, 3]);
  assert.deepEqual(render().orders['6'].ids, [2, 3, 1]);
  writes[1].resolve(saved([2, 3, 1]));
  await pending;
  assert.equal(reads, 2);
  assert.equal(recovery.size, 0);
  render().reorder('6', [2, 3, 1]);
  assert.equal(writes.length, 2);
  render().reorder('6', [3, 2, 1]);
  render().reorder('6', [1, 3, 2]);
  writes[2].reject(new Error('offline'));
  await wait();
  assert.equal(writes.length, 3);
  assert.equal(refreshes(), 0);
  assert.equal(errors.length, 1);
  assert.equal(render().orders['6'].failed, true);
  assert.deepEqual(render().orders['6'].ids, [2, 3, 1]);
  assert.equal(recovery.size, 1);
  const afterOffline = { ...original, orders: { ...original.orders, '6': saved([2, 3, 1]) } };
  await render().load(async () => afterOffline, signal); // Background download finished.
  assert.equal(writes.length, 3);
  assert.equal(render().orders['6'].failed, true);
  states.length = 0; // New page, same browser storage.
  await render().load(async () => ({ ...original, data_id: 'other' }), signal);
  assert.equal(writes.length, 3);
  await render().load(async () => afterOffline, signal);
  assert.equal(writes.length, 3);
  assert.equal(render().orders['6'].failed, true);
  render().refresh();
  await render().load(async () => afterOffline, signal);
  assert.equal(writes.length, 4);
  assert.deepEqual(writes[3].previous, [2, 3, 1]);
  assert.deepEqual(Array.from(writes[3].ids), [1, 3, 2]);
  // The previous page's first write landed after the new page loaded.
  writes[3].reject(Object.assign(new Error('conflict'), { status: 409 }));
  await wait();
  assert.equal(writes.length, 5);
  assert.deepEqual(Array.from(writes[4].previous), [3, 2, 1]);
  assert.deepEqual(Array.from(writes[4].ids), [1, 3, 2]);
  writes[4].resolve(saved([1, 3, 2]));
  await wait();
  assert.equal(recovery.size, 0);
  render().replaceItem({ id: 1, folder_id: null });
  render().replaceItem({ id: 3, folder_id: null });
  render().replaceItem({ id: 1, folder_id: 6 });
  assert.deepEqual(Array.from(render().orders['6'].ids), [1, 2]);
  assert.deepEqual(Array.from(render().orders.unclassified.ids), [3]);
  assert.deepEqual(render().orders.all.ids, [3, 2, 1]);
  render().replaceItem({ id: 4, folder_id: 6 });
  assert.deepEqual(Array.from(render().orders.all.ids), [4, 3, 2, 1]);
  assert.deepEqual(Array.from(render().orders['6'].ids), [4, 1, 2]);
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
  const context = { t: language.t, plural: language.plural, React: require('react'), storageSize: n => n + ' B' };
  vm.runInNewContext(transformSync(source, { loader: 'tsx' }).code, context);
  assert.equal(words(context.removalMessage({reports: 3, images: 2, cache_bytes: 56})), '保留 3 份研究报告和 2 张配图（含封面）。清理约 56 B 冗余分析缓存。');
  assert.equal(words(context.removalMessage({cache_bytes: 56})), '清理约 56 B 冗余分析缓存。');
  assert.equal(words(context.removalMessage({})), '');
  try {
    language.setLanguage('en');
    assert.equal(words(context.removalMessage({reports: 1, images: 1})), 'Keep 1 report and 1 image (including covers).');
    assert.equal(words(context.removalMessage({reports: 2, images: 2})), 'Keep 2 reports and 2 images (including covers).');
  } finally { language.setLanguage('zh'); }
  assert.match(text, /removeFile: false/);
  assert.match(text, /dialog.removeFile \? dialog.usage.video\?\.token : undefined/);
});

test('report deletion warns only for the final report of a removed bookmark', () => {
  const text = read('clean/CleanReports.tsx');
  const source = text.slice(text.indexOf('function reportDeletionMessage'), text.indexOf('export function matchTranscriptSegment'));
  const context = { t: language.t, React: require('react') };
  vm.runInNewContext(transformSync(source, { loader: 'tsx' }).code, context);
  const message = (...args) => words(context.reportDeletionMessage(...args));
  assert.match(message(false, 1), /视频收藏和可复用的分析缓存/);
  assert.match(message(true, 3), /保留其余 2 份报告及其配图/);
  assert.match(message(true, 1), /已移出收藏.*最后一份报告.*清理剩余分析数据/);
});

// Exercise the library's handlers and inspect the cells passed to the grid.
// A bookmark outside the viewport no longer has a mounted card to traverse.
function libraryHarness(items, api = {}, props = {}) {
  const states = [];
  let cursor = 0;
  const hooks = {
    useRef: current => states[cursor++] ??= { current },
    useMemo: create => create(), useLayoutEffect() {}, useImperativeHandle() {},
    useState(value) {
      const i = cursor++;
      if (!(i in states)) states[i] = value;
      return [states[i], next => { states[i] = typeof next === 'function' ? next(states[i]) : next; }];
    },
  };
  const filtering = { module: { exports: {} } };
  vm.runInNewContext(transformSync(read('clean/filtering.ts'), { loader: 'ts', format: 'cjs' }).code, filtering);
  const sorting = { module: { exports: {} } };
  vm.runInNewContext(transformSync(read('librarySort.ts'), { loader: 'ts', format: 'cjs' }).code, sorting);
  const libraryCode = transformSync(read('clean/CleanLibrary.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code;
  const context = { module: { exports: {} }, window: { scrollY: 0 }, require: name => {
    if (name === './i18n') return language;
    if (name === 'react/jsx-runtime') return require(name);
    if (name === 'react') return hooks;
    if (name === '../api') return { api, ApiError };
    if (name === '../librarySort') return sorting.module.exports;
    if (name === './filtering') return filtering.module.exports;
    if (name === '../taskPresentation') return { taskForUrl: () => undefined };
    if (name === './CleanControls') return { providers: [], Choice: 'Choice', SegmentedStrip: 'SegmentedStrip' };
    if (name === 'motion/react') return { motion: { form: 'form' }, AnimatePresence: 'AnimatePresence' };
    return new Proxy({}, { get: (_, key) => String(key) });
  } };
  vm.runInNewContext(libraryCode, context);
  return () => {
    cursor = 0;
    const nodes = descendants(context.module.exports.CleanLibrary({
      active: true, items, folders: [], tags: [], tasks: [], actions: {}, ...props,
    }));
    return {
      grid: nodes.find(node => node.type === 'VirtualLibraryGrid').props,
      sort: nodes.find(node => node.type === 'Choice' && node.props.label === '排序').props,
      platform: nodes.find(node => node.type === 'SegmentedStrip' && node.props.ariaLabel === '平台筛选').props,
    };
  };
}

test('repeated resolve while pending replaces one bookmark without invalidating the library', async () => {
  const calls = [], replacements = [], refreshes = [];
  let finish;
  const response = new Promise(resolve => { finish = resolve; });
  const render = libraryHarness([fixture, { ...fixture, id: 8 }], {
    resolveBookmark: id => { calls.push(id); return response; },
  }, {
    replaceItem: item => replacements.push(item), changed: () => refreshes.push(true), notify() {},
  });
  const target = render().grid.cells.find(cell => cell.id === 8).content;
  assert.equal(target.type, 'CleanCard');
  assert.equal(target.props.item.id, 8);
  target.props.onResolve();
  const pending = render().grid.cells;
  assert.deepEqual(Array.from(pending.filter(cell => cell.content.props.busy), cell => cell.id), [8]);
  pending.find(cell => cell.id === 8).content.props.onResolve();
  const updated = { ...fixture, id: 8, author: 'Updated' };
  finish({ item: updated });
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(calls, [8]);
  assert.deepEqual(replacements, [updated]);
  assert.deepEqual(refreshes, []);
  assert.ok(render().grid.cells.every(cell => !cell.content.props.busy));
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
  const context = { module: { exports: {} }, require: name => name === './i18n' ? language : name === 'react' ? { ...require(name), useRef: () => ({ current: null }) } : name === 'react/jsx-runtime' ? require(name) : new Proxy({}, { get: (_, key) => String(key) }) };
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

test('download dock uses each saved format and phase, never a stale download message or an inferred legacy format', () => {
  const tasksContext = { module: { exports: {} } };
  vm.runInNewContext(transformSync(read('taskPresentation.ts'), { loader: 'ts', format: 'cjs' }).code, tasksContext);
  const card = cardHarness();
  const context = { module: { exports: {} }, require: name => {
    if (name === './i18n') return language;
    if (name === './CleanCard') return card;
    if (name === '../taskPresentation') return tasksContext.module.exports;
    if (name === 'react') return { useRef: current => ({ current }), useState: init => [typeof init === 'function' ? init() : init] };
    if (name === 'react/jsx-runtime') return require(name);
    return new Proxy({}, { get: (_, key) => String(key) });
  } };
  vm.runInNewContext(transformSync(read('clean/CleanDownloadDock.tsx'), { loader: 'tsx', format: 'cjs', jsx: 'automatic' }).code, context);
  const base = { url: fixture.url, message: 'stale', status: 'running', percent: 100, files: [] };
  const tasks = [
    { ...base, id: 'r', phase: 'remuxing', download_format: 'original' },
    { ...base, id: 't', phase: 'transcoding', download_format: 'editing_mp4' },
    { ...base, id: 'old', status: 'completed', message: 'archive' },
  ];
  try {
    for (const [locale, original, editing, remux, transcode] of [
      ['zh', '原始音视频流', '剪辑兼容 MP4', '正在封装…', '正在转码…'],
      ['en', 'Original streams', 'Edit-ready MP4', 'Remuxing…', 'Transcoding…'],
    ]) {
      language.setLanguage(locale);
      const dock = context.module.exports.CleanDownloadDock({ open: true, bookmarks: [], downloads: { tasks }, actions: {} });
      const [r, t, old] = descendants(dock).filter(node => node.type === 'article').map(words);
      assert.ok(r.includes(original) && r.includes(remux) && !r.includes(editing));
      assert.ok(t.includes(editing) && t.includes(transcode) && !t.includes(original));
      assert.doesNotMatch(r + t, /stale|100%/);
      assert.ok(old.includes('archive') && !old.includes(original) && !old.includes(editing));
    }
  } finally { language.setLanguage('zh'); }
});

test('discover and library render the same track progress and processing state', () => {
  const { CleanCard } = cardHarness();
  for (const task of [
    { status: 'running', phase: 'downloading', percent: 24.5, is_estimate: true },
    { status: 'running', phase: 'merging', percent: 100 },
    { status: 'running', phase: 'remuxing', percent: 100 },
    { status: 'running', phase: 'transcoding', percent: 100 },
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
  const context = { t: language.t };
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
    const context = { module: { exports: {} }, require: name => name === './i18n' ? language : imports[name] ?? require(name) };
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


const youtubeCheck = {
  status: 'unverified', error_code: 'youtube_bot_check', can_download: false,
  message: 'YouTube 要求进行人机验证，当前网络 IP 可能受到限制。请尝试切换网络后重新解析，或稍后重试。',
};
const youtubePreview = {
  source: 'youtube', url: 'https://www.youtube.com/watch?v=ZJeEhfhyO5Q', title: 'Blender',
  author: 'Studio', thumbnail_url: 'https://i.ytimg.com/vi/ZJeEhfhyO5Q/hqdefault.jpg',
  metadata_status: 'partial', missing_fields: ['duration'], duration: null, verified: false,
};
test('YouTube human verification keeps discovery, retry and download advice distinct across language changes', () => {
  const ui = languageHarness().load();
  const retry = ui.uiError(new ApiError(youtubeCheck.message, 502, youtubeCheck.error_code, youtubeCheck));
  const download = youtubeCheck.message.replace('重新解析', '重新下载');
  const result = { ...youtubeCheck, items: [youtubePreview] };
  assert.equal(ui.discoveryMessage(result), youtubeCheck.message);
  assert.equal(ui.localizedMessage(retry), youtubeCheck.message);
  assert.equal(ui.localizedMessage(download, youtubeCheck.error_code), download);
  ui.setLanguage('en');
  assert.match(ui.discoveryMessage(result), /human.*IP address.*resolve.*bookmark/i);
  assert.doesNotMatch(ui.discoveryMessage(result), /sign.in|download/i);
  assert.match(ui.localizedMessage(retry), /human.*resolve/i);
  assert.match(ui.localizedMessage(download, youtubeCheck.error_code), /human.*download again/i);
  for (const code of ['login_required', 'restricted', 'deleted']) {
    assert.doesNotMatch(ui.discoveryMessage({ ...result, status: 'unavailable', error_code: code }), /human|bookmark/i);
  }
});
test('Discover keeps the YouTube preview after a failed retry and refreshes the same saved card on recovery', async () => {
  const { CleanCard } = cardHarness();
  const calls = [], bookmarks = [];
  const empty = { ...youtubePreview, author: '', thumbnail_url: null, title: '待核实的 YouTube 链接', metadata_status: 'unverified' };
  const render = discoverHarness({
    async discover() {
      calls.push('discover');
      return { ...youtubeCheck, items: [calls.length === 1 ? youtubePreview : empty] };
    },
    async saveBookmark(item) {
      calls.push('save');
      return { item: { ...item, id: 7, notes: '笔记', tags: ['tag'], folder_id: 3 } };
    },
    async resolveBookmark(id) {
      calls.push(id);
      const saved = { ...bookmarks[0], title: '自定标题' };
      if (calls.length === 4) throw new ApiError(youtubeCheck.message, 502, youtubeCheck.error_code, youtubeCheck, saved);
      const { missing_fields, ...bookmark } = saved;
      return { item: { ...bookmark, verified: true, duration: 94 }, missing_fields: [], discovery: { can_download: true, message: '已获取视频信息。' } };
    },
  }, { actions: {}, bookmarks, notify() {}, replaceItem: item => { bookmarks[0] = item; } });
  const tick = () => new Promise(resolve => setImmediate(resolve));
  const card = () => render().find(node => node.type === 'CleanCard').props;
  const retry = () => render().find(node => node.type === 'Button' && words(node) === '重试').props.onClick();
  render().find(node => node.type === 'SearchField').props.onChange({ target: { value: 'https://youtu.be/ZJeEhfhyO5Q' } });
  render().find(node => node.type === 'form').props.onSubmit({ preventDefault() {} });
  await tick();
  assert.match(words(CleanCard(card())), /信息不完整.*收藏/);
  assert.doesNotMatch(words(CleanCard(card())), /已解析|下载/);
  assert.doesNotMatch(words(render()), /查看平台设置/);
  retry(); await tick();
  assert.equal(card().item.title, youtubePreview.title);
  card().onSave(); await tick();
  retry(); await tick();
  assert.equal(card().item.title, '自定标题');
  assert.equal(card().item.author, 'Studio');
  assert.equal(card().item.thumbnail_url, youtubePreview.thumbnail_url);
  assert.equal(card().item.verified, false);
  assert.equal(card().downloadAllowed, false);
  assert.match(words(CleanCard({ ...card(), item: empty })), /待核实/);
  retry(); await tick();
  assert.deepEqual(calls, ['discover', 'discover', 'save', 7, 7]);
  assert.equal(card().item.verified, true);
  assert.equal(card().item.duration, 94);
  assert.equal(card().item.missing_fields?.length, 0);
  assert.equal(card().item.notes, '笔记');
  assert.match(words(CleanCard(card())), /已解析.*下载/);
});
test('a saved YouTube placeholder can display a fresh preview before the library has its cover', async () => {
  const { CleanCard } = cardHarness();
  const saved = { ...fixture, url: youtubePreview.url, title: '待核实的 YouTube 链接', author: '', thumbnail_url: null, verified: false };
  const bookmarks = [saved];
  const render = discoverHarness({
    async discover() { return { ...youtubeCheck, items: [youtubePreview] }; },
  }, { actions: { downloadSources: ['youtube'] }, bookmarks });
  render().find(node => node.type === 'SearchField').props.onChange({ target: { value: youtubePreview.url } });
  render().find(node => node.type === 'form').props.onSubmit({ preventDefault() {} });
  await new Promise(resolve => setImmediate(resolve));
  const card = render().find(node => node.type === 'CleanCard').props;
  assert.equal(card.item.title, youtubePreview.title);
  assert.equal(card.item.author, youtubePreview.author);
  assert.equal(card.item.verified, false);
  const image = descendants(CleanCard(card)).find(node => node.type === 'img');
  assert.equal(image.props.src, '/api/library/7/thumbnail');
  const target = { src: image.props.src, getAttribute(name) { return this[name]; } };
  image.props.onError({ currentTarget: target });
  assert.equal(target.src, youtubePreview.thumbnail_url);
  assert.equal(image.props.referrerPolicy, 'no-referrer');
  bookmarks[0] = { ...saved, verified: true, metadata_resolved_at: '2026-12-30T16:00:00Z' };
  assert.doesNotMatch(words(render()), /人机验证/);
  assert.equal(render().find(node => node.type === 'CleanCard').props.downloadAllowed, true);
});
test('a failed library resolve adopts only the saved YouTube preview and keeps retry available', async () => {
  const { CleanCard } = cardHarness();
  const saved = { ...fixture, ...youtubePreview, title: '自定标题', notes: '笔记' };
  const updates = [], help = [];
  const items = [{ ...saved, author: '', thumbnail_url: null }];
  const render = libraryHarness(items, {
    async resolveBookmark() { throw new ApiError(youtubeCheck.message, 502, youtubeCheck.error_code, youtubeCheck, saved); },
  }, { actions: { platformHelp: () => help.push(true) }, notify() {}, replaceItem: item => updates.push(item) });
  render().grid.cells[0].content.props.onResolve();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(updates, [saved]);
  assert.deepEqual(help, []);
  const cell = render().grid.cells[0].content.props;
  assert.equal(language.localizedMessage(cell.cardError), youtubeCheck.message);
  const card = CleanCard({ ...cell, item: saved });
  assert.match(words(card), /信息不完整.*人机验证.*尝试下载/);
  assert.ok(descendants(card).some(n => n.props['aria-label'] === '重新补全元数据' && !n.props.disabled));
  // A subsequent successful retry in Discover updates the shared bookmark.
  items[0] = { ...saved, verified: true, metadata_resolved_at: '2026-12-30T16:00:00Z' };
  assert.equal(render().grid.cells[0].content.props.cardError, undefined);
});

test('download actions follow the current platform and the link verdict', () => {
  const { CleanCard } = cardHarness();
  const props = { item: fixture, folders: [], actions: { downloadSources: ['youtube'] }, onSave() {} };
  assert.match(words(CleanCard(props)), /下载/);
  const preview = words(CleanCard({ ...props, downloadAllowed: false }));
  assert.doesNotMatch(preview, /下载/);
  assert.match(preview, /收藏/);
  const library = words(CleanCard({ ...props, library: true, actions: { downloadSources: [] } }));
  assert.match(library, /平台设置/);
  assert.doesNotMatch(library, /重新下载/);
  const note = { ...fixture, source: 'xiaohongshu', url: 'https://xhslink.com/a/abc' };
  assert.doesNotMatch(words(CleanCard({ ...props, item: note, downloadAllowed: true })), /下载/);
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
  const descriptions = [];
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
        descriptions.push(opts.types[0].description);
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
    if (name === './i18n') return language;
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
  try {
    language.setLanguage('en');
    for (const format of ['md_zip', 'md', 'pdf']) await exportReportFile({ id: 12, title: '中文报告' }, format);
    assert.deepEqual(descriptions, ['PDF 文档', 'Markdown report with images (ZIP)', 'Markdown document', 'PDF document']);
  } finally { language.setLanguage('zh'); }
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
  const context = { t: language.t };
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
  const context = { t: language.t };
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
