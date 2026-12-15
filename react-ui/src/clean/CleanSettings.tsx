import { AnimatePresence } from 'motion/react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { SlidersHorizontal, FolderOutput, FolderOpen, Sparkles, Plus, PlugZap, Star, Pencil, Trash2, RefreshCw } from 'lucide-react';
import type { useUpdates } from './useUpdates';
import { api, errorMessage, isAbort } from '../api';
import { Badge } from '../components/ui/badge';
import { Card, CardHeader, CardContent } from '../components/ui/card';
import { HaloSwitch } from '../components/ui/halo-switch';
import { Button } from '../components/ui/button';
import type { AIProvider, AIProviderInput, AIProviderModelInfo, AIProviderPreset, Notify, Settings, SettingsResponse } from '../types';
import { BeamHover, HaloButton, Choice, CleanDialog, DialogFormActions, SegmentedStrip, useBeamPalette, type BeamPalette } from './CleanControls';

interface ProviderFormState {
  presetId: string;
  name: string;
  base_url: string;
  model: string;
  api_key: string;
  supports_vision: boolean;
  thinking_enabled: boolean;
  max_frames: number;
  is_default: boolean;
}

function displayModelId(model?: string | null): string {
  const raw = (model || '').trim();
  return raw.toLowerCase().startsWith('models/') ? raw.slice(7) : raw;
}

function formatModelChoiceLabel(m: AIProviderModelInfo): string {
  const cleanId = displayModelId(m.id);
  const tags: string[] = [];
  if (m.supports_vision === true) tags.push('看图');
  else if (m.supports_vision === false) tags.push('纯文本');
  if (m.supports_video_input === true) tags.push('原生视频');
  if (m.supports_thinking) tags.push('可思考');
  return tags.length > 0 ? `${cleanId}（${tags.join(' · ')}）` : cleanId;
}

function emptyProviderForm(presets: AIProviderPreset[], isFirst: boolean): ProviderFormState {
  const first = presets[0];
  return {
    presetId: first?.preset_id ?? 'custom',
    name: first?.name ?? '',
    base_url: first?.base_url ?? 'https://api.deepseek.com/v1',
    model: first?.model ?? 'deepseek-flash',
    api_key: '',
    supports_vision: first?.supports_vision ?? true,
    thinking_enabled: first?.thinking_enabled ?? false,
    max_frames: first?.max_frames ?? 24,
    is_default: isFirst,
  };
}

function isLoopbackBaseUrl(url: string): boolean {
  const value = url.trim().toLowerCase();
  return value.startsWith('http://127.0.0.1:') || value.startsWith('http://localhost:') || value.startsWith('http://[::1]:');
}

export function CleanSettings({ openGuide, updates, settings, onSaved, notify, reload }: { openGuide: () => void; updates: ReturnType<typeof useUpdates>; settings: SettingsResponse | null; onSaved: (value: SettingsResponse) => void; notify: Notify; reload: () => void }) {
  const { palette: beamPalette, setPalette: setBeamPalette } = useBeamPalette();
  const [draft, setDraft] = useState<Settings | null>(settings?.settings ?? null); const [busy, setBusy] = useState(false); const [pickingDir, setPickingDir] = useState(false); const lock = useRef(false);
  const [reset, setReset] = useState(false); const [error, setError] = useState('');
  const [providers, setProviders] = useState<AIProvider[]>([]);
  const [presets, setPresets] = useState<AIProviderPreset[]>([]);
  const [storageEncrypted, setStorageEncrypted] = useState(false);
  const [providersLoading, setProvidersLoading] = useState(true);
  const [providerError, setProviderError] = useState('');
  const [providerDialog, setProviderDialog] = useState<{ mode: 'create' | 'edit'; target?: AIProvider } | null>(null);
  const [providerForm, setProviderForm] = useState<ProviderFormState>(() => emptyProviderForm([], true));
  const [providerBusy, setProviderBusy] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [deletingProvider, setDeletingProvider] = useState<AIProvider | null>(null);
  const [draftModels, setDraftModels] = useState<AIProviderModelInfo[]>([]);
  const [draftModelsLoading, setDraftModelsLoading] = useState(false);
  const [draftModelsNote, setDraftModelsNote] = useState('');
  const [draftShowAll, setDraftShowAll] = useState(false);
  const [draftCustomModel, setDraftCustomModel] = useState(false);

  useEffect(() => { setDraft(current => current ?? settings?.settings ?? null); }, [settings]);

  const loadProviders = useCallback((signal?: AbortSignal) => {
    setProvidersLoading(true);
    setProviderError('');
    void api.aiProviders(signal)
      .then(result => {
        if (signal?.aborted) return;
        setProviders(result.providers);
        setPresets(result.presets);
        setStorageEncrypted(Boolean(result.storage_encrypted));
      })
      .catch(reason => {
        if (!signal?.aborted && !isAbort(reason)) setProviderError(errorMessage(reason));
      })
      .finally(() => {
        if (!signal?.aborted) setProvidersLoading(false);
      });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    loadProviders(controller.signal);
    return () => controller.abort();
  }, [loadProviders]);

  async function persist(patch: Partial<Settings>, full = false, successMessage = '设置已保存。') {
    if (lock.current) return; lock.current = true; setBusy(true); setError('');
    try {
      const saved = await api.updateSettings(patch); onSaved(saved);
      setDraft(current => {
        if (full || !current) return saved.settings;
        const synced: Partial<Settings> = {};
        for (const key of Object.keys(patch) as (keyof Settings)[]) {
          (synced as Record<string, unknown>)[key] = saved.settings[key];
        }
        return { ...current, ...synced };
      });
      setReset(false); notify(successMessage, 'success');
    } catch (reason) { setError(errorMessage(reason)); notify(errorMessage(reason), 'error'); }
    finally { lock.current = false; setBusy(false); }
  }

  async function pickDownloadDirectory() {
    if (pickingDir || busy) return;
    setPickingDir(true); setError('');
    try {
      const res = await api.pickDirectory(draft?.download_directory || settings?.settings.download_directory);
      if (!res.cancelled && res.path) {
        setDraft(current => current ? { ...current, download_directory: res.path! } : current);
      }
    } catch (reason) {
      const msg = errorMessage(reason);
      setError(msg);
      notify(msg, 'error');
    } finally {
      setPickingDir(false);
    }
  }

  function resetDraftModels() {
    setDraftModels([]);
    setDraftModelsNote('');
    setDraftShowAll(false);
    setDraftCustomModel(false);
    setDraftModelsLoading(false);
  }

  function openCreateProvider() {
    resetDraftModels();
    setProviderForm(emptyProviderForm(presets, providers.length === 0));
    setProviderDialog({ mode: 'create' });
  }

  function openEditProvider(item: AIProvider) {
    resetDraftModels();
    setProviderForm({
      presetId: 'custom',
      name: item.name,
      base_url: item.base_url,
      model: displayModelId(item.model),
      api_key: '',
      supports_vision: item.supports_vision,
      thinking_enabled: item.thinking_enabled,
      max_frames: item.max_frames,
      is_default: item.is_default,
    });
    setProviderDialog({ mode: 'edit', target: item });
  }

  function applyPreset(presetId: string) {
    resetDraftModels();
    const found = presets.find(item => item.preset_id === presetId);
    if (!found) {
      setProviderForm(current => ({ ...current, presetId }));
      return;
    }
    setProviderForm(current => ({
      ...current,
      presetId,
      name: found.name,
      base_url: found.base_url,
      model: displayModelId(found.model),
      supports_vision: found.supports_vision,
      thinking_enabled: found.thinking_enabled,
      max_frames: found.max_frames,
    }));
  }

  async function fetchDraftModels() {
    if (!providerDialog || draftModelsLoading) return;
    const baseUrl = providerForm.base_url.trim();
    if (!baseUrl) {
      setDraftModelsNote('请先填写 API Base URL。');
      return;
    }
    setDraftModelsLoading(true);
    setDraftModelsNote('');
    try {
      const res = await api.aiProviderDraftModels({
        provider_id: providerDialog.mode === 'edit' ? providerDialog.target?.id : undefined,
        base_url: baseUrl,
        api_key: providerForm.api_key.trim() || undefined,
        model: providerForm.model.trim() || undefined,
        supports_vision: providerForm.supports_vision,
      });
      const liveOnly = res.source === 'live' ? res.models.filter(m => m.from_live) : [];
      const effectiveModels = liveOnly.length > 0 ? liveOnly : res.models;
      const currentId = displayModelId(providerForm.model);
      const currentInLive = liveOnly.some(m => displayModelId(m.id) === currentId);
      setDraftModels(effectiveModels);
      setDraftShowAll(false);
      setDraftCustomModel(false);
      if (res.source === 'live' && liveOnly.length > 0 && !currentInLive) {
        const autoPick = liveOnly.find(m => m.recommended !== false) ?? liveOnly[0];
        const nextId = displayModelId(autoPick.id);
        setProviderForm(current => ({
          ...current,
          model: nextId,
          supports_vision: autoPick.supports_vision !== null ? autoPick.supports_vision : current.supports_vision,
          thinking_enabled: autoPick.supports_thinking,
        }));
        setDraftModelsNote(
          currentId
            ? `原默认模型「${currentId}」未出现在当前接口实时列表中，已自动切换为推荐模型「${nextId}」（共拉取 ${liveOnly.length} 个可用模型）。`
            : `已从接口拉取 ${liveOnly.length} 个模型，已默认选中推荐模型「${nextId}」。`,
        );
      } else {
        setDraftModelsNote(
          res.source === 'live'
            ? `已从接口拉取 ${effectiveModels.length} 个可用模型，切换下方默认模型会自动同步看图与思考能力。`
            : (res.note || '未能从接口拉取列表，可手动输入模型 ID。'),
        );
      }
    } catch (reason) {
      setDraftModels([]);
      setDraftModelsNote(`拉取失败：${errorMessage(reason)}`);
    } finally {
      setDraftModelsLoading(false);
    }
  }

  function applyPickedModel(modelId: string) {
    if (modelId === '__custom__') {
      setDraftCustomModel(true);
      return;
    }
    setDraftCustomModel(false);
    const cleanId = displayModelId(modelId);
    const meta = draftModels.find(m => displayModelId(m.id) === cleanId);
    setProviderForm(current => ({
      ...current,
      model: cleanId,
      supports_vision: meta && meta.supports_vision !== null ? meta.supports_vision : current.supports_vision,
      thinking_enabled: meta ? meta.supports_thinking : current.thinking_enabled,
    }));
  }

  async function submitProvider(event: React.FormEvent) {
    event.preventDefault();
    if (!providerDialog || providerBusy) return;
    setProviderBusy(true);
    try {
      const frames = Math.max(1, Math.min(64, Math.round(Number(providerForm.max_frames) || 24)));
      const payload: AIProviderInput = {
        name: providerForm.name.trim(),
        base_url: providerForm.base_url.trim(),
        model: displayModelId(providerForm.model),
        supports_vision: providerForm.supports_vision,
        thinking_enabled: providerForm.thinking_enabled,
        max_frames: frames,
        is_default: providerForm.is_default,
      };
      if (providerDialog.mode === 'create' || providerForm.api_key.trim()) {
        payload.api_key = providerForm.api_key.trim();
      }
      if (providerDialog.mode === 'create') {
        await api.createAIProvider(payload);
        notify(`已添加模型配置「${payload.name}」。`, 'success');
      } else if (providerDialog.target) {
        await api.updateAIProvider(providerDialog.target.id, payload);
        notify(`已更新模型配置「${payload.name}」。`, 'success');
      }
      setProviderDialog(null);
      loadProviders();
      reload();
    } catch (reason) {
      notify(errorMessage(reason), 'error');
    } finally {
      setProviderBusy(false);
    }
  }

  async function setDefaultProvider(item: AIProvider) {
    if (providerBusy) return;
    setProviderBusy(true);
    try {
      await api.updateAIProvider(item.id, { is_default: true });
      notify(`已将「${item.name}」设为默认分析模型。`, 'success');
      loadProviders();
      reload();
    } catch (reason) {
      notify(errorMessage(reason), 'error');
    } finally {
      setProviderBusy(false);
    }
  }

  async function testProvider(item: AIProvider) {
    if (testingId) return;
    setTestingId(item.id);
    try {
      const res = await api.testAIProvider(item.id);
      notify(`连通成功：${displayModelId(res.model)}（${res.latency_ms} ms）`, 'success');
    } catch (reason) {
      notify(`连通测试失败：${errorMessage(reason)}`, 'error');
    } finally {
      setTestingId(null);
    }
  }

  async function confirmDeleteProvider() {
    if (!deletingProvider || providerBusy) return;
    setProviderBusy(true);
    try {
      const name = deletingProvider.name;
      await api.deleteAIProvider(deletingProvider.id);
      setDeletingProvider(null);
      notify(`已删除模型配置「${name}」。`, 'success');
      loadProviders();
      reload();
    } catch (reason) {
      notify(errorMessage(reason), 'error');
    } finally {
      setProviderBusy(false);
    }
  }

  const recommendedDraftModels = useMemo(() => {
    const currentId = displayModelId(providerForm.model);
    return draftModels.filter(m => m.recommended !== false || displayModelId(m.id) === currentId);
  }, [draftModels, providerForm.model]);
  const hiddenDraftCount = Math.max(0, draftModels.length - recommendedDraftModels.length);
  const visibleDraftModels = draftShowAll || recommendedDraftModels.length === 0 ? draftModels : recommendedDraftModels;

  if (!settings || !draft) return <section className="clean-page"><header className="clean-heading"><h1>设置</h1><Button type="button" variant="outline" onClick={openGuide}>支持的平台与设置</Button></header><p role="status">设置尚未读取。</p><Button type="button" onClick={reload}>重新读取</Button></section>;
  const field = <K extends keyof Settings>(key: K, value: Settings[K]) => setDraft(current => current ? { ...current, [key]: value } : current);
  const downloadDirDirty = draft.download_directory.trim() !== settings.settings.download_directory;
  const downloadDirIsDefault = draft.download_directory.trim() === settings.defaults.download_directory;
  const selectedPreset = presets.find(item => item.preset_id === providerForm.presetId);
  const keyRequired = providerDialog?.mode === 'create' && !isLoopbackBaseUrl(providerForm.base_url);
  const canFetchDraftModels = Boolean(
    providerForm.base_url.trim()
    && (providerForm.api_key.trim() || isLoopbackBaseUrl(providerForm.base_url) || (providerDialog?.mode === 'edit' && providerDialog.target?.has_api_key)),
  );
  const providerValid = Boolean(
    providerForm.name.trim() && providerForm.base_url.trim() && providerForm.model.trim()
    && (!keyRequired || providerForm.api_key.trim()),
  );

  return <section className="clean-page clean-settings"><header className="clean-heading"><h1>设置</h1><Button type="button" variant="outline" onClick={openGuide}>支持的平台与设置</Button></header>
    {error && <p role="alert">{error}</p>}
    <Card className="clean-settings-group lg:grid"><CardHeader><h2><SlidersHorizontal aria-hidden="true" size={18} />外观与动态</h2><p>更改即时生效。减少动态也遵循系统偏好。</p></CardHeader><CardContent className="grid max-w-md gap-3.5">
      <label className="flex items-center justify-between gap-4 text-sm">背景坐标网格<HaloSwitch aria-label="背景坐标网格" className={settings.settings.glow_enabled ? 'clean-switch-checked' : undefined} checked={settings.settings.glow_enabled} disabled={busy} onCheckedChange={checked => void persist({ glow_enabled: checked })} /></label>
      <label className="flex items-center justify-between gap-4 text-sm">减少动态效果<HaloSwitch aria-label="减少动态效果" className={settings.settings.reduced_motion ? 'clean-switch-checked' : undefined} checked={settings.settings.reduced_motion} disabled={busy} onCheckedChange={checked => void persist({ reduced_motion: checked })} /></label>
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
        <span>卡片流光边配色</span>
        <SegmentedStrip
          ariaLabel="卡片流光边配色"
          value={beamPalette}
          onValueChange={next => setBeamPalette(next as BeamPalette)}
          items={[
            { value: 'colorful', label: '彩虹流光' },
            { value: 'ice', label: '冰青冷光' },
          ]}
        />
      </div>
    </CardContent></Card>

    <Card className="clean-settings-group lg:grid">
      <CardHeader><h2><RefreshCw aria-hidden="true" size={18} />软件更新</h2>
        <p>FrameTrace {updates.state?.current} · Panlus Jing</p></CardHeader>
      <CardContent className="grid max-w-md gap-3.5">
        <label className="flex items-center justify-between gap-4 text-sm">自动检查更新
          <HaloSwitch aria-label="自动检查更新" className={updates.state?.enabled ? 'clean-switch-checked' : undefined}
            checked={updates.state?.enabled ?? true} disabled={!updates.state || Boolean(updates.busy)}
            onCheckedChange={enabled => void updates.run({ action: 'enable', enabled })} />
        </label>
        <p className="text-sm text-muted-foreground">启动时每 7 天最多检查一次 GitHub 正式版。不会自动下载或安装。</p>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="button" size="sm" variant="outline" disabled={Boolean(updates.busy)} onClick={() => void updates.run({ action: 'check' })}>
            {updates.busy === 'check' ? '正在检查…' : '检查更新'}
          </Button>
          <span role="status" className="text-sm">{updates.message}</span>
        </div>
      </CardContent>
    </Card>

    <Card className="clean-settings-group lg:grid">
      <CardHeader className="grid gap-2.5">
        <h2><FolderOutput aria-hidden="true" size={18} />视频下载</h2>
        <p>设置视频保存目录（默认工作区 <code>data/downloads</code>）与默认画质上限。更改后立即对新下载生效，无需重启服务。</p>
      </CardHeader>
      <CardContent className="grid min-w-0 gap-4">
        <form aria-label="视频下载存储目录" className="grid gap-3" onSubmit={event => {
          event.preventDefault();
          const trimmed = draft.download_directory.trim();
          void persist({ download_directory: trimmed }, false, `下载目录已切换为 ${trimmed}`);
        }}>
          <label className="clean-field" htmlFor="clean-download_directory">存储目录（本机绝对路径）
            <div className="flex flex-wrap items-center gap-2">
              <input id="clean-download_directory" className="clean-editor-input min-w-0 flex-1" required disabled={busy || pickingDir} maxLength={1024} value={draft.download_directory} onChange={event => field('download_directory', event.target.value)} />
              <BeamHover radius={8} disabled={busy || pickingDir}><Button type="button" variant="outline" className="clean-control h-10 rounded-lg px-3.5 shrink-0" disabled={busy || pickingDir} onClick={() => void pickDownloadDirectory()}>
                <FolderOpen aria-hidden="true" size={15} />{pickingDir ? '等待选择…' : '浏览文件夹…'}
              </Button></BeamHover>
            </div>
          </label>
          <div className="flex flex-wrap items-center gap-2.5">
            <BeamHover radius={8} disabled={busy || !downloadDirDirty}><Button type="submit" variant="secondary" className="clean-control rounded-lg px-4" disabled={busy || !downloadDirDirty}>{busy ? '保存中…' : '保存下载目录'}</Button></BeamHover>
            {!downloadDirIsDefault && <Button type="button" variant="ghost" size="sm" className="h-9 rounded-lg px-3" disabled={busy || pickingDir} onClick={() => field('download_directory', settings.defaults.download_directory)}>填回默认目录</Button>}
            <span className="text-xs text-muted-foreground" role="status">{downloadDirDirty ? '有未保存的目录修改，点击「保存下载目录」立即生效' : '已生效 · 新下载将保存至此目录'}</span>
          </div>
        </form>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3.5 text-sm">
          <div className="grid gap-0.5">
            <span>下载画质上限</span>
            <span className="text-xs text-muted-foreground">按上限选取最接近的可用清晰度，即时生效</span>
          </div>
          <SegmentedStrip
            ariaLabel="下载画质上限"
            disabled={busy}
            value={settings.settings.download_quality}
            onValueChange={next => void persist({ download_quality: next as Settings['download_quality'] }, false, `默认下载画质已切换为 ${next === 'best' ? '最佳可用' : next}`)}
            items={[
              { value: 'best', label: '最佳可用' },
              { value: '1080p', label: '1080p' },
              { value: '720p', label: '720p' },
              { value: '480p', label: '480p' },
            ]}
          />
        </div>
      </CardContent>
    </Card>

    <Card className="clean-settings-group lg:grid">
      <CardHeader className="grid gap-3">
        <h2><Sparkles aria-hidden="true" size={18} />AI 模型与分析 API</h2>
        <p>填写一个或多个 OpenAI 兼容接口（如 DeepSeek、Gemini、OpenAI、阿里云百炼或本机 Ollama）。支持实时拉取主流可用模型并自由切换；密钥仅保存于本机 <code>data/ai_providers.json</code>。</p>
        {storageEncrypted ? <div><Badge variant="secondary">本机 Windows DPAPI 加密落盘</Badge></div> : <div><Badge variant="outline">本机仅当前用户可读权限（0600）保存</Badge></div>}
        <div><HaloButton type="button" disabled={providerBusy} onClick={openCreateProvider}><span className="flex items-center gap-1.5"><Plus aria-hidden="true" size={15} />添加模型配置</span></HaloButton></div>
      </CardHeader>
      <CardContent className="grid min-w-0 gap-3">
        {providerError && <p role="alert" className="text-sm text-destructive">{providerError}</p>}
        {providersLoading && <p className="text-sm text-muted-foreground" role="status">正在读取已保存的模型配置…</p>}
        {!providersLoading && providers.length === 0 && <div className="grid gap-1.5 text-sm text-muted-foreground">
          <p className="m-0 font-medium text-foreground">尚未配置 AI 模型 API</p>
          <p className="m-0">点击左侧「添加模型配置」，可从 DeepSeek、Gemini、OpenAI 或本机 Ollama 预设快速填充。</p>
        </div>}
        {!providersLoading && providers.length > 0 && <div className="clean-settings-list">
          {providers.map(item => <div key={item.id} className="clean-settings-row">
            <div className="flex flex-wrap items-center gap-1.5">
              <strong className="text-sm font-semibold">{item.name}</strong>
              {item.is_default && <Badge variant="outline" className="clean-badge-ai">默认</Badge>}
              <Badge variant="secondary">{item.supports_vision ? '支持看图' : '纯文本推理'}</Badge>
              {item.thinking_enabled && <Badge variant="outline">深度思考</Badge>}
              {item.is_local && <Badge variant="outline">本机服务</Badge>}
            </div>
            <div className="grid gap-1 text-xs text-muted-foreground tabular-nums">
              <span className="break-all">默认模型：<code>{displayModelId(item.model)}</code> · 抽样最多 {item.max_frames} 帧</span>
              <span className="break-all">接口：<code>{item.base_url}</code></span>
              <span>API Key：{item.has_api_key ? <code>{item.api_key_masked}</code> : (item.is_local ? '本机免密' : '未填写')}</span>
            </div>
            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              <BeamHover radius={8} disabled={Boolean(testingId) || providerBusy}><Button type="button" variant="outline" size="sm" className="h-9 rounded-lg px-3" disabled={Boolean(testingId) || providerBusy} onClick={() => void testProvider(item)}>
                <PlugZap aria-hidden="true" size={14} />{testingId === item.id ? '测试中…' : '测试连通性'}
              </Button></BeamHover>
              {!item.is_default && <BeamHover radius={8} disabled={providerBusy}><Button type="button" variant="outline" size="sm" className="h-9 rounded-lg px-3" disabled={providerBusy} onClick={() => void setDefaultProvider(item)}>
                <Star aria-hidden="true" size={14} />设为默认
              </Button></BeamHover>}
              <BeamHover radius={8} disabled={providerBusy}><Button type="button" variant="ghost" size="sm" className="h-9 rounded-lg px-3" disabled={providerBusy} onClick={() => openEditProvider(item)}>
                <Pencil aria-hidden="true" size={14} />编辑
              </Button></BeamHover>
              <Button type="button" variant="ghost" size="sm" className="h-9 rounded-lg px-3 text-destructive" disabled={providerBusy} onClick={() => setDeletingProvider(item)}>
                <Trash2 aria-hidden="true" size={14} />删除
              </Button>
            </div>
          </div>)}
        </div>}
      </CardContent>
    </Card>

    <div className="clean-save-row">
      <div className="grid gap-0.5 mr-auto">
        <h2>恢复全部默认设置</h2>
        <span className="text-xs text-muted-foreground">将重置外观与视频下载设置为初始默认值，不影响 AI 模型配置、收藏与报告。</span>
      </div>
      <BeamHover radius={8} disabled={busy}><Button type="button" variant="outline" className="clean-control rounded-lg px-4" disabled={busy} onClick={() => setReset(true)}>恢复默认设置</Button></BeamHover>
    </div>

    <AnimatePresence initial={false}>{reset && <CleanDialog title="恢复默认设置" compact busy={busy} onClose={() => setReset(false)}>
      <p className="m-0 text-sm text-muted-foreground">将恢复并保存所有默认偏好（含外观设置），AI 模型配置、收藏与笔记保留。</p>
      <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
        <Button className="clean-control rounded-lg" type="button" variant="outline" disabled={busy} onClick={() => setReset(false)}>取消</Button>
        <Button className="clean-danger-btn rounded-lg px-4" variant="destructive" type="button" disabled={busy} onClick={() => void persist(settings.defaults, true)}>确认恢复并保存</Button>
      </footer>
    </CleanDialog>}</AnimatePresence>

    <AnimatePresence initial={false}>{providerDialog && <CleanDialog title={providerDialog.mode === 'create' ? '添加 AI 模型配置' : '编辑 AI 模型配置'} busy={providerBusy} onClose={() => setProviderDialog(null)}>
      <form className="grid gap-4" onSubmit={event => void submitProvider(event)}>
        {presets.length > 0 && <Choice neutral inDialog label="快速预设（可选）" disabled={providerBusy} value={providerForm.presetId}
          options={[...presets.map(item => ({ value: item.preset_id, label: item.name })), { value: 'custom', label: '自定义 OpenAI 兼容接口' }]}
          onChange={applyPreset} />}
        {selectedPreset && <p className="m-0 text-xs text-muted-foreground">{selectedPreset.notes}</p>}
        <label className="clean-field" htmlFor="ai-provider-name">配置名称
          <input id="ai-provider-name" className="clean-editor-input" required maxLength={80} disabled={providerBusy} placeholder="例如：Google Gemini / DeepSeek" value={providerForm.name} onChange={event => setProviderForm(current => ({ ...current, name: event.target.value }))} />
        </label>
        <label className="clean-field" htmlFor="ai-provider-url">API Base URL
          <input id="ai-provider-url" className="clean-editor-input" required maxLength={500} disabled={providerBusy} placeholder="https://api.deepseek.com/v1" value={providerForm.base_url} onChange={event => setProviderForm(current => ({ ...current, base_url: event.target.value }))} />
        </label>
        <label className="clean-field" htmlFor="ai-provider-key">API Key{keyRequired ? '（必填）' : '（可选）'}
          {providerDialog.mode === 'edit' && providerDialog.target?.has_api_key && <span className="text-xs text-muted-foreground">
            当前已保存：<code>{providerDialog.target.api_key_masked}</code>（留空不变，重新输入即覆盖）
          </span>}
          <input id="ai-provider-key" name="ft_api_token_secret" className="clean-editor-input" type="text" autoComplete="off" spellCheck={false} maxLength={512} disabled={providerBusy}
            placeholder={providerDialog.mode === 'edit' && providerDialog.target?.has_api_key
              ? '已有 API 密钥（留空不变，或重新填入覆盖）'
              : (isLoopbackBaseUrl(providerForm.base_url) ? '本机 Ollama 通常无需填写' : '填入接口 API Key')}
            value={providerForm.api_key} onChange={event => setProviderForm(current => ({ ...current, api_key: event.target.value }))} />
          <span className="text-xs text-muted-foreground">提交后仅保存在本机 <code>data/ai_providers.json</code>（{storageEncrypted ? '经 Windows DPAPI 加密落盘' : '无系统 DPAPI 时以 0600 仅当前用户可读权限保存原始密钥'}），不会触发浏览器密码同步，列表与日志仅显示掩码尾号。</span>
        </label>
        <div className="grid gap-3 border-t border-border pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-medium text-muted-foreground">默认模型（填完接口与 Key 后建议拉取实时列表）</span>
            <div className="flex flex-wrap items-center gap-3">
              {hiddenDraftCount > 0 && <label className="flex items-center gap-1.5 text-xs text-muted-foreground">显示全部（{draftModels.length}）
                <HaloSwitch aria-label="显示全部可用模型" className={draftShowAll ? 'clean-switch-checked' : undefined} checked={draftShowAll} disabled={providerBusy} onCheckedChange={setDraftShowAll} />
              </label>}
              <Button type="button" variant="outline" size="sm" className="h-9 rounded-lg px-3" disabled={!canFetchDraftModels || draftModelsLoading || providerBusy} onClick={() => void fetchDraftModels()}>
                <RefreshCw aria-hidden="true" size={13} />{draftModelsLoading ? '拉取中…' : '拉取可用模型'}
              </Button>
            </div>
          </div>
          {visibleDraftModels.length > 0 && <Choice neutral inDialog label="默认模型" disabled={providerBusy}
            value={draftCustomModel ? '__custom__' : (visibleDraftModels.some(m => displayModelId(m.id) === displayModelId(providerForm.model)) ? displayModelId(providerForm.model) : '__custom__')}
            placeholder="选择一个可用模型"
            options={[
              ...visibleDraftModels.map(m => ({ value: displayModelId(m.id), label: formatModelChoiceLabel(m) })),
              { value: '__custom__', label: '手动输入其他模型 ID…' },
            ]}
            onChange={applyPickedModel} />}
          {draftModelsNote && <p className="m-0 text-xs text-muted-foreground">{draftModelsNote}</p>}
          <div className="grid items-end gap-3 sm:grid-cols-2">
            {(visibleDraftModels.length === 0 || draftCustomModel || !visibleDraftModels.some(m => displayModelId(m.id) === displayModelId(providerForm.model))) && <label className="clean-field" htmlFor="ai-provider-model">
              <span>{visibleDraftModels.length > 0 ? '自定义模型 ID' : '默认模型 ID'}</span>
              <input id="ai-provider-model" className="clean-editor-input" required maxLength={120} disabled={providerBusy} placeholder="例如：gemini-4-carbon / deepseek-flash" value={providerForm.model} onChange={event => setProviderForm(current => ({ ...current, model: event.target.value }))} />
            </label>}
            <label className="clean-field" htmlFor="ai-provider-frames">
              <span>默认抽样关键帧（1–64）</span>
              <input id="ai-provider-frames" className="clean-editor-input tabular-nums" type="number" min={1} max={64} required disabled={providerBusy} value={String(providerForm.max_frames)} onChange={event => setProviderForm(current => ({ ...current, max_frames: Number(event.target.value) || 24 }))} />
            </label>
          </div>
        </div>
        <div className="grid gap-3 border-t border-border pt-3 text-sm">
          <label className="flex items-center justify-between gap-4">支持视觉图片输入（直接看关键帧）
            <HaloSwitch aria-label="支持视觉图片输入" className={providerForm.supports_vision ? 'clean-switch-checked' : undefined} checked={providerForm.supports_vision} disabled={providerBusy} onCheckedChange={checked => setProviderForm(current => ({ ...current, supports_vision: checked }))} />
          </label>
          <label className="flex items-center justify-between gap-4">默认开启深度思考（支持 DeepSeek / Gemini / OpenAI 推理模型）
            <HaloSwitch aria-label="默认开启深度思考" className={providerForm.thinking_enabled ? 'clean-switch-checked' : undefined} checked={providerForm.thinking_enabled} disabled={providerBusy} onCheckedChange={checked => setProviderForm(current => ({ ...current, thinking_enabled: checked }))} />
          </label>
          <label className="flex items-center justify-between gap-4">设为默认分析模型
            <HaloSwitch aria-label="设为默认分析模型" className={providerForm.is_default ? 'clean-switch-checked' : undefined} checked={providerForm.is_default} disabled={providerBusy} onCheckedChange={checked => setProviderForm(current => ({ ...current, is_default: checked }))} />
          </label>
        </div>
        <DialogFormActions label={providerDialog.mode === 'create' ? '添加并保存' : '保存修改'} valid={providerValid} busy={providerBusy} onCancel={() => setProviderDialog(null)} />
      </form>
    </CleanDialog>}</AnimatePresence>

    <AnimatePresence initial={false}>{deletingProvider && <CleanDialog title="删除模型配置" compact busy={providerBusy} onClose={() => setDeletingProvider(null)}>
      <p className="m-0 text-sm text-muted-foreground">确定删除「{deletingProvider.name}」吗？已生成的历史分析报告会完整保留。</p>
      <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
        <Button className="clean-control rounded-lg" type="button" variant="outline" disabled={providerBusy} onClick={() => setDeletingProvider(null)}>取消</Button>
        <Button className="clean-danger-btn rounded-lg px-4" type="button" variant="destructive" disabled={providerBusy} onClick={() => void confirmDeleteProvider()}>确认删除</Button>
      </footer>
    </CleanDialog>}</AnimatePresence>
  </section>;
}
