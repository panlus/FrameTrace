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
import type { BrowserCookies, DownloadOptions, DownloadTask, Folder, VideoItem } from '../types';

import { guideSource, type GuideRequest } from './PlatformGuide';

export interface CardActions {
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
  if (!task || !['failed', 'error'].includes(task.status) || !actions.platformHelp) return null;
  const source = guideSource(task.url);
  if (!source) return null;
  return <Button type="button" variant={needsDouyinGuide(task.error_code) ? 'default' : 'outline'} size="sm" className="justify-self-start text-xs" disabled={disabled}
    onClick={() => actions.platformHelp?.({ source, url: task.url, code: task.error_code ?? 'failed', operation: '下载', retry: () => actions.retryDownload(task) })}>
    {needsDouyinGuide(task.error_code) ? '验证与重试' : '查看平台设置'}</Button>;
}

export function durationLabel(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value) || value < 0) return null;
  const seconds = Math.floor(value);
  const parts = [Math.floor(seconds / 60) % 60, seconds % 60].map(part => String(part).padStart(2, '0'));
  return seconds >= 3600 ? [String(Math.floor(seconds / 3600)).padStart(2, '0'), ...parts].join(':') : `${Math.floor(seconds / 60)}:${parts[1]}`;
}
export function progressPresentation(task: DownloadTask) {
  if (task.status === 'cancelling') return { label: '取消中…', value: null };
  if (task.status === 'queued') return { label: '排队中，等待开始下载', value: null };
  if (task.phase === 'downloading') {
    if (!task.down_bytes && !task.total_bytes && /^https:\/\/(?:www|v)\.douyin\.com\//.test(task.url)) return { label: '正在获取抖音视频…', value: null };
    const percent = task.percent;
    const known = typeof percent === 'number' && Number.isFinite(percent) && percent >= 0 && percent <= 100;
    const speed = task.speed_bps;
    const rate = typeof speed !== 'number' || !Number.isFinite(speed) || speed < 0 ? '速度未知'
      : speed >= 1048576 ? `${(speed / 1048576).toFixed(1)} MiB/s`
      : speed >= 1024 ? `${(speed / 1024).toFixed(1)} KiB/s` : `${speed.toFixed(0)} B/s`;
    if (!known) return { label: `进度未知 · ${rate}`, value: null };
    const amount = `${task.is_estimate ? '约 ' : ''}${percent.toFixed(1)}%`;
    return { label: `当前分轨 ${amount} · ${rate}`, value: percent };
  }
  if (task.phase === 'merging') return { label: '正在处理媒体…', value: null };
  if (task.phase === 'finalizing') return { label: '正在校验并保存…', value: null };
  return { label: '正在处理…', value: null };
}

export function CleanCard({ item, folders, task, actions, busy, cardError, onSave, onEdit, onDelete, onResolve, onFolder, onTag, onOpenReport, library = false, shortNote = false }: {
  item: VideoItem; folders: Folder[]; task?: DownloadTask; actions: CardActions; busy?: boolean;
  library?: boolean; shortNote?: boolean; cardError?: string;
  onSave?: () => void; onEdit?: () => void; onDelete?: () => void; onResolve?: () => void;
  onFolder?: (id: number | null) => void; onTag?: (tag: string) => void; onOpenReport?: (reportId: string) => void;
}) {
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
  const supportsBrowserLogin = item.source === 'bilibili' || item.source === 'vimeo';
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
        onClick={() => actions.relinkDownload?.(item)}><Link2 />关联本地视频</Button> : null;
  if (library) {
    const currentTask = task ?? item.download;
    const inProgress = currentTask?.status === 'queued' || currentTask?.status === 'running' || currentTask?.status === 'cancelling';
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
    return <MediaCard aria-label={item.title} className="flex h-full min-w-0 flex-col box-border gap-2 pt-0 pb-3 text-sm leading-5 wrap-anywhere" data-video-id={item.id ?? item.url}>
      <CardHeader className="min-w-0 gap-1.5 px-3.5">
        <div className="clean-card-cover-frame relative -mx-3.5 grid aspect-video min-w-0 overflow-hidden">
          {primary && <img key={JSON.stringify([primary, fallback, localFallback])} ref={image} src={primary} alt={item.title} loading="lazy" width="480" height="270" className={`clean-card-cover-img col-start-1 row-start-1 aspect-video h-auto w-full object-cover ${coverState === 'loaded' ? '' : 'invisible'}`} referrerPolicy="no-referrer" onLoad={() => setCoverState('loaded')} onError={event => {
            const currentSrc = event.currentTarget.getAttribute('src');
            if (fallback && currentSrc !== fallback && currentSrc !== localFallback) event.currentTarget.src = fallback;
            else if (localFallback && currentSrc !== localFallback) event.currentTarget.src = localFallback;
            else setCoverState('failed');
          }} />}
          {(!primary || failed || coverState === 'retrying') && <div className="col-start-1 row-start-1 flex flex-col items-center justify-center gap-1.5 place-self-center text-xs text-muted-foreground">
            <Film size={20} />
            <span role="status" aria-label={item.title}>{coverState === 'retrying' ? '正在重试缩略图…' : '暂无缩略图'}</span>
            {primary && <Button type="button" size="xs" variant="outline" className="rounded-md" aria-label={`重试缩略图：${item.title}`} title="重试缩略图" disabled={coverState === 'retrying'} onClick={retryCover}><RefreshCw size={12} />重试</Button>}
          </div>}
          <div className="absolute top-2 left-2"><Badge variant="secondary" className="px-2 py-0.5 text-xs">{sourceLabel}</Badge></div>
          {url && <Button asChild size="icon-sm" variant="secondary" className="absolute top-2 right-2 rounded-md"><a data-ft-original href={url} target="_blank" rel="noopener noreferrer" aria-label={`在原站打开：${item.title}`} title="在原站打开"><ExternalLink size={14} /></a></Button>}
          {duration !== null && <span className="clean-timecode absolute right-2 bottom-2" aria-label={`时长 ${duration}`}>{duration}</span>}
        </div>
        <h3 className="m-0 line-clamp-2 text-base font-semibold leading-snug" title={item.title}>{url ? <a className="clean-source-title" data-ft-original href={url} target="_blank" rel="noopener noreferrer">{item.title}</a> : item.title}</h3>
        <div className="flex min-w-0 items-center justify-between gap-2 text-xs text-muted-foreground">
          <span className="clean-selectable min-w-0 truncate" title={item.author || undefined}>{item.author || '作者待解析'}</span>
          {(!item.verified || busy) && <span className="flex shrink-0 items-center gap-1"><span role="status">{busy ? '更新中…' : '未验证'}</span>{onResolve && <Button size="icon-xs" type="button" variant="ghost" className="clean-hit-expand rounded-md" disabled={busy} onClick={onResolve} aria-label="重新补全元数据" title="重新补全元数据（不下载视频）"><RefreshCw size={13} /></Button>}</span>}
        </div>
        <div className="flex flex-wrap gap-x-2 text-xs text-muted-foreground">{savedAt && <time dateTime={savedAt} title={savedAt}>{savedAt.slice(0, 10)}</time>}{publishedDay && <span>视频发布 <time dateTime={publication!}>{publishedDay}</time></span>}</div>
      </CardHeader>
      <CardContent className="grid min-w-0 gap-1.5 px-3.5">
        {description && <p className="clean-selectable m-0 line-clamp-2 text-xs leading-5 text-muted-foreground" title={description}>{description}</p>}
        {item.tags && item.tags.length > 0 && <div className="flex min-w-0 flex-wrap gap-1">{item.tags.map(tag => onTag ? <TagChip key={tag} tag={tag} label={`筛选标签 ${tag}`} onClick={() => onTag(tag)} /> : <Badge key={tag} variant="secondary">{tag}</Badge>)}</div>}
        {currentTask && currentTask.status !== 'completed' && <div role="status">{inProgress ? <HaloProgress indicatorClassName="from-cyan-300 to-sky-400" {...progressPresentation(currentTask)} /> : <p className="m-0 line-clamp-2 text-xs text-muted-foreground" title={currentTask.message}>{currentTask.message}</p>}</div>}
        <DownloadGuide task={currentTask} actions={actions} disabled={busy || inProgress} />
        {linkLocal}
        {cardError && <p className="m-0 text-xs" role="alert">{cardError}</p>}
      </CardContent>
      <CardFooter className="clean-library-footer mt-auto flex-col items-stretch gap-2 px-3.5">
        <div className="clean-card-organize min-w-0 border-t border-border pt-2" role="group" aria-label="收藏整理">
          {onFolder && <div className="min-w-0"><FolderChoice neutral compact cardLayout folders={folders} value={item.folder_id ?? null} disabled={busy} onChange={onFolder} /></div>}
          <div className="clean-card-tools shrink-0">
            {onEdit && <BeamHover radius={8} disabled={busy}><Button size="icon-sm" type="button" variant="outline" className="h-9 w-9 rounded-lg" disabled={busy} onClick={onEdit} aria-label={`编辑资料：${item.title}`} title="编辑资料"><Pencil size={15} /></Button></BeamHover>}
            {onDelete && <Button size="icon-sm" type="button" variant="ghost" className="h-9 w-9 rounded-lg text-destructive hover:bg-destructive/10 hover:text-destructive" disabled={busy} onClick={onDelete} aria-label={`移除收藏：${item.title}`} title="移除收藏"><Trash2 size={15} /></Button>}
          </div>
        </div>
        {/* Keep fixed action slots out of page-coordinate layout springs. */}
        <motion.div layout layoutRoot className="clean-card-actions" role="group" aria-label="主要操作">
          {downloaded ? <BeamHover inline={false} radius={8} disabled={busy}><DropdownMenu.Root modal={false}><DropdownMenu.Trigger asChild><Button size="xs" type="button" variant="outline" className="h-9 w-full min-w-0 rounded-lg font-medium" disabled={busy} aria-label="已下载视频操作" title={currentTask.directory ? `当前位置：${currentTask.directory}` : undefined}><Check className="size-3.5 shrink-0 text-emerald-400" /><span className="truncate">已下载</span><ChevronDown className="size-3.5 shrink-0 text-muted-foreground" /></Button></DropdownMenu.Trigger>
            <DropdownMenu.Portal><DropdownMenu.Content asChild side="top" align="start" sideOffset={6} collisionPadding={12} aria-label="已下载视频操作">
              <Card className="clean-action-menu z-50 min-w-40 gap-1 border-border p-1">
                <DropdownMenu.Item asChild onSelect={() => actions.openDownload(currentTask.id, 'file')}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy}><FileVideo />打开文件</Button></DropdownMenu.Item>
                <DropdownMenu.Item asChild onSelect={() => actions.openDownload(currentTask.id, 'folder')}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy}><FolderOpen />打开所在文件夹</Button></DropdownMenu.Item>
                <DropdownMenu.Item asChild onSelect={() => actions.retryDownload(item)}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy}><Download />重新下载</Button></DropdownMenu.Item>
              </Card>
            </DropdownMenu.Content></DropdownMenu.Portal>
          </DropdownMenu.Root></BeamHover> : missingDownload ? <BeamHover inline={false} radius={8} disabled={busy}><DropdownMenu.Root modal={false}><DropdownMenu.Trigger asChild><Button size="xs" type="button" variant="outline" className="h-9 w-full min-w-0 rounded-lg font-medium" disabled={busy} aria-label="原文件已移走操作" title={missingDownload.files[0] ? `未在当前目录找到「${missingDownload.files[0]}」，请将原视频移入当前下载目录后刷新，或点击重新关联本地文件` : '原下载文件已移走或不在当前下载目录，可重新关联本地文件或重新下载'}><AlertTriangle className="size-3.5 shrink-0 text-amber-400" /><span className="truncate">文件已移走</span><ChevronDown className="size-3.5 shrink-0 text-muted-foreground" /></Button></DropdownMenu.Trigger>
            <DropdownMenu.Portal><DropdownMenu.Content asChild side="top" align="start" sideOffset={6} collisionPadding={12} aria-label="原文件已移走操作">
              <Card className="clean-action-menu z-50 min-w-44 gap-1 border-border p-1">
                {actions.relinkDownload && <DropdownMenu.Item asChild onSelect={() => actions.relinkDownload?.(item)}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy}><Link2 />重新关联本地文件…</Button></DropdownMenu.Item>}
                <DropdownMenu.Item asChild onSelect={() => actions.retryDownload(item)}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy}><Download />重新下载</Button></DropdownMenu.Item>
              </Card>
            </DropdownMenu.Content></DropdownMenu.Portal>
          </DropdownMenu.Root></BeamHover> : <div className="clean-download-actions">
            <BeamHover inline={false} radius={8} disabled={busy || inProgress} className="min-w-0"><Button size="xs" type="button" variant="outline" className="h-9 w-full min-w-0 rounded-lg font-medium" disabled={busy || inProgress} aria-busy={inProgress} onClick={() => actions.download(item)}><Download className="size-3.5 shrink-0" /><span className="truncate">{currentTask?.status === 'queued' ? '排队中' : currentTask?.status === 'cancelling' ? '取消中…' : inProgress ? '下载中' : '下载'}</span></Button></BeamHover>
            {supportsBrowserLogin && <DropdownMenu.Root modal={false}><DropdownMenu.Trigger asChild>
              <Button type="button" variant="outline" size="icon-sm" className="h-9 w-8 shrink-0 rounded-lg px-0" disabled={busy || inProgress} aria-label="浏览器登录下载选项" title="浏览器登录下载选项"><ChevronDown className="size-3.5" /></Button>
            </DropdownMenu.Trigger><DropdownMenu.Portal><DropdownMenu.Content asChild side="top" align="start" sideOffset={6} collisionPadding={12} aria-label="浏览器登录下载选项">
              <Card className="clean-action-menu z-50 min-w-40 gap-1 border-border p-1">
                {(['chrome', 'edge', 'firefox'] as const).map(browser => <DropdownMenu.Item key={browser} asChild disabled={busy || inProgress} onSelect={() => actions.download(item, { browser_cookies: browser })}><Button type="button" variant="ghost" size="sm" className="justify-start data-highlighted:bg-accent" disabled={busy || inProgress}>从 {browser === 'chrome' ? 'Chrome' : browser === 'edge' ? 'Edge' : 'Firefox'} 登录状态下载</Button></DropdownMenu.Item>)}
              </Card>
            </DropdownMenu.Content></DropdownMenu.Portal></DropdownMenu.Root>}
          </div>}
          {(item.report_count ?? 0) > 0 ? <BeamHover inline={false} radius={8}><Button size="xs" type="button" variant="outline" className="clean-report-ready-btn h-9 w-full min-w-0 rounded-lg font-medium"
            title={item.latest_report_id ? '点击阅读最新 AI 分析报告' : '打开 AI 分析与报告'}
            onClick={() => { if (item.latest_report_id && onOpenReport) onOpenReport(`r-${item.latest_report_id}`); else actions.analyze(item); }}>
            <NotebookText className="size-3.5 shrink-0" /><span className="truncate">已有 {item.report_count} 份报告</span>
          </Button></BeamHover> : <BeamHover inline={false} radius={8}><Button size="xs" type="button" variant="secondary" className="h-9 w-full min-w-0 rounded-lg font-medium" onClick={() => actions.analyze(item)}><Sparkles className="size-3.5 shrink-0" /><span className="truncate">分析 / 报告</span></Button></BeamHover>}
        </motion.div>
      </CardFooter>
    </MediaCard>;
  }
  return <MediaCard aria-label={item.title} className="flex h-full min-w-0 flex-col box-border gap-3 py-4 text-sm leading-5 wrap-anywhere" data-video-id={item.id ?? item.url}>
    <CardHeader className="min-w-0 gap-2 px-4">
      <div className="clean-card-cover-frame grid aspect-video w-full min-w-0 overflow-hidden rounded-lg">
      {primary && <img ref={image} src={primary} alt={item.title} loading="lazy" width="480" height="270" className="clean-card-cover-img col-start-1 row-start-1 aspect-video h-auto w-full object-cover" referrerPolicy="no-referrer"
        onLoad={() => setCoverState('loaded')} onError={event => {
          if (fallback && event.currentTarget.getAttribute('src') !== fallback) event.currentTarget.src = fallback;
          else setCoverState('failed');
        }} />}
      {(!primary || failed) && <p className="col-start-1 row-start-1 m-0 place-self-center text-xs text-muted-foreground">暂无缩略图</p>}
      </div>
      {failed && <Button size="sm" type="button" variant="outline" className="rounded-lg" onClick={retryCover}>重试缩略图</Button>}
      <div className="flex flex-wrap items-center gap-1"><Badge variant="secondary">{sourceLabel}</Badge><Badge variant="outline">{item.verified ? '已解析' : '未验证链接'}</Badge>{completed && !running && <Badge variant="secondary">已下载</Badge>}</div>
      <h3 className="m-0 line-clamp-2 text-base font-semibold leading-snug" title={item.title}>{item.title}</h3><p className="m-0 line-clamp-1 text-xs text-muted-foreground tabular-nums">{item.author || '作者待解析'} {item.duration ? `· ${durationLabel(item.duration) ?? `${item.duration}s`}` : ''}</p>
    </CardHeader>
    <CardContent className="grid min-w-0 gap-2 px-4">
      {(item.description_snippet || item.summary) && <p className="m-0 line-clamp-2 text-xs text-muted-foreground">{item.description_snippet || item.summary}</p>}
      <DownloadGuide task={task} actions={actions} disabled={busy || running} />
      {task && task.status !== 'completed' && <div role="status">{running ? <HaloProgress indicatorClassName="from-cyan-300 to-sky-400" {...progressPresentation(task)} /> : <p className="m-0 line-clamp-2 text-xs text-muted-foreground">{task.message}</p>}</div>}
    </CardContent>
    <CardFooter className="mt-auto flex-col items-stretch gap-2 px-4">
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="主要操作">
      {linkLocal}
      {onSave && <Button type="button" variant={item.source === 'douyin' && !item.saved ? 'default' : 'secondary'} className="h-9 rounded-lg px-3 text-xs font-medium" disabled={busy} onClick={onSave}>{item.saved ? '更新收藏元数据' : '收藏'}</Button>}
      {!shortNote && <Button type="button" variant="outline" className="h-9 rounded-lg px-3 text-xs font-medium" disabled={busy || Boolean(running)} onClick={() => actions.download(item)}>{task?.status === 'cancelling' ? '取消中…' : task?.status === 'failed' ? '重新下载' : '下载'}</Button>}
      <Button type="button" variant="outline" className="h-9 rounded-lg px-3 text-xs font-medium" onClick={() => actions.analyze(item)}>分析 / 报告</Button>
      {url && <a className="clean-source-action ml-auto inline-flex items-center whitespace-nowrap text-xs" data-ft-original href={url} target="_blank" rel="noopener noreferrer">原始来源 ↗</a>}
      </div>
      <details className="min-w-0 text-xs text-muted-foreground"><summary>详情与更多操作</summary>
      <div className="mt-3 grid min-w-0 gap-3 text-sm text-foreground">
      <p className="m-0">{item.title}</p>
      {item.published_at && <time dateTime={item.published_at} className="text-xs text-muted-foreground tabular-nums">{item.published_at}</time>}
      {(item.description_snippet || item.summary) && <p className="clean-selectable m-0 whitespace-pre-wrap text-xs text-muted-foreground">{item.description_snippet || item.summary}</p>}
      {item.notes && <p className="clean-selectable m-0 whitespace-pre-wrap text-xs">{item.notes}</p>}
      <div className="flex flex-wrap gap-1.5">{item.tags?.map(tag => <Button size="xs" key={tag} type="button" variant="outline" className="rounded-md" disabled={!onTag} onClick={() => onTag?.(tag)}>{tag}</Button>)}</div>
      {onFolder && <FolderChoice neutral folders={folders} value={item.folder_id ?? null} disabled={busy} onChange={onFolder} />}
      {task && task.status !== 'completed' && <p className="m-0 text-xs text-muted-foreground">{task.message}</p>}
      <div className="flex flex-wrap gap-2">
      {onResolve && <Button size="sm" type="button" variant="outline" className="rounded-lg" disabled={busy} onClick={onResolve}>补全信息</Button>}
      {onEdit && <Button size="sm" type="button" variant="outline" className="rounded-lg" disabled={busy} onClick={onEdit}>编辑</Button>}
      {onDelete && <Button size="sm" type="button" variant="destructive" className="clean-danger-btn rounded-lg" disabled={busy} onClick={onDelete}>移除收藏</Button>}
      {completed && <><Button size="sm" type="button" variant="outline" className="rounded-lg" onClick={() => actions.openDownload(completed.id, 'file')}>打开文件</Button><Button size="sm" type="button" variant="outline" className="rounded-lg" onClick={() => actions.openDownload(completed.id, 'folder')}>打开目录</Button></>}
      {supportsBrowserLogin && <Button size="sm" type="button" variant="outline" className="rounded-lg" onClick={() => setAuthOpen(value => !value)}>登录下载选项</Button>}
      </div>
      {supportsBrowserLogin && authOpen && <div className="grid min-w-0 gap-2"><p className="m-0 text-xs text-muted-foreground">仅本次任务使用所选浏览器登录信息。</p><Choice neutral label="本次下载登录来源" value={cookies} onChange={setCookies} options={['none', 'chrome', 'edge', 'firefox'].map(value => ({ value, label: value === 'none' ? '不使用浏览器登录' : value }))} /><Button size="sm" type="button" variant="secondary" className="rounded-lg" disabled={busy || Boolean(running)} onClick={() => {
        actions.download(item, { browser_cookies: cookies === 'none' ? null : cookies as BrowserCookies });
        setCookies('none');
      }}>确认并下载</Button></div>}
      </div></details>
    </CardFooter>
  </MediaCard>;
}
