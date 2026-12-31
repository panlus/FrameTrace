import type { DiscoverResponse, SettingsResponse, UiMessage, VideoItem } from '../types';
import { api, errorMessage } from '../api';
import { chineseSetupMessage, englishAnalysisMessage } from './analysisMessages';
import { useSyncExternalStore } from 'react';

type Language = 'zh' | 'en';
const key = 'ft_language'; // 1.2.0 only. Its origin may be reused by a different workspace.
const signal = 'ft_language_changed';
const listeners = new Set<() => void>();
const valid = (value: unknown): value is Language => value === 'zh' || value === 'en';

function legacyChoice(): Language | undefined {
  try {
    const value = window.localStorage.getItem(key);
    if (valid(value)) return value;
  } catch { /* Browser storage is optional. */ }
}

let current: Language = legacyChoice() ?? 'zh';
// undefined denotes a legacy service, null means the first settings read failed.
let system: Language | undefined | null;
let saved: Language | undefined;
let writes = Promise.resolve();
let pending = 0;

function select(next: Language) {
  if (next === current) return;
  current = next;
  listeners.forEach(refresh => refresh());
}

function forgetLegacy() {
  try { window.localStorage.removeItem(key); } catch { /* Already stored by the application. */ }
}

// Use the settings response before mounting Clean. Merely showing the OS default
// is not a selection. The service arbitrates simultaneous imports from old tabs.
export async function initializeLanguage(result: SettingsResponse | null) {
  if (system) return;
  if (!result) { system = null; return; }
  system = result.system_language;
  if (!valid(system)) return;
  const legacy = legacyChoice();
  saved ??= result.settings.language;
  if (!pending) select(saved ?? legacy ?? system);
  if (!pending && !saved && legacy) {
    const response = await api.saveLanguage({ migrate_language: legacy });
    // The import may have committed before a newer click or tab update but
    // reached this page afterwards. Never roll the UI back to that snapshot.
    saved ??= response.settings.language;
    if (!pending && saved) select(saved);
  }
  if (saved && legacy) forgetLegacy();
}

function storageChanged(event: StorageEvent) {
  if (!system) {
    if (event.key === key || event.key === null) select(legacyChoice() ?? 'zh');
  } else if (event.key === signal && valid(event.newValue) && !pending) {
    saved = event.newValue;
    select(saved);
  }
}

function subscribe(refresh: () => void) {
  if (!listeners.size) window.addEventListener('storage', storageChanged);
  listeners.add(refresh);
  return () => {
    listeners.delete(refresh);
    if (!listeners.size) window.removeEventListener('storage', storageChanged);
  };
}

export async function setLanguage(next: string) {
  if (!valid(next) || (system && !pending && saved === next && current === next)) return;
  select(next);
  if (system === undefined) {
    // Compatibility with an older service that has no application preference.
    try { window.localStorage.setItem(key, next); } catch { /* Keep the selection for this tab. */ }
    return;
  }
  // Render immediately, but commit in click order, including a quick switch back.
  pending++;
  const write = writes.then(async () => {
    await api.saveLanguage({ language: next });
    saved = next;
    forgetLegacy();
    try {
      window.localStorage.setItem(signal, next);
      window.localStorage.removeItem(signal);
    } catch { /* Other tabs can still pick up the preference on reload. */ }
  });
  writes = write.catch(() => {});
  try { await write; }
  catch (error) {
    if (pending === 1) {
      select(saved ?? legacyChoice() ?? system ?? 'zh');
      throw error;
    }
  } finally { pending--; }
}

export const useLanguage = () => useSyncExternalStore(subscribe, () => current);
export const t = (zh: string, en: string) => current === 'en' ? en : zh;

// Store both variants for state that can outlive a language change.
export const msg = (zh: string, en: string) => ({ zh, en });
export const plural = (n: number, one: string, many = one + 's') => n === 1 ? one : many;

// Only translate application messages. Never rewrite titles, notes, tags or generated reports.
const messages = new Map([
  ['YouTube 要求进行人机验证，当前网络 IP 可能受到限制。请尝试切换网络后重新下载，或稍后重试。',
    'YouTube needs to verify that you’re human. Your IP address may be restricted. Switch networks and download again, or try again later.'],
  ['正在转码…', 'Transcoding…'],
  ['正在封装…', 'Remuxing…'],
  ['正在保存文件…', 'Saving file…'],
  ['下载格式必须是原始音视频流或剪辑兼容 MP4。', 'Choose Original streams or Edit-ready MP4.'],
  ['剪辑兼容 MP4 需要 FFmpeg 和 FFprobe，请检查下载组件或改用原始音视频流。', 'Edit-ready MP4 requires FFmpeg and FFprobe. Check the download tools or select Original streams.'],
  ['剪辑兼容 MP4 处理失败，请检查磁盘空间和 FFmpeg，或改用原始音视频流。', 'Could not create the edit-ready MP4. Check free space and FFmpeg, or select Original streams.'],
  ['无法确认剪辑兼容 MP4 的视频或音轨，请重试或改用原始音视频流。', 'Could not verify the video or audio in the edit-ready MP4. Try again or select Original streams.'],
  ['该账号已设为受保护状态，请在原平台确认访问权限。', 'This account is protected. Check your access on the original site.'],
  ['这条 X 帖子有年龄限制，请在 X 查看原帖。', 'This post is age-restricted. Open the original post on X.'],
  ['这条 X 帖子暂不可用，请在 X 确认原帖是否可见。', 'This post is unavailable. Check whether you can view it on X.'],
  ['X 请求过于频繁，请稍后重试。', 'Too many requests to X. Try again later.'],
  ['下载组件暂不支持这条 X 链接，请检查原帖地址。', 'The downloader does not support this X link. Check the original post URL.'],
  ['暂时无法从 X 获取视频，请稍后重试。', 'Could not fetch the video from X. Try again later.'],
  ['X 媒体未通过 FFprobe 视频流校验。', 'X media failed FFprobe video stream validation.'],
  ['Cobalt 媒体未通过 FFprobe 音视频双流校验。', 'Cobalt media failed FFprobe audio and video stream validation.'],
  ['无法识别媒体格式，请检查原帖是否为单条视频。', 'Unrecognized media format. Check whether the post contains a single video.'],
  ['此序号没有可用视频，请从原帖重新复制视频链接。', 'No video at that position. Copy the video link again from the post.'],
  ['暂时无法核实帖子的媒体列表，请稍后重试。', 'Could not verify the media in this post. Try again later.'],
  ['此帖未返回可下载的视频。', 'No downloadable video was returned for this post.'],
  ['此帖子包含多项媒体，请选择单个视频。', 'This post contains multiple items. Choose a single video.'],
  ['此帖没有可下载的视频流。', 'This post has no downloadable video stream.'],
  ['平台下载失败，已隐藏可能包含隐私的底层日志。', 'Download failed. Check the link or try again later.'],
  ['Vimeo 下载失败，已隐藏可能包含隐私的底层日志。', 'Vimeo download failed. Check the link or try again later.'],
  ['下载进程缺少文件访问权限，请检查文件或目录权限。', 'Check file and folder permissions for this download.'],
  ['平台信息提取失败，未能取得可用的视频信息。', 'Could not extract video details from the platform.'],
  ['媒体传输失败，未能完整接收媒体数据。', 'Transfer failed before the download finished.'],
  ['音视频流合并失败。', 'Could not merge audio and video.'],
  ['媒体后处理失败，未确认是否发生在合并步骤。', 'Media processing failed.'],
  ['yt-dlp 已退出，但未产生可确认的完整音视频文件（最终路径、流信息或文件校验未通过）。', 'The downloaded file could not be verified. Check the file and try again.'],
  ['帖子中未找到可下载的视频（error.api.fetch.empty）。', 'No downloadable video was found in this post.'],
  ['视频序号无效，请从原帖重新复制视频链接。', 'Invalid video number. Copy the video link again from the post.'],
  ['等待下载开始。', 'Waiting to download.'],
  ['本次使用浏览器登录状态下载，等待开始。', 'Waiting to download using the selected browser session.'],
  ['正在取消下载。', 'Cancelling download.'],
  ['服务已停止，下载已终止。可能留下 .part 文件。', 'The service stopped. Partial downloads may remain.'],
  ['下载完成。文件已保存；此操作不会添加到资料库。', 'Download complete. The file was saved separately from your library.'],
  ['下载已取消。', 'Download cancelled.'],
  ['下载文件已移走、删除或无法验证，可重新下载。', 'The file is missing or could not be verified. Download it again.'],
  ['下载进程或文件写入失败，请检查 tools/yt-dlp 与当前下载目录权限。', 'Download failed. Check yt-dlp and the download folder permissions.'],
  ['服务已停止，深度分析任务已终止。', 'The service stopped. Analysis ended.'],
  ['正在取消深度分析任务。', 'Cancelling analysis.'],
  ['深度分析任务已取消。', 'Analysis cancelled.'],
  ['原收藏已移除，正在取消深度分析任务。', 'Bookmark removed. Cancelling analysis.'],
  ['请求失败，请重试。', 'Request failed. Try again.'],
  ['服务器未返回有效 JSON，请检查本地服务。', 'Invalid response. Check the local service.'],
  ['同名收藏夹已存在。', 'A folder with this name already exists.'],
  ['收藏夹名称不能为空。', 'Enter a folder name.'],
  ['收藏夹不存在或已删除，请重新选择。', 'This folder is no longer available. Choose another one.'],
  ['标题不能为空。', 'Enter a title.'],
  ['标签必须是列表，最多 30 个。', 'Use up to 30 tags.'],
  ['原片已变化或未找到，未移除收藏。请重新确认。', 'The original file changed or is missing. Review it before removing the bookmark.'],
  ['本地视频删除失败，未移除收藏。请检查文件占用和权限。', 'Could not delete the video. The bookmark was kept. Check file access and permissions.'],
  ['所选视频文件不存在，请重新选择。', 'The video file is missing. Choose another file.'],
  ['请选择有效的本地视频文件路径。', 'Choose a local video file.'],
  ['此收藏不存在或已删除。', 'This bookmark is no longer available.'],
  ['此分析报告不存在或已删除。', 'This report is no longer available.'],
  ['下载任务不存在。', 'This download is no longer available.'],
  ['正在分析视频，请在任务结束后再清理。', 'Wait for analysis to finish before clearing the cache.'],
  ['已有 2 个下载任务正在运行，请稍后再试。', 'Two downloads are already running. Wait for one to finish.'],
  ['未检测到 yt-dlp，下载暂不可用。仅收藏功能可正常使用。', 'yt-dlp is missing. You can still bookmark the link.'],
  ['下载目录不安全，任务已停止。', 'Download stopped. Choose a different download folder.'],
  ['服务正在停止，无法创建新任务。', 'FrameTrace is shutting down. Start a new task after restarting it.'],
  ['视频文件超过 8 GB 安全上限。', 'The video exceeds the 8 GB size limit.'],
  ['MANA 媒体未通过 FFprobe 视频流校验。', 'FFprobe could not verify the MANA video stream.'],
  ['抖音媒体未通过 FFprobe 音视频双流校验。', 'FFprobe could not verify both video and audio from Douyin.'],
  ['Instagram 媒体未通过 FFprobe 音视频双流校验。', 'FFprobe could not verify both video and audio from Instagram.'],
  ['同名模型配置已存在，请更换名称。', 'A provider with this name already exists. Choose a different name.'],
  ['远程模型配置必须填写 API Key。', 'Enter an API key for the remote provider.'],
  ['切换到远程模型地址时必须提供 API Key。', 'Enter an API key when switching to a remote endpoint.'],
  ['API Key 格式无效或超过 512 字符限制。', 'Check the API key format and the 512-character limit.'],
  ['Base URL 不得包含账号密码、查询参数或片段。', 'Remove credentials, query parameters and fragments from the base URL.'],
  ['Base URL 不得指向内网或保留 IP 地址。', 'The base URL cannot use a private or reserved IP address.'],
  ['字幕语言最多 120 个字符。', 'Subtitle languages must fit within 120 characters.'],
  ['字幕语言使用逗号分隔的语言代码，例如 zh-Hans,en；最多 10 项。', 'Enter up to 10 comma-separated language codes, such as zh-Hans,en.'],
  ['导出格式仅支持 md_zip、md 或 pdf。', 'Choose ZIP, Markdown or PDF for export.'],
  ['请使用完整的公开帖子或原生视频链接。', 'Paste the full link to a public post or video.'],
  ['此链接是 Reddit 多项媒体相册，请使用单个视频帖子。', 'This is a Reddit gallery. Paste a link to a single video post.'],
  ['此链接是 MANA 图文文章页，请使用 MANA 视频作品页链接（/video/detail?id=...）。', 'This MANA link leads to an article. Use a video page (/video/detail?id=…).'],
]);

export function localizedMessage(message: UiMessage, code?: string | null): string {
  if (!message) return '';
  if (typeof message !== 'string') return message[current];
  if (current === 'zh') return chineseSetupMessage(message);
  const detail = englishMessage(message);
  if (detail !== message || !code || !/[\u4e00-\u9fff]/.test(message)) return detail;
  return messageForCode(code) ?? 'This task could not be completed. Check the settings and try again.';
}

export function englishMessage(message: string): string {
  if (!message) return '';
  const text = messages.get(message);
  if (text) return text;
  if (message.startsWith('暂不支持此网站')) return 'Unsupported site. Paste a public video link from a supported platform.';
  if (message.startsWith('尚未安装 yt-dlp')) return 'yt-dlp is missing. On Windows, run setup-yt-dlp.cmd in the app folder, restart FrameTrace, then refresh the video details. FFmpeg is not required.';
  const status = message.match(/^(请求|导出)失败\s*\((\d+)\)$/);
  if (status) return (status[1] === '导出' ? 'Export failed' : 'Request failed') + ' (HTTP ' + status[2] + ').';
  const cache = message.match(/^(\d+) 张缓存图片未能清理/);
  if (cache) return `Could not clear ${cache[1]} cached ${plural(Number(cache[1]), 'image')}. Try again in Settings.`;
  if (/^(?:远程 https )?Base URL /.test(message)) return 'Check the base URL. Use HTTPS for a remote server or http://127.0.0.1:port for a local server.';
  if (/^(?:请填写带盘符|目录必须是.*Windows)/.test(message)) return 'Enter a full Windows folder path including the drive letter.';
  if (/^(?:请填写以 \/ 开头|目录必须是.*绝对路径)/.test(message)) return 'Enter an absolute folder path starting with /.';
  if (message.startsWith('目录包含无效名称')) return 'Choose a folder without invalid names or parent directory references.';
  if (/^(?:无法保存|无法读取)(?:本地设置|模型配置)/.test(message)) return 'Could not access your settings. Check permissions for the data folder.';
  if (message.startsWith('Failed to fetch')) return 'Could not reach FrameTrace. Check the local service and retry.';
  const download = message.match(/^(本次使用浏览器登录状态下载；)?正在下载，完成后文件会保存到 (.+)。$/);
  if (download) return (download[1] ? 'Using browser session. ' : '') + 'Downloading to ' + download[2];
  const queued = message.match(/^排队中，准备使用「(.+)」执行深度分析。$/);
  if (queued) return 'Queued for analysis with ' + queued[1];
  const http = message.match(/^(平台|Vimeo )返回 HTTP (\d+)，本次请求未成功。$/);
  if (http) return 'Download failed (HTTP ' + http[2] + ').';
  if (message.startsWith('本机 Cobalt 不可用')) return 'Cobalt is unavailable. Restart FrameTrace with Cobalt enabled.';
  if (message.includes('要求登录，本次匿名下载失败')) return 'Sign-in required. Select a signed-in browser under download options.';
  if (message.includes('要求登录，本次授权下载失败')) return 'The selected browser session was not accepted. Check your sign-in.';
  return englishAnalysisMessage(message) ?? message;
}

// The API supplies a safe Chinese fallback. Re-evaluate the English text from the
// result code at render time so a language change never resubmits the link.
export const discoveryMessages: Record<string, string> = {
  images_only: 'This post contains only images. It cannot be saved as a video.',
  text_only: 'This is a text-only post. It cannot be saved as a video.',
  quoted_video: 'The video is in a quoted post. Open that post and copy its link.',
  youtube_bot_check: 'YouTube needs to verify that you’re human. Your IP address may be restricted. Switch networks and resolve the link again, or try again later.',
  login_required: 'This platform requires sign-in. Open the post and sign in to check access.',
  age_restricted: 'This post is age-restricted. Open the original post on X.',
  post_unavailable: 'This post is unavailable. Check whether you can view it on X.',
  protected_account: 'This account is protected. Check your access on the original site.',
  restricted: 'The platform has restricted access to this content.',
  deleted: 'The platform reports that this post has been deleted.',
  invalid_media_index: 'The selected video is unavailable at this position. Copy the video link again from the post.',
  unsupported_url: 'Check the link and paste the full URL of a supported video or post.',
  timed_out: 'The platform took too long to respond. Try again.',
  network_error: 'Could not reach the platform. Check your connection and try again.',
  rate_limited: 'Too many requests. Wait a moment and try again.',
  short_link: 'Open the short link and copy the full URL from the address bar.',
  tool_missing: 'The video extractor is missing. Check the installation and restart FrameTrace.',
  response_too_large: 'The platform response was too large to process. Try again later.',
  douyin_missing: 'Douyin support is not installed. Check platform settings.',
  douyin_disabled: 'Douyin support is disabled. Open FrameTrace with the desktop launcher.',
  douyin_start_failed: 'The local Douyin service could not start. Restart FrameTrace and try again.',
  douyin_stopped: 'The local Douyin service has stopped. Restart FrameTrace and retry.',
  public_unavailable: 'Douyin could not provide public video details. Check platform settings.',
  cookie_missing: 'The browser session is missing. Check platform settings.',
  cookie_invalid: 'The browser session has expired. Sign in again on the original site.',
  cookie_unreadable: 'The browser session could not be read. Check platform settings.',
  no_stream: 'No playable video stream could be verified.',
  extraction_failed: 'Could not verify a video. Check that the original post plays and try again.',
};

// Prefer specific API codes. Shared categories such as invalid_input still
// need the original detail to distinguish a duplicate folder from a bad URL.
const errorsByCode: Record<string, string> = {
  auth_failed: 'Check the API key and access to this model.',
  insufficient_balance: 'The provider has insufficient credit. Check your balance and try again.',
  model_not_found: 'The provider could not find this model. Check the model ID.',
  vision_unsupported: 'This model does not accept images. Disable vision or choose a vision model.',
  asset_missing: 'An image or cover is missing. Check the report files before exporting.',
  asset_read: 'Could not read a report image. Check file access before exporting.',
  pdf_markdown_missing: 'PDF export requires the Python Markdown package. You can print from the browser instead.',
  pdf_browser_missing: 'No supported browser was found for PDF export. Try printing from your browser.',
  pdf_timeout: 'PDF export timed out. Try printing from your browser.',
  pdf_render_failed: 'Could not create the PDF. Check the output folder or print from your browser.',
  pdf_exec_failed: 'Could not launch the PDF renderer. Try printing from your browser.',
  order_conflict: 'The bookmarks or their order changed. Refresh the library and try again.',
  closing: 'FrameTrace is closing. The order cannot be saved right now.',
  database_error: 'The library is unavailable. Check the data folder and try again.',
  internal_error: 'FrameTrace encountered an error. Try again.',
  dialog_unsupported: 'The file picker is available on Windows and macOS.',
  media_unavailable: 'The downloaded file is missing or could not be verified.',
  keyframe_missing: 'The keyframe could not be found or opened.',
  keyframe_invalid: 'The keyframe is damaged or in an unsupported format.',
};

const fallbackByCode: Record<string, string> = {
  settings_unavailable: 'Could not access settings. Check the data folder and permissions.',
  provider_store_unavailable: 'Check the saved model configuration and permissions for the data folder.',
  open_failed: 'Could not open this item. Check that it exists and is accessible.',
  dialog_failed: 'Could not open the file picker. Try again.',
  not_found: 'This item is no longer available. Refresh and try again.',
  invalid_input: 'Check the information you entered and try again.',
  invalid_response: 'The service returned an invalid response. Check the service and try again.',
  http_error: 'The provider rejected the request. Check the endpoint and configuration.',
  download_unavailable: 'Download unavailable. Check the platform settings and download folder.',
  download_failed: 'The download failed. Check the connection and try again.',
  busy: 'Another task is running. Wait for it to finish.',
  script_missing: 'The local AI setup script is missing. Check the installation.',
  export_failed: 'Export failed. Check the destination and try again.',
};

function messageForCode(code: string) {
  for (const catalog of [errorsByCode, discoveryMessages, fallbackByCode]) {
    if (Object.hasOwn(catalog, code)) return catalog[code];
  }
}

export function uiError(reason: unknown) {
  const zh = errorMessage(reason);
  const error = reason as { code?: string; discovery?: { error_code?: string } } | null;
  const code = error?.discovery?.error_code ?? error?.code ?? '';
  const byCode = Object.hasOwn(errorsByCode, code) ? errorsByCode[code] : undefined;
  const detail = englishMessage(zh);
  const discovery = Object.hasOwn(discoveryMessages, code) ? discoveryMessages[code] : undefined;
  const fallback = Object.hasOwn(fallbackByCode, code) ? fallbackByCode[code] : undefined;
  // tool_missing is also used by analysis tools. Keep the tool-specific guidance.
  const en = byCode ?? (code !== 'tool_missing' ? discovery : undefined)
    ?? (detail !== zh || !/[\u4e00-\u9fff]/.test(zh) ? detail : fallback ?? 'Request failed. Check the settings and try again.');
  return msg(zh, en);
}

export function discoveryMessage(result: DiscoverResponse) {
  if (result.status === 'resolved') {
    const item = result.items[0];
    const details = item?.missing_fields?.length ? 'Video found. Some details are missing.' : 'Video found.';
    const note = result.can_download === false ? ' Local download tools are unavailable. You can still bookmark the link.'
      : item?.source === 'vimeo' ? ' Download availability is checked separately.' : '';
    return t(result.message, details + note);
  }
  const reason = discoveryMessages[result.error_code ?? ''] ?? 'FrameTrace could not verify a video at this link.';
  const action = result.error_code === 'youtube_bot_check' || result.can_download === false ? ' You can bookmark the link.'
    : ' You can bookmark the link or try downloading it separately.';
  return t(result.message, result.status === 'unverified' ? reason + action : reason);
}

// The unverified title is generated by parse_video_url. All user titles stay verbatim.
export function videoTitle(item: VideoItem) {
  const name = { youtube: 'YouTube', bilibili: 'Bilibili', vimeo: 'Vimeo', instagram: 'Instagram', tiktok: 'TikTok',
    x: 'X / Twitter', pinterest: 'Pinterest', reddit: 'Reddit', douyin: '抖音', xiaohongshu: '小红书', mana: 'MANA' }[item.source];
  if (item.verified || item.title !== `待核实的 ${name} 链接`) return item.title;
  const platform = item.source === 'douyin' ? 'Douyin' : item.source === 'xiaohongshu' ? 'RedNote' : name;
  return t(item.title, `Unverified ${platform} link`);
}
