import { localizedMessage, t, uiError, useLanguage, videoTitle } from './i18n';
import { useRef, useState } from 'react';
import { Popover } from 'radix-ui';
import { ChevronDown, ChevronRight, Download, EyeOff, X } from 'lucide-react';
import { api } from '../api';
import type { useDownloadTasks } from '../hooks';
import type { Bookmark, DownloadTask, Health, UiMessage } from '../types';
import { dismissTask, isActiveTask, isTaskHidden, readDismissedTasks, taskTitle, terminalTask } from '../taskPresentation';
import { Button } from '../components/ui/button';
import { HaloProgress } from '../components/ui/halo-progress';
import { DownloadGuide, progressPresentation, type CardActions } from './CleanCard';
import { BeamHover } from './CleanControls';

type DockProps = {
  compact: boolean; open: boolean; onOpenChange: (open: boolean) => void;
  downloads: ReturnType<typeof useDownloadTasks>; bookmarks: Bookmark[]; health: Health | null;
  actions: Pick<CardActions, 'openDownload' | 'retryDownload' | 'platformHelp'>; reduced: boolean;
};

export function CleanDownloadDock({ compact, open, onOpenChange, downloads, bookmarks, health, actions, reduced }: DockProps) {
  useLanguage();
  const [dismissed, setDismissed] = useState(readDismissedTasks);
  const pending = useRef(new Set<string>());
  const [requests, setRequests] = useState<Record<string, UiMessage>>({});
  const tasks = downloads.tasks.filter(task => !isTaskHidden(task, dismissed));
  const active = tasks.filter(isActiveTask).length;
  const supported = health?.capabilities.cancel_download === true;
  async function cancel(task: DownloadTask) {
    const { id, status } = task;
    if (!supported || !['queued', 'running'].includes(status) || pending.current.has(id)) return;
    pending.current.add(id);
    setRequests(prev => ({ ...prev, [id]: '' }));
    try {
      const result = await api.cancelDownload(id);
      downloads.updateTask(result.task);
    } catch (reason) {
      setRequests(prev => ({ ...prev, [id]: uiError(reason) }));
      downloads.refresh();
    } finally {
      pending.current.delete(id);
      setRequests(prev => {
        if (prev[id]) return prev;
        const next = { ...prev };
        delete next[id];
        return next;
      });
    }
  }

  const triggerInner = <>
    <span className="flex min-w-0 items-center gap-2 whitespace-nowrap">
      <Download size={15} aria-hidden="true" className="clean-dock-icon shrink-0" />
      <span>{t('下载任务', 'Downloads')}</span>
    </span>
    <span className="flex shrink-0 items-center gap-1.5">
      <span className="clean-dock-count" data-active={active > 0 ? 'true' : undefined}>{!compact && active > 0 ? t(`${active} 进行中`, `${active} active`) : active}</span>
      <ChevronDown size={14} aria-hidden="true" className={open ? 'rotate-180 text-foreground' : 'text-muted-foreground'} />
    </span>
  </>;

  const panelBody = <div className="clean-task-list">
    {downloads.error && <p role="alert">{localizedMessage(downloads.error)} <Button size="sm" onClick={downloads.refresh}>{t('重试', 'Retry')}</Button></p>}
    {!tasks.length && <p className="m-0 py-2 text-muted-foreground">{t('暂无下载任务。', 'No downloads yet.')}</p>}
    {active > 0 && !supported && <p role="status">{health ? t('当前服务未启用取消下载。', 'Download cancellation is unavailable.') : t('正在确认取消下载能力…', 'Checking cancellation support…')}</p>}
    {tasks.map(task => {
      const title = taskTitle(task, bookmarks, t('视频任务', 'Video task'), videoTitle);
      const busy = requests[task.id] === '' || task.status === 'cancelling';
      const alreadyRunning = downloads.tasks.some(other => other.url === task.url && isActiveTask(other));
      const format = task.download_format === 'original' ? t('原始音视频流', 'Original streams')
        : task.download_format === 'editing_mp4' ? t('剪辑兼容 MP4', 'Edit-ready MP4') : null;
      const heading = <>
        <h3 title={title} className="m-0 line-clamp-2 font-semibold">{title}</h3>
        {format && <span className="text-xs text-muted-foreground">{format}</span>}
      </>;
      const progress = task.status === 'running' ? progressPresentation(task) : null;
      return <article key={task.id} className="grid min-w-0 gap-1 border-b border-border px-1 py-1.5 last:border-0" data-task-id={task.id} data-status={task.status}>
        {task.status === 'completed' ? <details className="group text-xs leading-4">
          <summary title={t('查看下载详情', 'View download details')} className="list-none cursor-pointer focus-visible:outline-ring">
            {heading}
            <span className="clean-task-completed flex items-center gap-1">
              <ChevronRight aria-hidden="true" size={12} className="group-open:rotate-90" />{t('已完成', 'Completed')}
            </span>
          </summary>
          {task.message && <p className="m-0">{localizedMessage(task.message, task.error_code)}</p>}
          {task.files.map((file, index) => <p className="m-0" key={index}>{file}</p>)}
        </details> : <>
          {heading}
          {task.status !== 'queued' && <p className="m-0 text-xs leading-4 text-muted-foreground">{progress && task.phase !== 'downloading' ? progress.label : localizedMessage(task.message, task.error_code)}</p>}
        </>}
        {progress && task.phase === 'downloading' && <HaloProgress indicatorClassName="from-cyan-300 to-sky-400" {...progress} />}
        {isActiveTask(task) && requests[task.id] && <p role="alert" className="m-0 text-xs">{localizedMessage(requests[task.id])}</p>}
        <DownloadGuide task={task} actions={actions} disabled={alreadyRunning} />
        <div className="flex items-center gap-1">
          {task.status === 'queued' && <span className="mr-auto text-xs text-muted-foreground">{t('排队中', 'Queued')}</span>}
          {supported && isActiveTask(task) && <Button size="sm" variant="outline" disabled={busy} onClick={() => void cancel(task)}>{busy ? t('取消中…', 'Cancelling…') : requests[task.id] ? t('重试取消', 'Retry cancellation') : t('取消下载', 'Cancel download')}</Button>}
          {task.status === 'completed' && <>
            <Button size="sm" variant="outline" className="px-2 text-xs" aria-label={t('打开文件', 'Open file')} title={t('打开文件', 'Open file')}
              onClick={() => actions.openDownload(task.id, 'file')}>{t('文件', 'File')}</Button>
            <Button size="sm" variant="outline" className="px-2 text-xs" aria-label={t('打开目录', 'Open folder')} title={t('打开目录', 'Open folder')}
              onClick={() => actions.openDownload(task.id, 'folder')}>{t('目录', 'Folder')}</Button>
          </>}
          {['failed', 'error'].includes(task.status) && <Button size="sm" variant="outline" disabled={alreadyRunning} onClick={() => actions.retryDownload(task)}>{t('重新下载', 'Download again')}</Button>}
          {terminalTask(task) && <Button size="icon-sm" variant="ghost" className="ml-auto" title={t('隐藏任务记录（保留文件）', 'Hide task and keep files')} aria-label={t('隐藏任务记录（保留文件）', 'Hide task and keep files')} onClick={() => setDismissed(current => dismissTask(task, current))}><EyeOff aria-hidden="true" /></Button>}
        </div>
      </article>;
    })}
  </div>;

  if (!compact) {
    return <div className="clean-dock-group" data-open={open ? 'true' : undefined}>
      <BeamHover inline={false} radius={8}>
        <Button variant="ghost" type="button" aria-expanded={open} aria-label={t(`下载任务，${active} 项进行中`, `Downloads, ${active} active`)}
          data-active={active > 0 ? 'true' : undefined}
          data-open={open ? 'true' : undefined}
          className="clean-dock-trigger clean-dock-download"
          onClick={() => onOpenChange(!open)}>
          {triggerInner}
        </Button>
      </BeamHover>
      {open && <section aria-label={t('下载任务', 'Downloads')} className="clean-dock-inline clean-dock-inline-download" data-reduced={reduced}>
        <header className="clean-dock-inline-head">
          <span className="flex items-center gap-1.5 text-xs font-semibold"><Download size={13} aria-hidden="true" className="clean-dock-icon" />{t('下载任务', 'Downloads')}</span>
          <Button variant="ghost" size="icon-xs" aria-label={t('收起下载任务', 'Collapse downloads')} title={t('收起下载任务', 'Collapse downloads')} onClick={() => onOpenChange(false)}><X size={13} /></Button>
        </header>
        {panelBody}
      </section>}
    </div>;
  }

  return <Popover.Root modal={false} open={open} onOpenChange={onOpenChange}>
    <div className="inline-flex w-full">
      <Popover.Trigger asChild>
        <Button variant="ghost" type="button" aria-label={t(`下载任务，${active} 项进行中`, `Downloads, ${active} active`)}
          data-active={active > 0 ? 'true' : undefined}
          data-open={open ? 'true' : undefined}
          className="clean-dock-trigger clean-dock-download justify-between gap-1 px-2 text-xs">
          {triggerInner}
        </Button>
      </Popover.Trigger>
    </div>
    <Popover.Portal>
      <Popover.Content side="bottom" align="start" sideOffset={6}
        avoidCollisions collisionPadding={16} aria-label={t('下载任务', 'Downloads')} className="clean-download-dock clean-dock-inline-download" data-reduced={reduced}>
        <header className="clean-dock-inline-head">
          <span className="flex items-center gap-1.5 text-xs font-semibold"><Download size={13} aria-hidden="true" className="clean-dock-icon" />{t('下载任务', 'Downloads')}</span>
          <Popover.Close asChild><Button variant="ghost" size="icon-sm" aria-label={t('收起下载任务', 'Collapse downloads')} title={t('收起下载任务', 'Collapse downloads')}><X size={14} /></Button></Popover.Close>
        </header>
        {panelBody}
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>;
}
