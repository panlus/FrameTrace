import { localizedMessage, plural, t, uiError, useLanguage } from './i18n';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Download, RefreshCw, Settings2, Square } from 'lucide-react';
import { api, isAbort } from '../api';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { HaloProgress } from '../components/ui/halo-progress';
import { HaloSwitch } from '../components/ui/halo-switch';
import type {
  AIProvider, AIProviderModelInfo, AnalysisTemplate, AnalyzeOptions,
  Bookmark, LocalAIStatus, CleanNotify, UiMessage, PipelineTask, ReasoningEffort, ReportFacts, ReportSummary, VisionMode,
} from '../types';
import { Choice, CleanDialog, DialogFormActions, HaloButton, SegmentedStrip } from './CleanControls';

type FramePreset = 'standard' | 'dense' | 'hd';
type LocalTranscribeMode = 'speech' | 'music' | 'vocal_sep' | 'none';

const MAX_TIER_FRAMES = 64;

const templateItems = [
  { value: 'auto', get label() { return t('自动', 'Auto'); } },
  { value: 'visual', get label() { return t('视觉拉片', 'Visual'); } },
  { value: 'tutorial', get label() { return t('技术管线', 'Workflow'); } },
  { value: 'interview', get label() { return t('访谈观点', 'Interview'); } },
];

const reasoningEffortItems = [
  { value: 'off', get label() { return t('关闭', 'Off'); } },
  { value: 'medium', get label() { return t('标准', 'Standard'); } },
  { value: 'high', get label() { return t('深度', 'High'); } },
  { value: 'xhigh', get label() { return t('极致', 'Max'); } },
];

const framePresetItems = [
  { value: 'standard', get label() { return t('标准', 'Standard'); } },
  { value: 'dense', get label() { return t('加密动态', 'Motion'); } },
  { value: 'hd', get label() { return t('高清细节', 'Detail'); } },
];

const framePresetHints: Record<FramePreset, string> = {
  get standard() { return t('1280p · 每 10 秒补帧 · 最高 64 帧（常规短片、访谈）', '1280p · Extra frames every 10s · Up to 64 (short films, interviews)'); },
  get dense() { return t('1280p · 每 5 秒加密补帧 · 最高 64 帧（动态图形、快剪 PV）', '1280p · Extra frames every 5s · Up to 64 (motion graphics, fast cuts)'); },
  get hd() { return t('1920p 原画细节 · 每 5 秒加密补帧 · 最高 64 帧（节点教程、UI 小字）', '1920p · Extra frames every 5s · Up to 64 (node tutorials, small UI text)'); },
};

const transcribeModeOptions = [
  { value: 'speech', get label() { return t('旁白 / 访谈 / 教程（自动识别语种）', 'Narration / interviews / tutorials (auto-detect language)'); } },
  { value: 'music', get label() { return t('MV / 轻伴奏唱词', 'Music videos / light accompaniment'); } },
  { value: 'vocal_sep', get label() { return t('强配乐 MV（GPU 分离人声）', 'Loud backing track (GPU vocal separation)'); } },
  { value: 'none', get label() { return t('无旁白 / 纯配乐（跳过转录）', 'No speech / instrumental only (skip transcription)'); } },
];

const transcribeLanguageOptions = [
  { value: 'auto', get label() { return t('自动检测', 'Auto-detect'); } },
  { value: 'zh', get label() { return t('中文（普通话）', 'Mandarin Chinese'); } },
  { value: 'yue', get label() { return t('粤语', 'Cantonese'); } },
  { value: 'en', get label() { return t('英文', 'English'); } },
  { value: 'ja', get label() { return t('日文', 'Japanese'); } },
  { value: 'ko', get label() { return t('韩文', 'Korean'); } },
];

const detectorOptions = [
  { value: 'auto', get label() { return t('自动', 'Auto'); } },
  { value: 'transnetv2', get label() { return t('TransNetV2（GPU）', 'TransNetV2 (GPU)'); } },
  { value: 'pyscenedetect', label: 'PySceneDetect' },
];

const maxTokenOptions = [
  { value: 'auto', get label() { return t('自动（推荐）', 'Auto (recommended)'); } },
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
    case 'completed': return t('已完成', 'Completed');
    case 'reused': return t('已复用', 'Reused');
    case 'running': return t('执行中', 'Running');
    case 'skipped': return t('已跳过', 'Skipped');
    case 'skipped_no_audio': return t('无音轨', 'No audio');
    case 'failed': return t('失败', 'Failed');
    default: return t('等待中', 'Waiting');
  }
}

function modelLabel(m: AIProviderModelInfo): string {
  const cleanId = displayModelId(m.id);
  const tags: string[] = [];
  if (m.supports_vision === true) tags.push(t('看图', 'Vision'));
  else if (m.supports_vision === false) tags.push(t('纯文本', 'Text only'));
  if (m.supports_video_input === true) tags.push(t('原生视频', 'Native video'));
  if (m.supports_thinking) tags.push(t('思考', 'Reasoning'));
  if (m.is_configured) tags.push(t('默认', 'Default'));
  return tags.length > 0 ? t(`${cleanId}（${tags.join(' · ')}）`, `${cleanId} (${tags.join(' · ')})`) : cleanId;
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
  notify: CleanNotify;
}) {
  const language = useLanguage();
  const [providers, setProviders] = useState<AIProvider[]>([]);
  const [reports, setReports] = useState<ReportSummary[]>([]);
  const [localAI, setLocalAI] = useState<LocalAIStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<UiMessage>('');

  const initialHasLocal = Boolean(bookmark.preprocessed);
  const [template, setTemplate] = useState<AnalysisTemplate>('auto');
  const [providerId, setProviderId] = useState<string>('');
  const [liveModels, setLiveModels] = useState<AIProviderModelInfo[]>([]);
  const [showAllModels, setShowAllModels] = useState(false);
  const [modelsSource, setModelsSource] = useState<'live' | 'fallback' | ''>('');
  const [modelsNote, setModelsNote] = useState<UiMessage>('');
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
        if (!controller.signal.aborted && !isAbort(reason)) setLoadError(uiError(reason));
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
          setModelsNote(uiError(reason));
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
        { value: 'auto', label: t('双模型接力（配视觉眼读图，推荐）', 'Two models (vision model first, recommended)') },
        { value: 'text_only', label: t('纯文本（仅读转录与背景）', 'Text only (transcript and context)') },
      ];
    }
    if (providerSupportsNativeVideo) {
      return [
        { value: 'auto', label: t('关键帧序列（默认 · 省流稳健）', 'Keyframes (default, less data)') },
        { value: 'native_video', label: t('原生音视频流（连续动态 + 配乐音效）', 'Native video (motion, music and sound)') },
        { value: 'two_stage', label: t('双模型接力（另配视觉眼先读图）', 'Two models (vision model first)') },
        { value: 'text_only', label: t('纯文本（仅读转录与背景）', 'Text only (transcript and context)') },
      ];
    }
    return [
      { value: 'auto', label: t('关键帧序列（默认）', 'Keyframes (default)') },
      { value: 'two_stage', label: t('双模型接力（另配视觉眼先读图）', 'Two models (vision model first)') },
      { value: 'text_only', label: t('纯文本（仅读转录与背景）', 'Text only (transcript and context)') },
    ];
  }, [effectiveSupportsVision, providerSupportsNativeVideo, language]);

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
    if (!localAI.components.ffmpeg.ready) return t('未检测到 FFmpeg，无法提取视频关键帧。', 'FFmpeg was not detected. Keyframes cannot be extracted.');
    if (!localAI.components.ffprobe.ready) return localizedMessage(localAI.components.ffprobe.message);
    if (localAI.components.venv.stale) return localizedMessage(localAI.components.venv.message);
    if (!localAI.components.venv.exists) return t('FFmpeg 已就绪，但尚未初始化本地 AI 分析环境（tools/analysis/.venv）。', 'FFmpeg is ready. Set up the local AI environment in tools/analysis/.venv.');
    return t('本地 AI 环境缺少镜头切分组件（PySceneDetect / TransNetV2）。', 'Shot detection tools are missing (PySceneDetect / TransNetV2).');
  }, [localAI, prepBlocked, language]);
  const transcribeWillRun = transcribeMode !== 'none' && (!bookmark.transcribed || forceTranscribe || (editingLocalAssets && bookmark.transcript?.mode !== transcribeMode));
  const transcribeMissingReason = useMemo(() => {
    if (!localAI || !transcribeWillRun) return '';
    if (!localAI.components.faster_whisper.ready) return t('尚未安装 faster-whisper 语音转录组件。', 'Install faster-whisper to transcribe speech.');
    if (transcribeMode === 'vocal_sep' && !localAI.components.vocal_separation.ready) return t('尚未安装完整的人声分离组件（Audio-Separator）。', 'Install the complete Audio-Separator package for vocal separation.');
    return '';
  }, [localAI, transcribeWillRun, transcribeMode, language]);
  const formLocked = parallelSlotsFull || prepBlocked || (
    thisRunningTasks.length > 0 && (
      !bookmark.preprocessed || localStageBusyOnThis || needsPreprocessUpgrade || needsTranscribeChange
    )
  );

  const localAssetSummary = useMemo(() => {
    const frameCount = bookmark.preprocess?.frame_count ?? latestFacts?.frame_count ?? 0;
    const presetTag = existingPreset === 'hd' ? t('1920p 高清 · 5s', '1920p detail · 5s') : existingPreset === 'dense' ? t('1280p · 5s 加密', '1280p motion · 5s') : t('1280p 标准', '1280p standard');
    const frameText = frameCount > 0 ? t(`${frameCount} 帧（${presetTag}）`, `${frameCount} ${plural(frameCount, 'frame')} (${presetTag})`) : t('已切分关键帧', 'Keyframes ready');
    let audioText = t('暂无转录', 'No transcript');
    if (bookmark.transcript) {
      const count = bookmark.transcript.segment_count;
      const segments = `${count} ${plural(count, 'segment')}`;
      if (bookmark.transcript.status === 'skipped_no_audio') {
        audioText = t('无音轨', 'No audio');
      } else if (bookmark.transcript.mode === 'vocal_sep') {
        audioText = t(`人声分离歌词（${count} 段）`, `Isolated vocals (${segments})`);
      } else if (bookmark.transcript.mode === 'music') {
        audioText = t(`唱词转录（${count} 段）`, `Lyrics (${segments})`);
      } else {
        audioText = t(`语音转录（${count} 段）`, `Speech (${segments})`);
      }
    }
    return `${frameText} · ${audioText}`;
  }, [bookmark.preprocess, bookmark.transcript, existingPreset, latestFacts, language]);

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
        report_language: language,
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
      notify(uiError(reason), 'error');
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
      notify(uiError(reason), 'error');
    } finally {
      setCancellingIds(current => current.filter(id => id !== taskId));
    }
  }

  const modelChoiceOptions = [
    ...(visibleModels.length > 0
      ? visibleModels.map(m => ({ value: displayModelId(m.id), label: modelLabel(m) }))
      : (selectedProvider ? [{ value: displayModelId(selectedProvider.model), label: t(`${displayModelId(selectedProvider.model)}（当前配置）`, `${displayModelId(selectedProvider.model)} (configured)`) }] : [])),
    { value: '__custom__', label: t('手动输入模型 ID…', 'Enter model ID…') },
  ];

  const visionEyeOptions = [
    { value: 'auto', label: t('自动匹配视觉眼（同 Key 优先）', 'Auto-select vision model (prefer same key)') },
    ...sameKeyVisionModels.map(m => ({ value: `same:${displayModelId(m.id)}`, label: t(`同 Key：${displayModelId(m.id)}`, `Same key · ${displayModelId(m.id)}`) })),
    ...otherVisionProviders.map(p => ({ value: `provider:${p.id}`, label: t(`跨配置：${p.name} · ${displayModelId(p.model)}`, `Other profile · ${p.name} · ${displayModelId(p.model)}`) })),
  ];

  return <CleanDialog title={hasReports ? t('重新分析设置', 'Analyze again') : t('深度分析设置', 'Analysis settings')} onClose={onClose}>
    <div className="grid min-w-0 gap-4">
      <div className="grid gap-2 border-b border-border pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <strong className="text-sm font-semibold">{bookmark.title}</strong>
          <div className="flex flex-wrap items-center gap-2">
            {!downloaded && <Badge variant="destructive">{t('尚未下载本地视频', 'Video not downloaded')}</Badge>}
            {reportTotalCount > 0 && <Badge variant="outline" className="clean-badge-ai">{reportTotalCount}{t(' 份报告', ` ${plural(reportTotalCount, 'report')}`)}</Badge>}
          </div>
        </div>
        {downloaded && hasLocalAssets && <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>{t('本地资产：', 'Local files · ')}{localAssetSummary}{!editingLocalAssets ? t('（直接复用）', ' (reuse)') : ''}</span>
          <Button
            type="button"
            variant="ghost"
            size="xs"
            className="rounded-md"
            disabled={submitting || (thisRunningTasks.length > 0 && localStageBusyOnThis)}
            onClick={() => setEditingLocalAssets(open => !open)}
          >
            {editingLocalAssets ? t('收起抽帧与转录', 'Hide frame and audio options') : t('更改抽帧 / 转录', 'Edit frame and audio options')}
          </Button>
        </div>}
      </div>

      {displayTasks.map(task => {
        const isCancelling = cancellingIds.includes(task.id);
        return <div key={task.id} className="grid gap-3 rounded-lg border border-border p-3" role="status">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-sm font-medium">{t('正在使用「', 'Analyzing with ')}{task.provider_name} / {displayModelId(task.model)}{t('」分析', '')}</span>
            <Badge variant={task.status === 'failed' ? 'destructive' : 'secondary'}>{task.status === 'completed' ? t('已完成', 'Completed') : task.status === 'failed' ? t('失败', 'Failed') : task.status === 'cancelled' ? t('已取消', 'Cancelled') : t('运行中', 'Running')}</Badge>
          </div>
          <HaloProgress label={localizedMessage(task.message)} value={task.status === 'queued' ? null : task.percent} showValue={task.status !== 'queued'} />
          <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
            <Badge variant="outline">{t('1. 镜头切分：', '1. Shots · ')}{stepLabel(task.steps.preprocess)}{task.timings?.preprocess_seconds != null ? ` (${task.timings.preprocess_seconds}s)` : ''}</Badge>
            <Badge variant="outline">{t('2. 语音歌词：', '2. Audio · ')}{stepLabel(task.steps.transcribe)}{task.timings?.transcribe_stage_seconds != null ? ` (${task.timings.transcribe_stage_seconds}s)` : ''}</Badge>
            <Badge variant="outline">{t('3. AI 报告：', '3. Report · ')}{stepLabel(task.steps.analyze)}{task.timings?.analyze_seconds != null ? ` (${task.timings.analyze_seconds}s)` : ''}</Badge>
          </div>
          {task.warnings.length > 0 && <div className="grid gap-1 text-xs text-muted-foreground">
            {task.warnings.map((warning, index) => <p key={index} className="m-0">{t('提示：', 'Note · ')}{localizedMessage(warning)}</p>)}
          </div>}
          {(task.status === 'queued' || task.status === 'running') && <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs text-muted-foreground">
              {bookmark.preprocessed && !localStageBusyOnThis && !parallelSlotsFull
                ? t('已有切分数据，下方可直接换模型并行再跑一份，或关闭弹窗继续浏览。', 'Shot data is ready. Start another analysis with a different model or close this dialog to keep browsing.')
                : t('可关闭弹窗继续浏览，完成后将自动提示。', 'You can keep browsing. FrameTrace will notify you when the analysis is complete.')}
            </span>
            <Button type="button" variant="outline" size="sm" className="clean-control rounded-lg" disabled={isCancelling} onClick={() => void handleCancel(task.id)}>
              <Square aria-hidden="true" size={13} />{isCancelling ? t('正在取消…', 'Cancelling…') : t('取消任务', 'Cancel task')}
            </Button>
          </div>}
        </div>;
      })}

      {parallelSlotsFull && <p className="m-0 text-xs text-muted-foreground" role="status">{t('当前并行分析任务已达上限（4 个），请等待任一任务完成后再启动新任务。', 'Four analyses are running. Wait for one to finish before starting another.')}</p>}

      {downloaded && prepBlocked && <div className="grid gap-2.5 rounded-lg border border-border p-3 text-sm" role="alert">
        <p className="m-0 font-medium">{t('本地镜头切分环境未就绪', 'Local shot detection is unavailable')}</p>
        <p className="m-0 text-xs text-muted-foreground">{prepMissingReason}</p>
        <div className="flex flex-wrap gap-2">
          <Button type="button" size="sm" variant="outline" className="clean-control rounded-lg" onClick={() => { onClose(); (onOpenLocalAISettings ?? onOpenSettings)(); }}>
            <Settings2 aria-hidden="true" size={14} />{t('前往设置初始化本地 AI', 'Set up local AI')}
          </Button>
        </div>
      </div>}

      {downloaded && !prepBlocked && transcribeMissingReason && <div className="grid gap-2 rounded-lg border border-border p-3 text-sm" role="status">
        <p className="m-0 text-xs text-muted-foreground">{transcribeMissingReason}{t(' 若直接开始分析，将自动跳过语音转录并仅基于关键帧生成报告。', ' Starting now will skip transcription and use keyframes only.')}</p>
        <div className="flex flex-wrap gap-2">
          <Button type="button" size="sm" variant="outline" className="clean-control rounded-lg" onClick={() => { onClose(); (onOpenLocalAISettings ?? onOpenSettings)(); }}>
            <Settings2 aria-hidden="true" size={14} />{t('前往设置安装组件', 'Install in Settings')}
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => { setEditingLocalAssets(true); setTranscribeMode('none'); }}>
            {t('本次跳过转录', 'Skip transcription')}
          </Button>
        </div>
      </div>}

      {downloaded && !prepBlocked && transcribeWillRun && localAI && !transcribeMissingReason && (localAI.hardware.is_cpu_only || !localAI.ready.whisper_model) && <p className="m-0 text-xs text-muted-foreground" role="status">
        {localAI.hardware.is_cpu_only && <>{t('当前为', 'Using ')}<strong className="font-bold text-primary">{t('纯 CPU 模式', 'CPU only')}</strong>{t('（保持 ', ' (keeping ')}<strong className="font-bold text-primary">large-v3-turbo</strong>{t('），长视频转录耗时较长。', '). Long videos may take more time.')}</>}
        {localAI.hardware.is_cpu_only && !localAI.ready.whisper_model && ' '}
        {!localAI.ready.whisper_model && <>{t('首次转录将自动下载语音模型（约 ', 'First use downloads the speech model (about ')}<strong className="font-bold text-primary">1.5 GiB</strong>{t('），连接较慢时自动切换至', '). On slow connections, the download switches to ')}<strong className="font-bold text-primary">{t('魔搭社区', 'ModelScope')}</strong>{t('。', '.')}</>}
      </p>}

      {loadError && <p role="alert" className="m-0 text-sm text-destructive">{localizedMessage(loadError)}</p>}

      {!downloaded ? <div className="grid gap-3 rounded-lg border border-border p-4 text-sm text-muted-foreground">
        <p className="m-0">{t('深度分析需要读取本机视频来切分镜头、抽取关键帧并按需转录语音。请先下载此视频。', 'Download the video to detect shots, extract keyframes and optionally transcribe speech.')}</p>
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" variant="outline" className="clean-control rounded-lg" onClick={onClose}>{t('关闭', 'Close')}</Button>
          <HaloButton type="button" onClick={() => { onDownload(bookmark); onClose(); }}><span className="flex items-center gap-1.5"><Download aria-hidden="true" size={15} />{t('立即下载视频', 'Download video')}</span></HaloButton>
        </div>
      </div> : loading ? <p className="m-0 text-sm text-muted-foreground" role="status">{t('正在读取已配置的 AI 模型…', 'Loading AI models…')}</p>
        : providers.length === 0 ? <div className="grid gap-3 rounded-lg border border-border p-4 text-sm text-muted-foreground">
          <p className="m-0 font-medium text-foreground">{t('尚未配置 AI 模型 API', 'No AI model configured')}</p>
          <p className="m-0">{t('请先前往「设置 → AI 模型与分析 API」填入 DeepSeek、Gemini、OpenAI、MiniMax API Key 或本机 Ollama。', 'In Settings → AI models and API, add a DeepSeek, Gemini, OpenAI or MiniMax API key, or set up local Ollama.')}</p>
          <div className="flex flex-wrap justify-end gap-2">
            <Button type="button" variant="outline" className="clean-control rounded-lg" onClick={onClose}>{t('取消', 'Cancel')}</Button>
            <HaloButton type="button" onClick={() => { onClose(); onOpenSettings(); }}><span className="flex items-center gap-1.5"><Settings2 aria-hidden="true" size={15} />{t('前往设置配置 API', 'Set up API')}</span></HaloButton>
          </div>
        </div> : <form className="grid gap-4" onSubmit={event => void handleSubmit(event)}>
          <div className="grid min-w-0 gap-1.5">
            <span className="text-sm font-medium">{t('分析视角', 'Analysis template')}</span>
            <SegmentedStrip
              ariaLabel={t('分析视角', 'Analysis template')}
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
                {t('模型与推理', 'Model and reasoning')}{modelsSource === 'live' ? t(`（${visibleModels.length}/${liveModels.length}）`, ` (${visibleModels.length}/${liveModels.length})`) : ''}
              </span>
              <div className="flex flex-wrap items-center gap-3">
                {hiddenModelCount > 0 && <label className="flex items-center gap-1.5 text-xs text-muted-foreground">{t('全部模型', 'All models')}
                  <HaloSwitch aria-label={t('显示全部接口模型', 'Show all provider models')} className={showAllModels ? 'clean-switch-checked' : undefined} checked={showAllModels} disabled={submitting || formLocked} onCheckedChange={setShowAllModels} />
                </label>}
                <Button type="button" variant="ghost" size="xs" className="rounded-md" disabled={modelsLoading || submitting || formLocked} onClick={() => fetchModels(providerId)}>
                  <RefreshCw aria-hidden="true" size={12} />{modelsLoading ? t('拉取中…', 'Fetching…') : t('刷新列表', 'Refresh')}
                </Button>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <Choice neutral inDialog label={t('服务商', 'Provider')} disabled={submitting || formLocked} value={providerId}
                options={providers.map(p => ({ value: p.id, label: p.name }))}
                onChange={handleProviderChange} />
              <Choice neutral inDialog label={t('模型', 'Model')} disabled={submitting || formLocked} value={modelSelection}
                options={modelChoiceOptions}
                onChange={handleModelChange} />
            </div>

            {modelSelection === '__custom__' && <label className="clean-field" htmlFor="analyze-custom-model">{t('自定义模型 ID', 'Custom model ID')}
              <input id="analyze-custom-model" className="clean-editor-input" required maxLength={128} disabled={submitting || formLocked}
                placeholder={t('例如：gemini-4-carbon / gpt-6.3-astra / MiniMax-M4 / deepseek-flash', 'e.g. gemini-4-carbon / gpt-6.3-astra / MiniMax-M4 / deepseek-flash')} value={customModel} onChange={event => setCustomModel(event.target.value)} />
            </label>}
            {modelsNote && <p className="m-0 text-xs text-muted-foreground">{localizedMessage(modelsNote)}</p>}

            <div className="grid min-w-0 gap-1.5">
              <span className="text-sm">{t('思考深度', 'Reasoning effort')}</span>
              <SegmentedStrip
                ariaLabel={t('思考深度', 'Reasoning effort')}
                fullWidth
                disabled={submitting || formLocked}
                value={reasoningEffort}
                onValueChange={value => setReasoningEffort(value as ReasoningEffort)}
                items={reasoningEffortItems}
              />
            </div>

            <Choice neutral inDialog label={t('画面输入', 'Visual input')} disabled={submitting || formLocked} value={resolvedVisionMode}
              options={effectiveVisionModeOptions}
              onChange={value => setVisionMode(value as VisionMode)} />

            {resolvedVisionMode === 'native_video' && <p className="m-0 text-xs text-muted-foreground">
              {t('自动生成轻量 720p+原声流直传模型（≤15 分钟），适合纯动态图形、商业 PV 与展演短片，同时保留关键帧配图。', 'Send a lightweight 720p video with original audio (up to 15 minutes) to the model. Useful for motion graphics, promos and exhibition videos. Reports still include keyframes.')}
            </p>}

            {showVisionEyePicker && <Choice neutral inDialog label={t('视觉眼模型', 'Vision model')} disabled={submitting || formLocked} value={visionEye}
              options={visionEyeOptions}
              onChange={setVisionEye} />}

            <div className="flex items-center justify-between gap-4 pt-1">
              <div className="grid gap-0.5">
                <label htmlFor="analyze-web-search" className="cursor-pointer text-sm">{t('联网补充背景与技法', 'Search the web for context and techniques')}</label>
                <span className="text-xs text-muted-foreground">{t('检索作品展讯与视觉流派；关闭则仅基于影像本体细读', 'Include exhibition details and visual influences, or leave off to focus on the video.')}</span>
              </div>
              <HaloSwitch id="analyze-web-search" aria-label={t('联网补充背景与技法', 'Search the web for context and techniques')} className={webSearch ? 'clean-switch-checked' : undefined} checked={webSearch} disabled={submitting || formLocked} onCheckedChange={setWebSearch} />
            </div>
          </div>

          {(!hasLocalAssets || editingLocalAssets) && <div className="grid gap-3 border-t border-border pt-3.5">
            <span className="text-xs font-medium text-muted-foreground">{t('本地画面与音频提取', 'Local video and audio processing')}</span>
            <div className="grid min-w-0 gap-1.5">
              <span className="text-sm">{t('抽帧规格', 'Frame sampling')}</span>
              <SegmentedStrip
                ariaLabel={t('抽帧规格', 'Frame sampling')}
                fullWidth
                disabled={submitting || formLocked}
                value={framePreset}
                onValueChange={value => setFramePreset(value as FramePreset)}
                items={framePresetItems}
              />
              <span className="text-xs text-muted-foreground">{framePresetHints[framePreset]}</span>
            </div>

            <div className={showLanguagePicker ? 'grid gap-3 sm:grid-cols-2' : 'grid gap-3'}>
              <Choice neutral inDialog label={t('音频处理', 'Audio processing')} disabled={submitting || formLocked} value={transcribeMode}
                options={transcribeModeOptions}
                onChange={value => setTranscribeMode(value as LocalTranscribeMode)} />
              {showLanguagePicker && <Choice neutral inDialog label={t('歌词 / 转录语种', 'Lyrics / transcript language')} disabled={submitting || formLocked} value={transcribeLanguage}
                options={transcribeLanguageOptions}
                onChange={setTranscribeLanguage} />}
            </div>
          </div>}

          <label className="clean-field border-t border-border pt-3.5" htmlFor="analyze-prompt-focus">{t('研究焦点（可选）', 'Analysis focus (optional)')}
            <input id="analyze-prompt-focus" className="clean-editor-input" maxLength={500} disabled={submitting || formLocked}
              placeholder={t('例如：重点拆解动态节奏与配乐对位 / 重点还原 Octane 节点与参数避坑', 'e.g. Compare visual rhythm with the score or explain key Octane nodes and settings')}
              value={promptFocus} onChange={event => setPromptFocus(event.target.value)} />
          </label>

          <details className="grid gap-3 border-t border-border pt-3 text-sm">
            <summary className="cursor-pointer text-xs font-medium text-muted-foreground">{t('底层调试参数（切分引擎、采样温度、输出上限与强制重跑）', 'Advanced settings (shot detection, temperature, token limit and reruns)')}</summary>
            <div className="grid gap-3 pt-3">
              <div className="grid items-end gap-3 sm:grid-cols-3">
                <Choice neutral inDialog label={t('镜头切分引擎', 'Shot detection')} disabled={submitting || formLocked} value={detector}
                  options={detectorOptions}
                  onChange={value => setDetector(value as 'auto' | 'transnetv2' | 'pyscenedetect')} />
                <Choice neutral inDialog label={t('最大输出 Token', 'Max output tokens')} disabled={submitting || formLocked} value={maxTokens}
                  options={maxTokenOptions} onChange={setMaxTokens} />
                <label className="clean-field" htmlFor="analyze-temp">{t('采样温度 (0–1.5)', 'Temperature (0–1.5)')}
                  <input id="analyze-temp" className="clean-editor-input tabular-nums" type="number" step="0.1" min={0} max={1.5}
                    disabled={submitting || formLocked || thinkingActive}
                    value={temperature} onChange={event => setTemperature(event.target.value)} />
                </label>
              </div>
              <label className="flex items-center justify-between gap-4 text-xs text-muted-foreground">{t('强制重新切分镜头与关键帧', 'Detect shots and extract frames again')}
                <HaloSwitch aria-label={t('强制重新切分镜头与关键帧', 'Detect shots and extract frames again')} className={forcePreprocess ? 'clean-switch-checked' : undefined} checked={forcePreprocess} disabled={submitting || (thisRunningTasks.length > 0 && !forcePreprocess)} onCheckedChange={setForcePreprocess} />
              </label>
              <label className="flex items-center justify-between gap-4 text-xs text-muted-foreground">{t('强制重新执行语音转录', 'Transcribe audio again')}
                <HaloSwitch aria-label={t('强制重新执行语音转录', 'Transcribe audio again')} className={forceTranscribe ? 'clean-switch-checked' : undefined} checked={forceTranscribe} disabled={submitting || transcribeMode === 'none' || (thisRunningTasks.length > 0 && !forceTranscribe)} onCheckedChange={setForceTranscribe} />
              </label>
            </div>
          </details>

          <DialogFormActions
            label={hasReports ? t('用当前配置再解读', 'Analyze again') : t('开始深度分析', 'Start analysis')}
            busy={submitting || formLocked}
            loading={submitting}
            valid={Boolean(selectedProvider && effectiveModelId) && !formLocked}
            onCancel={onClose}
          />
        </form>}
    </div>
  </CleanDialog>;
}
