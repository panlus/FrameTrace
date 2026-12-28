import { localizedMessage, t, useLanguage } from './i18n';
import { useRef, useState } from 'react';
import { Popover } from 'radix-ui';
import { ChevronDown, EyeOff, NotebookText, RotateCcw, Sparkles, X } from 'lucide-react';
import type { Bookmark, PipelineTask } from '../types';
import { Button } from '../components/ui/button';
import { HaloProgress } from '../components/ui/halo-progress';
import { formatLocalShortTime } from './formatTime';
import { BeamHover } from './CleanControls';

const DISMISSED_KEY = 'frametrace.dismissedAnalysisTasks';

function readDismissedAnalysis(): Record<string, string> {
  try {
    const raw = window.localStorage.getItem(DISMISSED_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function saveDismissedAnalysis(map: Record<string, string>) {
  try {
    window.localStorage.setItem(DISMISSED_KEY, JSON.stringify(map));
  } catch {
    // Ignore storage quota / privacy mode errors.
  }
}

function isAnalysisActive(task: PipelineTask): boolean {
  return task.status === 'queued' || task.status === 'running' || task.status === 'cancelling';
}

function isAnalysisTerminal(task: PipelineTask): boolean {
  return task.status === 'completed' || task.status === 'failed' || task.status === 'cancelled';
}

function phaseLabel(task: PipelineTask): string {
  if (task.status === 'queued') return t('排队等待启动…', 'Queued…');
  if (task.status === 'cancelling') return t('正在取消…', 'Cancelling…');
  if (task.phase === 'preprocess' || task.phase === 'preprocessing') return t('镜头切分与关键帧抽样', 'Detecting shots and sampling frames');
  if (task.phase === 'transcribe' || task.phase === 'transcribing') return t('本地语音 / 歌词转录', 'Transcribing speech or lyrics locally');
  if (task.phase === 'web_search') return t('联网补充背景参考', 'Searching for context');
  if (task.phase === 'video_proxy') return t('生成轻量音视频流', 'Preparing video and audio');
  if (task.phase === 'vision') return t('视觉模型读取画面', 'Analyzing frames');
  if (task.phase === 'synthesizing') return t('主模型撰写研究报告', 'Writing report');
  if (task.phase === 'saving') return t('正在保存分析报告', 'Saving report');
  if (task.phase === 'analyze' || task.phase === 'analyzing') return t('AI 深度研究分析', 'Analyzing video');
  if (task.status === 'completed') return t('分析完成', 'Analysis complete');
  if (task.status === 'failed') return t('分析失败', 'Analysis failed');
  if (task.status === 'cancelled') return t('已取消', 'Cancelled');
  return t('正在处理…', 'Processing…');
}

type AnalysisDockProps = {
  compact: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  tasks: PipelineTask[];
  bookmarks: Bookmark[];
  reduced: boolean;
  onCancel: (taskId: string) => void;
  onInspect: (bookmark: Bookmark) => void;
  onOpenReport: (reportId: string) => void;
};

export function CleanAnalysisDock({
  compact,
  open,
  onOpenChange,
  tasks,
  bookmarks,
  reduced,
  onCancel,
  onInspect,
  onOpenReport,
}: AnalysisDockProps) {
  useLanguage();
  const [dismissed, setDismissed] = useState<Record<string, string>>(readDismissedAnalysis);
  const cancelling = useRef(new Set<string>());
  const [cancelBusyId, setCancelBusyId] = useState<string | null>(null);

  const taskStamp = (task: PipelineTask) => task.completed_at || task.created_at;
  const visibleTasks = tasks.filter(task => isAnalysisActive(task) || dismissed[task.id] !== taskStamp(task));
  const activeCount = visibleTasks.filter(isAnalysisActive).length;

  function hideTask(task: PipelineTask) {
    setDismissed(current => {
      const next = { ...current, [task.id]: taskStamp(task) };
      saveDismissedAnalysis(next);
      return next;
    });
  }

  function requestCancel(task: PipelineTask) {
    if (!isAnalysisActive(task) || task.status === 'cancelling' || cancelling.current.has(task.id)) return;
    cancelling.current.add(task.id);
    setCancelBusyId(task.id);
    try {
      onCancel(task.id);
    } finally {
      window.setTimeout(() => {
        cancelling.current.delete(task.id);
        setCancelBusyId(current => (current === task.id ? null : current));
      }, 600);
    }
  }

  const triggerInner = <>
    <span className="flex min-w-0 items-center gap-2 whitespace-nowrap">
      <Sparkles size={15} aria-hidden="true" className="clean-dock-icon shrink-0" />
      <span>{t('AI 分析任务', 'AI analysis')}</span>
    </span>
    <span className="flex shrink-0 items-center gap-1.5">
      <span className="clean-dock-count" data-active={activeCount > 0 ? 'true' : undefined}>{!compact && activeCount > 0 ? t(`${activeCount} 进行中`, `${activeCount} active`) : activeCount}</span>
      <ChevronDown size={14} aria-hidden="true" className={open ? 'rotate-180 text-foreground' : 'text-muted-foreground'} />
    </span>
  </>;

  const panelBody = <div className="clean-task-list">
    {!visibleTasks.length && <p className="m-0 py-2 text-muted-foreground">{t('暂无 AI 分析任务。在资料库任一视频点击「分析 / 报告」即可启动。', 'No analysis tasks. Select Analysis on a video in Library to start.')}</p>}
    {visibleTasks.map(task => {
      const active = isAnalysisActive(task);
      const bookmark = bookmarks.find(item => item.id === task.bookmark_id);
      const busyCancel = task.status === 'cancelling' || cancelBusyId === task.id;
      return <article key={task.id} className="grid min-w-0 gap-1.5 border-b border-border px-1 py-2 last:border-0" data-task-id={task.id} data-status={task.status}>
        <h3 title={task.bookmark_title} className="m-0 line-clamp-2 font-semibold">{task.bookmark_title}</h3>
        <p className="m-0 text-xs leading-4 text-muted-foreground">
          {localizedMessage(task.message, task.error_code) || phaseLabel(task)}
          {!active && taskStamp(task) ? ` · ${formatLocalShortTime(taskStamp(task))}` : ''}
        </p>
        {active && <HaloProgress indicatorClassName="from-cyan-300 to-sky-400" label={`${phaseLabel(task)} · ${task.percent}%`} value={task.status === 'queued' ? null : task.percent} />}
        {task.status === 'failed' && task.error_code && <p role="alert" className="m-0 line-clamp-3 text-xs">{task.error_code}</p>}
        <div className="flex flex-wrap items-center gap-1.5">
          {active && <Button size="sm" variant="outline" className="px-2 text-xs" disabled={busyCancel} onClick={() => requestCancel(task)}>
            {busyCancel ? t('取消中…', 'Cancelling…') : t('取消', 'Cancel')}
          </Button>}
          {active && bookmark && <Button size="sm" variant="outline" className="px-2 text-xs" onClick={() => onInspect(bookmark)}>
            {t('查看详情', 'Details')}
          </Button>}
          {task.status === 'completed' && task.report_id && <Button size="sm" variant="secondary" className="px-2 text-xs" onClick={() => onOpenReport(`r-${task.report_id}`)}>
            <NotebookText aria-hidden="true" size={13} />{t('查看报告', 'View report')}
          </Button>}
          {(task.status === 'failed' || task.status === 'cancelled') && bookmark && <Button size="sm" variant="outline" className="px-2 text-xs" onClick={() => onInspect(bookmark)}>
            <RotateCcw aria-hidden="true" size={13} />{t('重新分析', 'Analyze again')}
          </Button>}
          {isAnalysisTerminal(task) && <Button size="icon-sm" variant="ghost" className="ml-auto" title={t('隐藏任务记录（保留已生成报告）', 'Hide task and keep reports')} aria-label={t('隐藏任务记录（保留已生成报告）', 'Hide task and keep reports')} onClick={() => hideTask(task)}>
            <EyeOff aria-hidden="true" />
          </Button>}
        </div>
      </article>;
    })}
  </div>;

  if (!compact) {
    return <div className="clean-dock-group" data-open={open ? 'true' : undefined}>
      <BeamHover inline={false} radius={8}>
        <Button variant="ghost" type="button" aria-expanded={open} aria-label={t(`AI 分析任务，${activeCount} 项进行中`, `AI analysis, ${activeCount} active`)}
          data-active={activeCount > 0 ? 'true' : undefined}
          data-open={open ? 'true' : undefined}
          className="clean-dock-trigger clean-dock-analysis"
          onClick={() => onOpenChange(!open)}>
          {triggerInner}
        </Button>
      </BeamHover>
      {open && <section aria-label={t('AI 分析任务', 'AI analysis')} className="clean-dock-inline clean-dock-inline-analysis" data-reduced={reduced}>
        <header className="clean-dock-inline-head">
          <span className="flex items-center gap-1.5 text-xs font-semibold"><Sparkles size={13} aria-hidden="true" className="clean-dock-icon" />{t('AI 分析任务', 'AI analysis')}</span>
          <Button variant="ghost" size="icon-xs" aria-label={t('收起 AI 分析任务', 'Collapse AI analysis')} title={t('收起 AI 分析任务', 'Collapse AI analysis')} onClick={() => onOpenChange(false)}><X size={13} /></Button>
        </header>
        {panelBody}
      </section>}
    </div>;
  }

  return <Popover.Root modal={false} open={open} onOpenChange={onOpenChange}>
    <div className="inline-flex w-full">
      <Popover.Trigger asChild>
        <Button variant="ghost" type="button" aria-label={t(`AI 分析任务，${activeCount} 项进行中`, `AI analysis, ${activeCount} active`)}
          data-active={activeCount > 0 ? 'true' : undefined}
          data-open={open ? 'true' : undefined}
          className="clean-dock-trigger clean-dock-analysis justify-between gap-1 px-2 text-xs">
          {triggerInner}
        </Button>
      </Popover.Trigger>
    </div>
    <Popover.Portal>
      <Popover.Content side="bottom" align="start" sideOffset={6}
        avoidCollisions collisionPadding={16}
        aria-label={t('AI 分析任务', 'AI analysis')} className="clean-download-dock clean-dock-inline-analysis" data-reduced={reduced}>
        <header className="clean-dock-inline-head">
          <span className="flex items-center gap-1.5 text-xs font-semibold"><Sparkles size={13} aria-hidden="true" className="clean-dock-icon" />{t('AI 分析任务', 'AI analysis')}</span>
          <Popover.Close asChild><Button variant="ghost" size="icon-sm" aria-label={t('收起 AI 分析任务', 'Collapse AI analysis')} title={t('收起 AI 分析任务', 'Collapse AI analysis')}><X size={14} /></Button></Popover.Close>
        </header>
        {panelBody}
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>;
}
