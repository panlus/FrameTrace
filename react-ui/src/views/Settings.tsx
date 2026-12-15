import { HaloSwitch } from '../components/ui/halo-switch';
import { Choice } from '../components/HaloControls';
import { Action } from '../components/HaloControls';
import { HaloCard } from '../components/ui/halo-card';
import { HaloInput } from '../components/ui/halo-input';
import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import type { Settings as SettingsModel, SettingsResponse } from '../types';
import '../settings.css';

type Notify = (message: string, kind?: 'success' | 'error' | 'info') => void;
interface Props { settings: SettingsResponse | null; onSaved: (value: SettingsResponse) => void; notify: Notify }

export function Settings({ settings, onSaved, notify }: Props) {
  const [response, setResponse] = useState<SettingsResponse | null>(settings);
  const [draft, setDraft] = useState<SettingsModel | null>(settings?.settings || null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [resetOpen, setResetOpen] = useState(false);
  const alive = useRef(false);
  const inFlight = useRef(false);
  const callbacks = useRef({ onSaved, notify });
  callbacks.current = { onSaved, notify };
  useEffect(() => {
    alive.current = true;
    const controller = new AbortController();
    setLoading(true); setError('');
    api.settings(controller.signal).then(value => {
      if (controller.signal.aborted) return;
      setResponse(value); setDraft(value.settings); callbacks.current.onSaved(value);
    }).catch((reason: unknown) => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '无法读取设置。');
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => { alive.current = false; controller.abort(); };
  }, [retry]);

  async function persist(values: Partial<SettingsModel>, reset = false) {
    if (inFlight.current) return;
    inFlight.current = true; setSaving(true); setError('');
    try {
      const saved = await api.updateSettings(values);
      callbacks.current.onSaved(saved);
      if (alive.current) {
        setResponse(saved);
        setDraft(previous => reset || !previous ? saved.settings : { ...previous, ...Object.fromEntries(Object.keys(values).map(key => [key, saved.settings[key as keyof SettingsModel]])) });
        setResetOpen(false);
        callbacks.current.notify(reset ? '已恢复并保存默认设置。' : '设置已保存。', 'success');
      }
    } catch (reason) {
      if (alive.current) { const message = reason instanceof Error ? reason.message : '保存失败，请重试。'; setError(message); callbacks.current.notify(message, 'error'); }
    } finally { inFlight.current = false; if (alive.current) setSaving(false); }
  }
  function field<K extends keyof SettingsModel>(key: K, value: SettingsModel[K]) {
    setDraft(current => current ? { ...current, [key]: value } : current);
  }
  const dirty = !!draft && !!response && JSON.stringify(draft) !== JSON.stringify(response.settings);
  return <section className="settings-view">
    <header className="page-heading"><p className="eyebrow">MAKE ROOM FOR YOUR PROCESS</p><h1>设置</h1><p>把工作空间，调整到适合你的节奏。</p></header>
    {loading && <p role="status" className="settings-status">正在读取本地设置…</p>}
    {error && <div className="settings-error" role="alert"><p>{error}</p>{!response && <Action type="button" onClick={() => setRetry(value => value + 1)}>重新读取设置</Action>}</div>}
    {draft && response && <form className="settings-form" onSubmit={event => { event.preventDefault(); void persist(draft); }}>
      <fieldset disabled={loading || saving}>
        <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><section className="settings-section"><div className="settings-section-heading"><h2>外观与动态</h2><span>即时保存</span></div><p className="settings-help">开关在服务器保存成功后应用。系统的“减少动态效果”偏好始终优先。</p>
          <label className="settings-switch-row"><span><strong>Glow 氛围光晕</strong><small>仅在搜索聚焦和任务处理中显示原版动态光效，普通卡片保持静态。</small></span><HaloSwitch aria-label="Glow 氛围光晕" disabled={loading || saving} checked={response.settings.glow_enabled} onCheckedChange={checked => { void persist({ glow_enabled: checked }); }} /></label>
          <label className="settings-switch-row"><span><strong>减少动态效果</strong><small>停止装饰动画，保留所有内容与交互功能。</small></span><HaloSwitch aria-label="减少动态效果" disabled={loading || saving} checked={response.settings.reduced_motion} onCheckedChange={checked => { void persist({ reduced_motion: checked }); }} /></label>
        </section></HaloCard>
        <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><section className="settings-section"><div className="settings-section-heading"><h2>输出目录</h2><span>仅保存偏好 · 尚未执行</span></div><p className="settings-help">当前下载器仍使用项目 data/downloads。保存以下偏好不会创建目录、移动文件，也不会改变实际下载位置。</p>
          <label className="settings-field">下载目录<HaloInput value={draft.download_directory} maxLength={1024} onChange={event => field('download_directory', event.target.value)} required spellCheck={false} /><small>带盘符的 Windows 绝对路径。等待下载器接入。</small></label>
          <label className="settings-field">报告目录<HaloInput value={draft.report_directory} maxLength={1024} onChange={event => field('report_directory', event.target.value)} required spellCheck={false} /><small>真实报告生成尚未实现。示例报告可通过浏览器打印为 PDF。</small></label>
        </section></HaloCard>
        <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><section className="settings-section"><div className="settings-section-heading"><h2>下载与字幕</h2><span>仅保存偏好 · 尚未执行</span></div><p className="settings-help">以下值会持久保存，目前不传入下载任务。实际画质与字幕取决于未来下载器的实现与视频来源。</p><div className="settings-columns">
          <label className="settings-field">画质<Choice label="画质" disabled={loading || saving} value={draft.download_quality} onValueChange={value => field('download_quality', value as SettingsModel['download_quality'])} options={[{value:'best',label:'最佳可用'},{value:'1080p',label:'1080p 上限'},{value:'720p',label:'720p 上限'},{value:'480p',label:'480p 上限'}]} /></label>
          <label className="settings-field">字幕<Choice label="字幕" disabled={loading || saving} value={draft.subtitle_mode} onValueChange={value => field('subtitle_mode', value as SettingsModel['subtitle_mode'])} options={[{value:'none',label:'不下载字幕'},{value:'original',label:'原始字幕（如果可用）'},{value:'auto',label:'自动生成字幕（如果可用）'}]} /></label>
        </div><label className="settings-field">字幕语言<HaloInput value={draft.subtitle_languages} maxLength={120} onChange={event => field('subtitle_languages', event.target.value)} placeholder="zh-Hans,en" spellCheck={false} /><small>最多 10 项，以逗号分隔；留空表示未指定。翻译功能尚未接入。</small></label></section></HaloCard>
        {resetOpen && <div className="settings-reset-confirm" role="group" aria-label="确认恢复默认设置"><p>恢复所有默认设置，包括 Glow、动态效果和输出偏好？这会立即保存，不影响收藏与笔记。</p><Action type="button" className="secondary" onClick={() => setResetOpen(false)}>取消</Action><Action type="button" className="primary" onClick={() => { void persist(response.defaults, true); }}>确认恢复并保存</Action></div>}
        <div className="settings-actions"><Action type="button" className="secondary" onClick={() => setResetOpen(true)}>恢复默认设置</Action><span role="status">{saving ? '正在保存…' : dirty ? '有尚未保存的修改' : '所有偏好已同步'}</span><Action type="submit" className="primary" disabled={!dirty || saving}>{saving ? '保存中…' : '保存设置'}</Action></div>
      </fieldset>
    </form>}
    <p className="settings-footnote">设置保存在当前项目的 data/settings.json。修改设置不会更改收藏数据库。实时能力以服务端 API 返回为准。</p>
  </section>;
}
