import { Button as PlainButton } from '@base-ui/react/button';
import { HaloCard } from './ui/halo-card';
import { Action } from './HaloControls';
import { HaloBadge } from './ui/halo-badge';
import { DropdownMenu } from '@radix-ui/themes';
import { DownloadProgress } from './DownloadProgress';
import type { DownloadOptions, DownloadTask, Folder, VideoItem, OpenDownload } from '../types';
import { completedTaskId } from './OpenDownloadButtons';
import { Icon } from './Icon';
import { FolderPicker } from './FolderPicker';
import { safeExternalUrl } from '../api';
import { folderColor, folderIcon } from '../folderPalette';
import { isActiveTask } from '../taskPresentation';
import { cardThumbnail, safeThumbnailUrl } from '../thumbnails';

const sourceNames: Record<string, string> = { youtube: 'YouTube', vimeo: 'Vimeo', instagram: 'Instagram', tiktok: 'TikTok', x: 'X / Twitter', pinterest: 'Pinterest', reddit: 'Reddit', bilibili: 'Bilibili', douyin: '抖音', xiaohongshu: '小红书' };
function durationLabel(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value)) return '时长未解析';
  const seconds = Math.max(0, Math.floor(value));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
export function VideoCard({ item, folders = [], task, onSave, onEdit, onDelete, onFolderChange, onTag, onDownload, onOpenDownload, onAnalyze, onReparse, reparseLabel = '补全信息', reparsing = false, busy = false, reportDemo = false, demo, demoFolder }: {
  item: VideoItem; folders?: Folder[]; task?: DownloadTask; onSave?: () => void; onEdit?: () => void;
  onDelete?: () => void; onFolderChange?: (id: number | null) => void; onTag?: (tag: string) => void;
  onDownload?: (options?: DownloadOptions) => void; onAnalyze?: () => void; busy?: boolean; reportDemo?: boolean;
  onOpenDownload?: OpenDownload;
  onReparse?: () => void; reparseLabel?: string; reparsing?: boolean;
  demo?: 'rich' | 'sparse' | 'report'; demoFolder?: Folder;
}) {
  const saved = Boolean(item.id || item.bookmark_id || item.saved);
  // Mock cards are presentation-only even if a caller accidentally passes handlers.
  const currentTask = demo ? undefined : task ?? item.download ?? undefined;
  const running = isActiveTask(currentTask);
  const runningLabel = currentTask?.status === 'cancelling' ? '取消中…' : '下载中';
  const downloaded = currentTask ? currentTask.status === 'completed' : item.downloaded;
  const thumbnail = demo ? (item.thumbnail_url?.startsWith('data:image/svg+xml,') ? item.thumbnail_url : null) : cardThumbnail(item);
  const original = demo ? null : safeExternalUrl(item.url);
  const tags = item.tags ?? [];
  const selectedFolder = demo ? demoFolder : folders.find(folder => folder.id === item.folder_id);
  return <HaloCard padding="none" translucent={false} interactive className="ft-video-surface"><article className={`ft-video-card folder-color-${folderColor(selectedFolder?.color)}`} data-demo={demo || undefined}>
    <div className="ft-video-cover">
      <div className="ft-cover-placeholder"><Icon name="film" /><span>FRAME / REFERENCE</span></div>
      {thumbnail && <img key={`${item.url}:${thumbnail}:${item.thumbnail_url}:${item.metadata_resolved_at ?? ''}`} src={thumbnail} alt="" loading="lazy" referrerPolicy="no-referrer" onError={event => {
        const image = event.currentTarget;
        if (image.hidden) return;
        const fallback = demo ? undefined : safeThumbnailUrl(item.thumbnail_url);
        if (fallback && fallback !== thumbnail && image.dataset.fallback !== 'attempted') {
          image.dataset.fallback = 'attempted';
          image.src = fallback;
        } else image.hidden = true;
      }} />}
      <HaloBadge className={`ft-source-badge source-${item.source}`} interactive={false}>{sourceNames[item.source] ?? item.source}</HaloBadge>
      {demo && <span className="ft-demo-badge">DEMO</span>}
      {original && <a className="ft-original-link" href={original} target="_blank" rel="noopener noreferrer" aria-label={`在原站打开：${item.title}`}><Icon name="external" /></a>}
      <span className="ft-duration">{durationLabel(item.duration)}</span>
    </div>
    <div className="ft-card-content">
      <div className="ft-card-meta"><span title={item.author || undefined}>{item.author || '作者未解析'}</span><span className="ft-metadata-status">{demo ? '排版预览' : item.verified ? '已解析元数据' : '未验证元数据'}{!demo && onReparse && <Action type="button" className="ft-metadata-refresh" disabled={busy || reparsing} onClick={onReparse} aria-busy={reparsing} aria-label={`${reparseLabel}（仅元数据）`} title={reparsing ? '正在解析…' : `${reparseLabel}（仅元数据，不下载视频）`}><Icon name="refresh" /></Action>}</span></div>
      <div className="ft-card-date">{saved && <span className="ft-saved-status"><Icon name="check" />已收藏</span>}{(item.verified || demo) && item.published_at ? <time dateTime={item.published_at}>{item.published_at}</time> : <span>发布日期未提供</span>}</div>
      <h3 title={item.title}>{onEdit && !demo ? <PlainButton type="button" disabled={busy} onClick={onEdit}>{item.title}</PlainButton> : item.title}</h3>
      {item.verified && item.description_snippet && <p className="ft-card-description" title={item.description_snippet}>{item.description_snippet}</p>}
      {(item.summary || item.notes) && <p className="ft-card-notes">{item.summary || item.notes}</p>}
      <div className="ft-card-tags">{tags.length ? tags.map(tag => onTag && !demo ? <Action type="button" key={tag} className="ft-tag" onClick={() => onTag(tag)} aria-label={`筛选标签 ${tag}`}>{tag}</Action> : <HaloBadge key={tag} className="ft-tag">{tag}</HaloBadge>) : <span className="muted">尚未添加标签</span>}</div>
      <div className="ft-card-organization">
        {onFolderChange && !demo ? <FolderPicker folders={folders} value={item.folder_id ?? null} onChange={onFolderChange} disabled={busy} /> : <span className={`ft-folder-pill ft-folder-static folder-color-${folderColor(selectedFolder?.color)}`} title={selectedFolder?.name ?? '未分类'}><Icon name={folderIcon(selectedFolder?.icon)} /><span>{selectedFolder?.name ?? '未分类'}</span></span>}
        <div className="ft-card-tools">
          <Action type="button" disabled={Boolean(demo) || busy || !onEdit} onClick={demo ? undefined : onEdit} aria-label={`编辑资料：${item.title}`} title="编辑资料"><Icon name="edit" /></Action>
          <Action type="button" className="danger" disabled={Boolean(demo) || busy || !onDelete} onClick={demo ? undefined : onDelete} aria-label={`移除收藏：${item.title}`} title="移除收藏"><Icon name="trash" /></Action>
        </div>
      </div>
    </div>
    <div className={saved ? 'ft-card-actions ft-card-actions-saved' : 'ft-card-actions'}>
      {!saved && <div className="ft-card-action-slot">
      <Action type="button" disabled={Boolean(demo) || busy || saved || !onSave} onClick={demo ? undefined : onSave} className={saved ? 'is-saved' : ''}><Icon name={saved ? 'check' : 'bookmark'} />{saved ? '已收藏' : '收藏'}</Action>
      </div>}<div className="ft-card-action-slot">
      {!demo && downloaded && (onDownload || (completedTaskId(currentTask) && onOpenDownload)) ? <DropdownMenu.Root>
        <DropdownMenu.Trigger>
          <Action type="button" disabled={busy} className="ft-download-state is-complete"><Icon name="check" />已下载<Icon name="chevron" /></Action>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content size="1" variant="soft" side="top" align="center" collisionPadding={12} className="ft-download-menu" aria-label="已下载视频操作">
          {completedTaskId(currentTask) && onOpenDownload && (['file', 'folder'] as const).map(action => <DropdownMenu.Item key={action} disabled={busy} onSelect={() => onOpenDownload(completedTaskId(currentTask)!, action)}><Icon name={action === 'file' ? 'film' : 'folder'} />{action === 'file' ? '打开文件' : '打开所在文件夹'}</DropdownMenu.Item>)}
          {onDownload && <DropdownMenu.Item disabled={busy} onSelect={() => onDownload()}><Icon name="download" />重新下载</DropdownMenu.Item>}
        </DropdownMenu.Content>
      </DropdownMenu.Root> : <Action type="button" disabled={Boolean(demo) || busy || running || !onDownload} onClick={demo ? undefined : () => onDownload?.()} translucent={!downloaded && !running} isLoading={running} loadingText={runningLabel} className={`ft-download-state ${running ? 'is-running' : downloaded ? 'is-complete' : 'is-idle'}`} aria-busy={running || undefined} title={demo ? '排版预览，不执行下载' : undefined}><Icon name={running ? 'refresh' : downloaded ? 'check' : 'download'} />{running ? runningLabel : downloaded ? '已下载' : '下载'}</Action>}
      </div><div className="ft-card-action-slot">
      <Action type="button" aria-label={reportDemo || demo === 'report' ? '打开示例报告' : '分析视频'} disabled={Boolean(demo) || busy || !onAnalyze} onClick={demo ? undefined : onAnalyze} title={demo ? '排版预览，不生成真实报告' : reportDemo ? '打开 UI 示例报告' : undefined}><Icon name="sparkles" />{reportDemo || demo === 'report' ? '示例报告' : '分析'}</Action>
      </div>
    </div>
    {currentTask && currentTask.status !== 'completed' && <div className={`ft-card-task task-${currentTask.status}`} role="status">
      {running && <DownloadProgress task={currentTask} />}
      {!running && <span>{currentTask.message.length > 80 ? `${currentTask.message.slice(0, 80)}…` : currentTask.message} · 完整信息见下载任务</span>}
    </div>}
  </article></HaloCard>;
}
