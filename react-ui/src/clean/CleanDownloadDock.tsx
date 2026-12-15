import { useRef, useState } from 'react';
import { Popover } from 'radix-ui';
import { ChevronDown, ChevronRight, Download, EyeOff, X } from 'lucide-react';
import { api, errorMessage } from '../api';
import type { useDownloadTasks } from '../hooks';
import type { Bookmark, DownloadTask, Health } from '../types';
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
  const [dismissed, setDismissed] = useState(readDismissedTasks);
  const pending = useRef(new Set<string>());
  const [requests, setRequests] = useState<Record<string, string>>({});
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
      setRequests(prev => ({ ...prev, [id]: errorMessage(reason) }));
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
      <span>下载任务</span>
    </span>
    <span className="flex shrink-0 items-center gap-1.5">
      <span className="clean-dock-count" data-active={active > 0 ? 'true' : undefined}>{active > 0 ? `${active} 进行中` : '0'}</span>
      <ChevronDown size={14} aria-hidden="true" className={open ? 'rotate-180 text-foreground' : 'text-muted-foreground'} />
    </span>
  </>;

  const panelBody = <div className="clean-task-list">
    {downloads.error && <p role="alert">{downloads.error} <Button size="sm" onClick={downloads.refresh}>重试</Button></p>}
    {!tasks.length && <p className="m-0 py-2 text-muted-foreground">暂无下载任务。</p>}
    {active > 0 && !supported && <p role="status">{health ? '当前服务未启用取消下载。' : '正在确认取消下载能力…'}</p>}
    {tasks.map(task => {
      const title = taskTitle(task, bookmarks);
      const busy = requests[task.id] === '' || task.status === 'cancelling';
      const alreadyRunning = downloads.tasks.some(other => other.url === task.url && isActiveTask(other));
      const heading = <h3 title={title} className="m-0 line-clamp-2 font-semibold">{title}</h3>;
      return <article key={task.id} className="grid min-w-0 gap-1 border-b border-border px-1 py-1.5 last:border-0" data-task-id={task.id} data-status={task.status}>
        {task.status === 'completed' ? <details className="group text-xs leading-4">
          <summary title="查看下载详情" className="list-none cursor-pointer focus-visible:outline-ring">
            {heading}
            <span className="clean-task-completed flex items-center gap-1">
              <ChevronRight aria-hidden="true" size={12} className="group-open:rotate-90" />已完成
            </span>
          </summary>
          {task.message && <p className="m-0">{task.message}</p>}
          {task.files.map((file, index) => <p className="m-0" key={index}>{file}</p>)}
        </details> : <>
          {heading}
          {task.status !== 'queued' && <p className="m-0 text-xs leading-4 text-muted-foreground">{task.message || (task.status === 'running' ? progressPresentation(task).label : '')}</p>}
        </>}
        {task.status === 'running' && task.phase === 'downloading' && <HaloProgress indicatorClassName="from-cyan-300 to-sky-400" {...progressPresentation(task)} />}
        {isActiveTask(task) && requests[task.id] && <p role="alert" className="m-0 text-xs">{requests[task.id]}</p>}
        <DownloadGuide task={task} actions={actions} disabled={alreadyRunning} />
        <div className="flex items-center gap-1">
          {task.status === 'queued' && <span className="mr-auto text-xs text-muted-foreground">排队中</span>}
          {supported && isActiveTask(task) && <Button size="sm" variant="outline" disabled={busy} onClick={() => void cancel(task)}>{busy ? '取消中…' : requests[task.id] ? '重试取消' : '取消下载'}</Button>}
          {task.status === 'completed' && <>
            <Button size="sm" variant="outline" className="px-2 text-xs" aria-label="打开文件" title="打开文件"
              onClick={() => actions.openDownload(task.id, 'file')}>文件</Button>
            <Button size="sm" variant="outline" className="px-2 text-xs" aria-label="打开目录" title="打开目录"
              onClick={() => actions.openDownload(task.id, 'folder')}>目录</Button>
          </>}
          {['failed', 'error'].includes(task.status) && <Button size="sm" variant="outline" disabled={alreadyRunning} onClick={() => actions.retryDownload(task)}>重新下载</Button>}
          {terminalTask(task) && <Button size="icon-sm" variant="ghost" className="ml-auto" title="隐藏任务记录（保留文件）" aria-label="隐藏任务记录（保留文件）" onClick={() => setDismissed(current => dismissTask(task, current))}><EyeOff aria-hidden="true" /></Button>}
        </div>
      </article>;
    })}
  </div>;

  if (!compact) {
    return <div className="clean-dock-group" data-open={open ? 'true' : undefined}>
      <BeamHover inline={false} radius={8}>
        <Button variant="ghost" type="button" aria-expanded={open} aria-label={`下载任务，${active} 项进行中`}
          data-active={active > 0 ? 'true' : undefined}
          data-open={open ? 'true' : undefined}
          className="clean-dock-trigger clean-dock-download"
          onClick={() => onOpenChange(!open)}>
          {triggerInner}
        </Button>
      </BeamHover>
      {open && <section aria-label="下载任务" className="clean-dock-inline clean-dock-inline-download" data-reduced={reduced}>
        <header className="clean-dock-inline-head">
          <span className="flex items-center gap-1.5 text-xs font-semibold"><Download size={13} aria-hidden="true" className="clean-dock-icon" />下载任务</span>
          <Button variant="ghost" size="icon-xs" aria-label="收起下载任务" title="收起下载任务" onClick={() => onOpenChange(false)}><X size={13} /></Button>
        </header>
        {panelBody}
      </section>}
    </div>;
  }

  return <Popover.Root modal={false} open={open} onOpenChange={onOpenChange}>
    <div className="inline-flex w-full">
      <Popover.Trigger asChild>
        <Button variant="ghost" type="button" aria-label={`下载任务，${active} 项进行中`}
          data-active={active > 0 ? 'true' : undefined}
          data-open={open ? 'true' : undefined}
          className="clean-dock-trigger clean-dock-download">
          {triggerInner}
        </Button>
      </Popover.Trigger>
    </div>
    <Popover.Portal>
      <Popover.Content side="bottom" align="start" sideOffset={6}
        avoidCollisions collisionPadding={16} aria-label="下载任务" className="clean-download-dock clean-dock-inline-download" data-reduced={reduced}>
        <header className="clean-dock-inline-head">
          <span className="flex items-center gap-1.5 text-xs font-semibold"><Download size={13} aria-hidden="true" className="clean-dock-icon" />下载任务</span>
          <Popover.Close asChild><Button variant="ghost" size="icon-sm" aria-label="收起下载任务" title="收起下载任务"><X size={14} /></Button></Popover.Close>
        </header>
        {panelBody}
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>;
}
