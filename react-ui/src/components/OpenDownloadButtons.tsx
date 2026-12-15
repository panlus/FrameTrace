import { Action } from './HaloControls';

import type { DownloadTask, OpenDownload } from '../types';
import { Icon } from './Icon';

export function completedTaskId(task?: DownloadTask | null): string | undefined {
  if (task?.status !== 'completed') return undefined;
  return [task.id, task.task_id].find(id => typeof id === 'string' && /^[a-f0-9]{32}$/.test(id));
}

export function OpenDownloadButtons({ task, onOpenDownload, busy = false, iconsOnly = false }: {
  task?: DownloadTask | null; onOpenDownload?: OpenDownload; busy?: boolean; iconsOnly?: boolean;
}) {
  const id = completedTaskId(task);
  if (!id || !onOpenDownload) return null;
  return <>{(['file', 'folder'] as const).map(action => {
    const label = action === 'file' ? '打开文件' : '打开所在文件夹';
    return <Action type="button" key={action} disabled={busy} title={label} aria-label={label} onClick={() => onOpenDownload(id, action)}><Icon name={action === 'file' ? 'film' : 'folder'} />{!iconsOnly && label}</Action>;
  })}</>;
}
