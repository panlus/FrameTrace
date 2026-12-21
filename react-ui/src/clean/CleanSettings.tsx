import { AnimatePresence } from 'motion/react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { storageSize } from './storageSize';
import { HardDrive, SlidersHorizontal, FolderOutput, FolderOpen, Sparkles, Plus, PlugZap, Star, Pencil, Trash2, RefreshCw, Cpu, Download, Wrench } from 'lucide-react';
import type { useUpdates } from './useUpdates';
import { api, errorMessage, isAbort } from '../api';
import { Badge } from '../components/ui/badge';
import { Card, CardHeader, CardContent } from '../components/ui/card';
import { HaloProgress } from '../components/ui/halo-progress';
import { HaloSwitch } from '../components/ui/halo-switch';
import { Button } from '../components/ui/button';
import type { StorageUsage, AIProvider, AIProviderInput, AIProviderModelInfo, AIProviderPreset, LocalAIStatus, Notify, Settings, SettingsResponse, WhisperDownloadSource } from '../types';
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

function StorageSection({ notify, reload }: { notify: Notify; reload: () => void }) {
  const [usage, setUsage] = useState<StorageUsage | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const refresh = useCallback(async () => {
    setBusy(true);
    setError('');
    try { setUsage(await api.storage()); }
    catch (reason) { setError(errorMessage(reason)); }
    finally { setBusy(false); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);
  async function clear() {
    setBusy(true);
    try {
      const result = await api.clearAnalysis();
      setUsage(result.usage);
      setConfirm(false);
      reload();
      if (result.failed) notify(`${result.failed} 张缓存图片未能清理，请检查文件占用和权限后重试。`, 'error');
      else notify('已清理分析缓存，报告和配图已保留。', 'success');
    } catch (reason) { notify(errorMessage(reason), 'error'); }
    finally { setBusy(false); }
  }
  return <Card className="clean-settings-group lg:grid">
    <CardHeader><h2><HardDrive aria-hidden="true" size={18} />存储空间</h2>
      <p>仅统计已关联且能找到的视频。<strong className="font-bold text-primary">共用图片只计一次</strong>。数据库按内容大小估算，实际释放的空间可能较少。</p>
    </CardHeader>
    <CardContent className="grid max-w-md gap-3.5">
      {error && <p role="alert">{error}</p>}
      {usage ? <dl className="grid gap-3 text-sm">
        {Object.entries({ '本地视频': usage.video_bytes, '研究报告及配图': usage.report_bytes, '可清理的分析缓存': usage.cache_bytes }).map(([label, bytes]) =>
          <div key={label} className="flex items-center justify-between gap-3"><dt>{label}</dt>
            <dd className="font-bold text-primary tabular-nums">{storageSize(bytes)}</dd></div>)}
      </dl> : busy && <p role="status">正在统计…</p>}
      <div className="flex flex-wrap gap-3">
        <Button type="button" size="sm" variant="outline" disabled={busy || !usage?.cache_bytes} onClick={() => setConfirm(true)}>清理分析缓存</Button>
        <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => void refresh()}><RefreshCw size={14} />重新统计</Button>
      </div>
    </CardContent>
    <AnimatePresence initial={false}>{confirm && usage && <CleanDialog title="清理分析缓存" compact busy={busy} onClose={() => setConfirm(false)}>
      <div className="grid gap-2 text-sm text-muted-foreground">
        <p>将清理全库约 <strong className="font-bold text-primary">{storageSize(usage.cache_bytes)}</strong> 的分析缓存。</p>
        <p><strong className="font-bold text-primary">研究报告和配图</strong>都会保留，收藏和本地视频不受影响。</p>
        <p>再次分析时可能需要<strong className="font-bold text-primary">重新切分和转录</strong>。</p>
      </div>
      <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
        <Button type="button" variant="outline" disabled={busy} onClick={() => setConfirm(false)}>取消</Button>
        <Button type="button" variant="destructive" className="clean-danger-btn rounded-lg px-4" disabled={busy} onClick={() => void clear()}>确认清理</Button>
      </footer>
    </CleanDialog>}</AnimatePresence>
  </Card>;
}

const whisperSourceItems: { value: WhisperDownloadSource; label: string }[] = [
  { value: 'auto', label: '自动（推荐）' },
  { value: 'modelscope', label: '魔搭社区' },
  { value: 'hf_mirror', label: 'HF 镜像' },
  { value: 'huggingface', label: 'HF 官方' },
];

function formatSpeed(bps: number | null | undefined): string {
  if (typeof bps !== 'number' || !Number.isFinite(bps) || bps <= 0) return '';
  if (bps >= 1048576) return `${(bps / 1048576).toFixed(1)} MiB/s`;
  if (bps >= 1024) return `${(bps / 1024).toFixed(0)} KiB/s`;
  return `${Math.round(bps)} B/s`;
}

function LocalAISection({ notify, reload }: { notify: Notify; reload: () => void }) {
  const [status, setStatus] = useState<LocalAIStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirmRepair, setConfirmRepair] = useState(false);

  const load = useCallback(async (signal?: AbortSignal) => {
    setError('');
    try {
      const next = await api.localAIStatus(signal);
      if (!signal?.aborted) setStatus(next);
    } catch (reason) {
      if (!signal?.aborted && !isAbort(reason)) setError(errorMessage(reason));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const activeTask = status?.task && ['queued', 'running', 'cancelling'].includes(status.task.status) ? status.task : null;
  const activeTaskId = activeTask?.id ?? null;
  const lastTaskId = useRef<string | null>(null);
  const reloadRef = useRef(reload);
  reloadRef.current = reload;
  const notifyRef = useRef(notify);
  notifyRef.current = notify;

  useEffect(() => {
    if (!activeTaskId) return;
    lastTaskId.current = activeTaskId;
    let cancelled = false;
    let timer: number | undefined;
    const controller = new AbortController();
    const poll = async () => {
      try {
        const next = await api.localAIStatus(controller.signal);
        if (cancelled) return;
        setStatus(next);
        const done = next.task && !['queued', 'running', 'cancelling'].includes(next.task.status);
        if (done && next.task) {
          if (lastTaskId.current === next.task.id) {
            lastTaskId.current = null;
            reloadRef.current();
            if (next.task.status === 'completed') notifyRef.current(next.task.message, 'success');
            else if (next.task.status === 'failed') notifyRef.current(next.task.message, 'error');
            else if (next.task.status === 'cancelled') notifyRef.current(next.task.message, 'info');
          }
          return;
        }
      } catch {
        if (cancelled) return;
      }
      if (!cancelled) timer = window.setTimeout(() => { void poll(); }, 900);
    };
    timer = window.setTimeout(() => { void poll(); }, 900);
    return () => {
      cancelled = true;
      controller.abort();
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [activeTaskId]);

  async function runSetup(mode: 'install' | 'repair') {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const res = await api.startLocalAISetup(mode);
      setStatus(res.status);
      setConfirmRepair(false);
      notify(mode === 'repair' ? '已开始重新初始化本地 AI 环境…' : '已开始后台初始化本地 AI 环境…', 'info');
    } catch (reason) {
      const msg = errorMessage(reason);
      setError(msg);
      notify(msg, 'error');
    } finally {
      setBusy(false);
    }
  }

  async function runDownloadModel() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const res = await api.downloadWhisperModel();
      setStatus(res.status);
      if (res.reused) notify('默认语音模型 large-v3-turbo 已就绪，无需重复下载。', 'success');
      else notify('已开始在后台下载默认语音模型 large-v3-turbo…', 'info');
    } catch (reason) {
      const msg = errorMessage(reason);
      setError(msg);
      notify(msg, 'error');
    } finally {
      setBusy(false);
    }
  }

  async function cancelTask() {
    if (busy) return;
    setBusy(true);
    try {
      const res = await api.cancelLocalAI();
      setStatus(res.status);
      notify('已请求取消本地 AI 任务。', 'info');
    } catch (reason) {
      notify(errorMessage(reason), 'error');
    } finally {
      setBusy(false);
    }
  }

  async function updateSource(source: WhisperDownloadSource) {
    if (busy) return;
    setBusy(true);
    try {
      const next = await api.updateLocalAI({ whisper_download_source: source });
      setStatus(next);
      notify('语音模型下载源已保存。', 'success');
    } catch (reason) {
      notify(errorMessage(reason), 'error');
    } finally {
      setBusy(false);
    }
  }

  async function openFolder() {
    try {
      await api.openLocalAIFolder();
    } catch (reason) {
      notify(errorMessage(reason), 'error');
    }
  }

  const comps = status?.components;
  const allEnvReady = Boolean(status?.ready.preprocess && status?.ready.transcribe && status?.ready.vocal_separation);
  const setupLabel = !comps?.venv.exists
    ? '一键初始化本地 AI 环境'
    : comps.venv.stale
      ? '修复本地 AI 环境'
      : '补齐缺失组件';
  const speedText = activeTask ? formatSpeed(activeTask.speed_bps) : '';
  const sceneEngines = comps?.scene_detect
    ? [comps.scene_detect.transnetv2 ? 'TransNetV2' : '', comps.scene_detect.pyscenedetect ? 'PySceneDetect' : ''].filter(Boolean).join(' · ')
    : '';

  return <Card id="clean-local-ai-settings" className="clean-settings-group lg:grid">
    <CardHeader className="grid gap-2.5">
      <h2><Cpu aria-hidden="true" size={18} />本地分析环境</h2>
      <p>镜头切分与语音转录使用独立隔离环境，避免与其他 Python 项目的依赖冲突。首次使用可在下方<strong className="font-bold text-primary">一键初始化</strong>并预下载模型，完成后<strong className="font-bold text-primary">无需重启</strong>即可生效。</p>
      {status && <p className="text-xs text-muted-foreground">检测硬件：<strong className="font-bold text-primary">{status.hardware.label}</strong></p>}
      {status?.hardware.is_cpu_only && <p className="text-xs text-muted-foreground">当前为<strong className="font-bold text-primary">纯 CPU 模式</strong>，语音转录继续使用 <strong className="font-bold text-primary">large-v3-turbo</strong> 模型，长视频耗时较长。</p>}
    </CardHeader>
    <CardContent className="grid min-w-0 gap-4">
      {error && <p role="alert" className="m-0 text-sm text-destructive">{error}</p>}
      {loading && !status && <p role="status" className="m-0 text-sm text-muted-foreground">正在检测本机分析环境…</p>}
      {status && comps && <>
        <div className="grid gap-2 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>FFmpeg（视频处理）</span>
            <Badge variant={comps.ffmpeg.ready ? 'secondary' : 'destructive'}>{comps.ffmpeg.ready ? '已就绪' : '未检测到'}</Badge>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>FFprobe（媒体与音轨探测）</span>
            <Badge variant={comps.ffprobe.ready ? 'secondary' : 'destructive'}>{comps.ffprobe.ready ? '已就绪' : (comps.ffmpeg.ready ? '缺失配套工具' : '未检测到')}</Badge>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>Python 分析环境</span>
            <Badge variant={comps.venv.ready ? 'secondary' : 'outline'}>{comps.venv.ready ? '已就绪' : (comps.venv.stale ? '路径已失效' : '未初始化')}</Badge>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>镜头切分引擎</span>
            <Badge variant={comps.scene_detect.ready ? 'secondary' : 'outline'}>{comps.scene_detect.ready ? (sceneEngines || '已就绪') : '未安装'}</Badge>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>语音转录（Faster-Whisper）</span>
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={comps.faster_whisper.ready ? 'secondary' : 'outline'}>{comps.faster_whisper.ready ? '组件已就绪' : '未安装'}</Badge>
              <Badge variant={comps.faster_whisper.model_cached ? 'outline' : 'secondary'} className={comps.faster_whisper.model_cached ? 'clean-badge-ai' : undefined}>
                {comps.faster_whisper.model_cached ? 'large-v3-turbo 已缓存' : '模型待下载（约 1.5 GiB）'}
              </Badge>
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>MV 人声分离（Audio-Separator）</span>
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={comps.vocal_separation.ready ? 'secondary' : 'outline'}>{comps.vocal_separation.ready ? '组件已就绪' : '未安装'}</Badge>
              {comps.vocal_separation.ready && <Badge variant="outline">{comps.vocal_separation.model_cached ? 'BS-RoFormer 已缓存' : '首次分离时下载'}</Badge>}
            </div>
          </div>
        </div>

        {!comps.ffprobe.ready && <p className="m-0 text-xs text-destructive">{comps.ffprobe.message}</p>}
        {comps.venv.stale && <p className="m-0 text-xs text-destructive">{comps.venv.message}</p>}

        {status.task && (activeTask || status.task.status === 'failed' || status.task.status === 'completed') && <div className="grid gap-2 rounded-lg border border-border p-3" role="status">
          <HaloProgress
            label={`${status.task.message}${speedText ? ` · ${speedText}` : ''}`}
            value={activeTask && status.task.percent === 0 ? null : status.task.percent}
            showValue={Boolean(activeTask ? status.task.percent > 0 : true)}
          />
          {activeTask && <div className="flex justify-end">
            <Button type="button" size="sm" variant="outline" className="clean-control rounded-lg" disabled={busy || status.task.status === 'cancelling'} onClick={() => void cancelTask()}>
              {status.task.status === 'cancelling' ? '取消中…' : '取消'}
            </Button>
          </div>}
          {status.task.log_tail.length > 0 && <details className="text-xs text-muted-foreground">
            <summary className="cursor-pointer">查看安装日志（最近 {status.task.log_tail.length} 行）</summary>
            <pre className="clean-selectable mt-2 max-h-44 overflow-auto whitespace-pre-wrap break-all rounded-md border border-border p-2">{status.task.log_tail.join('\n')}</pre>
          </details>}
        </div>}

        <div className="flex flex-wrap items-center gap-2.5">
          {!allEnvReady ? <HaloButton type="button" disabled={busy || Boolean(activeTask)} onClick={() => void runSetup('install')}>
            <span className="flex items-center gap-1.5"><Wrench aria-hidden="true" size={14} />{setupLabel}</span>
          </HaloButton> : <BeamHover radius={8} disabled={busy || Boolean(activeTask)}>
            <Button type="button" size="sm" variant="outline" className="clean-control rounded-lg" disabled={busy || Boolean(activeTask)} onClick={() => setConfirmRepair(true)}>
              <Wrench aria-hidden="true" size={14} />重新初始化 / 修复
            </Button>
          </BeamHover>}
          {!comps.faster_whisper.model_cached && <BeamHover radius={8} disabled={busy || Boolean(activeTask)}>
            <Button type="button" size="sm" variant="outline" className="clean-control rounded-lg" disabled={busy || Boolean(activeTask)} onClick={() => void runDownloadModel()}>
              <Download aria-hidden="true" size={14} />预先下载默认语音模型
            </Button>
          </BeamHover>}
          <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => void load()}>
            <RefreshCw aria-hidden="true" size={14} />重新检测
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => void openFolder()}>
            <FolderOpen aria-hidden="true" size={14} />打开模型目录
          </Button>
        </div>

        <div className="grid gap-2 border-t border-border pt-3.5 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>语音模型下载源</span>
            <SegmentedStrip
              ariaLabel="语音模型下载源"
              disabled={busy}
              value={status.config.whisper_download_source}
              onValueChange={next => void updateSource(next as WhisperDownloadSource)}
              items={whisperSourceItems}
            />
          </div>
          <p className="m-0 text-xs text-muted-foreground">默认 <strong className="font-bold text-primary">自动（推荐）</strong>：优先 Hugging Face，连接失败或长时间低速时自动切换至<strong className="font-bold text-primary">魔搭社区</strong>并校验文件完整性。MV 人声分离模型来自上游 GitHub Releases，首次使用自动下载。</p>
          <div className="grid gap-1 text-xs text-muted-foreground">
            <span>分析环境位置：<code className="clean-selectable break-all">{status.paths.venv_dir}</code></span>
            <span>手动放置语音模型目录：<code className="clean-selectable break-all">{status.paths.whisper_manual_dir}</code></span>
          </div>
        </div>
      </>}
    </CardContent>
    <AnimatePresence initial={false}>{confirmRepair && <CleanDialog title="重新初始化本地 AI 环境" compact busy={busy} onClose={() => setConfirmRepair(false)}>
      <p className="m-0 text-sm text-muted-foreground">将重建 <code className="clean-selectable">tools/analysis/.venv</code> 并重新安装切镜与转录组件，期间需要联网下载数 GB 依赖。已下载的模型缓存、收藏与研究报告都会保留。</p>
      <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
        <Button type="button" variant="outline" disabled={busy} onClick={() => setConfirmRepair(false)}>取消</Button>
        <Button type="button" variant="destructive" className="clean-danger-btn rounded-lg px-4" disabled={busy} onClick={() => void runSetup('repair')}>确认修复</Button>
      </footer>
    </CleanDialog>}</AnimatePresence>
  </Card>;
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

    <StorageSection notify={notify} reload={reload} />

    <LocalAISection notify={notify} reload={reload} />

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
