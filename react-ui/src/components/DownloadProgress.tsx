import { HaloProgress } from './ui/halo-progress';
import type { DownloadTask } from '../types';

export function DownloadProgress({ task }: { task: DownloadTask }) {
  if (task.status !== 'running' && task.status !== 'queued') return null;
  const downloading = task.phase === 'downloading';
  const valid = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n) && n >= 0 && n <= Number.MAX_SAFE_INTEGER;
  const percent = downloading && valid(task.percent) && task.percent <= 100 ? task.percent : undefined;
  const speed = downloading && valid(task.speed_bps) ? task.speed_bps : undefined;
  const speedText = speed === undefined ? '' : speed >= 1024 * 1024 ? `${(speed / 1024 / 1024).toFixed(1)} MB/s` : `${(speed / 1024).toFixed(1)} KB/s`;
  const label = downloading ? `当前文件/分轨进度${percent === undefined ? ' · 正在获取总量…' : ` · ${task.is_estimate ? '约 ' : ''}${percent.toFixed(1)}%`}`
    : task.phase === 'finalizing' ? '正在校验并保存…' : task.phase === 'processing' || task.phase === 'merging' ? '正在处理/合并…' : '正在获取下载信息…';
  return <div className="ft-download-progress"><HaloProgress value={percent ?? null} max={100} label={<span>{label}{speedText && ` · ${speedText}`}</span>} aria-label="当前文件/分轨进度（非整体任务进度）" aria-valuetext={label} /></div>;
}
