import { localizedMessage, t, useLanguage, videoTitle } from './i18n';
import { useEffect, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { DropdownMenu } from 'radix-ui';
import { AlertTriangle, Check, ChevronDown, Download, ExternalLink, FileVideo, Film, FolderOpen, Link2, NotebookText, Pencil, RefreshCw, Sparkles, Trash2 } from 'lucide-react';
import { Card, CardHeader, CardContent, CardFooter } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Badge } from '../components/ui/badge';
import { HaloProgress } from '../components/ui/halo-progress';
import { cardThumbnail, safeThumbnailUrl } from '../thumbnails';
import { safeExternalUrl } from '../api';
import { BeamHover, Choice, FolderChoice, MediaCard, TagChip, providers } from './CleanControls';
import type { BrowserCookies, DownloadOptions, DownloadTask, Folder, UiMessage, VideoItem } from '../types';

import { guideSource, isNoteShort, type GuideRequest } from './PlatformGuide';

export interface CardActions {
  downloadSources?: VideoItem['source'][];
  browserDownloads?: boolean;
  platformHelp?: (guide: GuideRequest) => void;
  download: (item: Pick<VideoItem, 'url'>, options?: DownloadOptions) => void;
  retryDownload: (item: Pick<VideoItem, 'url'>) => void;
  analyze: (item: VideoItem) => void;
  openDownload: (id: string, action: 'file' | 'folder') => void;
  relinkDownload?: (item: VideoItem) => void;
}
export function needsDouyinGuide(code?: string) {
  return code === 'public_unavailable' || code === 'cookie_missing' || code === 'cookie_invalid' || code === 'cookie_unreadable';
}

export function DownloadGuide({ task, actions, disabled }: {
  task?: DownloadTask | null; actions: Pick<CardActions, 'platformHelp' | 'retryDownload'>; disabled?: boolean;
}) {
  if (!task || task.error_code === 'youtube_bot_check' || !['failed', 'error'].includes(task.status) || !actions.platformHelp) return null;
  const source = guideSource(task.url);
  if (!source) return null;
  return <Button type="button" variant={needsDouyinGuide(task.error_code) ? 'default' : 'outline'} size="sm" className="justify-self-start text-xs" disabled={disabled}
    onClick={() => actions.platformHelp?.({ source, url: task.url, code: task.error_code ?? 'failed', operation: '下载', retry: () => actions.retryDownload(task) })}>
    {needsDouyinGuide(task.error_code) ? t('验证与重试', 'Verify and retry') : t('查看平台设置', 'Platform settings')}</Button>;
}

export function durationLabel(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value) || value < 0) return null;
  const seconds = Math.floor(value);
  const parts = [Math.floor(seconds / 60) % 60, seconds % 60].map(part => String(part).padStart(2, '0'));
  return seconds >= 3600 ? [String(Math.floor(seconds / 3600)).padStart(2, '0'), ...parts].join(':') : `${Math.floor(seconds / 60)}:${parts[1]}`;
}
export function progressPresentation(task: DownloadTask) {
  if (task.status === 'cancelling') return { label: t('取消中…', 'Cancelling…'), value: null };
  if (task.status === 'queued') return { label: t('排队中，等待开始下载', 'Queued for download'), value: null };
  if (task.phase === 'downloading') {
    if (!task.down_bytes && !task.total_bytes && /^https:\/\/(?:www|v)\.douyin\.com\//.test(task.url)) return { label: t('正在获取抖音视频…', 'Fetching Douyin video…'), value: null };
    const percent = task.percent;
    const known = typeof percent === 'number' && Number.isFinite(percent) && percent >= 0 && percent <= 100;
    const speed = task.speed_bps;
    const rate = typeof speed !== 'number' || !Number.isFinite(speed) || speed < 0 ? t('速度未知', 'Speed unknown')
      : speed >= 1048576 ? `${(speed / 1048576).toFixed(1)} MiB/s`
      : speed >= 1024 ? `${(speed / 1024).toFixed(1)} KiB/s` : `${speed.toFixed(0)} B/s`;
    if (!known) return { label: t(`进度未知 · ${rate}`, `Progress unknown · ${rate}`), value: null };
    const amount = t(`${task.is_estimate ? '约 ' : ''}${percent.toFixed(1)}%`, `${task.is_estimate ? '~' : ''}${percent.toFixed(1)}%`);
    return { label: t(`当前分轨 ${amount} · ${rate}`, `Track ${amount} · ${rate}`), value: percent };
  }
  if (task.phase === 'processing') return { label: t('正在处理媒体…', 'Processing media…'), value: null };
  if (task.phase === 'merging') return { label: t('正在合并音视频…', 'Merging streams…'), value: null };
  if (task.phase === 'remuxing') return { label: t('正在封装…', 'Remuxing…'), value: null };
  if (task.phase === 'transcoding') return { label: t('正在转码…', 'Transcoding…'), value: null };
  if (task.phase === 'finalizing') return { label: t('正在校验并保存…', 'Verifying and saving…'), value: null };
  return { label: t('正在处理…', 'Working…'), value: null };
}

export function CleanCard({ item, folders, task, actions, busy, cardError, onSave, onEdit, onDelete, onResolve, onFolder, onTag, onOpenReport, library = false, shortNote = false, downloadAllowed, youtubeBotCheck = false }: {
  item: VideoItem; folders: Folder[]; task?: DownloadTask; actions: CardActions; busy?: boolean;
  library?: boolean; shortNote?: boolean; downloadAllowed?: boolean; youtubeBotCheck?: boolean; cardError?: UiMessage;
  onSave?: () => void; onEdit?: () => void; onDelete?: () => void; onResolve?: () => void;
  onFolder?: (id: number | null) => void; onTag?: (tag: string) => void; onOpenReport?: (reportId: string) => void;
}) {
  useLanguage();
  // Keep the failed attempt in the dock, but show a newer local link on the card.
  if (item.source === 'douyin' && item.download?.status === 'completed' && task
    && (task.status === 'failed' || task.status === 'error')
    && Date.parse(String(item.download.completed_at)) >= Date.parse(String(task.created_at))) {
    task = item.download;
  }
  const isDownloaded = Boolean(item.downloaded || item.download?.status === 'completed' || task?.status === 'completed');
  const primary = cardThumbnail(item) || (isDownloaded && Number.isSafeInteger(item.id) && Number(item.id) > 0 ? `/api/library/${item.id}/thumbnail` : undefined);
  const fallback = safeThumbnailUrl(item.thumbnail_url);
  const localFallback = isDownloaded && Number.isSafeInteger(item.id) && Number(item.id) > 0 ? `/api/library/${item.id}/thumbnail/local` : undefined;
  const [coverState, setCoverState] = useState<'loading' | 'loaded' | 'failed' | 'retrying'>('loading');
  const failed = coverState === 'failed';
  const image = useRef<HTMLImageElement>(null);
  const sourceLabel = providers.find(provider => provider.value === item.source)?.label ?? item.source;
  const displayTitle = videoTitle(item);
  const youtubePending = item.source === 'youtube' && (!item.verified || youtubeBotCheck);
  const previewLabel = youtubePending
    ? item.metadata_status === 'partial' || item.author || item.thumbnail_url
      ? t('信息不完整', 'Incomplete details') : t('待核实', 'Unverified')
    : null;
  const canDownload = !youtubeBotCheck && !shortNote && !(item.source === 'xiaohongshu' && isNoteShort(item.url))
    && (downloadAllowed ?? actions.downloadSources?.includes(item.source) ?? true);
  const supportsBrowserLogin = canDownload && actions.browserDownloads !== false && (item.source === 'bilibili' || item.source === 'vimeo');
  const [cookies, setCookies] = useState('none'); const [authOpen, setAuthOpen] = useState(false);
  useEffect(() => { setCoverState('loading'); }, [primary, fallback, localFallback]);
  function retryCover() {
    if (!image.current || !primary) return;
    setCoverState('retrying');
    image.current.removeAttribute('src');
    image.current.src = primary;
  }
  const url = safeExternalUrl(item.url); const completed = task?.status === 'completed' ? task : item.download?.status === 'completed' ? item.download : undefined;
  const running = task && ['queued', 'running', 'cancelling'].includes(task.status);
  const linkLocal = item.source === 'douyin' && item.id && !isDownloaded && !item.missing_download && actions.relinkDownload
    ? <Button type="button" variant="outline" size="sm" className="justify-self-start text-xs" disabled={busy || Boolean(running)}
        onClick={() => actions.relinkDownload?.(item)}><Link2 />{t("关联本地视频", 'Link local video')}</Button> : null;
  if (library) {
    const currentTask = task ?? item.download;
    const inProgress = currentTask?.status === 'queued' || currentTask?.status === 'running' || currentTask?.status === 'cancelling';
    const downloadLabel = !inProgress ? (youtubePending ? t('尝试下载', 'Try download') : t('下载', 'Download'))
      : currentTask.status === 'queued' ? t('排队中', 'Queued')
      : currentTask.status === 'cancelling' ? t('取消中…', 'Cancelling…')
      : currentTask.phase === 'downloading' ? t('下载中', 'Downloading') : t('处理中', 'Processing');
    const downloaded = currentTask?.status === 'completed';
    const missingDownload = !downloaded && !inProgress ? (item.missing_download ?? null) : null;
    const duration = durationLabel(item.duration);
    const description = item.description_snippet || item.summary || '';
    const savedAt = 'created_at' in item && typeof item.created_at === 'string' ? item.created_at : null;
    const publication = item.published_at;
    const publicationDay = publication?.slice(0, 10);
    const publishedDay = publication && publicationDay && /^\d{4}-\d{2}-\d{2}(?:$|T)/.test(publication)
      && Number.isFinite(Date.parse(publication)) && Number.isFinite(Date.parse(publicationDay))
      && new Date(publicationDay).toISOString().slice(0, 10) === publicationDay ? publicationDay : null;
    return <MediaCard aria-label={displayTitle} className="flex h-full min-w-0 flex-col box-border gap-2 pt-0 pb-3 text-sm leading-5 wrap-anywhere" data-video-id={item.id ?? item.url}>
      <CardHeader className="min-w-0 gap-1.5 px-3.5">
        <div className="clean-card-cover-frame relative -mx-3.5 grid aspect-video min-w-0 overflow-hidden">
          {primary && <img key={JSON.stringify([primary, fallback, localFallback])} ref={image} src={primary} draggable={false} alt={displayTitle} loading="lazy" width="480" height="270" className={`clean-card-cover-img col-start-1 row-start-1 aspect-video h-auto w-full object-cover ${coverState === 'loaded' ? '' : 'invisible'}`} referrerPolicy="no-referrer" onLoad={() => setCoverState('loaded')} onError={event => {
            const currentSrc = event.currentTarget.getAttribute('src');
            if (fallback && currentSrc !== fallback && currentSrc !== localFallback) event.currentTarget.src = fallback;
            else if (localFallback && currentSrc !== localFallback) event.currentTarget.src = localFallback;
            else setCoverState('failed');
          }} />}
          {(!primary || failed || coverState === 'retrying') && <div className="col-start-1 row-start-1 flex flex-col items-center justify-center gap-1.5 place-self-center text-xs text-muted-foreground">
            <Film size={20} />
            <span role="status" aria-label={displayTitle}>{coverState === 'retrying' ? t('正在重试缩略图…', 'Retrying thumbnail…') : t('暂无缩略图', 'No thumbnail')}</span>
            {primary && <Button type="button" size="xs" variant="outline" className="rounded-md" aria-label={t(`重试缩略图：${displayTitle}`, `Retry thumbnail: ${displayTitle}`)} title={t("重试缩略图", 'Retry thumbnail')} disabled={coverState === 'retrying'} onClick={retryCover}><RefreshCw size={12} />{t("重试", 'Retry')}</Button>}
          </div>}
          <div className="absolute top-2 left-2"><Badge variant="secondary" className="px-2 py-0.5 text-xs">{sourceLabel}</Badge></div>
          {url && <Button asChild size="icon-sm" variant="secondary" className="absolute top-2 right-2 rounded-md"><a data-ft-original href={url} target="_blank" rel="noopener noreferrer" aria-label={t(`在原站打开：${displayTitle}`, `Open original: ${displayTitle}`)} title={t("在原站打开", 'Open original')}><ExternalLink size={14} /></a></Button>}
          {duration !== null && <span className="clean-timecode absolute right-2 bottom-2" aria-label={t(`时长 ${duration}`, `Duration ${duration}`)}>{duration}</span>}
        </div>
        <h3 className="m-0 line-clamp-2 text-base font-semibold leading-snug" title={displayTitle}>{url ? <a className="clean-source-title" data-ft-original href={url} target="_blank" rel="noopener noreferrer">{displayTitle}</a> : displayTitle}</h3>
        <div className="flex min-w-0 items-center justify-between gap-2 text-xs text-muted-foreground">
          <span className="clean-selectable min-w-0 truncate" title={item.author || undefined}>{item.author || t('作者待解析', 'Unknown author')}</span>
          {(!item.verified || busy) && <span className="flex shrink-0 items-center gap-1"><span role="status">{busy ? t('更新中…', 'Updating…') : previewLabel ?? t('未验证', 'Unverified')}</span>{onResolve && <Button size="icon-xs" type="button" variant="ghost" className="clean-hit-expand rounded-md" disabled={busy} onClick={onResolve} aria-label={t("重新补全元数据", 'Refresh metadata')} title={t("重新补全元数据（不下载视频）", 'Refresh metadata without downloading')}><RefreshCw size={13} /></Button>}</span>}
        </div>
        <div className="flex flex-wrap gap-x-2 text-xs text-muted-foreground">{savedAt && <time dateTime={savedAt} title={savedAt}>{savedAt.slice(0, 10)}</time>}{publishedDay && <span>{t("视频发布", 'Published')} <time dateTime={publication!}>{publishedDay}</time></span>}</div>
      </CardHeader>
      <CardContent className="grid min-w-0 gap-1.5 px-3.5">
        {description && <p className="clean-selectable m-0 line-clamp-2 text-xs leading-5 text-muted-foreground" title={description}>{description}</p>}
        {item.tags && item.tags.length > 0 && <div className="flex min-w-0 flex-wrap gap-1">{item.tags.map(tag => onTag ? <TagChip key={tag} tag={tag} label={t(`筛选标签 ${tag}`, `Filter by tag ${tag}`)} onClick={() => onTag(tag)} /> : <Badge key={tag} variant="secondary">{tag}</Badge>)}</div>}
        {currentTask && currentTask.status !== 'completed' && <div role="status">{inProgress ? <HaloProgress indicatorClassName="from-cyan-300 to-sky-400" {...progressPresentation(currentTask)} /> : <p className="m-0 line-clamp-2 text-xs text-muted-foreground" title={localizedMessage(currentTask.message, currentTask.error_code)}>{localizedMessage(currentTask.message, currentTask.error_code)}</p>}</div>}
        {canDownload && <DownloadGuide task={currentTask} actions={actions} disabled={busy || inProgress} />}
        {linkLocal}
        {cardError && <p className="m-0 text-xs" role="alert">{localizedMessage(cardError)}</p>}
      </CardContent>
      <CardFooter className="clean-library-footer mt-auto flex-col items-stretch gap-2 px-3.5">
        <div className="clean-card-organize min-w-0 border-t border-border pt-2" role="group" aria-label={t("收藏整理", 'Organize')}>
          {onFolder && <div className="min-w-0"><FolderChoice neutral compact cardLayout folders={folders} value={item.folder_id ?? null} disabled={busy} onChange={onFolder} /></div>}
          <div className="clean-card-tools shrink-0">
            {onEdit && <BeamHover radius={8} disabled={busy}><Button size="icon-sm" type="button" variant="outline" className="h-9 w-9 rounded-lg" disabled={busy} onClick={onEdit} aria-label={t(`编辑资料：${displayTitle}`, `Edit details: ${displayTitle}`)} title={t("编辑资料", 'Edit details')}><Pencil size={15} /></Button></BeamHover>}
            {onDelete && <Button size="icon-sm" type="button" variant="ghost" className="h-9 w-9 rounded-lg text-destructive hover:bg-destructive/10 hover:text-destructive" disabled={busy} onClick={onDelete} aria-label={t(`移除收藏：${displayTitle}`, `Remove bookmark: ${displayTitle}`)} title={t("移除收藏", 'Remove bookmark')}><Trash2 size={15} /></Button>}
          </div>
        </div>
        {/* Keep fixed action slots out of page-coordinate layout springs. */}
        <motion.div layout layoutRoot
          layoutDependency={`${downloaded}:${!!missingDownload}:${supportsBrowserLogin}:${!!item.report_count}`}
          className="clean-card-actions" data-split-download={supportsBrowserLogin && !downloaded && !missingDownload || undefined} role="group" aria-label={t("主要操作", 'Actions')}>
          {downloaded ? <BeamHover inline={false} radius={8} disabled={busy}><DropdownMenu.Root modal={false}><DropdownMenu.Trigger asChild><Button size="xs" type="button" variant="outline" className="h-9 w-full min-w-0 rounded-lg font-medium" disabled={busy} aria-label={t("已下载视频操作", 'Downloaded video actions')} title={currentTask.directory ? t(`当前位置：${currentTask.directory}`, `Location: ${currentTask.directory}`) : undefined}><Check className="size-3.5 shrink-0 text-emerald-400" /><span className="truncate">{t("已下载", 'Downloaded')}</span><ChevronDown className="size-3.5 shrink-0 text-muted-foreground" /></Button></DropdownMenu.Trigger>
            <DropdownMenu.Portal><DropdownMenu.Content asChild side="top" align="start" sideOffset={6} collisionPadding={12} aria-label={t("已下载视频操作", 'Downloaded video actions')}>
              <Card className="clean-action-menu z-50 min-w-40 gap-1 border-border p-1">
                <DropdownMenu.Item asChild onSelect={() => actions.openDownload(currentTask.id, 'file')}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy}><FileVideo />{t("打开文件", 'Open file')}</Button></DropdownMenu.Item>
                <DropdownMenu.Item asChild onSelect={() => actions.openDownload(currentTask.id, 'folder')}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy}><FolderOpen />{t("打开所在文件夹", 'Show in folder')}</Button></DropdownMenu.Item>
                {canDownload && <DropdownMenu.Item asChild onSelect={() => actions.retryDownload(item)}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy}><Download />{t("重新下载", 'Download again')}</Button></DropdownMenu.Item>}
              </Card>
            </DropdownMenu.Content></DropdownMenu.Portal>
          </DropdownMenu.Root></BeamHover> : missingDownload ? <BeamHover inline={false} radius={8} disabled={busy}><DropdownMenu.Root modal={false}><DropdownMenu.Trigger asChild><Button size="xs" type="button" variant="outline" className="h-9 w-full min-w-0 rounded-lg font-medium" disabled={busy} aria-label={t("原文件已移走操作", 'Missing file actions')} title={missingDownload.files[0] ? t(`未在当前目录找到「${missingDownload.files[0]}」，请将原视频移入当前下载目录后刷新，或点击重新关联本地文件`, `“${missingDownload.files[0]}” is missing. Move it back to your download folder and refresh, or relink it.`) : t('原下载文件已移走或不在当前下载目录，可重新关联本地文件或重新下载', 'File missing from the download folder. Relink or download again.')}><AlertTriangle className="size-3.5 shrink-0 text-amber-400" /><span className="truncate">{t("文件已移走", 'Missing')}</span><ChevronDown className="size-3.5 shrink-0 text-muted-foreground" /></Button></DropdownMenu.Trigger>
            <DropdownMenu.Portal><DropdownMenu.Content asChild side="top" align="start" sideOffset={6} collisionPadding={12} aria-label={t("原文件已移走操作", 'Missing file actions')}>
              <Card className="clean-action-menu z-50 min-w-44 gap-1 border-border p-1">
                {actions.relinkDownload && <DropdownMenu.Item asChild onSelect={() => actions.relinkDownload?.(item)}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy}><Link2 />{t("重新关联本地文件…", 'Relink local file…')}</Button></DropdownMenu.Item>}
                {canDownload && <DropdownMenu.Item asChild onSelect={() => actions.retryDownload(item)}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy}><Download />{t("重新下载", 'Download again')}</Button></DropdownMenu.Item>}
              </Card>
            </DropdownMenu.Content></DropdownMenu.Portal>
          </DropdownMenu.Root></BeamHover> : !canDownload && !inProgress ?
            <Button size="xs" type="button" variant="outline" className="h-9 w-full min-w-0 rounded-lg font-medium" disabled={busy}
              onClick={() => actions.platformHelp?.({ source: item.source, url: item.url, code: 'tool_missing', operation: '下载' })}>
              {t('平台设置', 'Platform settings')}
            </Button> : <div className="clean-download-actions">
            <BeamHover inline={false} radius={8} disabled={busy || inProgress} className="min-w-0"><Button size="xs" type="button" variant="outline" className="h-9 w-full min-w-0 rounded-lg font-medium" disabled={busy || inProgress} aria-busy={inProgress} onClick={() => actions.download(item)}><Download className="clean-download-icon size-3.5 shrink-0" /><span className="truncate">{downloadLabel}</span></Button></BeamHover>
            {supportsBrowserLogin && <DropdownMenu.Root modal={false}><DropdownMenu.Trigger asChild>
              <Button type="button" variant="outline" size="icon-sm" className="h-9 w-8 shrink-0 rounded-lg px-0" disabled={busy || inProgress} aria-label={t("浏览器登录下载选项", 'Browser sign-in options')} title={t("浏览器登录下载选项", 'Browser sign-in options')}><ChevronDown className="size-3.5" /></Button>
            </DropdownMenu.Trigger><DropdownMenu.Portal><DropdownMenu.Content asChild side="top" align="start" sideOffset={6} collisionPadding={12} aria-label={t("浏览器登录下载选项", 'Browser sign-in options')}>
              <Card className="clean-action-menu z-50 min-w-40 gap-1 border-border p-1">
                {(['chrome', 'edge', 'firefox'] as const).map(browser => <DropdownMenu.Item key={browser} asChild disabled={busy || inProgress} onSelect={() => actions.download(item, { browser_cookies: browser })}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy || inProgress}>{t("从", 'Use')} {browser === 'chrome' ? 'Chrome' : browser === 'edge' ? 'Edge' : 'Firefox'} {t("登录状态下载", 'session')}</Button></DropdownMenu.Item>)}
              </Card>
            </DropdownMenu.Content></DropdownMenu.Portal></DropdownMenu.Root>}
          </div>}
          {(item.report_count ?? 0) > 0 ? <BeamHover inline={false} radius={8}><Button size="xs" type="button" variant="outline" className="clean-report-ready-btn h-9 w-full min-w-0 rounded-lg font-medium"
            title={item.latest_report_id ? t('点击阅读最新 AI 分析报告', 'Read the latest AI report') : t('打开 AI 分析与报告', 'Open analysis and reports')}
            onClick={() => { if (item.latest_report_id && onOpenReport) onOpenReport(`r-${item.latest_report_id}`); else actions.analyze(item); }}>
            <NotebookText className="size-3.5 shrink-0" /><span className="truncate">{t(`已有 ${item.report_count} 份报告`, `${item.report_count} ${item.report_count === 1 ? 'report' : 'reports'}`)}</span>
          </Button></BeamHover> : <BeamHover inline={false} radius={8}><Button size="xs" type="button" variant="secondary" className="h-9 w-full min-w-0 rounded-lg font-medium" onClick={() => actions.analyze(item)}><Sparkles className="size-3.5 shrink-0" /><span className="truncate">{t("分析 / 报告", 'Analysis')}</span></Button></BeamHover>}
        </motion.div>
      </CardFooter>
    </MediaCard>;
  }
  return <MediaCard aria-label={displayTitle} className="flex h-full min-w-0 flex-col box-border gap-3 py-4 text-sm leading-5 wrap-anywhere" data-video-id={item.id ?? item.url}>
    <CardHeader className="min-w-0 gap-2 px-4">
      <div className="clean-card-cover-frame grid aspect-video w-full min-w-0 overflow-hidden rounded-lg">
      {primary && <img ref={image} src={primary} alt={displayTitle} loading="lazy" width="480" height="270" className="clean-card-cover-img col-start-1 row-start-1 aspect-video h-auto w-full object-cover" referrerPolicy="no-referrer"
        onLoad={() => setCoverState('loaded')} onError={event => {
          if (fallback && event.currentTarget.getAttribute('src') !== fallback) event.currentTarget.src = fallback;
          else setCoverState('failed');
        }} />}
      {(!primary || failed) && <p className="col-start-1 row-start-1 m-0 place-self-center text-xs text-muted-foreground">{t("暂无缩略图", 'No thumbnail')}</p>}
      </div>
      {failed && <Button size="sm" type="button" variant="outline" className="rounded-lg" onClick={retryCover}>{t("重试缩略图", 'Retry thumbnail')}</Button>}
      <div className="flex flex-wrap items-center gap-1"><Badge variant="secondary">{sourceLabel}</Badge><Badge variant="outline">{previewLabel ?? (item.verified ? t('已解析', 'Resolved') : t('未验证链接', 'Unverified link'))}</Badge>{completed && !running && <Badge variant="secondary">{t("已下载", 'Downloaded')}</Badge>}</div>
      <h3 className="m-0 line-clamp-2 text-base font-semibold leading-snug" title={displayTitle}>{displayTitle}</h3><p className="m-0 line-clamp-1 text-xs text-muted-foreground tabular-nums">{item.author || t('作者待解析', 'Unknown author')} {item.duration ? `· ${durationLabel(item.duration) ?? `${item.duration}s`}` : ''}</p>
    </CardHeader>
    <CardContent className="grid min-w-0 gap-2 px-4">
      {(item.description_snippet || item.summary) && <p className="m-0 line-clamp-2 text-xs text-muted-foreground">{item.description_snippet || item.summary}</p>}
      {canDownload && <DownloadGuide task={task} actions={actions} disabled={busy || running} />}
      {task && task.status !== 'completed' && <div role="status">{running ? <HaloProgress indicatorClassName="from-cyan-300 to-sky-400" {...progressPresentation(task)} /> : <p className="m-0 line-clamp-2 text-xs text-muted-foreground">{localizedMessage(task.message, task.error_code)}</p>}</div>}
    </CardContent>
    <CardFooter className="mt-auto flex-col items-stretch gap-2 px-4">
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label={t("主要操作", 'Actions')}>
      {linkLocal}
      {onSave && <Button type="button" variant={item.source === 'douyin' && !item.saved ? 'default' : 'secondary'} className="h-9 rounded-lg px-3 text-xs font-medium" disabled={busy} onClick={onSave}>{item.saved ? t('更新收藏元数据', 'Update bookmark') : t('收藏', 'Bookmark')}</Button>}
      {canDownload && <Button type="button" variant="outline" className="h-9 rounded-lg px-3 text-xs font-medium" disabled={busy || Boolean(running)} onClick={() => actions.download(item)}>{task?.status === 'cancelling' ? t('取消中…', 'Cancelling…') : task?.status === 'failed' ? t('重新下载', 'Download again') : t('下载', 'Download')}</Button>}
      {item.saved && isDownloaded && <Button type="button" variant="outline" className="h-9 rounded-lg px-3 text-xs font-medium" onClick={() => actions.analyze(item)}>{t("分析 / 报告", 'Analysis')}</Button>}
      {url && <a className="clean-source-action ml-auto inline-flex items-center whitespace-nowrap text-xs" data-ft-original href={url} target="_blank" rel="noopener noreferrer">{t("原始来源 ↗", 'Source ↗')}</a>}
      </div>
      <details className="min-w-0 text-xs text-muted-foreground"><summary>{t("详情与更多操作", 'Details and more actions')}</summary>
      <div className="mt-3 grid min-w-0 gap-3 text-sm text-foreground">
      <p className="m-0">{displayTitle}</p>
      {item.published_at && <time dateTime={item.published_at} className="text-xs text-muted-foreground tabular-nums">{item.published_at}</time>}
      {(item.description_snippet || item.summary) && <p className="clean-selectable m-0 whitespace-pre-wrap text-xs text-muted-foreground">{item.description_snippet || item.summary}</p>}
      {item.notes && <p className="clean-selectable m-0 whitespace-pre-wrap text-xs">{item.notes}</p>}
      <div className="flex flex-wrap gap-1.5">{item.tags?.map(tag => <Button size="xs" key={tag} type="button" variant="outline" className="rounded-md" disabled={!onTag} onClick={() => onTag?.(tag)}>{tag}</Button>)}</div>
      {onFolder && <FolderChoice neutral folders={folders} value={item.folder_id ?? null} disabled={busy} onChange={onFolder} />}
      {task && task.status !== 'completed' && <p className="m-0 text-xs text-muted-foreground">{localizedMessage(task.message, task.error_code)}</p>}
      <div className="flex flex-wrap gap-2">
      {onResolve && <Button size="sm" type="button" variant="outline" className="rounded-lg" disabled={busy} onClick={onResolve}>{t("补全信息", 'Get metadata')}</Button>}
      {onEdit && <Button size="sm" type="button" variant="outline" className="rounded-lg" disabled={busy} onClick={onEdit}>{t("编辑", 'Edit')}</Button>}
      {onDelete && <Button size="sm" type="button" variant="destructive" className="clean-danger-btn rounded-lg" disabled={busy} onClick={onDelete}>{t("移除收藏", 'Remove bookmark')}</Button>}
      {completed && <><Button size="sm" type="button" variant="outline" className="rounded-lg" onClick={() => actions.openDownload(completed.id, 'file')}>{t("打开文件", 'Open file')}</Button><Button size="sm" type="button" variant="outline" className="rounded-lg" onClick={() => actions.openDownload(completed.id, 'folder')}>{t("打开目录", 'Open folder')}</Button></>}
      {supportsBrowserLogin && <Button size="sm" type="button" variant="outline" className="rounded-lg" onClick={() => setAuthOpen(value => !value)}>{t("登录下载选项", 'Sign-in options')}</Button>}
      </div>
      {supportsBrowserLogin && authOpen && <div className="grid min-w-0 gap-2"><p className="m-0 text-xs text-muted-foreground">{t("仅本次任务使用所选浏览器登录信息。", 'Use the selected browser session for this download only.')}</p><Choice neutral label={t("本次下载登录来源", 'Browser session')} value={cookies} onChange={setCookies} options={['none', 'chrome', 'edge', 'firefox'].map(value => ({ value, label: value === 'none' ? t('不使用浏览器登录', 'No browser sign-in') : value === 'chrome' ? 'Chrome' : value === 'edge' ? 'Edge' : 'Firefox' }))} /><Button size="sm" type="button" variant="secondary" className="rounded-lg" disabled={busy || Boolean(running)} onClick={() => {
        actions.download(item, { browser_cookies: cookies === 'none' ? null : cookies as BrowserCookies });
        setCookies('none');
      }}>{t("确认并下载", 'Confirm download')}</Button></div>}
      </div></details>
    </CardFooter>
  </MediaCard>;
}
