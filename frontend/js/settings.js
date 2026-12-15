import { request } from './api.js';

export function applyAppearance(settings) {
  document.documentElement.dataset.glow = settings.glow_enabled ? 'on' : 'off';
  document.documentElement.dataset.reducedMotion = settings.reduced_motion ? 'true' : 'false';
}

export async function loadAppearance() {
  const result = await request('/api/settings');
  applyAppearance(result.settings);
  return result;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function field(form, key, label, help, options) {
  const row = element('div', 'settings-field');
  const title = element('label', '', label);
  title.htmlFor = `setting-${key}`;
  const control = element(options ? 'select' : 'input');
  control.id = `setting-${key}`;
  control.name = key;
  if (options) {
    options.forEach(([value, text]) => {
      const option = element('option', '', text);
      option.value = value;
      control.append(option);
    });
  } else {
    control.type = 'text';
    control.autocomplete = 'off';
    control.spellcheck = false;
    control.maxLength = key.includes('directory') ? 1024 : 200;
  }
  const description = element('p', 'settings-help', help);
  description.id = `${control.id}-help`;
  control.setAttribute('aria-describedby', description.id);
  row.append(title, control, description);
  form.append(row);
  return control;
}

function section(title, description, badge) {
  const group = element('section', 'settings-section');
  const heading = element('div', 'settings-section-heading');
  heading.append(element('h2', '', title));
  if (badge) heading.append(element('span', 'settings-badge', badge));
  group.append(heading, element('p', 'settings-section-description', description));
  return group;
}

export function mountSettings(container, { onAppearanceChange, onError } = {}) {
  const abort = new AbortController();
  let alive = true;
  container.replaceChildren(element('p', 'settings-loading', '正在读取本地设置…'));
  const reportError = error => { if (alive && error.name !== 'AbortError') onError?.(error); };
  request('/api/settings', { signal: abort.signal }).then(result => {
    if (!alive) return;
    applyAppearance(result.settings);
    const wrapper = element('div', 'settings-page');
    const header = element('header', 'settings-page-header');
    header.append(element('p', 'eyebrow', 'LOCAL PREFERENCES'), element('h1', '', '设置'), element('p', 'page-description', '调整阅读氛围，规划你的本地输出。'));
    wrapper.append(header);
    const form = element('form', 'settings-form');
    const controls = {};
    const status = element('p', 'settings-status', '设置保存在当前项目的 data/settings.json。');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    const showStatus = (message, error = false) => {
      status.textContent = message;
      status.classList.toggle('is-error', error);
    };
    const appearance = section('外观与动效', '默认使用更明亮的氛围光晕。外观开关即时保存，所有页面同步生效。', '即时生效');
    const preview = element('div', 'settings-glow-preview');
    preview.setAttribute('aria-hidden', 'true');
    preview.append(element('span', '', 'FrameTrace'), element('i'), element('i'), element('i'));
    appearance.append(preview);
    const switches = [
      ['glow_enabled', 'Glow 氛围光晕', '开启：青蓝与紫色光晕、搜索框和卡片聚焦高光。关闭：安静的深色外观。'],
      ['reduced_motion', '减少动态效果', '停止装饰动画。系统的“减少动态效果”偏好始终优先；关闭此项也不会覆盖系统设置。'],
    ];
    for (const [key, label, help] of switches) {
      const row = element('label', 'settings-switch-row');
      const copy = element('span', 'settings-switch-copy');
      copy.append(element('strong', '', label), element('span', '', help));
      const checkbox = element('input', 'settings-switch');
      checkbox.type = 'checkbox';
      checkbox.name = key;
      checkbox.id = `setting-${key}`;
      checkbox.setAttribute('role', 'switch');
      checkbox.checked = result.settings[key];
      controls[key] = checkbox;
      checkbox.addEventListener('change', async () => {
        const proposed = checkbox.checked;
        if (busy) { checkbox.checked = !proposed; return; }
        busy = true;
        for (const control of [...Object.values(controls), reset, save]) control.disabled = true;
        showStatus('正在保存外观设置…');
        try {
          const saved = await request('/api/settings', { method: 'PATCH', body: { [key]: proposed } });
          result.settings = saved.settings;
          applyAppearance(saved.settings);
          onAppearanceChange?.(saved.settings);
          if (alive) showStatus('外观设置已保存。');
        } catch (error) {
          checkbox.checked = !proposed;
          if (alive) showStatus(error.message, true);
          reportError(error);
        } finally {
          busy = false;
          for (const control of [...Object.values(controls), reset, save]) control.disabled = false;
        }
      });
      row.append(copy, checkbox);
      appearance.append(row);
    }
    appearance.append(element('p', 'settings-system-note', window.matchMedia('(prefers-reduced-motion: reduce)').matches ? '当前系统已启用减少动态效果，装饰动画会保持关闭。' : '当前遵循系统动态效果偏好，也可用上方开关主动减少动画。'));

    const paths = section('输出位置', '路径文本用于保存未来输出意向。v0.4 仍使用下方“当前下载位置”，尚未启用自定义输出目录。', '自定义路径待接入');
    const effective = element('div', 'settings-current-path');
    effective.append(element('strong', '', '当前下载位置'), element('code', '', result.defaults.download_directory));
    paths.append(effective, element('p', 'settings-help', '后端下载工具将视频保存到项目 data/downloads，不使用浏览器默认的“下载”文件夹。保存设置不会创建目录，也不会向这些路径写入文件。'));
    controls.download_directory = field(paths, 'download_directory', '下载输出目录 · 未来使用', '填写绝对 Windows 目录，例如 D:\\VideoReferences。当前版本仅保存偏好，不改变现有下载位置。');
    controls.report_directory = field(paths, 'report_directory', '报告输出目录 · 未来使用', '默认项目 data/reports。真实报告生成尚未开放；演示报告不会保存到此目录。');

    const download = section('未来下载默认值', '这些偏好可以保存，但尚未传给 yt-dlp。现有“仅下载”继续使用 v0.2 的下载策略。', '已保存 ≠ 已接入');
    const columns = element('div', 'settings-columns');
    controls.download_quality = field(columns, 'download_quality', '画质', '待下载器接入后用于新下载任务。', [['best', '最佳可用'], ['1080p', '1080p 上限'], ['720p', '720p 上限'], ['480p', '480p 上限']]);
    controls.subtitle_mode = field(columns, 'subtitle_mode', '字幕', '仅表达可用字幕的下载偏好，不承诺来源提供字幕。', [['none', '不下载字幕'], ['original', '原始字幕（如果可用）'], ['auto', '自动生成字幕（如果可用）']]);
    download.append(columns);
    controls.subtitle_languages = field(download, 'subtitle_languages', '字幕语言', '选填语言代码，以逗号分隔，例如 zh-Hans,en；留空表示尚未指定。');
    const translation = element('div', 'settings-disabled-feature');
    const disabled = element('input');
    disabled.type = 'checkbox';
    disabled.disabled = true;
    disabled.id = 'setting-translation';
    const translationCopy = element('div');
    const translationLabel = element('label', '', '自动翻译为中文字幕（待接入）');
    translationLabel.htmlFor = disabled.id;
    translationCopy.append(translationLabel, element('p', '', '翻译是独立的后续步骤，需要先获得字幕或转写，再接入 AI 翻译；当前不支持实时自动中文字幕。'));
    translation.append(disabled, translationCopy);
    download.append(translation);

    const actions = element('div', 'settings-actions');
    const reset = element('button', 'secondary-button', '恢复全部默认设置');
    reset.type = 'button';
    const save = element('button', 'primary-button', '保存路径与下载偏好');
    save.type = 'submit';
    actions.append(reset, save);
    form.append(appearance, paths, download, actions, status);
    wrapper.append(form);
    container.replaceChildren(wrapper);
    const fill = settings => {
      Object.entries(controls).forEach(([key, control]) => {
        if (control.type === 'checkbox') control.checked = settings[key];
        else control.value = settings[key];
      });
    };
    fill(result.settings);
    let busy = false;
    async function persist(values, message) {
      if (busy) return;
      busy = true;
      for (const control of [...Object.values(controls), reset, save]) control.disabled = true;
      showStatus('正在保存设置…');
      try {
        const saved = await request('/api/settings', { method: 'PATCH', body: values });
        result.settings = saved.settings;
        applyAppearance(saved.settings);
        onAppearanceChange?.(saved.settings);
        if (alive) { fill(saved.settings); showStatus(message); }
      } catch (error) {
        if (alive) showStatus(error.message, true);
        reportError(error);
      } finally {
        busy = false;
        for (const control of [...Object.values(controls), reset, save]) control.disabled = false;
      }
    }
    form.addEventListener('submit', event => {
      event.preventDefault();
      const values = {};
      Object.entries(controls).forEach(([key, control]) => {
        if (control.type !== 'checkbox') values[key] = control.value.trim();
      });
      void persist(values, '设置已保存。自定义输出目录、画质与字幕偏好仍待接入；当前下载位置不变。');
    });
    reset.addEventListener('click', () => { void persist(result.defaults, '已恢复并保存默认设置。Glow 已开启，动态效果遵循系统偏好。'); });
  }).catch(error => {
    if (!alive || error.name === 'AbortError') return;
    container.replaceChildren(element('p', 'settings-status is-error', error.message));
    reportError(error);
  });
  return () => { alive = false; abort.abort(); };
}
