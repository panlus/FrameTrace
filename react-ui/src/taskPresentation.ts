import type { Bookmark, DownloadTask } from './types';

const key = 'frametrace.dismissed-download-tasks.v1';
const limit = 256;
const opaqueId = (id: unknown): id is string => typeof id === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(id);
export const isActiveTask = (task?: DownloadTask | null) => !!task && ['queued', 'running', 'cancelling'].includes(task.status);
export function taskForUrl(tasks: DownloadTask[], url: string) {
  return tasks.find(task => task.url === url && isActiveTask(task)) ?? tasks.find(task => task.url === url);
}
export const terminalTask = (task: DownloadTask) => ['completed', 'failed', 'missing', 'error', 'cancelled'].includes(task.status);
export const isTaskHidden = (task: DownloadTask, ids: string[]) => terminalTask(task) && ids.includes(task.id);
export function readDismissedTasks(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key) || '[]');
    return Array.isArray(value) ? [...new Set(value.filter(opaqueId))].slice(-limit) : [];
  } catch { return []; }
}
export function dismissTask(task: DownloadTask, ids: string[]): string[] {
  if (!terminalTask(task) || !opaqueId(task.id)) return ids;
  const next = [...new Set([...ids.filter(opaqueId), task.id])].slice(-limit);
  try { localStorage.setItem(key, JSON.stringify(next)); } catch { /* Current-session dismissal still works. */ }
  return next;
}
export function taskTitle(task: DownloadTask, bookmarks: Bookmark[], fallback = '视频任务', formatTitle?: (item: Bookmark) => string): string {
  if (task.status === 'completed' && task.files[0]) {
    const filename = task.files[0].split(/[\\/]/).filter(Boolean).pop();
    if (filename) return filename;
  }
  const bookmark = bookmarks.find(item => item.url === task.url);
  if (bookmark?.title) return formatTitle ? formatTitle(bookmark) : bookmark.title;
  try {
    const url = new URL(task.url);
    const id = url.searchParams.get('v') || url.pathname.split('/').filter(Boolean).pop() || url.hostname;
    return id.replace(/[^a-zA-Z0-9._-]/g, '').slice(0, 48) || fallback;
  } catch { return fallback; }
}
