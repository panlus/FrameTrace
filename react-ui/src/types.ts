export type BrowserCookies = 'chrome' | 'edge' | 'firefox';
export interface DownloadOptions { browser_cookies?: BrowserCookies | null }
export type OpenDownload = (id: string, action: 'file' | 'folder') => void;
export type Source = 'youtube' | 'bilibili' | 'vimeo' | 'instagram' | 'tiktok' | 'x' | 'pinterest' | 'reddit' | 'douyin' | 'xiaohongshu' | 'mana';
export type FolderColor = 'cyan' | 'blue' | 'purple' | 'pink' | 'amber' | 'green';
export type FolderIcon = 'folder' | 'bookmark' | 'star' | 'film' | 'book' | 'lightbulb' | 'image' | 'layers';
export type DownloadFormat = 'original' | 'editing_mp4';
export interface DownloadTask {
  id: string; task_id?: string; url: string;
  status: 'queued' | 'running' | 'cancelling' | 'cancelled' | 'completed' | 'failed' | 'error' | 'missing';
  message: string; error_code?: string; files: string[]; bytes?: number; created_at: string | number;
  completed_at?: string; persisted?: boolean; directory?: string; relinked?: boolean;
  download_format?: DownloadFormat;
  phase?: 'downloading' | 'processing' | 'merging' | 'remuxing' | 'transcoding' | 'finalizing' | null;
  percent?: number | null; speed_bps?: number | null; eta_seconds?: number | null;
  down_bytes?: number | null; total_bytes?: number | null; is_estimate?: boolean | null;
}
export interface MissingDownloadInfo {
  task_id: string; files: string[]; directory: string; relinked?: boolean; completed_at: string;
}
export interface NativePickResponse { cancelled: boolean; path: string | null }
export interface PreprocessSummary {
  shot_count: number; frame_count: number; detector: string; has_audio?: boolean;
  detector_config?: { max_keyframe_interval?: number; max_frame_width?: number };
}
export interface TranscriptSummary {
  status: string; mode: string; language: string; segment_count: number;
  config?: { requested_language?: string | null };
}
export interface VideoItem {
  url: string; source: Source; title: string; author: string;
  thumbnail_url: string | null; duration: number | null; verified: boolean;
  id?: number; bookmark_id?: number | null; saved?: boolean;
  notes?: string; tags?: string[]; folder_id?: number | null;
  summary?: string; published_at?: string | null; description_snippet?: string | null;
  metadata_resolved_at?: string | null; missing_fields?: string[]; metadata_status?: 'complete' | 'partial' | 'unverified';
  downloaded?: boolean; download?: DownloadTask | null; missing_download?: MissingDownloadInfo | null; report_available?: boolean;
  preprocessed?: boolean; preprocess?: PreprocessSummary | null;
  transcribed?: boolean; transcript?: TranscriptSummary | null;
  report_count?: number; latest_report_id?: number | null;
}
export interface Bookmark extends VideoItem {
  removal_counts?: { shots: number; frames: number; segments: number };
  id: number; notes: string; tags: string[]; folder_id: number | null;
  created_at: string; updated_at: string;
}
export interface Folder { id: number; name: string; color: FolderColor; icon: FolderIcon; count?: number; created_at?: string; updated_at?: string }
export interface TagCatalog { tags: { name: string; count: number }[] }
export interface LibraryOrder { ids: number[]; revision?: number }
export interface LibraryResponse {
  items: Bookmark[]; total: number; filtered: number;
  data_id?: string;
  orders?: Record<string, LibraryOrder>;
}
export interface FoldersResponse { items: Folder[]; total: number; unclassified: number }
export interface Capabilities {
  download_sources?: Source[];
  system?: string; mac_app?: boolean; cobalt?: boolean; douyin_api?: boolean; douyin_guest?: boolean;
  douyin_state?: 'missing' | 'disabled' | 'failed' | 'started';
  cancel_download?: boolean; yt_dlp: boolean; metadata_resolution?: boolean; vimeo_public_metadata?: boolean;
  download: boolean; fts5: boolean; analysis: boolean; folders: boolean; tags: boolean;
  persistent_downloads: boolean; settings: boolean; report_demo: boolean; reports: boolean;
  ffmpeg?: boolean; ffmpeg_bin?: boolean; ffprobe?: boolean; venv_stale?: boolean;
  scene_detect?: boolean; preprocess?: boolean; transcribe?: boolean;
  vocal_separation?: boolean; ai_providers?: boolean; ai_providers_configured?: number; multi_model_reports?: boolean;
  fts5_trigram?: boolean; global_search?: boolean; export_markdown?: boolean; export_pdf?: boolean;
}
export interface Health { source_build?: boolean; ok: boolean; app: string; version: string; capabilities: Capabilities; data_id?: string }
export interface Settings {
  language?: 'zh' | 'en';
  download_directory: string; report_directory: string;
  download_quality: 'best' | '1080p' | '720p' | '480p';
  download_format: DownloadFormat;
  subtitle_mode: 'none' | 'original' | 'auto'; subtitle_languages: string;
  glow_enabled: boolean; reduced_motion: boolean;
}
export interface SettingsResponse { system_language?: 'zh' | 'en'; settings: Settings; defaults: Settings; capabilities: { custom_output_paths: boolean; download_preferences: boolean } }
export interface DiscoverResponse { can_download?: boolean; status: 'unavailable' | 'unverified' | 'resolved' | 'external' | 'results' | 'error'; items: VideoItem[]; external_url?: string; message: string; error_code?: string }
export interface LibraryFilters { q?: string; source?: Source | 'all'; folder?: string | number; tag?: string }
export type UiMessage = string | { zh: string; en: string };
export type Notify<T = string> = (message: T, kind?: 'success' | 'error' | 'info') => void;
export type CleanNotify = Notify<UiMessage>;
export type View = 'discover' | 'library' | 'reports' | 'settings';

export interface AIProvider {
  id: string; name: string; base_url: string; model: string;
  supports_vision: boolean; thinking_enabled: boolean; max_frames: number;
  has_api_key: boolean; api_key_masked: string; is_local: boolean; is_default: boolean;
  created_at: string; updated_at: string;
}
export interface AIProviderPreset {
  preset_id: string; name: string; base_url: string; model: string;
  supports_vision: boolean; thinking_enabled: boolean; max_frames: number;
  requires_api_key: boolean; notes: string;
}
export interface AIProvidersResponse { providers: AIProvider[]; default_id: string | null; presets: AIProviderPreset[]; storage_encrypted?: boolean }
export interface AIProviderModelInfo {
  id: string; owned_by: string; supports_vision: boolean | null;
  supports_video_input?: boolean | null;
  supports_thinking: boolean; suggested_vision_model: string;
  from_live: boolean; is_configured: boolean; recommended?: boolean;
}
export interface AIProviderModelsResponse {
  provider_id: string; name: string; source: 'live' | 'fallback';
  note: string; models: AIProviderModelInfo[];
}
export type AnalysisTemplate = 'auto' | 'visual' | 'tutorial' | 'interview';
export type VisionMode = 'auto' | 'direct' | 'native_video' | 'two_stage' | 'text_only';
export type ReasoningEffort = 'off' | 'low' | 'medium' | 'high' | 'xhigh';
export interface AIProviderInput {
  name: string; base_url: string; model: string; api_key?: string;
  supports_vision?: boolean; thinking_enabled?: boolean; max_frames?: number; is_default?: boolean;
}
export interface AIProviderTestResponse { ok: boolean; model: string; latency_ms: number; reply: string; usage: Record<string, number> }

export interface ReportKeyframe {
  id: number; shot_id: number; timestamp_seconds: number;
  width: number; height: number; available: boolean; url: string;
  figure_number?: number | null;
}
export interface ReportChapter {
  id: string; chapter_index: number; start_seconds: number; end_seconds: number;
  title: string; summary: string; body?: string; observation: string; method: string; takeaway: string;
  keyframe_ids: number[]; keyframes: ReportKeyframe[];
}
export type ReaderFontSize = 'sm' | 'md' | 'lg';
export type ReaderEmphasis = 'contrast' | 'accent';
export interface ReportPacing {
  shot_count: number; avg_shot_seconds: number; median_shot_seconds: number;
  min_shot_seconds: number; max_shot_seconds: number; cuts_per_minute: number;
}
export interface ReportWebSource { title: string; url: string }
export interface ReportFacts {
  bookmark_title?: string; bookmark_source?: string; bookmark_author?: string;
  bookmark_url?: string; published_at?: string; description_snippet?: string;
  bookmark_notes?: string; bookmark_tags?: string[];
  duration_seconds: number | null; width: number | null; height: number | null;
  aspect_ratio: string | null; fps: number | null;
  video_codec?: string; audio_codec?: string; has_audio: boolean | null;
  detector?: string; preprocess_available?: boolean;
  keyframe_interval?: number | null; frame_max_width?: number | null;
  shot_count: number; frame_count: number; pacing: ReportPacing | null;
  transcript_status?: string; transcript_language?: string; transcript_mode?: string;
  transcript_model?: string; transcript_segment_count?: number;
  native_video_used?: boolean; web_search_engine?: string; web_sources?: ReportWebSource[];
  warnings?: string[];
  timings?: PipelineTimings;
  transcript_snapshot?: (TranscriptDetail & { media_sha256?: string; truncated?: boolean }) | null;
  model_options?: {
    thinking_enabled?: boolean; reasoning_effort?: string;
    temperature?: number; max_tokens?: number; max_frames?: number;
    vision_mode_requested?: string; vision_mode?: string; web_search?: boolean;
  };
}
export interface ReportHighlightItem { label: string; content: string }
export interface ReportHighlights { heading: string; core_thesis: string; items: ReportHighlightItem[] }
export interface ReportSectionLabels { observation: string; method: string; takeaway: string }
export interface ReportSummary {
  id: number; bookmark_id: number; bookmark_removed?: boolean; bookmark_title: string; bookmark_url: string;
  bookmark_source: string; bookmark_author: string; cover_keyframe_url: string | null;
  preprocess_run_id: string | null; media_sha256: string;
  provider_id: string; provider_name: string; model: string;
  vision_provider_name: string; vision_model: string;
  pipeline_mode: 'single_vlm' | 'two_stage' | 'text_only'; prompt_focus: string;
  template?: 'visual' | 'tutorial' | 'interview';
  highlights?: ReportHighlights | null;
  section_labels?: ReportSectionLabels | null;
  title: string; category: string; abstract: string; question: string;
  suggested_tags: string[]; facts: ReportFacts; usage: Record<string, unknown>;
  ai_generated: boolean; chapter_count: number; created_at: string;
}
export interface ReportDetail extends ReportSummary { chapters: ReportChapter[] }

export interface TranscriptSegment {
  id?: number; start_seconds: number; end_seconds: number; text: string; speaker?: string | null;
}
export interface TranscriptDetail {
  bookmark_id: number; status: string; language: string; language_probability: number | null;
  engine: string; model: string; mode: string; device: string;
  segment_count: number; segments: TranscriptSegment[];
}
export interface AnalyzeOptions {
  report_language?: 'zh' | 'en';
  provider_id?: string; vision_provider_id?: string;
  model?: string; vision_model?: string; vision_mode?: VisionMode;
  template?: AnalysisTemplate; thinking_enabled?: boolean; reasoning_effort?: ReasoningEffort;
  temperature?: number; max_tokens?: number;
  detector?: 'auto' | 'transnetv2' | 'pyscenedetect';
  max_keyframe_interval?: number; max_frame_width?: number;
  transcribe_mode?: 'auto' | 'speech' | 'music' | 'vocal_sep' | 'none';
  transcribe_model?: string; transcribe_language?: string;
  prompt_focus?: string; max_frames?: number;
  force_preprocess?: boolean; force_transcribe?: boolean; reuse_vision_cache?: boolean;
  web_search?: boolean;
}
export interface PipelineTimings {
  preprocess_seconds?: number;
  transcribe_stage_seconds?: number;
  model_download_seconds?: number;
  model_load_seconds?: number;
  separate_seconds?: number;
  transcribe_seconds?: number;
  analyze_seconds?: number;
  total_before_analyze_seconds?: number;
  total_seconds?: number;
  transcribe_device?: string;
  fallback_reason?: string;
  download_source_used?: string;
}
export interface PipelineTask {
  id: string; bookmark_id: number; bookmark_title: string;
  status: 'queued' | 'running' | 'cancelling' | 'cancelled' | 'completed' | 'failed';
  phase: string; percent: number;
  provider_id: string; provider_name: string; model: string;
  detector: string; transcribe_mode: string; report_id: number | null;
  steps: { preprocess: string; transcribe: string; analyze: string };
  timings?: PipelineTimings;
  warnings: string[]; message: string; error_code?: string;
  created_at: string; completed_at?: string;
}

export type WhisperDownloadSource = 'auto' | 'modelscope' | 'hf_mirror' | 'huggingface';
export interface LocalAITask {
  id: string;
  kind: 'install' | 'repair' | 'download_model';
  status: 'queued' | 'running' | 'cancelling' | 'cancelled' | 'completed' | 'failed';
  percent: number;
  step_index: number;
  step_total: number;
  source: string | null;
  speed_bps: number | null;
  message: string;
  log_tail: string[];
  created_at: string;
  completed_at: string | null;
}
export interface LocalAIStatus {
  config: { whisper_download_source: WhisperDownloadSource };
  hardware: { backend: 'cuda' | 'macos' | 'cpu'; label: string; gpu_name: string; is_cpu_only: boolean };
  paths: {
    workspace: string;
    venv_dir: string;
    cache_dir: string;
    whisper_cache_dir: string;
    whisper_manual_dir: string;
    separator_cache_dir: string;
    setup_log: string;
  };
  components: {
    ffmpeg: { ready: boolean; path: string | null; message: string };
    ffprobe: { ready: boolean; path: string | null; message: string };
    venv: { ready: boolean; exists: boolean; stale: boolean; path: string; message: string };
    scene_detect: { ready: boolean; pyscenedetect: boolean; transnetv2: boolean; pyav: boolean };
    faster_whisper: { ready: boolean; model_name: string; model_cached: boolean; model_path: string | null; model_bytes: number };
    vocal_separation: { ready: boolean; model_name: string; model_cached: boolean; model_path: string | null };
  };
  ready: {
    media_tools: boolean;
    preprocess: boolean;
    transcribe: boolean;
    vocal_separation: boolean;
    whisper_model: boolean;
  };
  task: LocalAITask | null;
}

export type SearchScope = 'all' | 'bookmarks' | 'reports' | 'transcripts';
export type SearchDocKind = 'bookmark' | 'report_meta' | 'report_chapter' | 'transcript_segment';
export interface SearchSnippetPart { text: string; hit: boolean }
export interface SearchHit {
  id: number; kind: SearchDocKind;
  bookmark_id: number; bookmark_title: string; bookmark_source: Source | string;
  bookmark_author: string; bookmark_folder_id: number | null;
  report_id: number | null; report_title: string | null; report_model: string | null;
  report_provider_name: string | null; report_category: string | null; report_created_at: string | null;
  latest_report_id: number | null;
  chapter_id: string | null; chapter_index: number | null; chapter_title: string | null;
  segment_id: number | null; start_seconds: number | null; end_seconds: number | null;
  match_field: 'title' | 'body' | 'meta';
  snippet: string; snippet_parts: SearchSnippetPart[];
}
export interface GlobalSearchResponse {
  query: string; scope: SearchScope; engine: string;
  counts: { total: number; bookmarks: number; reports: number; transcripts: number };
  results: SearchHit[];
}
export type ReportExportFormat = 'md_zip' | 'md' | 'pdf';
export interface ReportFocusTarget {
  reportId: number;
  chapterId?: string | null;
  segmentId?: number | null;
  startSeconds?: number | null;
  nonce: number;
}

export interface StorageUsage {
  video_bytes: number;
  report_bytes: number;
  cache_bytes: number;
  reports: number;
  images: number;
  video?: { path: string; bytes: number; token: string } | null;
}
