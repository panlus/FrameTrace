import { localizedMessage, msg, plural, t, uiError, useLanguage } from './i18n';
import { AnimatePresence } from 'motion/react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { storageSize } from './storageSize';
import { HardDrive, SlidersHorizontal, FolderOutput, FolderOpen, Sparkles, Plus, PlugZap, Star, Pencil, Trash2, RefreshCw, Cpu, Download, Wrench } from 'lucide-react';
import type { useUpdates } from './useUpdates';
import { api, isAbort } from '../api';
import { Badge } from '../components/ui/badge';
import { Card, CardHeader, CardContent } from '../components/ui/card';
import { HaloProgress } from '../components/ui/halo-progress';
import { HaloSwitch } from '../components/ui/halo-switch';
import { Button } from '../components/ui/button';
import type { StorageUsage, AIProvider, AIProviderInput, AIProviderModelInfo, AIProviderPreset, LocalAIStatus, CleanNotify, UiMessage, Settings, SettingsResponse, WhisperDownloadSource } from '../types';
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
  if (m.supports_vision === true) tags.push(t('看图', 'Vision'));
  else if (m.supports_vision === false) tags.push(t('纯文本', 'Text only'));
  if (m.supports_video_input === true) tags.push(t('原生视频', 'Native video'));
  if (m.supports_thinking) tags.push(t('可思考', 'Reasoning'));
  return tags.length > 0 ? t(`${cleanId}（${tags.join(' · ')}）`, `${cleanId} (${tags.join(' · ')})`) : cleanId;
}

// Translate built-in suggestions only. Existing profiles and edited names are user data.
const englishPresets: Record<string, [string, string]> = {
  'deepseek-flash': ['DeepSeek Flash (vision)', 'Analyze keyframes directly and generate an illustrated report with DeepSeek-V4.1-Flash (1M context).'],
  'deepseek-v4-pro': ['DeepSeek V4 Pro (reasoning)', 'For visual analysis, pair this text model with DeepSeek Flash or a local Ollama vision model.'],
  'gemini-openai': ['Google Gemini (OpenAI-compatible)', 'Use a Google AI Studio key with the OpenAI-compatible endpoint to retrieve models available to your account.'],
  openai: ['OpenAI', 'OpenAI Chat Completions with vision support.'],
  minimax: ['MiniMax', 'OpenAI-compatible multimodal reasoning with MiniMax-M4 or M3.1-Flash.'],
  'dashscope-qwen-vl': ['Alibaba Cloud Qwen-VL', 'OpenAI-compatible API for Qwen vision models.'],
  openrouter: ['OpenRouter (multi-model)', 'Use a single key for Claude, Gemini, GPT, Qwen and other vision or reasoning models.'],
  'ollama-local': ['Local Ollama (RTX 4090 / 4060)', 'Run offline without a key, or pair a local vision model with a cloud reasoning model.'],
};

function presetName(item: AIProviderPreset) {
  return t(item.name, englishPresets[item.preset_id]?.[0] ?? item.name);
}

function emptyProviderForm(presets: AIProviderPreset[], isFirst: boolean): ProviderFormState {
  const first = presets[0];
  return {
    presetId: first?.preset_id ?? 'custom',
    name: first ? presetName(first) : '',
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

function StorageSection({ notify, reload }: { notify: CleanNotify; reload: () => void }) {
  const [usage, setUsage] = useState<StorageUsage | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<UiMessage>('');
  const refresh = useCallback(async () => {
    setBusy(true);
    setError('');
    try { setUsage(await api.storage()); }
    catch (reason) { setError(uiError(reason)); }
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
      if (result.failed) notify(msg(`${result.failed} 张缓存图片未能清理，请检查文件占用和权限后重试。`, `Could not clear ${result.failed} cached ${plural(result.failed, 'image')}. Check file permissions and close any apps using the files, then retry.`), 'error');
      else notify(msg('已清理分析缓存，报告和配图已保留。', 'Analysis cache cleared. Reports and images were kept.'), 'success');
    } catch (reason) { notify(uiError(reason), 'error'); }
    finally { setBusy(false); }
  }
  return <Card className="clean-settings-group lg:grid">
    <CardHeader><h2><HardDrive aria-hidden="true" size={18} />{t('存储空间', 'Storage')}</h2>
      <p>{t('仅统计已关联且能找到的视频。', 'Only linked videos found on disk are included. ')}<strong className="font-bold text-primary">{t('共用图片只计一次', 'Shared images count once')}</strong>{t('。数据库按内容大小估算，实际释放的空间可能较少。', '. Database sizes are estimates. Actual space freed may be lower.')}</p>
    </CardHeader>
    <CardContent className="grid max-w-md gap-3.5">
      {error && <p role="alert">{localizedMessage(error)}</p>}
      {usage ? <dl className="grid gap-3 text-sm">
        {Object.entries({ [t('本地视频', 'Local videos')]: usage.video_bytes, [t('研究报告及配图', 'Reports and images')]: usage.report_bytes, [t('可清理的分析缓存', 'Removable analysis cache')]: usage.cache_bytes }).map(([label, bytes]) =>
          <div key={label} className="flex items-center justify-between gap-3"><dt>{label}</dt>
            <dd className="font-bold text-primary tabular-nums">{storageSize(bytes)}</dd></div>)}
      </dl> : busy && <p role="status">{t('正在统计…', 'Calculating…')}</p>}
      <div className="flex flex-wrap gap-3">
        <Button type="button" size="sm" variant="outline" disabled={busy || !usage?.cache_bytes} onClick={() => setConfirm(true)}>{t('清理分析缓存', 'Clear analysis cache')}</Button>
        <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => void refresh()}><RefreshCw size={14} />{t('重新统计', 'Recalculate')}</Button>
      </div>
    </CardContent>
    <AnimatePresence initial={false}>{confirm && usage && <CleanDialog title={t('清理分析缓存', 'Clear analysis cache')} compact busy={busy} onClose={() => setConfirm(false)}>
      <div className="grid gap-2 text-sm text-muted-foreground">
        <p>{t('将清理全库约 ', 'This will clear about ')}<strong className="font-bold text-primary">{storageSize(usage.cache_bytes)}</strong>{t(' 的分析缓存。', ' of cached analysis data across the library.')}</p>
        <p><strong className="font-bold text-primary">{t('研究报告和配图', 'Reports and images')}</strong>{t('都会保留，收藏和本地视频不受影响。', ', saved entries and local videos will be kept.')}</p>
        <p>{t('再次分析时可能需要', 'Future analyses may need to ')}<strong className="font-bold text-primary">{t('重新切分和转录', 'detect shots and transcribe again')}</strong>{t('。', '.')}</p>
      </div>
      <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
        <Button type="button" variant="outline" disabled={busy} onClick={() => setConfirm(false)}>{t('取消', 'Cancel')}</Button>
        <Button type="button" variant="destructive" className="clean-danger-btn rounded-lg px-4" disabled={busy} onClick={() => void clear()}>{t('确认清理', 'Clear cache')}</Button>
      </footer>
    </CleanDialog>}</AnimatePresence>
  </Card>;
}

const whisperSourceItems: { value: WhisperDownloadSource; label: string }[] = [
  { value: 'auto', get label() { return t('自动（推荐）', 'Auto'); } },
  { value: 'modelscope', get label() { return t('魔搭社区', 'ModelScope'); } },
  { value: 'hf_mirror', get label() { return t('HF 镜像', 'HF mirror'); } },
  { value: 'huggingface', get label() { return t('HF 官方', 'HF'); } },
];

function formatSpeed(bps: number | null | undefined): string {
  if (typeof bps !== 'number' || !Number.isFinite(bps) || bps <= 0) return '';
  if (bps >= 1048576) return `${(bps / 1048576).toFixed(1)} MiB/s`;
  if (bps >= 1024) return `${(bps / 1024).toFixed(0)} KiB/s`;
  return `${Math.round(bps)} B/s`;
}

function LocalAISection({ notify, reload }: { notify: CleanNotify; reload: () => void }) {
  const [status, setStatus] = useState<LocalAIStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<UiMessage>('');
  const [busy, setBusy] = useState(false);
  const [confirmRepair, setConfirmRepair] = useState(false);

  const load = useCallback(async (signal?: AbortSignal) => {
    setError('');
    try {
      const next = await api.localAIStatus(signal);
      if (!signal?.aborted) setStatus(next);
    } catch (reason) {
      if (!signal?.aborted && !isAbort(reason)) setError(uiError(reason));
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
      notify(mode === 'repair' ? msg('已开始重新初始化本地 AI 环境…', 'Rebuilding the local AI environment…') : msg('已开始后台初始化本地 AI 环境…', 'Setting up local AI in the background…'), 'info');
    } catch (reason) {
      const failure = uiError(reason);
      setError(failure);
      notify(failure, 'error');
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
      if (res.reused) notify(msg('默认语音模型 large-v3-turbo 已就绪，无需重复下载。', 'The default speech model large-v3-turbo is ready.'), 'success');
      else notify(msg('已开始在后台下载默认语音模型 large-v3-turbo…', 'Downloading large-v3-turbo in the background…'), 'info');
    } catch (reason) {
      const failure = uiError(reason);
      setError(failure);
      notify(failure, 'error');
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
      notify(msg('已请求取消本地 AI 任务。', 'Cancellation requested for the local AI task.'), 'info');
    } catch (reason) {
      notify(uiError(reason), 'error');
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
      notify(msg('语音模型下载源已保存。', 'Speech model download source saved.'), 'success');
    } catch (reason) {
      notify(uiError(reason), 'error');
    } finally {
      setBusy(false);
    }
  }

  async function openFolder() {
    try {
      await api.openLocalAIFolder();
    } catch (reason) {
      notify(uiError(reason), 'error');
    }
  }

  const comps = status?.components;
  const allEnvReady = Boolean(status?.ready.preprocess && status?.ready.transcribe && status?.ready.vocal_separation);
  const setupLabel = !comps?.venv.exists
    ? t('一键初始化本地 AI 环境', 'Set up local AI')
    : comps.venv.stale
      ? t('修复本地 AI 环境', 'Repair local AI')
      : t('补齐缺失组件', 'Install missing components');
  const speedText = activeTask ? formatSpeed(activeTask.speed_bps) : '';
  const sceneEngines = comps?.scene_detect
    ? [comps.scene_detect.transnetv2 ? 'TransNetV2' : '', comps.scene_detect.pyscenedetect ? 'PySceneDetect' : ''].filter(Boolean).join(' · ')
    : '';

  return <Card id="clean-local-ai-settings" className="clean-settings-group lg:grid">
    <CardHeader className="grid gap-2.5">
      <h2><Cpu aria-hidden="true" size={18} />{t('本地分析环境', 'Local analysis')}</h2>
      <p>{t('镜头切分与语音转录使用独立隔离环境，避免与其他 Python 项目的依赖冲突。首次使用可在下方', 'Shot detection and transcription use a separate Python environment to avoid conflicts. To get started, ')}<strong className="font-bold text-primary">{t('一键初始化', 'set up local AI')}</strong>{t('并预下载模型，完成后', ' and download the model. Changes take effect ')}<strong className="font-bold text-primary">{t('无需重启', 'without restarting')}</strong>{t('即可生效。', '.')}</p>
      {status && <p className="text-xs text-muted-foreground">{t('检测硬件：', 'Hardware · ')}<strong className="font-bold text-primary">{localizedMessage(status.hardware.label)}</strong></p>}
      {status?.hardware.is_cpu_only && <p className="text-xs text-muted-foreground">{t('当前为', 'Using ')}<strong className="font-bold text-primary">{t('纯 CPU 模式', 'CPU only')}</strong>{t('，语音转录继续使用 ', ' with ')}<strong className="font-bold text-primary">large-v3-turbo</strong>{t(' 模型，长视频耗时较长。', '. Transcribing long videos may take more time.')}</p>}
    </CardHeader>
    <CardContent className="grid min-w-0 gap-4">
      {error && <p role="alert" className="m-0 text-sm text-destructive">{localizedMessage(error)}</p>}
      {loading && !status && <p role="status" className="m-0 text-sm text-muted-foreground">{t('正在检测本机分析环境…', 'Checking local analysis tools…')}</p>}
      {status && comps && <>
        <div className="grid gap-2 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{t('FFmpeg（视频处理）', 'FFmpeg (video processing)')}</span>
            <Badge variant={comps.ffmpeg.ready ? 'secondary' : 'destructive'}>{comps.ffmpeg.ready ? t('已就绪', 'Ready') : t('未检测到', 'Not detected')}</Badge>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{t('FFprobe（媒体与音轨探测）', 'FFprobe (media and audio detection)')}</span>
            <Badge variant={comps.ffprobe.ready ? 'secondary' : 'destructive'}>{comps.ffprobe.ready ? t('已就绪', 'Ready') : (comps.ffmpeg.ready ? t('缺失配套工具', 'Companion tool missing') : t('未检测到', 'Not detected'))}</Badge>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{t('Python 分析环境', 'Python environment')}</span>
            <Badge variant={comps.venv.ready ? 'secondary' : 'outline'}>{comps.venv.ready ? t('已就绪', 'Ready') : (comps.venv.stale ? t('路径已失效', 'Invalid path') : t('未初始化', 'Not set up'))}</Badge>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{t('镜头切分引擎', 'Shot detection')}</span>
            <Badge variant={comps.scene_detect.ready ? 'secondary' : 'outline'}>{comps.scene_detect.ready ? (sceneEngines || t('已就绪', 'Ready')) : t('未安装', 'Not installed')}</Badge>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{t('语音转录（Faster-Whisper）', 'Transcription (Faster-Whisper)')}</span>
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={comps.faster_whisper.ready ? 'secondary' : 'outline'}>{comps.faster_whisper.ready ? t('组件已就绪', 'Installed') : t('未安装', 'Not installed')}</Badge>
              <Badge variant={comps.faster_whisper.model_cached ? 'outline' : 'secondary'} className={comps.faster_whisper.model_cached ? 'clean-badge-ai' : undefined}>
                {comps.faster_whisper.model_cached ? t('large-v3-turbo 已缓存', 'large-v3-turbo cached') : t('模型待下载（约 1.5 GiB）', 'Download required (~1.5 GiB)')}
              </Badge>
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{t('MV 人声分离（Audio-Separator）', 'Vocal separation (Audio-Separator)')}</span>
            <div className="flex flex-wrap items-center gap-1.5">
              <Badge variant={comps.vocal_separation.ready ? 'secondary' : 'outline'}>{comps.vocal_separation.ready ? t('组件已就绪', 'Installed') : t('未安装', 'Not installed')}</Badge>
              {comps.vocal_separation.ready && <Badge variant="outline">{comps.vocal_separation.model_cached ? t('BS-RoFormer 已缓存', 'BS-RoFormer cached') : t('首次分离时下载', 'Downloads on first use')}</Badge>}
            </div>
          </div>
        </div>

        {!comps.ffprobe.ready && <p className="m-0 text-xs text-destructive">{localizedMessage(comps.ffprobe.message)}</p>}
        {comps.venv.stale && <p className="m-0 text-xs text-destructive">{localizedMessage(comps.venv.message)}</p>}

        {status.task && (activeTask || status.task.status === 'failed' || status.task.status === 'completed') && <div className="grid gap-2 rounded-lg border border-border p-3" role="status">
          <HaloProgress
            label={`${localizedMessage(status.task.message)}${speedText ? ` · ${speedText}` : ''}`}
            value={activeTask && status.task.percent === 0 ? null : status.task.percent}
            showValue={Boolean(activeTask ? status.task.percent > 0 : true)}
          />
          {activeTask && <div className="flex justify-end">
            <Button type="button" size="sm" variant="outline" className="clean-control rounded-lg" disabled={busy || status.task.status === 'cancelling'} onClick={() => void cancelTask()}>
              {status.task.status === 'cancelling' ? t('取消中…', 'Cancelling…') : t('取消', 'Cancel')}
            </Button>
          </div>}
          {status.task.log_tail.length > 0 && <details className="text-xs text-muted-foreground">
            <summary className="cursor-pointer">{t('查看安装日志（最近 ', 'View setup log (last ')}{status.task.log_tail.length}{t(' 行）', ` ${plural(status.task.log_tail.length, 'line')})`)}</summary>
            <pre className="clean-selectable mt-2 max-h-44 overflow-auto whitespace-pre-wrap break-all rounded-md border border-border p-2">{status.task.log_tail.join('\n')}</pre>
          </details>}
        </div>}

        <div className="flex flex-wrap items-center gap-2.5">
          {!allEnvReady ? <HaloButton type="button" disabled={busy || Boolean(activeTask)} onClick={() => void runSetup('install')}>
            <span className="flex items-center gap-1.5"><Wrench aria-hidden="true" size={14} />{setupLabel}</span>
          </HaloButton> : <BeamHover radius={8} disabled={busy || Boolean(activeTask)}>
            <Button type="button" size="sm" variant="outline" className="clean-control rounded-lg" disabled={busy || Boolean(activeTask)} onClick={() => setConfirmRepair(true)}>
              <Wrench aria-hidden="true" size={14} />{t('重新初始化 / 修复', 'Rebuild / repair')}
            </Button>
          </BeamHover>}
          {!comps.faster_whisper.model_cached && <BeamHover radius={8} disabled={busy || Boolean(activeTask)}>
            <Button type="button" size="sm" variant="outline" className="clean-control rounded-lg" disabled={busy || Boolean(activeTask)} onClick={() => void runDownloadModel()}>
              <Download aria-hidden="true" size={14} />{t('预先下载默认语音模型', 'Download speech model')}
            </Button>
          </BeamHover>}
          <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={() => void load()}>
            <RefreshCw aria-hidden="true" size={14} />{t('重新检测', 'Check again')}
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => void openFolder()}>
            <FolderOpen aria-hidden="true" size={14} />{t('打开模型目录', 'Open model folder')}
          </Button>
        </div>

        <div className="grid gap-2 border-t border-border pt-3.5 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span>{t('语音模型下载源', 'Speech model source')}</span>
            <SegmentedStrip
              className="flex-wrap" ariaLabel={t('语音模型下载源', 'Speech model source')}
              disabled={busy}
              value={status.config.whisper_download_source}
              onValueChange={next => void updateSource(next as WhisperDownloadSource)}
              items={whisperSourceItems}
            />
          </div>
          <p className="m-0 text-xs text-muted-foreground">{t('默认 ', 'The default, ')}<strong className="font-bold text-primary">{t('自动（推荐）', 'Auto')}</strong>{t('：优先 Hugging Face，连接失败或长时间低速时自动切换至', ', tries Hugging Face first. On a slow or failed connection, it switches to ')}<strong className="font-bold text-primary">{t('魔搭社区', 'ModelScope')}</strong>{t('并校验文件完整性。MV 人声分离模型来自上游 GitHub Releases，首次使用自动下载。', ' and checks file integrity. Vocal separation models download from GitHub Releases on first use.')}</p>
          <div className="grid gap-1 text-xs text-muted-foreground">
            <span>{t('分析环境位置：', 'Environment · ')}<code className="clean-selectable break-all">{status.paths.venv_dir}</code></span>
            <span>{t('手动放置语音模型目录：', 'Manual speech model folder · ')}<code className="clean-selectable break-all">{status.paths.whisper_manual_dir}</code></span>
          </div>
        </div>
      </>}
    </CardContent>
    <AnimatePresence initial={false}>{confirmRepair && <CleanDialog title={t('重新初始化本地 AI 环境', 'Rebuild local AI')} compact busy={busy} onClose={() => setConfirmRepair(false)}>
      <p className="m-0 text-sm text-muted-foreground">{t('将重建 ', 'FrameTrace will rebuild ')}<code className="clean-selectable">tools/analysis/.venv</code>{t(' 并重新安装切镜与转录组件，期间需要联网下载数 GB 依赖。已下载的模型缓存、收藏与研究报告都会保留。', ' and reinstall shot detection and transcription tools. This downloads several GB of dependencies. Cached models, saved videos and reports will be kept.')}</p>
      <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
        <Button type="button" variant="outline" disabled={busy} onClick={() => setConfirmRepair(false)}>{t('取消', 'Cancel')}</Button>
        <Button type="button" variant="destructive" className="clean-danger-btn rounded-lg px-4" disabled={busy} onClick={() => void runSetup('repair')}>{t('确认修复', 'Repair')}</Button>
      </footer>
    </CleanDialog>}</AnimatePresence>
  </Card>;
}

export function CleanSettings({ openGuide, updates, settings, onSaved, notify, reload }: { openGuide: () => void; updates: ReturnType<typeof useUpdates>; settings: SettingsResponse | null; onSaved: (value: SettingsResponse) => void; notify: CleanNotify; reload: () => void }) {
  useLanguage();
  const { palette: beamPalette, setPalette: setBeamPalette } = useBeamPalette();
  const [draft, setDraft] = useState<Settings | null>(settings?.settings ?? null); const [busy, setBusy] = useState(false); const [pickingDir, setPickingDir] = useState(false); const lock = useRef(false);
  const [reset, setReset] = useState(false); const [error, setError] = useState<UiMessage>('');
  const [providers, setProviders] = useState<AIProvider[]>([]);
  const [presets, setPresets] = useState<AIProviderPreset[]>([]);
  const [storageEncrypted, setStorageEncrypted] = useState(false);
  const [providersLoading, setProvidersLoading] = useState(true);
  const [providerError, setProviderError] = useState<UiMessage>('');
  const [providerDialog, setProviderDialog] = useState<{ mode: 'create' | 'edit'; target?: AIProvider } | null>(null);
  const [providerForm, setProviderForm] = useState<ProviderFormState>(() => emptyProviderForm([], true));
  const [providerBusy, setProviderBusy] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [deletingProvider, setDeletingProvider] = useState<AIProvider | null>(null);
  const [draftModels, setDraftModels] = useState<AIProviderModelInfo[]>([]);
  const [draftModelsLoading, setDraftModelsLoading] = useState(false);
  const [draftModelsNote, setDraftModelsNote] = useState<UiMessage>('');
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
        if (!signal?.aborted && !isAbort(reason)) setProviderError(uiError(reason));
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

  async function persist(patch: Partial<Settings>, full = false, successMessage = msg('设置已保存。', 'Settings saved.')) {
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
    } catch (reason) {
      const failure = uiError(reason);
      setError(failure);
      notify(failure, 'error');
    }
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
      const failure = uiError(reason);
      setError(failure);
      notify(failure, 'error');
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
      name: presetName(found),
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
      setDraftModelsNote(msg('请先填写 API Base URL。', 'Enter the API base URL first.'));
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
            ? msg(`原默认模型「${currentId}」未出现在当前接口实时列表中，已自动切换为推荐模型「${nextId}」（共拉取 ${liveOnly.length} 个可用模型）。`, `Retrieved ${liveOnly.length} ${plural(liveOnly.length, 'model')}. “${currentId}” wasn’t listed, so FrameTrace selected the recommended model “${nextId}”.`)
            : msg(`已从接口拉取 ${liveOnly.length} 个模型，已默认选中推荐模型「${nextId}」。`, `Retrieved ${liveOnly.length} ${plural(liveOnly.length, 'model')}. Selected the recommended “${nextId}”.`),
        );
      } else {
        setDraftModelsNote(
          res.source === 'live'
            ? msg(`已从接口拉取 ${effectiveModels.length} 个可用模型，切换下方默认模型会自动同步看图与思考能力。`, `Retrieved ${effectiveModels.length} ${plural(effectiveModels.length, 'model')}. Choosing a default updates vision and reasoning settings.`)
            : res.note || msg('未能从接口拉取列表，可手动输入模型 ID。', 'Could not retrieve models. Enter a model ID manually.'),
        );
      }
    } catch (reason) {
      setDraftModels([]);
      const failure = uiError(reason);
      setDraftModelsNote(msg(`拉取失败：${failure.zh}`, `Could not fetch models. ${failure.en}`));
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
        notify(msg(`已添加模型配置「${payload.name}」。`, `Added “${payload.name}”.`), 'success');
      } else if (providerDialog.target) {
        await api.updateAIProvider(providerDialog.target.id, payload);
        notify(msg(`已更新模型配置「${payload.name}」。`, `Updated “${payload.name}”.`), 'success');
      }
      setProviderDialog(null);
      loadProviders();
      reload();
    } catch (reason) {
      notify(uiError(reason), 'error');
    } finally {
      setProviderBusy(false);
    }
  }

  async function setDefaultProvider(item: AIProvider) {
    if (providerBusy) return;
    setProviderBusy(true);
    try {
      await api.updateAIProvider(item.id, { is_default: true });
      notify(msg(`已将「${item.name}」设为默认分析模型。`, `Set “${item.name}” as the default analysis model.`), 'success');
      loadProviders();
      reload();
    } catch (reason) {
      notify(uiError(reason), 'error');
    } finally {
      setProviderBusy(false);
    }
  }

  async function testProvider(item: AIProvider) {
    if (testingId) return;
    setTestingId(item.id);
    try {
      const res = await api.testAIProvider(item.id);
      notify(msg(`连通成功：${displayModelId(res.model)}（${res.latency_ms} ms）`, `Connected to ${displayModelId(res.model)} (${res.latency_ms} ms)`), 'success');
    } catch (reason) {
      const failure = uiError(reason);
      notify(msg(`连通测试失败：${failure.zh}`, `Connection test failed. ${failure.en}`), 'error');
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
      notify(msg(`已删除模型配置「${name}」。`, `Removed “${name}”.`), 'success');
      loadProviders();
      reload();
    } catch (reason) {
      notify(uiError(reason), 'error');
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

  if (!settings || !draft) return <section className="clean-page"><header className="clean-heading"><h1>{t('设置', 'Settings')}</h1><Button type="button" variant="outline" onClick={openGuide}>{t('支持的平台与设置', 'Supported platforms and setup')}</Button></header><p role="status">{t('设置尚未读取。', 'Settings have not loaded.')}</p><Button type="button" onClick={reload}>{t('重新读取', 'Reload')}</Button></section>;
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

  return <section className="clean-page clean-settings"><header className="clean-heading"><h1>{t('设置', 'Settings')}</h1><Button type="button" variant="outline" onClick={openGuide}>{t('支持的平台与设置', 'Supported platforms and setup')}</Button></header>
    {error && <p role="alert">{localizedMessage(error)}</p>}
    <Card className="clean-settings-group lg:grid"><CardHeader><h2><SlidersHorizontal aria-hidden="true" size={18} />{t('外观与动态', 'Appearance and motion')}</h2><p>{t('更改即时生效。减少动态也遵循系统偏好。', 'Changes apply immediately. Reduced motion also follows system preferences.')}</p></CardHeader><CardContent className="grid max-w-md gap-3.5">
      <label className="flex items-center justify-between gap-4 text-sm">{t('背景坐标网格', 'Background grid')}<HaloSwitch aria-label={t('背景坐标网格', 'Background grid')} className={settings.settings.glow_enabled ? 'clean-switch-checked' : undefined} checked={settings.settings.glow_enabled} disabled={busy} onCheckedChange={checked => void persist({ glow_enabled: checked })} /></label>
      <label className="flex items-center justify-between gap-4 text-sm">{t('减少动态效果', 'Reduce motion')}<HaloSwitch aria-label={t('减少动态效果', 'Reduce motion')} className={settings.settings.reduced_motion ? 'clean-switch-checked' : undefined} checked={settings.settings.reduced_motion} disabled={busy} onCheckedChange={checked => void persist({ reduced_motion: checked })} /></label>
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
        <span>{t('卡片流光边配色', 'Card glow')}</span>
        <SegmentedStrip
          ariaLabel={t('卡片流光边配色', 'Card glow')}
          value={beamPalette}
          onValueChange={next => setBeamPalette(next as BeamPalette)}
          items={[
            { value: 'colorful', label: t('彩虹流光', 'Rainbow') },
            { value: 'ice', label: t('冰青冷光', 'Ice blue') },
          ]}
        />
      </div>
    </CardContent></Card>

    <StorageSection notify={notify} reload={reload} />

    <LocalAISection notify={notify} reload={reload} />

    <Card className="clean-settings-group lg:grid">
      <CardHeader><h2><RefreshCw aria-hidden="true" size={18} />{t('软件更新', 'Software updates')}</h2>
        <p>FrameTrace {updates.state?.current} · Panlus Jing</p></CardHeader>
      <CardContent className="grid max-w-md gap-3.5">
        <label className="flex items-center justify-between gap-4 text-sm">{t('自动检查更新', 'Check for updates automatically')}
          <HaloSwitch aria-label={t('自动检查更新', 'Check for updates automatically')} className={updates.state?.enabled ? 'clean-switch-checked' : undefined}
            checked={updates.state?.enabled ?? true} disabled={!updates.state || Boolean(updates.busy)}
            onCheckedChange={enabled => void updates.run({ action: 'enable', enabled })} />
        </label>
        <p className="text-sm text-muted-foreground">{t('启动时每 7 天最多检查一次 GitHub 正式版。不会自动下载或安装。', 'Check GitHub releases at startup, at most once a week. Downloads and installation stay manual.')}</p>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="button" size="sm" variant="outline" disabled={Boolean(updates.busy)} onClick={() => void updates.run({ action: 'check' })}>
            {updates.busy === 'check' ? t('正在检查…', 'Checking…') : t('检查更新', 'Check for updates')}
          </Button>
          <span role="status" className="text-sm">{localizedMessage(updates.message)}</span>
        </div>
      </CardContent>
    </Card>

    <Card className="clean-settings-group lg:grid">
      <CardHeader className="grid gap-2.5">
        <h2><FolderOutput aria-hidden="true" size={18} />{t('视频下载', 'Video downloads')}</h2>
        <p>{t('设置视频保存目录（默认工作区 ', 'Choose the video folder (default workspace ')}<code>data/downloads</code>{t('）、画质上限和格式。画质和格式自动保存，仅对新下载生效。', '), resolution limit and format. Quality and format are saved automatically for new downloads.')}</p>
      </CardHeader>
      <CardContent className="grid min-w-0 gap-4">
        <form aria-label={t('视频下载存储目录', 'Video download folder')} className="grid gap-3" onSubmit={event => {
          event.preventDefault();
          const trimmed = draft.download_directory.trim();
          void persist({ download_directory: trimmed }, false, msg(`下载目录已切换为 ${trimmed}`, `Downloads will be saved to ${trimmed}`));
        }}>
          <label className="clean-field" htmlFor="clean-download_directory">{t('存储目录（本机绝对路径）', 'Folder (absolute local path)')}
            <div className="flex flex-wrap items-center gap-2">
              <input id="clean-download_directory" className="clean-editor-input min-w-0 flex-1" required disabled={busy || pickingDir} maxLength={1024} value={draft.download_directory} onChange={event => field('download_directory', event.target.value)} />
              <BeamHover radius={8} disabled={busy || pickingDir}><Button type="button" variant="outline" className="clean-control h-10 rounded-lg px-3.5 shrink-0" disabled={busy || pickingDir} onClick={() => void pickDownloadDirectory()}>
                <FolderOpen aria-hidden="true" size={15} />{pickingDir ? t('等待选择…', 'Selecting…') : t('浏览文件夹…', 'Browse…')}
              </Button></BeamHover>
            </div>
          </label>
          <div className="flex flex-wrap items-center gap-2.5">
            <BeamHover radius={8} disabled={busy || !downloadDirDirty}><Button type="submit" variant="secondary" className="clean-control rounded-lg px-4" disabled={busy || !downloadDirDirty}>{busy ? t('保存中…', 'Saving…') : t('保存下载目录', 'Save folder')}</Button></BeamHover>
            {!downloadDirIsDefault && <Button type="button" variant="ghost" size="sm" className="h-9 rounded-lg px-3" disabled={busy || pickingDir} onClick={() => field('download_directory', settings.defaults.download_directory)}>{t('填回默认目录', 'Use default folder')}</Button>}
            <span className="text-xs text-muted-foreground" role="status">{downloadDirDirty ? t('有未保存的目录修改，点击「保存下载目录」立即生效', 'Unsaved change. Select “Save folder” to apply.') : t('已生效 · 新下载将保存至此目录', 'Saved · New downloads will use this folder')}</span>
          </div>
        </form>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3.5 text-sm">
          <div className="grid gap-0.5">
            <span>{t('下载画质上限', 'Resolution limit')}</span>
            <span className="text-xs text-muted-foreground">{t('优先选择上限内的清晰度。X 等平台可能返回更高画质。', 'Prefers resolutions within this limit. X and some other sources may return higher quality.')}</span>
          </div>
          <SegmentedStrip
            className="flex-wrap" ariaLabel={t('下载画质上限', 'Resolution limit')}
            disabled={busy}
            value={settings.settings.download_quality}
            onValueChange={next => void persist({ download_quality: next as Settings['download_quality'] }, false, msg(`默认下载画质已切换为 ${next === 'best' ? '最佳可用' : next}`, `Download quality set to ${next === 'best' ? 'Best' : next}`))}
            items={[
              { value: 'best', label: t('最佳可用', 'Best') },
              { value: '1080p', label: '1080p' },
              { value: '720p', label: '720p' },
              { value: '480p', label: '480p' },
            ]}
          />
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-3.5 text-sm">
          <div className="grid gap-0.5">
            <span>{t('下载格式', 'Download format')}</span>
            <span className="text-xs text-muted-foreground">
              {t('保留原编码，或只将不兼容的轨道转为 ', 'Original streams keep their codecs. Edit-ready MP4 converts incompatible tracks to ')}
              <strong className="font-bold text-primary">H.264 {t('或', 'or')} AAC</strong>{t('。', '.')}
            </span>
          </div>
          <SegmentedStrip
            className="flex-wrap" ariaLabel={t('下载格式', 'Download format')}
            disabled={busy}
            value={settings.settings.download_format ?? 'editing_mp4'}
            onValueChange={next => void persist({ download_format: next as Settings['download_format'] }, false, msg('下载格式已保存，将用于新任务。', 'Download format saved for new tasks.'))}
            items={[
              { value: 'original', label: t('原始音视频流', 'Original streams') },
              { value: 'editing_mp4', label: t('剪辑兼容 MP4', 'Edit-ready MP4') },
            ]}
          />
        </div>
      </CardContent>
    </Card>

    <Card className="clean-settings-group lg:grid">
      <CardHeader className="grid gap-3">
        <h2><Sparkles aria-hidden="true" size={18} />{t('AI 模型与分析 API', 'AI models and API')}</h2>
        <p>{t('填写一个或多个 OpenAI 兼容接口（如 DeepSeek、Gemini、OpenAI、阿里云百炼或本机 Ollama）。支持实时拉取主流可用模型并自由切换；密钥仅保存于本机 ', 'Add OpenAI-compatible endpoints such as DeepSeek, Gemini, OpenAI, Alibaba Cloud Model Studio or local Ollama. Fetch and switch models here. Keys stay on this device in ')}<code>data/ai_providers.json</code>{t('。', '.')}</p>
        {storageEncrypted ? <div><Badge variant="secondary">{t('本机 Windows DPAPI 加密落盘', 'Encrypted with Windows DPAPI')}</Badge></div> : <div><Badge variant="outline">{t('本机仅当前用户可读权限（0600）保存', 'Owner-only access (0600)')}</Badge></div>}
        <div><HaloButton type="button" disabled={providerBusy} onClick={openCreateProvider}><span className="flex items-center gap-1.5"><Plus aria-hidden="true" size={15} />{t('添加模型配置', 'Add model')}</span></HaloButton></div>
      </CardHeader>
      <CardContent className="grid min-w-0 gap-3">
        {providerError && <p role="alert" className="text-sm text-destructive">{localizedMessage(providerError)}</p>}
        {providersLoading && <p className="text-sm text-muted-foreground" role="status">{t('正在读取已保存的模型配置…', 'Loading saved models…')}</p>}
        {!providersLoading && providers.length === 0 && <div className="grid gap-1.5 text-sm text-muted-foreground">
          <p className="m-0 font-medium text-foreground">{t('尚未配置 AI 模型 API', 'No AI model configured')}</p>
          <p className="m-0">{t('点击左侧「添加模型配置」，可从 DeepSeek、Gemini、OpenAI 或本机 Ollama 预设快速填充。', 'Select “Add model” to use presets for DeepSeek, Gemini, OpenAI or local Ollama.')}</p>
        </div>}
        {!providersLoading && providers.length > 0 && <div className="clean-settings-list">
          {providers.map(item => <div key={item.id} className="clean-settings-row">
            <div className="flex flex-wrap items-center gap-1.5">
              <strong className="text-sm font-semibold">{item.name}</strong>
              {item.is_default && <Badge variant="outline" className="clean-badge-ai">{t('默认', 'Default')}</Badge>}
              <Badge variant="secondary">{item.supports_vision ? t('支持看图', 'Vision') : t('纯文本推理', 'Text reasoning')}</Badge>
              {item.thinking_enabled && <Badge variant="outline">{t('深度思考', 'Reasoning')}</Badge>}
              {item.is_local && <Badge variant="outline">{t('本机服务', 'Local')}</Badge>}
            </div>
            <div className="grid gap-1 text-xs text-muted-foreground tabular-nums">
              <span className="break-all">{t('默认模型：', 'Default model · ')}<code>{displayModelId(item.model)}</code>{t(' · 抽样最多 ', ' · Up to ')}{item.max_frames}{t(' 帧', ' frames')}</span>
              <span className="break-all">{t('接口：', 'Endpoint · ')}<code>{item.base_url}</code></span>
              <span>{t('API Key：', 'API key · ')}{item.has_api_key ? <code>{item.api_key_masked}</code> : (item.is_local ? t('本机免密', 'Local, no key') : t('未填写', 'Not set'))}</span>
            </div>
            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              <BeamHover radius={8} disabled={Boolean(testingId) || providerBusy}><Button type="button" variant="outline" size="sm" className="h-9 rounded-lg px-3" disabled={Boolean(testingId) || providerBusy} onClick={() => void testProvider(item)}>
                <PlugZap aria-hidden="true" size={14} />{testingId === item.id ? t('测试中…', 'Testing…') : t('测试连通性', 'Test connection')}
              </Button></BeamHover>
              {!item.is_default && <BeamHover radius={8} disabled={providerBusy}><Button type="button" variant="outline" size="sm" className="h-9 rounded-lg px-3" disabled={providerBusy} onClick={() => void setDefaultProvider(item)}>
                <Star aria-hidden="true" size={14} />{t('设为默认', 'Make default')}
              </Button></BeamHover>}
              <BeamHover radius={8} disabled={providerBusy}><Button type="button" variant="ghost" size="sm" className="h-9 rounded-lg px-3" disabled={providerBusy} onClick={() => openEditProvider(item)}>
                <Pencil aria-hidden="true" size={14} />{t('编辑', 'Edit')}
              </Button></BeamHover>
              <Button type="button" variant="ghost" size="sm" className="h-9 rounded-lg px-3 text-destructive" disabled={providerBusy} onClick={() => setDeletingProvider(item)}>
                <Trash2 aria-hidden="true" size={14} />{t('删除', 'Delete')}
              </Button>
            </div>
          </div>)}
        </div>}
      </CardContent>
    </Card>

    <div className="clean-save-row">
      <div className="grid gap-0.5 mr-auto">
        <h2>{t('恢复全部默认设置', 'Reset preferences')}</h2>
        <span className="text-xs text-muted-foreground">{t('将重置外观与视频下载设置为初始默认值，不影响 AI 模型配置、收藏与报告。', 'Restore default appearance and download settings. AI models, saved videos and reports will be kept.')}</span>
      </div>
      <BeamHover radius={8} disabled={busy}><Button type="button" variant="outline" className="clean-control rounded-lg px-4" disabled={busy} onClick={() => setReset(true)}>{t('恢复默认设置', 'Restore defaults')}</Button></BeamHover>
    </div>

    <AnimatePresence initial={false}>{reset && <CleanDialog title={t('恢复默认设置', 'Restore defaults')} compact busy={busy} onClose={() => setReset(false)}>
      <p className="m-0 text-sm text-muted-foreground">{t('将恢复并保存所有默认偏好（含外观设置），AI 模型配置、收藏与笔记保留。', 'This saves the default preferences, including appearance. AI models, saved videos and notes will be kept.')}</p>
      <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
        <Button className="clean-control rounded-lg" type="button" variant="outline" disabled={busy} onClick={() => setReset(false)}>{t('取消', 'Cancel')}</Button>
        <Button className="clean-danger-btn rounded-lg px-4" variant="destructive" type="button" disabled={busy} onClick={() => void persist(settings.defaults, true)}>{t('确认恢复并保存', 'Restore and save')}</Button>
      </footer>
    </CleanDialog>}</AnimatePresence>

    <AnimatePresence initial={false}>{providerDialog && <CleanDialog title={providerDialog.mode === 'create' ? t('添加 AI 模型配置', 'Add AI model') : t('编辑 AI 模型配置', 'Edit AI model')} busy={providerBusy} onClose={() => setProviderDialog(null)}>
      <form className="grid gap-4" onSubmit={event => void submitProvider(event)}>
        {presets.length > 0 && <Choice neutral inDialog label={t('快速预设（可选）', 'Preset (optional)')} disabled={providerBusy} value={providerForm.presetId}
          options={[...presets.map(item => ({ value: item.preset_id, label: presetName(item) })), { value: 'custom', label: t('自定义 OpenAI 兼容接口', 'Custom OpenAI-compatible API') }]}
          onChange={applyPreset} />}
        {selectedPreset && <p className="m-0 text-xs text-muted-foreground">{t(selectedPreset.notes, englishPresets[selectedPreset.preset_id]?.[1] ?? selectedPreset.notes)}</p>}
        <label className="clean-field" htmlFor="ai-provider-name">{t('配置名称', 'Name')}
          <input id="ai-provider-name" className="clean-editor-input" required maxLength={80} disabled={providerBusy} placeholder={t('例如：Google Gemini / DeepSeek', 'e.g. Google Gemini / DeepSeek')} value={providerForm.name} onChange={event => setProviderForm(current => ({ ...current, name: event.target.value }))} />
        </label>
        <label className="clean-field" htmlFor="ai-provider-url">API Base URL
          <input id="ai-provider-url" className="clean-editor-input" required maxLength={500} disabled={providerBusy} placeholder="https://api.deepseek.com/v1" value={providerForm.base_url} onChange={event => setProviderForm(current => ({ ...current, base_url: event.target.value }))} />
        </label>
        <label className="clean-field" htmlFor="ai-provider-key">API Key{keyRequired ? t('（必填）', ' (required)') : t('（可选）', ' (optional)')}
          {providerDialog.mode === 'edit' && providerDialog.target?.has_api_key && <span className="text-xs text-muted-foreground">
            {t('当前已保存：', 'Saved key · ')}<code>{providerDialog.target.api_key_masked}</code>{t('（留空不变，重新输入即覆盖）', ' (leave blank to keep, enter a new key to replace)')}
          </span>}
          <input id="ai-provider-key" name="ft_api_token_secret" className="clean-editor-input" type="text" autoComplete="off" spellCheck={false} maxLength={512} disabled={providerBusy}
            placeholder={providerDialog.mode === 'edit' && providerDialog.target?.has_api_key
              ? t('已有 API 密钥（留空不变，或重新填入覆盖）', 'Leave blank to keep the saved key or enter a new one')
              : (isLoopbackBaseUrl(providerForm.base_url) ? t('本机 Ollama 通常无需填写', 'Usually unnecessary for local Ollama') : t('填入接口 API Key', 'Enter API key'))}
            value={providerForm.api_key} onChange={event => setProviderForm(current => ({ ...current, api_key: event.target.value }))} />
          <span className="text-xs text-muted-foreground">{t('提交后仅保存在本机 ', 'The key stays on this device in ')}<code>data/ai_providers.json</code>{t('（', ' (')}{storageEncrypted ? t('经 Windows DPAPI 加密落盘', 'encrypted with Windows DPAPI') : t('无系统 DPAPI 时以 0600 仅当前用户可读权限保存原始密钥', 'stored as plain text with owner-only permissions (0600) when DPAPI is unavailable')}{t('），不会触发浏览器密码同步，列表与日志仅显示掩码尾号。', '). Browser password sync is disabled for this field. Lists and logs show a masked key.')}</span>
        </label>
        <div className="grid gap-3 border-t border-border pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-medium text-muted-foreground">{t('默认模型（填完接口与 Key 后建议拉取实时列表）', 'Default model (fetch the list after entering the endpoint and key)')}</span>
            <div className="flex flex-wrap items-center gap-3">
              {hiddenDraftCount > 0 && <label className="flex items-center gap-1.5 text-xs text-muted-foreground">{t('显示全部（', 'Show all (')}{draftModels.length}{t('）', ')')}
                <HaloSwitch aria-label={t('显示全部可用模型', 'Show all available models')} className={draftShowAll ? 'clean-switch-checked' : undefined} checked={draftShowAll} disabled={providerBusy} onCheckedChange={setDraftShowAll} />
              </label>}
              <Button type="button" variant="outline" size="sm" className="h-9 rounded-lg px-3" disabled={!canFetchDraftModels || draftModelsLoading || providerBusy} onClick={() => void fetchDraftModels()}>
                <RefreshCw aria-hidden="true" size={13} />{draftModelsLoading ? t('拉取中…', 'Fetching…') : t('拉取可用模型', 'Fetch models')}
              </Button>
            </div>
          </div>
          {visibleDraftModels.length > 0 && <Choice neutral inDialog label={t('默认模型', 'Default model')} disabled={providerBusy}
            value={draftCustomModel ? '__custom__' : (visibleDraftModels.some(m => displayModelId(m.id) === displayModelId(providerForm.model)) ? displayModelId(providerForm.model) : '__custom__')}
            placeholder={t('选择一个可用模型', 'Select a model')}
            options={[
              ...visibleDraftModels.map(m => ({ value: displayModelId(m.id), label: formatModelChoiceLabel(m) })),
              { value: '__custom__', label: t('手动输入其他模型 ID…', 'Enter another model ID…') },
            ]}
            onChange={applyPickedModel} />}
          {draftModelsNote && <p className="m-0 text-xs text-muted-foreground">{localizedMessage(draftModelsNote)}</p>}
          <div className="grid items-end gap-3 sm:grid-cols-2">
            {(visibleDraftModels.length === 0 || draftCustomModel || !visibleDraftModels.some(m => displayModelId(m.id) === displayModelId(providerForm.model))) && <label className="clean-field" htmlFor="ai-provider-model">
              <span>{visibleDraftModels.length > 0 ? t('自定义模型 ID', 'Custom model ID') : t('默认模型 ID', 'Default model ID')}</span>
              <input id="ai-provider-model" className="clean-editor-input" required maxLength={120} disabled={providerBusy} placeholder={t('例如：gemini-4-carbon / deepseek-flash', 'e.g. gemini-4-carbon / deepseek-flash')} value={providerForm.model} onChange={event => setProviderForm(current => ({ ...current, model: event.target.value }))} />
            </label>}
            <label className="clean-field" htmlFor="ai-provider-frames">
              <span>{t('默认抽样关键帧（1–64）', 'Keyframes per sample (1–64)')}</span>
              <input id="ai-provider-frames" className="clean-editor-input tabular-nums" type="number" min={1} max={64} required disabled={providerBusy} value={String(providerForm.max_frames)} onChange={event => setProviderForm(current => ({ ...current, max_frames: Number(event.target.value) || 24 }))} />
            </label>
          </div>
        </div>
        <div className="grid gap-3 border-t border-border pt-3 text-sm">
          <label className="flex items-center justify-between gap-4">{t('支持视觉图片输入（直接看关键帧）', 'Accept image input (keyframes)')}
            <HaloSwitch aria-label={t('支持视觉图片输入', 'Accept image input')} className={providerForm.supports_vision ? 'clean-switch-checked' : undefined} checked={providerForm.supports_vision} disabled={providerBusy} onCheckedChange={checked => setProviderForm(current => ({ ...current, supports_vision: checked }))} />
          </label>
          <label className="flex items-center justify-between gap-4">{t('默认开启深度思考（支持 DeepSeek / Gemini / OpenAI 推理模型）', 'Enable reasoning by default (DeepSeek, Gemini and OpenAI reasoning models)')}
            <HaloSwitch aria-label={t('默认开启深度思考', 'Enable reasoning by default')} className={providerForm.thinking_enabled ? 'clean-switch-checked' : undefined} checked={providerForm.thinking_enabled} disabled={providerBusy} onCheckedChange={checked => setProviderForm(current => ({ ...current, thinking_enabled: checked }))} />
          </label>
          <label className="flex items-center justify-between gap-4">{t('设为默认分析模型', 'Set as default for analysis')}
            <HaloSwitch aria-label={t('设为默认分析模型', 'Set as default for analysis')} className={providerForm.is_default ? 'clean-switch-checked' : undefined} checked={providerForm.is_default} disabled={providerBusy} onCheckedChange={checked => setProviderForm(current => ({ ...current, is_default: checked }))} />
          </label>
        </div>
        <DialogFormActions label={providerDialog.mode === 'create' ? t('添加并保存', 'Add and save') : t('保存修改', 'Save changes')} valid={providerValid} busy={providerBusy} onCancel={() => setProviderDialog(null)} />
      </form>
    </CleanDialog>}</AnimatePresence>

    <AnimatePresence initial={false}>{deletingProvider && <CleanDialog title={t('删除模型配置', 'Delete model')} compact busy={providerBusy} onClose={() => setDeletingProvider(null)}>
      <p className="m-0 text-sm text-muted-foreground">{t('确定删除「', 'Delete “')}{deletingProvider.name}{t('」吗？已生成的历史分析报告会完整保留。', '”? Existing reports will be kept.')}</p>
      <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
        <Button className="clean-control rounded-lg" type="button" variant="outline" disabled={providerBusy} onClick={() => setDeletingProvider(null)}>{t('取消', 'Cancel')}</Button>
        <Button className="clean-danger-btn rounded-lg px-4" type="button" variant="destructive" disabled={providerBusy} onClick={() => void confirmDeleteProvider()}>{t('确认删除', 'Delete')}</Button>
      </footer>
    </CleanDialog>}</AnimatePresence>
  </section>;
}
