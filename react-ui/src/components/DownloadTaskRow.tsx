import { TaskSurface } from './HaloControls';
import { HaloBadge } from './ui/halo-badge';
import { Action } from './HaloControls';

import type { Bookmark, DownloadTask, OpenDownload } from '../types';
import { taskTitle, terminalTask } from '../taskPresentation';
import { DownloadProgress } from './DownloadProgress';
import { OpenDownloadButtons } from './OpenDownloadButtons';
import { Icon } from './Icon';

const labels = { queued: '排队中', running: '下载中', cancelling: '正在取消', cancelled: '已取消', completed: '已下载', failed: '下载失败', error: '下载失败', missing: '文件已移走' };
const dismissLabel = '从任务列表移除（不删除视频）';
export function DownloadTaskRow({ task, bookmarks, onOpenDownload, onDismiss }: {
  task: DownloadTask; bookmarks: Bookmark[]; onOpenDownload: OpenDownload; onDismiss: () => void;
}) {
  const title = taskTitle(task, bookmarks);
  const active = task.status === 'running' || task.status === 'queued';
  return <li className="ft-task-row" data-status={task.status}><TaskSurface active={active}>
    <div className="ft-task-heading">
      <div className="ft-task-identity"><strong title={title}>{title}</strong><HaloBadge className={`ft-task-badge task-${task.status}`}>{labels[task.status]}</HaloBadge></div>
      <div className="ft-task-actions">
        <OpenDownloadButtons task={task} onOpenDownload={onOpenDownload} iconsOnly />
        {terminalTask(task) && <Action type="button" aria-label={dismissLabel} title={dismissLabel} onClick={onDismiss}><Icon name="close" /></Action>}
      </div>
    </div>
    {active && <DownloadProgress task={task} />}
    {task.status === 'completed' ? <small>{task.files.length} 个文件 · 本地服务已核实</small> : !active && <p>{task.message}</p>}
  </TaskSurface></li>;
}
