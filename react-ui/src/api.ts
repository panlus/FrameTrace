import type {
  AIProvider, AIProviderInput, AIProviderModelsResponse, AIProvidersResponse, AIProviderTestResponse, AnalyzeOptions,
  Bookmark, DiscoverResponse, DownloadOptions, DownloadTask, Folder, FoldersResponse, GlobalSearchResponse,
  Health, LibraryFilters, LibraryOrder, LibraryResponse, LocalAIStatus, LocalAITask, NativePickResponse, PipelineTask, ReportDetail, ReportExportFormat, ReportSummary,
  SearchScope, StorageUsage, Settings, SettingsResponse, Source, TagCatalog, TranscriptDetail, VideoItem, WhisperDownloadSource,
} from './types';

export class ApiError extends Error {
  constructor(message: string, public status: number, public code: string,
    public discovery?: Pick<DiscoverResponse, 'status' | 'error_code' | 'message' | 'can_download'>,
    public item?: Bookmark) { super(message); this.name = 'ApiError'; }
}
export function isAbort(error: unknown): boolean { return error instanceof Error && error.name === 'AbortError'; }
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError && error.code === 'tool_missing' && !error.message.includes('FFmpeg') && !error.message.includes('FFprobe') && !error.message.includes('本地 AI') && !error.message.includes('镜头') && !error.message.includes('转录') && !error.message.includes('人声分离')) return '尚未安装 yt-dlp。请在可联网的 Windows 电脑上双击项目内 setup-yt-dlp.cmd，完成后重启 FrameTrace，再点击「补全信息」。无需安装 ffmpeg。';
  return error instanceof Error ? error.message : '请求失败，请重试。';
}
export function safeExternalUrl(value?: string | null): string | undefined {
  if (!value) return undefined;
  try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password ? url.href : undefined; } catch { return undefined; }
}
async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api${path}`, { ...options, credentials: 'same-origin', headers: { Accept: 'application/json', ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...options.headers } });
  let body;
  try { body = await response.json(); } catch { throw new ApiError('服务器未返回有效 JSON，请检查本地服务。', response.status, 'invalid_response'); }
  if (!response.ok) throw new ApiError(body?.error?.message ?? `请求失败 (${response.status})`, response.status, body?.error?.code ?? 'request_failed', body?.discovery, body?.item);
  return body as T;
}
function query(values: object) { const params = new URLSearchParams(); for (const [key, value] of Object.entries(values)) if (value !== undefined && value !== '') params.set(key, String(value)); return params.size ? `?${params}` : ''; }
const json = (method: string, value: unknown): RequestInit => ({ method, body: JSON.stringify(value) });
// Concurrent drops in different folders share this page’s keepalive allowance.
let orderBytes = 0;
export const api = {
  health: (signal?: AbortSignal) => request<Health>('/health', { signal }),
  discover: (q: string, source: Source, signal?: AbortSignal) => request<DiscoverResponse>(`/discover${query({ q, source })}`, { signal }),
  library: (filters: LibraryFilters = {}, signal?: AbortSignal) => request<LibraryResponse>(`/library${query(filters)}`, { signal }),
  reorder: (folder: string, previous: number[], ids: number[], revision?: number) => {
    const body = JSON.stringify({ folder, previous, ids, revision });
    // Scope names and numeric IDs are ASCII. Large saves still use ordinary fetch.
    const reserved = orderBytes + body.length <= 60 * 1024 ? body.length : 0;
    orderBytes += reserved;
    return request<LibraryOrder>('/library/order', { method: 'POST', body, keepalive: reserved > 0 })
      .finally(() => { orderBytes -= reserved; });
  },
  bookmark: (id: number, signal?: AbortSignal) => request<{item: Bookmark}>(`/library/${id}`, { signal }),
  saveBookmark: (item: VideoItem) => request<{item: Bookmark; created: boolean; enriched?: boolean}>('/library', json('POST', { url: item.url, title: item.title, author: item.author, thumbnail_url: item.thumbnail_url, duration: item.duration, verified: item.verified, notes: item.notes ?? '', tags: item.tags ?? [], folder_id: item.folder_id ?? null })),
  resolveBookmark: (id: number) => request<{item: Bookmark; missing_fields?: string[]; discovery?: Pick<DiscoverResponse, 'message' | 'can_download'>}>(`/library/${id}/resolve`, json('POST', {})),
  updateBookmark: (id: number, patch: Partial<Pick<Bookmark, 'title' | 'notes' | 'tags' | 'folder_id'>>) => request<{item: Bookmark}>(`/library/${id}`, json('PATCH', patch)),
  removal: (id: number) => request<{item: Bookmark; usage: StorageUsage}>(`/library/${id}/removal`),
  deleteBookmark: (id: number, video_token?: string) => request<{ok: boolean; warnings: string[]}>(`/library/${id}`, json('DELETE', { video_token })),
  storage: () => request<StorageUsage>('/storage'),
  clearAnalysis: () => request<{failed: number; usage: StorageUsage}>('/storage/clear-analysis', json('POST', { confirm: 'clear-analysis' })),
  folders: (signal?: AbortSignal) => request<FoldersResponse>('/folders', { signal }),
  createFolder: (folder: Pick<Folder, 'name' | 'color' | 'icon'>) => request<{folder: Folder}>('/folders', json('POST', folder)),
  updateFolder: (id: number, folder: Partial<Pick<Folder, 'name' | 'color' | 'icon'>>) => request<{folder: Folder}>(`/folders/${id}`, json('PATCH', folder)),
  deleteFolder: (id: number) => request<{ok: boolean}>(`/folders/${id}`, { method: 'DELETE' }),
  tags: (signal?: AbortSignal) => request<TagCatalog>('/tags', { signal }),
  settings: (signal?: AbortSignal) => request<SettingsResponse>('/settings', { signal }),
  saveLanguage: (patch: { language: 'zh' | 'en' } | { migrate_language: 'zh' | 'en' }) =>
    request<SettingsResponse>('/settings', { ...json('PATCH', patch), keepalive: true, signal: AbortSignal.timeout(3000) }),
  updateSettings: (patch: Partial<Settings>) => request<SettingsResponse>('/settings', json('PATCH', patch)),
  downloads: (signal?: AbortSignal) => request<{tasks: DownloadTask[]}>('/downloads', { signal }),
  cancelDownload: (id: string) => request<{task: DownloadTask}>(`/downloads/${encodeURIComponent(id)}/cancel`, json('POST', {})),
  openDownload: (id: string, action: 'file' | 'folder') => request<{ok: boolean}>(`/downloads/${encodeURIComponent(id)}/open-${action}`, json('POST', {})),
  downloadTask: (id: string, signal?: AbortSignal) => request<{task: DownloadTask}>(`/downloads/${encodeURIComponent(id)}`, { signal }),
  download: (url: string, options?: DownloadOptions) => request<{task: DownloadTask}>('/downloads', json('POST', { url, browser_cookies: options?.browser_cookies ?? null })),
  analyze: (target: string | number, options?: AnalyzeOptions) => typeof target === 'number' ? request<{ task: PipelineTask }>(`/library/${target}/analyze`, json('POST', options ?? {})) : request<never>('/analyze', json('POST', { url: target })),
  aiProviders: (signal?: AbortSignal) => request<AIProvidersResponse>('/ai-providers', { signal }),
  aiProviderModels: (id: string, signal?: AbortSignal) => request<AIProviderModelsResponse>(`/ai-providers/${encodeURIComponent(id)}/models`, { signal }),
  aiProviderDraftModels: (draft: { provider_id?: string; base_url?: string; api_key?: string; model?: string; supports_vision?: boolean }, signal?: AbortSignal) =>
    request<AIProviderModelsResponse>('/ai-providers/models', { ...json('POST', draft), signal }),
  createAIProvider: (provider: AIProviderInput) => request<{ provider: AIProvider }>('/ai-providers', json('POST', provider)),
  updateAIProvider: (id: string, patch: Partial<AIProviderInput>) => request<{ provider: AIProvider }>(`/ai-providers/${encodeURIComponent(id)}`, json('PATCH', patch)),
  deleteAIProvider: (id: string) => request<{ ok: boolean }>(`/ai-providers/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  testAIProvider: (id: string) => request<AIProviderTestResponse>(`/ai-providers/${encodeURIComponent(id)}/test`, json('POST', {})),
  reports: (filters: { bookmark_id?: number; q?: string } = {}, signal?: AbortSignal) => request<{ reports: ReportSummary[] }>(`/reports${query(filters)}`, { signal }),
  bookmarkReports: (bookmarkId: number, signal?: AbortSignal) => request<{ bookmark_id: number; reports: ReportSummary[] }>(`/library/${bookmarkId}/reports`, { signal }),
  report: (id: number, signal?: AbortSignal) => request<{ report: ReportDetail }>(`/reports/${id}`, { signal }),
  deleteReport: (id: number) => request<{ ok: boolean; warnings: string[] }>(`/reports/${id}`, { method: 'DELETE' }),
  pipelineTasks: (signal?: AbortSignal) => request<{ tasks: PipelineTask[] }>('/pipeline', { signal }),
  pipelineTask: (id: string, signal?: AbortSignal) => request<{ task: PipelineTask }>(`/pipeline/${encodeURIComponent(id)}`, { signal }),
  cancelPipeline: (id: string) => request<{ task: PipelineTask }>(`/pipeline/${encodeURIComponent(id)}/cancel`, json('POST', {})),
  bookmarkTranscript: (bookmarkId: number, signal?: AbortSignal) => request<{ bookmark_id: number; transcribed: boolean; transcript: TranscriptDetail | null }>(`/library/${bookmarkId}/transcript`, { signal }),
  search: (q: string, options: { scope?: SearchScope; bookmark_id?: number; limit?: number } = {}, signal?: AbortSignal) =>
    request<GlobalSearchResponse>(`/search${query({ q, ...options })}`, { signal }),
  reportExportUrl: (id: number, format: ReportExportFormat, includeTranscript = true) =>
    `/api/reports/${id}/export${query({ format, include_transcript: includeTranscript ? 1 : 0 })}`,
  pickDirectory: (initialDir?: string) => request<NativePickResponse>('/system/pick-directory', json('POST', initialDir ? { initial_dir: initialDir } : {})),
  pickMediaFile: (initialDir?: string) => request<NativePickResponse>('/system/pick-media-file', json('POST', initialDir ? { initial_dir: initialDir } : {})),
  relinkDownload: (id: number, path: string) => request<{ item: Bookmark }>(`/library/${id}/relink`, json('POST', { path })),
  localAIStatus: (signal?: AbortSignal) => request<LocalAIStatus>('/local-ai', { signal }),
  updateLocalAI: (patch: { whisper_download_source: WhisperDownloadSource }) => request<LocalAIStatus>('/local-ai', json('PATCH', patch)),
  startLocalAISetup: (mode: 'install' | 'repair' = 'install') => request<{ task: LocalAITask; status: LocalAIStatus }>('/local-ai/setup', json('POST', { mode })),
  downloadWhisperModel: (source?: WhisperDownloadSource) => request<{ task: LocalAITask; reused: boolean; status: LocalAIStatus }>('/local-ai/download-model', json('POST', source ? { source } : {})),
  cancelLocalAI: () => request<{ task: LocalAITask | null; status: LocalAIStatus }>('/local-ai/cancel', json('POST', {})),
  openLocalAIFolder: () => request<{ ok: boolean }>('/local-ai/open-folder', json('POST', {})),
};
