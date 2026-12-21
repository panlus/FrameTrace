import { useCallback, useEffect, useMemo, useState } from 'react';
import { Download, RefreshCw, Settings2, Square } from 'lucide-react';
import { api, errorMessage, isAbort } from '../api';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { HaloProgress } from '../components/ui/halo-progress';
import { HaloSwitch } from '../components/ui/halo-switch';
import type {
  AIProvider, AIProviderModelInfo, AnalysisTemplate, AnalyzeOptions,
  Bookmark, LocalAIStatus, Notify, PipelineTask, ReasoningEffort, ReportFacts, ReportSummary, VisionMode,
} from '../types';
import { Choice, CleanDialog, DialogFormActions, HaloButton, SegmentedStrip } from './CleanControls';

type FramePreset = 'standard' | 'dense' | 'hd';
type LocalTranscribeMode = 'speech' | 'music' | 'vocal_sep' | 'none';

const MAX_TIER_FRAMES = 64;

const templateItems = [
  { value: 'auto', label: '自动' },
  { value: 'visual', label: '视觉拉片' },
  { value: 'tutorial', label: '技术管线' },
  { value: 'interview', label: '访谈观点' },
];

const reasoningEffortItems = [
  { value: 'off', label: '关闭' },
  { value: 'medium', label: '标准' },
  { value: 'high', label: '深度' },
  { value: 'xhigh', label: '极致' },
];

const framePresetItems = [
  { value: 'standard', label: '标准' },
  { value: 'dense', label: '加密动态' },
  { value: 'hd', label: '高清细节' },
];

const framePresetHints: Record<FramePreset, string> = {
  standard: '1280p · 每 10 秒补帧 · 最高 64 帧（常规短片、访谈）',
  dense: '1280p · 每 5 秒加密补帧 · 最高 64 帧（动态图形、快剪 PV）',
  hd: '1920p 原画细节 · 每 5 秒加密补帧 · 最高 64 帧（节点教程、UI 小字）',
};

const transcribeModeOptions = [
  { value: 'speech', label: '旁白 / 访谈 / 教程（自动识别语种）' },
  { value: 'music', label: 'MV / 轻伴奏唱词' },
  { value: 'vocal_sep', label: '强配乐 MV（GPU 分离人声）' },
  { value: 'none', label: '无旁白 / 纯配乐（跳过转录）' },
];

const transcribeLanguageOptions = [
  { value: 'auto', label: '自动检测' },
  { value: 'zh', label: '中文（普通话）' },
  { value: 'yue', label: '粤语' },
  { value: 'en', label: '英文' },
  { value: 'ja', label: '日文' },
  { value: 'ko', label: '韩文' },
];

const detectorOptions = [
  { value: 'auto', label: '自动' },
  { value: 'transnetv2', label: 'TransNetV2（GPU）' },
  { value: 'pyscenedetect', label: 'PySceneDetect' },
];

const maxTokenOptions = [
  { value: 'auto', label: '自动（推荐）' },
  { value: '8192', label: '8K' },
  { value: '16384', label: '16K' },
  { value: '24576', label: '24K' },
  { value: '32768', label: '32K' },
  { value: '65536', label: '64K' },
];

function displayModelId(model?: string | null): string {
  const raw = (model || '').trim();
  return raw.toLowerCase().startsWith('models/') ? raw.slice(7) : raw;
}

function stepLabel(state: string): string {
  switch (state) {
    case 'completed': return '已完成';
    case 'reused': return '已复用';
    case 'running': return '执行中';
    case 'skipped': return '已跳过';
    case 'skipped_no_audio': return '无音轨';
    case 'failed': return '失败';
    default: return '等待中';
  }
}

function modelLabel(m: AIProviderModelInfo): string {
  const cleanId = displayModelId(m.id);
  const tags: string[] = [];
  if (m.supports_vision === true) tags.push('看图');
  else if (m.supports_vision === false) tags.push('纯文本');
  if (m.supports_video_input === true) tags.push('原生视频');
  if (m.supports_thinking) tags.push('思考');
  if (m.is_configured) tags.push('默认');
  return tags.length > 0 ? `${cleanId}（${tags.join(' · ')}）` : cleanId;
}

function isTaskRunningStatus(task: PipelineTask): boolean {
  return task.status === 'queued' || task.status === 'running' || task.status === 'cancelling';
}

function detectExistingPreset(bookmark: Bookmark, latestFacts?: ReportFacts | null): FramePreset {
  const width = bookmark.preprocess?.detector_config?.max_frame_width ?? latestFacts?.frame_max_width ?? 1280;
  const interval = bookmark.preprocess?.detector_config?.max_keyframe_interval ?? latestFacts?.keyframe_interval ?? 10;
  if (width >= 1920) return 'hd';
  if (interval <= 5.5) return 'dense';
  return 'standard';
}

function detectExistingTranscribeMode(bookmark: Bookmark, hasLocal: boolean): LocalTranscribeMode {
  if (bookmark.transcript) {
    if (bookmark.transcript.status === 'skipped_no_audio') return 'none';
    const m = bookmark.transcript.mode;
    if (m === 'speech' || m === 'music' || m === 'vocal_sep') return m;
  }
  return hasLocal ? 'none' : 'speech';
}

function detectExistingTranscribeLang(bookmark: Bookmark): string {
  const req = bookmark.transcript?.config?.requested_language;
  return typeof req === 'string' && req ? req : 'auto';
}

export function CleanAnalyzeDialog({
  bookmark,
  activeTasks,
  reportsRevision = 0,
  onStart,
  onCancelTask,
  onOpenSettings,
  onOpenLocalAISettings,
  onDownload,
  onClose,
  notify,
}: {
  bookmark: Bookmark;
  activeTasks: PipelineTask[];
  reportsRevision?: number;
  onStart: (bookmarkId: number, options: AnalyzeOptions) => Promise<void>;
  onCancelTask: (taskId: string) => Promise<void>;
  onOpenSettings: () => void;
  onOpenLocalAISettings?: () => void;
  onDownload: (bookmark: Bookmark) => void;
  onClose: () => void;
  notify: Notify;
}) {
  const [providers, setProviders] = useState<AIProvider[]>([]);
  const [reports, setReports] = useState<ReportSummary[]>([]);
  const [localAI, setLocalAI] = useState<LocalAIStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');

  const initialHasLocal = Boolean(bookmark.preprocessed);
  const [template, setTemplate] = useState<AnalysisTemplate>('auto');
  const [providerId, setProviderId] = useState<string>('');
  const [liveModels, setLiveModels] = useState<AIProviderModelInfo[]>([]);
  const [showAllModels, setShowAllModels] = useState(false);
  const [modelsSource, setModelsSource] = useState<'live' | 'fallback' | ''>('');
  const [modelsNote, setModelsNote] = useState('');
  const [modelsLoading, setModelsLoading] = useState(false);
  const [modelSelection, setModelSelection] = useState<string>('');
  const [customModel, setCustomModel] = useState('');

  const [reasoningEffort, setReasoningEffort] = useState<ReasoningEffort>('off');
  const [visionMode, setVisionMode] = useState<VisionMode>('auto');
  // Encoding: 'auto' | 'same:<model_id>' | 'provider:<provider_id>'
  const [visionEye, setVisionEye] = useState<string>('auto');
  const [webSearch, setWebSearch] = useState(true);

  const [editingLocalAssets, setEditingLocalAssets] = useState(false);
  const [framePreset, setFramePreset] = useState<FramePreset>(() => detectExistingPreset(bookmark));
  const [transcribeMode, setTranscribeMode] = useState<LocalTranscribeMode>(() => detectExistingTranscribeMode(bookmark, initialHasLocal));
  const [transcribeLanguage, setTranscribeLanguage] = useState<string>(() => detectExistingTranscribeLang(bookmark));

  const [detector, setDetector] = useState<'auto' | 'transnetv2' | 'pyscenedetect'>('auto');
  const [temperature, setTemperature] = useState('0.3');
  const [maxTokens, setMaxTokens] = useState('auto');
  const [promptFocus, setPromptFocus] = useState('');
  const [forcePreprocess, setForcePreprocess] = useState(false);
  const [forceTranscribe, setForceTranscribe] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [cancellingIds, setCancellingIds] = useState<string[]>([]);

  const downloaded = Boolean(bookmark.downloaded || bookmark.download?.status === 'completed');

  useEffect(() => {
    const hasLocal = Boolean(bookmark.preprocessed);
    setEditingLocalAssets(false);
    setFramePreset(detectExistingPreset(bookmark));
    setTranscribeMode(detectExistingTranscribeMode(bookmark, hasLocal));
    setTranscribeLanguage(detectExistingTranscribeLang(bookmark));
    setForcePreprocess(false);
    setForceTranscribe(false);
  }, [bookmark.id]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setLoadError('');
    void api.aiProviders(controller.signal)
      .then(res => {
        if (controller.signal.aborted) return;
        setProviders(res.providers);
        const def = res.providers.find(p => p.is_default) ?? res.providers[0];
        if (def) {
          setProviderId(def.id);
          setModelSelection(displayModelId(def.model));
          setReasoningEffort(def.thinking_enabled ? 'high' : 'off');
        }
      })
      .catch(reason => {
        if (!controller.signal.aborted && !isAbort(reason)) setLoadError(errorMessage(reason));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    void api.bookmarkReports(bookmark.id, controller.signal)
      .then(res => {
        if (!controller.signal.aborted) setReports(res.reports);
      })
      .catch(() => {});
    void api.localAIStatus(controller.signal)
      .then(res => {
        if (!controller.signal.aborted) setLocalAI(res);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [bookmark.id]);

  useEffect(() => {
    if (reportsRevision === 0) return;
    const controller = new AbortController();
    void api.bookmarkReports(bookmark.id, controller.signal)
      .then(res => {
        if (!controller.signal.aborted) setReports(res.reports);
      })
      .catch(() => {});
    void api.localAIStatus(controller.signal)
      .then(res => {
        if (!controller.signal.aborted) setLocalAI(res);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [bookmark.id, reportsRevision]);

  const fetchModels = useCallback((pid: string, signal?: AbortSignal) => {
    if (!pid) return;
    setModelsLoading(true);
    setModelsNote('');
    void api.aiProviderModels(pid, signal)
      .then(res => {
        if (signal?.aborted) return;
        setLiveModels(res.models);
        setModelsSource(res.source);
        setModelsNote(res.note);
      })
      .catch(reason => {
        if (!signal?.aborted && !isAbort(reason)) {
          setLiveModels([]);
          setModelsSource('fallback');
          setModelsNote(errorMessage(reason));
        }
      })
      .finally(() => {
        if (!signal?.aborted) setModelsLoading(false);
      });
  }, []);

  useEffect(() => {
    if (!providerId) return;
    const controller = new AbortController();
    setShowAllModels(false);
    fetchModels(providerId, controller.signal);
    return () => controller.abort();
  }, [providerId, fetchModels]);

  const selectedProvider = providers.find(p => p.id === providerId);
  const effectiveModelId = modelSelection === '__custom__'
    ? customModel.trim()
    : displayModelId(modelSelection || selectedProvider?.model || '');
  const selectedModelMeta = liveModels.find(m => displayModelId(m.id) === effectiveModelId);
  const effectiveSupportsVision = selectedModelMeta?.supports_vision !== undefined && selectedModelMeta?.supports_vision !== null
    ? selectedModelMeta.supports_vision
    : Boolean(selectedProvider?.supports_vision);

  const recommendedModels = useMemo(() => {
    return liveModels.filter(m => m.recommended !== false || m.is_configured || displayModelId(m.id) === effectiveModelId);
  }, [liveModels, effectiveModelId]);
  const hiddenModelCount = Math.max(0, liveModels.length - recommendedModels.length);
  const visibleModels = showAllModels || recommendedModels.length === 0 ? liveModels : recommendedModels;

  const sameKeyVisionModels = visibleModels.filter(m => m.supports_vision === true && displayModelId(m.id) !== effectiveModelId);
  const otherVisionProviders = providers.filter(p => p.supports_vision && p.id !== providerId);

  const providerSupportsNativeVideo = useMemo(() => {
    const base = (selectedProvider?.base_url || '').toLowerCase();
    const mid = effectiveModelId.toLowerCase();
    if (!base || !effectiveSupportsVision) return false;
    if (base.includes('api.deepseek.com') || base.includes('api.anthropic.com')) return false;
    if (selectedModelMeta?.supports_video_input === true) return true;
    if (selectedModelMeta?.supports_video_input === false) return false;
    if (base.includes('openrouter.ai')) {
      const bare = (mid.includes('/') ? mid.slice(mid.lastIndexOf('/') + 1) : mid).split(':')[0];
      if (/^gpt-(?:6\.(?:[3-9]|[1-9]\d)|[7-9])(?:$|[.-])/.test(bare)) return true;
      return bare.includes('gemini') || bare.includes('qwen-vl') || bare.includes('qwen2.5-vl') || bare.includes('qwen3-vl') || bare.includes('minimax') || bare.includes('video');
    }
    if (/^gpt-(?:6\.(?:[3-9]|[1-9]\d)|[7-9])(?:$|[.-])/.test(mid)) return true;
    if (base.includes('api.openai.com')) return false;
    if (
      base.includes('generativelanguage.googleapis.com')
      || base.endsWith('/v1beta/openai')
      || base.includes('minimax.cn')
      || base.includes('minimax.io')
      || base.includes('aliyuncs.com')
      || base.includes('volces.com')
    ) return true;
    return (base.includes('127.0.0.1') || base.includes('localhost')) && (mid.includes('minimax') || mid.includes('qwen') || mid.includes('gemini'));
  }, [selectedProvider, selectedModelMeta, effectiveModelId, effectiveSupportsVision]);

  const effectiveVisionModeOptions = useMemo(() => {
    if (!effectiveSupportsVision) {
      return [
        { value: 'auto', label: '双模型接力（配视觉眼读图，推荐）' },
        { value: 'text_only', label: '纯文本（仅读转录与背景）' },
      ];
    }
    if (providerSupportsNativeVideo) {
      return [
        { value: 'auto', label: '关键帧序列（默认 · 省流稳健）' },
        { value: 'native_video', label: '原生音视频流（连续动态 + 配乐音效）' },
        { value: 'two_stage', label: '双模型接力（另配视觉眼先读图）' },
        { value: 'text_only', label: '纯文本（仅读转录与背景）' },
      ];
    }
    return [
      { value: 'auto', label: '关键帧序列（默认）' },
      { value: 'two_stage', label: '双模型接力（另配视觉眼先读图）' },
      { value: 'text_only', label: '纯文本（仅读转录与背景）' },
    ];
  }, [effectiveSupportsVision, providerSupportsNativeVideo]);

  const resolvedVisionMode: VisionMode = effectiveVisionModeOptions.some(opt => opt.value === visionMode)
    ? visionMode
    : 'auto';

  useEffect(() => {
    if (resolvedVisionMode !== visionMode) {
      setVisionMode(resolvedVisionMode);
    }
  }, [resolvedVisionMode, visionMode]);

  const showVisionEyePicker = resolvedVisionMode === 'two_stage' || (resolvedVisionMode === 'auto' && !effectiveSupportsVision);

  const hasReports = reports.length > 0 || (bookmark.report_count ?? 0) > 0;
  const reportTotalCount = Math.max(reports.length, bookmark.report_count ?? 0);
  const hasLocalAssets = Boolean(bookmark.preprocessed);
  const latestFacts = bookmark.preprocessed ? reports[0]?.facts ?? null : null;
  const existingPreset = detectExistingPreset(bookmark, latestFacts);

  const requestedWidth = framePreset === 'hd' ? 1920 : 1280;
  const requestedInterval = framePreset === 'standard' ? 10 : 5;
  const cachedWidth = bookmark.preprocess?.detector_config?.max_frame_width ?? latestFacts?.frame_max_width ?? 1280;
  const cachedInterval = bookmark.preprocess?.detector_config?.max_keyframe_interval ?? latestFacts?.keyframe_interval ?? 10;
  const needsPreprocessUpgrade = !bookmark.preprocessed || forcePreprocess || requestedWidth > cachedWidth || cachedInterval > requestedInterval + 0.01;
  const needsTranscribeChange = forceTranscribe || (
    editingLocalAssets
    && transcribeMode !== 'none'
    && (!bookmark.transcribed || bookmark.transcript?.mode !== transcribeMode)
  );

  const thisRunningTasks = activeTasks.filter(t => t.bookmark_id === bookmark.id && isTaskRunningStatus(t));
  const thisFailedTasks = activeTasks.filter(t => t.bookmark_id === bookmark.id && t.status === 'failed').slice(0, 1);
  const displayTasks = thisRunningTasks.length > 0 ? thisRunningTasks : thisFailedTasks;
  const totalRunningCount = activeTasks.filter(isTaskRunningStatus).length;
  const localStageBusyOnThis = thisRunningTasks.some(
    t => t.phase === 'preprocessing' || t.phase === 'transcribing' || (t.phase === 'queued' && !bookmark.preprocessed),
  );
  const thinkingActive = reasoningEffort !== 'off';
  const parallelSlotsFull = totalRunningCount >= 4;
  const prepBlocked = Boolean(needsPreprocessUpgrade && localAI && !localAI.ready.preprocess);
  const prepMissingReason = useMemo(() => {
    if (!localAI || !prepBlocked) return '';
    if (!localAI.components.ffmpeg.ready) return '未检测到 FFmpeg，无法提取视频关键帧。';
    if (!localAI.components.ffprobe.ready) return localAI.components.ffprobe.message;
    if (localAI.components.venv.stale) return localAI.components.venv.message;
    if (!localAI.components.venv.exists) return 'FFmpeg 已就绪，但尚未初始化本地 AI 分析环境（tools/analysis/.venv）。';
    return '本地 AI 环境缺少镜头切分组件（PySceneDetect / TransNetV2）。';
  }, [localAI, prepBlocked]);
  const transcribeWillRun = transcribeMode !== 'none' && (!bookmark.transcribed || forceTranscribe || (editingLocalAssets && bookmark.transcript?.mode !== transcribeMode));
  const transcribeMissingReason = useMemo(() => {
    if (!localAI || !transcribeWillRun) return '';
    if (!localAI.components.faster_whisper.ready) return '尚未安装 faster-whisper 语音转录组件。';
    if (transcribeMode === 'vocal_sep' && !localAI.components.vocal_separation.ready) return '尚未安装完整的人声分离组件（Audio-Separator）。';
    return '';
  }, [localAI, transcribeWillRun, transcribeMode]);
  const formLocked = parallelSlotsFull || prepBlocked || (
    thisRunningTasks.length > 0 && (
      !bookmark.preprocessed || localStageBusyOnThis || needsPreprocessUpgrade || needsTranscribeChange
    )
  );

  const localAssetSummary = useMemo(() => {
    const frameCount = bookmark.preprocess?.frame_count ?? latestFacts?.frame_count ?? 0;
    const presetTag = existingPreset === 'hd' ? '1920p 高清 · 5s' : existingPreset === 'dense' ? '1280p · 5s 加密' : '1280p 标准';
    const frameText = frameCount > 0 ? `${frameCount} 帧（${presetTag}）` : '已切分关键帧';
    let audioText = '暂无转录';
    if (bookmark.transcript) {
      if (bookmark.transcript.status === 'skipped_no_audio') {
        audioText = '无音轨';
      } else if (bookmark.transcript.mode === 'vocal_sep') {
        audioText = `人声分离歌词（${bookmark.transcript.segment_count} 段）`;
      } else if (bookmark.transcript.mode === 'music') {
        audioText = `唱词转录（${bookmark.transcript.segment_count} 段）`;
      } else {
        audioText = `语音转录（${bookmark.transcript.segment_count} 段）`;
      }
    }
    return `${frameText} · ${audioText}`;
  }, [bookmark.preprocess, bookmark.transcript, existingPreset, latestFacts]);

  const showLanguagePicker = transcribeMode === 'music'
    || transcribeMode === 'vocal_sep'
    || (transcribeMode === 'speech' && transcribeLanguage !== 'auto');

  function handleProviderChange(nextId: string) {
    setProviderId(nextId);
    const next = providers.find(p => p.id === nextId);
    if (next) {
      setModelSelection(displayModelId(next.model));
      setCustomModel('');
      setReasoningEffort(next.thinking_enabled ? 'high' : 'off');
      setVisionEye('auto');
    }
  }

  function handleModelChange(nextModel: string) {
    setModelSelection(nextModel);
    if (nextModel === '__custom__') return;
    const meta = liveModels.find(m => m.id === nextModel || displayModelId(m.id) === nextModel);
    if (meta) {
      if (meta.supports_vision === false && meta.supports_thinking) {
        setReasoningEffort(prev => prev === 'off' ? 'high' : prev);
      } else if (selectedProvider && displayModelId(nextModel) === displayModelId(selectedProvider.model)) {
        setReasoningEffort(selectedProvider.thinking_enabled ? 'high' : 'off');
      }
      if (meta.suggested_vision_model) {
        setVisionEye(`same:${displayModelId(meta.suggested_vision_model)}`);
      } else {
        setVisionEye('auto');
      }
    }
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    if (!selectedProvider || !effectiveModelId || submitting || formLocked) return;
    setSubmitting(true);
    try {
      const parsedTemp = Number(temperature);
      const useAutoReuseTranscribe = hasLocalAssets && !editingLocalAssets && !forceTranscribe;
      const options: AnalyzeOptions = {
        provider_id: selectedProvider.id,
        model: effectiveModelId,
        template,
        vision_mode: resolvedVisionMode,
        thinking_enabled: thinkingActive,
        reasoning_effort: reasoningEffort,
        max_frames: MAX_TIER_FRAMES,
        detector,
        transcribe_mode: useAutoReuseTranscribe ? 'auto' : transcribeMode,
        force_preprocess: forcePreprocess,
        force_transcribe: forceTranscribe,
        web_search: webSearch,
      };
      if (requestedInterval !== 10) {
        options.max_keyframe_interval = requestedInterval;
      }
      if (requestedWidth !== 1280) {
        options.max_frame_width = requestedWidth;
      }
      if (maxTokens !== 'auto') {
        options.max_tokens = Math.max(1024, Math.min(65536, Math.round(Number(maxTokens) || 8192)));
      } else if (thinkingActive) {
        options.max_tokens = 32768;
      }
      if (!thinkingActive && Number.isFinite(parsedTemp) && parsedTemp >= 0 && parsedTemp <= 1.5) {
        options.temperature = Math.round(parsedTemp * 100) / 100;
      }
      if (!useAutoReuseTranscribe && transcribeMode !== 'none' && transcribeLanguage !== 'auto') {
        options.transcribe_language = transcribeLanguage;
      }
      if (showVisionEyePicker && visionEye !== 'auto') {
        if (visionEye.startsWith('same:')) {
          options.vision_model = visionEye.slice(5);
        } else if (visionEye.startsWith('provider:')) {
          options.vision_provider_id = visionEye.slice(9);
        }
      }
      if (promptFocus.trim()) {
        options.prompt_focus = promptFocus.trim();
      }
      await onStart(bookmark.id, options);
    } catch (reason) {
      notify(errorMessage(reason), 'error');
    } finally {
      setSubmitting(false);
    }
  }

  async function handleCancel(taskId: string) {
    if (cancellingIds.includes(taskId)) return;
    setCancellingIds(current => [...current, taskId]);
    try {
      await onCancelTask(taskId);
    } catch (reason) {
      notify(errorMessage(reason), 'error');
    } finally {
      setCancellingIds(current => current.filter(id => id !== taskId));
    }
  }

  const modelChoiceOptions = [
    ...(visibleModels.length > 0
      ? visibleModels.map(m => ({ value: displayModelId(m.id), label: modelLabel(m) }))
      : (selectedProvider ? [{ value: displayModelId(selectedProvider.model), label: `${displayModelId(selectedProvider.model)}（当前配置）` }] : [])),
    { value: '__custom__', label: '手动输入模型 ID…' },
  ];

  const visionEyeOptions = [
    { value: 'auto', label: '自动匹配视觉眼（同 Key 优先）' },
    ...sameKeyVisionModels.map(m => ({ value: `same:${displayModelId(m.id)}`, label: `同 Key：${displayModelId(m.id)}` })),
    ...otherVisionProviders.map(p => ({ value: `provider:${p.id}`, label: `跨配置：${p.name} · ${displayModelId(p.model)}` })),
  ];

  return <CleanDialog title={hasReports ? '重新分析设置' : '深度分析设置'} onClose={onClose}>
    <div className="grid min-w-0 gap-4">
      <div className="grid gap-2 border-b border-border pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <strong className="text-sm font-semibold">{bookmark.title}</strong>
          <div className="flex flex-wrap items-center gap-2">
            {!downloaded && <Badge variant="destructive">尚未下载本地视频</Badge>}
            {reportTotalCount > 0 && <Badge variant="outline" className="clean-badge-ai">{reportTotalCount} 份报告</Badge>}
          </div>
        </div>
        {downloaded && hasLocalAssets && <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>本地资产：{localAssetSummary}{!editingLocalAssets ? '（直接复用）' : ''}</span>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            className="rounded-md"
            disabled={submitting || (thisRunningTasks.length > 0 && localStageBusyOnThis)}
            onClick={() => setEditingLocalAssets(open => !open)}
          >
            {editingLocalAssets ? '收起抽帧与转录' : '更改抽帧 / 转录'}
          </Button>
        </div>}
      </div>

      {displayTasks.map(task => {
        const isCancelling = cancellingIds.includes(task.id);
        return <div key={task.id} className="grid gap-3 rounded-lg border border-border p-3" role="status">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-sm font-medium">正在使用「{task.provider_name} / {displayModelId(task.model)}」分析</span>
            <Badge variant={task.status === 'failed' ? 'destructive' : 'secondary'}>{task.status === 'completed' ? '已完成' : task.status === 'failed' ? '失败' : task.status === 'cancelled' ? '已取消' : '运行中'}</Badge>
          </div>
          <HaloProgress label={task.message} value={task.status === 'queued' ? null : task.percent} showValue={task.status !== 'queued'} />
          <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
            <Badge variant="outline">1. 镜头切分：{stepLabel(task.steps.preprocess)}{task.timings?.preprocess_seconds != null ? ` (${task.timings.preprocess_seconds}s)` : ''}</Badge>
            <Badge variant="outline">2. 语音歌词：{stepLabel(task.steps.transcribe)}{task.timings?.transcribe_stage_seconds != null ? ` (${task.timings.transcribe_stage_seconds}s)` : ''}</Badge>
            <Badge variant="outline">3. AI 报告：{stepLabel(task.steps.analyze)}{task.timings?.analyze_seconds != null ? ` (${task.timings.analyze_seconds}s)` : ''}</Badge>
          </div>
          {task.warnings.length > 0 && <div className="grid gap-1 text-xs text-muted-foreground">
            {task.warnings.map((warning, index) => <p key={index} className="m-0">提示：{warning}</p>)}
          </div>}
          {(task.status === 'queued' || task.status === 'running') && <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs text-muted-foreground">
              {bookmark.preprocessed && !localStageBusyOnThis && !parallelSlotsFull
                ? '已有切分数据，下方可直接换模型并行再跑一份，或关闭弹窗继续浏览。'
                : '可关闭弹窗继续浏览，完成后将自动提示。'}
            </span>
            <Button type="button" variant="outline" size="sm" className="clean-control rounded-lg" disabled={isCancelling} onClick={() => void handleCancel(task.id)}>
              <Square aria-hidden="true" size={13} />{isCancelling ? '正在取消…' : '取消任务'}
            </Button>
          </div>}
        </div>;
      })}

      {parallelSlotsFull && <p className="m-0 text-xs text-muted-foreground" role="status">当前并行分析任务已达上限（4 个），请等待任一任务完成后再启动新任务。</p>}

      {downloaded && prepBlocked && <div className="grid gap-2.5 rounded-lg border border-border p-3 text-sm" role="alert">
        <p className="m-0 font-medium">本地镜头切分环境未就绪</p>
        <p className="m-0 text-xs text-muted-foreground">{prepMissingReason}</p>
        <div className="flex flex-wrap gap-2">
          <Button type="button" size="sm" variant="outline" className="clean-control rounded-lg" onClick={() => { onClose(); (onOpenLocalAISettings ?? onOpenSettings)(); }}>
            <Settings2 aria-hidden="true" size={14} />前往设置初始化本地 AI
          </Button>
        </div>
      </div>}

      {downloaded && !prepBlocked && transcribeMissingReason && <div className="grid gap-2 rounded-lg border border-border p-3 text-sm" role="status">
        <p className="m-0 text-xs text-muted-foreground">{transcribeMissingReason} 若直接开始分析，将自动跳过语音转录并仅基于关键帧生成报告。</p>
        <div className="flex flex-wrap gap-2">
          <Button type="button" size="sm" variant="outline" className="clean-control rounded-lg" onClick={() => { onClose(); (onOpenLocalAISettings ?? onOpenSettings)(); }}>
            <Settings2 aria-hidden="true" size={14} />前往设置安装组件
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => { setEditingLocalAssets(true); setTranscribeMode('none'); }}>
            本次跳过转录
          </Button>
        </div>
      </div>}

      {downloaded && !prepBlocked && transcribeWillRun && localAI && !transcribeMissingReason && (localAI.hardware.is_cpu_only || !localAI.ready.whisper_model) && <p className="m-0 text-xs text-muted-foreground" role="status">
        {localAI.hardware.is_cpu_only && <>当前为<strong className="font-bold text-primary">纯 CPU 模式</strong>（保持 <strong className="font-bold text-primary">large-v3-turbo</strong>），长视频转录耗时较长。</>}
        {localAI.hardware.is_cpu_only && !localAI.ready.whisper_model && ' '}
        {!localAI.ready.whisper_model && <>首次转录将自动下载语音模型（约 <strong className="font-bold text-primary">1.5 GiB</strong>），连接较慢时自动切换至<strong className="font-bold text-primary">魔搭社区</strong>。</>}
      </p>}

      {loadError && <p role="alert" className="m-0 text-sm text-destructive">{loadError}</p>}

      {!downloaded ? <div className="grid gap-3 rounded-lg border border-border p-4 text-sm text-muted-foreground">
        <p className="m-0">深度分析需要读取本机视频来切分镜头、抽取关键帧并按需转录语音。请先下载此视频。</p>
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" variant="outline" className="clean-control rounded-lg" onClick={onClose}>关闭</Button>
          <HaloButton type="button" onClick={() => { onDownload(bookmark); onClose(); }}><span className="flex items-center gap-1.5"><Download aria-hidden="true" size={15} />立即下载视频</span></HaloButton>
        </div>
      </div> : loading ? <p className="m-0 text-sm text-muted-foreground" role="status">正在读取已配置的 AI 模型…</p>
        : providers.length === 0 ? <div className="grid gap-3 rounded-lg border border-border p-4 text-sm text-muted-foreground">
          <p className="m-0 font-medium text-foreground">尚未配置 AI 模型 API</p>
          <p className="m-0">请先前往「设置 → AI 模型与分析 API」填入 DeepSeek、Gemini、OpenAI、MiniMax API Key 或本机 Ollama。</p>
          <div className="flex flex-wrap justify-end gap-2">
            <Button type="button" variant="outline" className="clean-control rounded-lg" onClick={onClose}>取消</Button>
            <HaloButton type="button" onClick={() => { onClose(); onOpenSettings(); }}><span className="flex items-center gap-1.5"><Settings2 aria-hidden="true" size={15} />前往设置配置 API</span></HaloButton>
          </div>
        </div> : <form className="grid gap-4" onSubmit={event => void handleSubmit(event)}>
          <div className="grid min-w-0 gap-1.5">
            <span className="text-sm font-medium">分析视角</span>
            <SegmentedStrip
              ariaLabel="分析视角"
              fullWidth
              disabled={submitting || formLocked}
              value={template}
              onValueChange={value => setTemplate(value as AnalysisTemplate)}
              items={templateItems}
            />
          </div>

          <div className="grid gap-3 border-t border-border pt-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-medium text-muted-foreground">
                模型与推理{modelsSource === 'live' ? `（${visibleModels.length}/${liveModels.length}）` : ''}
              </span>
              <div className="flex flex-wrap items-center gap-3">
                {hiddenModelCount > 0 && <label className="flex items-center gap-1.5 text-xs text-muted-foreground">全部模型
                  <HaloSwitch aria-label="显示全部接口模型" className={showAllModels ? 'clean-switch-checked' : undefined} checked={showAllModels} disabled={submitting || formLocked} onCheckedChange={setShowAllModels} />
                </label>}
                <Button type="button" variant="ghost" size="xs" className="rounded-md" disabled={modelsLoading || submitting || formLocked} onClick={() => fetchModels(providerId)}>
                  <RefreshCw aria-hidden="true" size={12} />{modelsLoading ? '拉取中…' : '刷新列表'}
                </Button>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <Choice neutral inDialog label="服务商" disabled={submitting || formLocked} value={providerId}
                options={providers.map(p => ({ value: p.id, label: p.name }))}
                onChange={handleProviderChange} />
              <Choice neutral inDialog label="模型" disabled={submitting || formLocked} value={modelSelection}
                options={modelChoiceOptions}
                onChange={handleModelChange} />
            </div>

            {modelSelection === '__custom__' && <label className="clean-field" htmlFor="analyze-custom-model">自定义模型 ID
              <input id="analyze-custom-model" className="clean-editor-input" required maxLength={128} disabled={submitting || formLocked}
                placeholder="例如：gemini-4-carbon / gpt-6.3-astra / MiniMax-M4 / deepseek-flash" value={customModel} onChange={event => setCustomModel(event.target.value)} />
            </label>}
            {modelsNote && <p className="m-0 text-xs text-muted-foreground">{modelsNote}</p>}

            <div className="grid min-w-0 gap-1.5">
              <span className="text-sm">思考深度</span>
              <SegmentedStrip
                ariaLabel="思考深度"
                fullWidth
                disabled={submitting || formLocked}
                value={reasoningEffort}
                onValueChange={value => setReasoningEffort(value as ReasoningEffort)}
                items={reasoningEffortItems}
              />
            </div>

            <Choice neutral inDialog label="画面输入" disabled={submitting || formLocked} value={resolvedVisionMode}
              options={effectiveVisionModeOptions}
              onChange={value => setVisionMode(value as VisionMode)} />

            {resolvedVisionMode === 'native_video' && <p className="m-0 text-xs text-muted-foreground">
              自动生成轻量 720p+原声流直传模型（≤15 分钟），适合纯动态图形、商业 PV 与展演短片，同时保留关键帧配图。
            </p>}

            {showVisionEyePicker && <Choice neutral inDialog label="视觉眼模型" disabled={submitting || formLocked} value={visionEye}
              options={visionEyeOptions}
              onChange={setVisionEye} />}

            <div className="flex items-center justify-between gap-4 pt-1">
              <div className="grid gap-0.5">
                <label htmlFor="analyze-web-search" className="cursor-pointer text-sm">联网补充背景与技法</label>
                <span className="text-xs text-muted-foreground">检索作品展讯与视觉流派；关闭则仅基于影像本体细读</span>
              </div>
              <HaloSwitch id="analyze-web-search" aria-label="联网补充背景与技法" className={webSearch ? 'clean-switch-checked' : undefined} checked={webSearch} disabled={submitting || formLocked} onCheckedChange={setWebSearch} />
            </div>
          </div>

          {(!hasLocalAssets || editingLocalAssets) && <div className="grid gap-3 border-t border-border pt-3.5">
            <span className="text-xs font-medium text-muted-foreground">本地画面与音频提取</span>
            <div className="grid min-w-0 gap-1.5">
              <span className="text-sm">抽帧规格</span>
              <SegmentedStrip
                ariaLabel="抽帧规格"
                fullWidth
                disabled={submitting || formLocked}
                value={framePreset}
                onValueChange={value => setFramePreset(value as FramePreset)}
                items={framePresetItems}
              />
              <span className="text-xs text-muted-foreground">{framePresetHints[framePreset]}</span>
            </div>

            <div className={showLanguagePicker ? 'grid gap-3 sm:grid-cols-2' : 'grid gap-3'}>
              <Choice neutral inDialog label="音频处理" disabled={submitting || formLocked} value={transcribeMode}
                options={transcribeModeOptions}
                onChange={value => setTranscribeMode(value as LocalTranscribeMode)} />
              {showLanguagePicker && <Choice neutral inDialog label="歌词 / 转录语种" disabled={submitting || formLocked} value={transcribeLanguage}
                options={transcribeLanguageOptions}
                onChange={setTranscribeLanguage} />}
            </div>
          </div>}

          <label className="clean-field border-t border-border pt-3.5" htmlFor="analyze-prompt-focus">研究焦点（可选）
            <input id="analyze-prompt-focus" className="clean-editor-input" maxLength={500} disabled={submitting || formLocked}
              placeholder="例如：重点拆解动态节奏与配乐对位 / 重点还原 Octane 节点与参数避坑"
              value={promptFocus} onChange={event => setPromptFocus(event.target.value)} />
          </label>

          <details className="grid gap-3 border-t border-border pt-3 text-sm">
            <summary className="cursor-pointer text-xs font-medium text-muted-foreground">底层调试参数（切分引擎、采样温度、输出上限与强制重跑）</summary>
            <div className="grid gap-3 pt-3">
              <div className="grid items-end gap-3 sm:grid-cols-3">
                <Choice neutral inDialog label="镜头切分引擎" disabled={submitting || formLocked} value={detector}
                  options={detectorOptions}
                  onChange={value => setDetector(value as 'auto' | 'transnetv2' | 'pyscenedetect')} />
                <Choice neutral inDialog label="最大输出 Token" disabled={submitting || formLocked} value={maxTokens}
                  options={maxTokenOptions} onChange={setMaxTokens} />
                <label className="clean-field" htmlFor="analyze-temp">采样温度 (0–1.5)
                  <input id="analyze-temp" className="clean-editor-input tabular-nums" type="number" step="0.1" min={0} max={1.5}
                    disabled={submitting || formLocked || thinkingActive}
                    value={temperature} onChange={event => setTemperature(event.target.value)} />
                </label>
              </div>
              <label className="flex items-center justify-between gap-4 text-xs text-muted-foreground">强制重新切分镜头与关键帧
                <HaloSwitch aria-label="强制重新切分镜头与关键帧" className={forcePreprocess ? 'clean-switch-checked' : undefined} checked={forcePreprocess} disabled={submitting || (thisRunningTasks.length > 0 && !forcePreprocess)} onCheckedChange={setForcePreprocess} />
              </label>
              <label className="flex items-center justify-between gap-4 text-xs text-muted-foreground">强制重新执行语音转录
                <HaloSwitch aria-label="强制重新执行语音转录" className={forceTranscribe ? 'clean-switch-checked' : undefined} checked={forceTranscribe} disabled={submitting || transcribeMode === 'none' || (thisRunningTasks.length > 0 && !forceTranscribe)} onCheckedChange={setForceTranscribe} />
              </label>
            </div>
          </details>

          <DialogFormActions
            label={hasReports ? '用当前配置再解读' : '开始深度分析'}
            busy={submitting || formLocked}
            loading={submitting}
            valid={Boolean(selectedProvider && effectiveModelId) && !formLocked}
            onCancel={onClose}
          />
        </form>}
    </div>
  </CleanDialog>;
}
