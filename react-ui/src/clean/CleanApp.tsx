import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { Compass, Library, NotebookText, Settings2, Activity, Circle, RefreshCw, Search, Sparkles } from 'lucide-react';
import ShapeGrid from '../vendor/react-bits/ShapeGrid/ShapeGrid';
import { AnimatePresence, motion, MotionConfig } from 'motion/react';
import { ApiError, api, errorMessage, isAbort, safeExternalUrl } from '../api';
import { useDownloadTasks, useRoute } from '../hooks';
import { CleanDownloadDock } from './CleanDownloadDock';
import { CleanAnalysisDock } from './CleanAnalysisDock';
import { createPortal } from 'react-dom';
import { BrandMark } from '../components/BrandMark';
import { HaloPolishedNotification } from '../components/ui/halo-notification';
import type { AnalyzeOptions, Bookmark, Folder, Health, Notify, PipelineTask, ReportFocusTarget, SettingsResponse, View } from '../types';
import type { CardActions } from './CleanCard';
import { PlatformGuide, guideSource, type GuideRequest } from './PlatformGuide';
import { Button } from '../components/ui/button';
import { BeamHover, BeamPaletteContext, Choice, CleanDialog, DialogFormActions, DialogNoticeHost, loadBeamPalette, saveBeamPalette, type BeamPalette } from './CleanControls';
import { CleanAnalyzeDialog } from './CleanAnalyzeDialog';
import { CleanLibrary } from './CleanLibrary';
import { CleanDiscover } from './CleanDiscover';
import { CleanReports } from './CleanReports';
import { CleanSearchDialog } from './CleanSearchDialog';
import { useUpdates } from './useUpdates';
import { CleanSettings } from './CleanSettings';

function subscribeVisibility(change: () => void) {
  document.addEventListener('visibilitychange', change);
  return () => document.removeEventListener('visibilitychange', change);
}
const documentHidden = () => document.hidden;
const railQuery = '(max-width: 47.99rem)';
function subscribeRail(change: () => void) {
  const query = window.matchMedia(railQuery);
  query.addEventListener('change', change);
  return () => query.removeEventListener('change', change);
}
const compactRail = () => window.matchMedia(railQuery).matches;

const motionQuery = '(prefers-reduced-motion: reduce)';
function subscribeMotion(change: () => void) {
  const query = window.matchMedia(motionQuery);
  query.addEventListener('change', change);
  return () => query.removeEventListener('change', change);
}
const systemReducedMotion = () => window.matchMedia(motionQuery).matches;

const pages = [
  { value: 'discover', label: '发现', icon: Compass },
  { value: 'library', label: '资料库', icon: Library },
  { value: 'reports', label: '报告', icon: NotebookText },
  { value: 'settings', label: '设置', icon: Settings2 },
] as const satisfies ReadonlyArray<{ value: View; label: string; icon: typeof Compass }>;

const retryModes = [
  { value: 'anonymous', label: '匿名下载' }, { value: 'chrome', label: 'Chrome' },
  { value: 'edge', label: 'Edge' }, { value: 'firefox', label: 'Firefox' },
] satisfies { value: 'anonymous' | 'chrome' | 'edge' | 'firefox'; label: string }[];

function isTaskActive(task: PipelineTask): boolean {
  return task.status === 'queued' || task.status === 'running' || task.status === 'cancelling';
}

function RetryDownloadDialog({ url, download, close }: { url: string; download: CardActions['download']; close: () => void }) {
  const [selection, setSelection] = useState<string | null>(null);
  const mode = retryModes.find(option => option.value === selection)?.value;
  return <CleanDialog title="重新下载" compact onClose={close}>
    <form className="grid gap-4" onSubmit={event => {
      event.preventDefault();
      if (!mode) return;
      download({ url }, { browser_cookies: mode === 'anonymous' ? null : mode });
      close();
    }}>
      <Choice neutral inDialog label="仅本次下载使用" placeholder="选择下载方式" value={selection} onChange={setSelection} options={retryModes} />
      <DialogFormActions label="确认并下载" valid={Boolean(mode)} busy={false} onCancel={close} />
    </form>
  </CleanDialog>;
}

export function CleanApp() {
  const updates = useUpdates();
  const release = updates.state;
  const { view, report, navigate } = useRoute();
  const library = useRef<{ openBookmark: (item: Bookmark) => void; focusBookmark: (bookmarkId: number) => void }>(null);
  const currentNav = useRef<HTMLButtonElement>(null);
  const focusNav = useRef(false);
  const skipScrollTop = useRef(false);
  useLayoutEffect(() => {
    if (focusNav.current) currentNav.current?.focus({ preventScroll: true });
    focusNav.current = false;
  }, [view]);
  useEffect(() => {
    if (skipScrollTop.current) {
      skipScrollTop.current = false;
      return;
    }
    window.scrollTo({ top: 0, behavior: 'instant' });
  }, [view, report]);
  const [bookmarks, setBookmarks] = useState<Bookmark[]>([]); const [folders, setFolders] = useState<Folder[]>([]); const [tags, setTags] = useState<string[]>([]);
  const [health, setHealth] = useState<Health | null>(null); const [settings, setSettings] = useState<SettingsResponse | null>(null);
  const [revision, setRevision] = useState(0); const [loading, setLoading] = useState(true); const [error, setError] = useState('');
  const [showTasks, setShowTasks] = useState(false);
  const [showAnalysisTasks, setShowAnalysisTasks] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [reportFocus, setReportFocus] = useState<ReportFocusTarget | null>(null);
  const focusNonce = useRef(0);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey)) return;
      const key = event.key.toLowerCase();
      if (key === 'k') {
        event.preventDefault();
        setSearchOpen(open => !open);
        return;
      }
      if (key === 'a' && !event.altKey && !event.shiftKey) {
        const target = event.target instanceof Element ? event.target : null;
        if (target && (target.closest('input, textarea, [contenteditable="true"], [contenteditable=""]'))) {
          return;
        }
        const selectElement = (el: Element) => {
          const selection = window.getSelection();
          if (!selection) return;
          const range = document.createRange();
          range.selectNodeContents(el);
          selection.removeAllRanges();
          selection.addRange(range);
        };
        const openDialog = document.querySelector('dialog.clean-dialog[open]');
        if (openDialog) {
          const sel = window.getSelection();
          const anchorEl = sel && !sel.isCollapsed && sel.anchorNode
            ? (sel.anchorNode instanceof Element ? sel.anchorNode : sel.anchorNode.parentElement)
            : null;
          const scoped = anchorEl?.closest('.clean-selectable, pre, code, [role="alert"]');
          if (scoped && openDialog.contains(scoped)) {
            event.preventDefault();
            selectElement(scoped);
          } else {
            event.preventDefault();
          }
          return;
        }
        const paper = document.querySelector('.clean-paper');
        if (paper && paper.getBoundingClientRect().height > 0) {
          event.preventDefault();
          selectElement(paper);
          return;
        }
        const sel = window.getSelection();
        const anchorEl = sel && !sel.isCollapsed && sel.anchorNode
          ? (sel.anchorNode instanceof Element ? sel.anchorNode : sel.anchorNode.parentElement)
          : null;
        const scoped = anchorEl?.closest('.clean-selectable, pre, code, [role="alert"]');
        if (scoped) {
          event.preventDefault();
          selectElement(scoped);
          return;
        }
        event.preventDefault();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
  const [beamPalette, setBeamPaletteState] = useState<BeamPalette>(loadBeamPalette);
  const setBeamPalette = useCallback((next: BeamPalette) => {
    setBeamPaletteState(next);
    saveBeamPalette(next);
  }, []);
  const beamPaletteCtx = useMemo(() => ({ palette: beamPalette, setPalette: setBeamPalette }), [beamPalette, setBeamPalette]);
  const [guide, setGuide] = useState<GuideRequest | null>(null);
  const [manualSource, setManualSource] = useState<string>();
  function openOriginal(event: React.MouseEvent) {
    if (!event.isTrusted || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey
        || event.shiftKey || event.altKey || !(event.target instanceof Element)) return;
    const link = event.target.closest<HTMLAnchorElement>('a[data-ft-original][href]');
    if (!link) return;
    const desktop = document.querySelector<HTMLMetaElement>('meta[name="frametrace-desktop"]')?.content;
    const url = safeExternalUrl(link.href);
    if (!desktop || !url || link.origin === location.origin) return;
    event.preventDefault();
    void fetch('/api/system/open-source', {
      method: 'POST', redirect: 'error',
      headers: { 'Content-Type': 'application/json', 'X-FrameTrace-Desktop': desktop },
      body: JSON.stringify({ url }),
    }).then(response => { if (!response.ok) setManualSource(url); }, () => setManualSource(url));
  }
  const [retryUrl, setRetryUrl] = useState<string | null>(null);
  const [analyzeBookmark, setAnalyzeBookmark] = useState<Bookmark | null>(null);
  const [pipelineTasks, setPipelineTasks] = useState<PipelineTask[]>([]);
  const [reportsRevision, setReportsRevision] = useState(0);
  const analyzeBookmarkRef = useRef<Bookmark | null>(null);
  analyzeBookmarkRef.current = analyzeBookmark;
  const trackedTaskIds = useRef(new Set<string>());
  const announcedTaskIds = useRef(new Set<string>());
  const pipelinePollSeq = useRef(0);
  const pending = useRef(new Set<string>());
  const [notice, setNotice] = useState<{ id: number; message: string; kind: string } | null>(null);
  const [noticeHost, setNoticeHost] = useState<HTMLDivElement | null>(null);
  const [noticeFocused, setNoticeFocused] = useState(false);
  const returnFocus = useRef<HTMLElement | null>(null);
  const sequence = useRef(0);
  const notify: Notify = useCallback((message, kind = 'info') => {
    setNotice({ id: ++sequence.current, message, kind });
  }, []);
  const dismissNotice = () => {
    if (document.activeElement?.closest('.clean-notices')) {
      const target = returnFocus.current;
      (target?.isConnected ? target : currentNav.current)?.focus({ preventScroll: true });
    }
    setNoticeFocused(false);
    setNotice(null);
  };
  useEffect(() => {
    if (!notice || noticeFocused) return;
    const timer = window.setTimeout(() => setNotice(current => current?.id === notice.id ? null : current),
      notice.kind === 'error' ? 6500 : 3500);
    return () => window.clearTimeout(timer);
  }, [notice, noticeFocused]);
  const replaceItem = useCallback((item: Bookmark) => {
    setBookmarks(current => current.some(previous => previous.id === item.id)
      ? current.map(previous => previous.id === item.id ? item : previous) : [item, ...current]);
  }, []);
  const changed = useCallback(() => setRevision(current => current + 1), []);
  const downloads = useDownloadTasks(changed);
  // Library is delivered independently: slow folders/tags must never gate thumbnails.
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError('');
    const fail = (reason: unknown) => { if (!controller.signal.aborted && !isAbort(reason)) setError(current => [current, errorMessage(reason)].filter(Boolean).join(' · ')); };
    void api.library({}, controller.signal).then(result => { if (!controller.signal.aborted) setBookmarks(result.items); }).catch(fail).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    void api.folders(controller.signal).then(result => { if (!controller.signal.aborted) setFolders(result.items); }).catch(fail);
    void api.tags(controller.signal).then(result => { if (!controller.signal.aborted) setTags(result.tags.filter(tag => tag.count > 0).map(tag => tag.name)); }).catch(fail);
    return () => controller.abort();
  }, [revision]);
  useEffect(() => {
    const controller = new AbortController();
    const fail = (reason: unknown) => { if (!controller.signal.aborted && !isAbort(reason)) notify(errorMessage(reason), 'error'); };
    void api.health(controller.signal).then(result => { if (!controller.signal.aborted) setHealth(result); }).catch(fail);
    void api.settings(controller.signal).then(result => { if (!controller.signal.aborted) setSettings(result); }).catch(fail);
    return () => controller.abort();
  }, [revision, notify]);
  useEffect(() => {
    const controller = new AbortController();
    void api.pipelineTasks(controller.signal).then(result => {
      if (controller.signal.aborted) return;
      for (const task of result.tasks) {
        trackedTaskIds.current.add(task.id);
        if (!isTaskActive(task)) announcedTaskIds.current.add(task.id);
      }
      if (result.tasks.length > 0) setPipelineTasks(result.tasks);
    }).catch(() => {});
    return () => controller.abort();
  }, []);
  const runningPipelines = pipelineTasks.filter(isTaskActive);
  const hasRunningPipelines = runningPipelines.length > 0;
  const changedRef = useRef(changed);
  changedRef.current = changed;
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const notifyRef = useRef(notify);
  notifyRef.current = notify;
  useEffect(() => {
    if (!hasRunningPipelines) return;
    let cancelled = false;
    let timer: number | undefined;
    const controller = new AbortController();
    const poll = async () => {
      const seq = ++pipelinePollSeq.current;
      let keepPolling = true;
      try {
        const result = await api.pipelineTasks(controller.signal);
        if (cancelled) return;
        if (seq === pipelinePollSeq.current) {
          const serverTasks = result.tasks;
          for (const task of serverTasks) {
            if (isTaskActive(task)) trackedTaskIds.current.add(task.id);
          }
          const relevant = serverTasks.filter(task => trackedTaskIds.current.has(task.id));
          setPipelineTasks(relevant);
          for (const task of relevant) {
            if (isTaskActive(task) || announcedTaskIds.current.has(task.id)) continue;
            announcedTaskIds.current.add(task.id);
            if (task.status === 'completed') {
              changedRef.current();
              setReportsRevision(current => current + 1);
              notifyRef.current(task.warnings.length ? `${task.message}（含 ${task.warnings.length} 条提示）` : task.message, 'success');
              const stillRunningSameBookmark = relevant.some(
                other => other.id !== task.id && other.bookmark_id === task.bookmark_id && isTaskActive(other),
              );
              if (task.report_id && analyzeBookmarkRef.current?.id === task.bookmark_id && !stillRunningSameBookmark) {
                setAnalyzeBookmark(null);
                navigateRef.current('reports', `r-${task.report_id}`);
              }
            } else if (task.status === 'failed') {
              changedRef.current();
              notifyRef.current(`${task.bookmark_title}：${task.message || '深度分析失败，请重试。'}`, 'error');
            } else if (task.status === 'cancelled') {
              notifyRef.current(task.message || '深度分析任务已取消。', 'info');
            }
          }
          keepPolling = relevant.some(isTaskActive);
        }
      } catch (reason) {
        if (!cancelled && !isAbort(reason)) notifyRef.current(errorMessage(reason), 'error');
      }
      if (!cancelled && keepPolling) timer = window.setTimeout(() => { void poll(); }, 900);
    };
    timer = window.setTimeout(() => { void poll(); }, 900);
    return () => { cancelled = true; controller.abort(); if (timer !== undefined) window.clearTimeout(timer); };
  }, [hasRunningPipelines]);
  const startAnalysis = useCallback(async (bookmarkId: number, options: AnalyzeOptions) => {
    const result = await api.analyze(bookmarkId, options);
    pipelinePollSeq.current += 1;
    const task = result.task;
    trackedTaskIds.current.add(task.id);
    setPipelineTasks(current => [task, ...current.filter(item => item.id !== task.id)]);
    notify(task.message || '深度分析流水线已启动。', 'info');
  }, [notify]);
  const cancelAnalysis = useCallback(async (taskId: string) => {
    const result = await api.cancelPipeline(taskId);
    const task = result.task;
    setPipelineTasks(current => current.map(item => item.id === task.id ? task : item));
    notify('已请求取消深度分析任务。', 'info');
  }, [notify]);
  const locateBookmark = useCallback((bookmarkId: number) => {
    skipScrollTop.current = true;
    navigate('library');
    requestAnimationFrame(() => library.current?.focusBookmark(bookmarkId));
  }, [navigate]);
  const openReportWithFocus = useCallback((reportId: number, focus?: Omit<ReportFocusTarget, 'nonce'>) => {
    if (focus) {
      skipScrollTop.current = true;
      setReportFocus({ ...focus, reportId, nonce: ++focusNonce.current });
    } else {
      setReportFocus(null);
    }
    navigate('reports', `r-${reportId}`);
  }, [navigate]);
  const adoptReportTag = useCallback(async (bookmark: Bookmark, tag: string) => {
    const clean = tag.trim();
    if (!clean) return;
    if (bookmark.tags.includes(clean)) {
      notify(`原视频已包含标签「${clean}」。`, 'info');
      return;
    }
    try {
      const nextTags = [...bookmark.tags, clean];
      const result = await api.updateBookmark(bookmark.id, { tags: nextTags });
      replaceItem(result.item);
      changed();
      notify(`已将标签「${clean}」加入原视频。`, 'success');
    } catch (reason) {
      notify(errorMessage(reason), 'error');
    }
  }, [replaceItem, changed, notify]);
  const actions: CardActions = {
    platformHelp: guide => {
      setShowTasks(false);
      const saved = guide.source === 'douyin' && bookmarks.find(item => item.url === guide.url);
      setGuide(saved && !saved.downloaded && !saved.download && !saved.missing_download
        ? { ...guide, relink: () => actions.relinkDownload?.(saved) } : guide);
    },
    retryDownload: item => {
      if (item.url.startsWith('https://vimeo.com/') || item.url.startsWith('https://www.bilibili.com/video/')) {
        setShowTasks(false);
        setRetryUrl(item.url);
      } else actions.download(item);
    },
    download: async (item, options) => {
      if (pending.current.has(item.url)) return; pending.current.add(item.url);
      try { const result = await api.download(item.url, options); downloads.refresh(); setShowAnalysisTasks(false); setShowTasks(true); notify(result.task.message || '下载任务已提交。'); }
      catch (reason) {
        const source = guideSource(item.url);
        if (source && reason instanceof ApiError) {
          actions.platformHelp?.({ source, url: item.url, code: reason.code, operation: '下载', retry: () => actions.retryDownload(item) });
        }
        notify(errorMessage(reason), 'error');
      } finally { pending.current.delete(item.url); }
    },
    analyze: item => {
      const saved = bookmarks.find(bookmark => bookmark.url === item.url);
      if (saved) setAnalyzeBookmark(saved);
      else notify('请先点击「收藏」并下载该视频，再执行深度分析。', 'info');
    },
    openDownload: (id, action) => {
      void api.openDownload(id, action).catch(reason => {
        notify(errorMessage(reason), 'error');
        if (reason instanceof ApiError && reason.code === 'media_unavailable') {
          changed();
          downloads.refresh();
        }
      });
    },
    relinkDownload: async item => {
      if (!Number.isSafeInteger(item.id) || Number(item.id) <= 0) return;
      const key = `relink:${item.id}`;
      if (pending.current.has(key)) return;
      pending.current.add(key);
      try {
        const initialDir = item.missing_download?.directory || settings?.settings.download_directory;
        const picked = await api.pickMediaFile(initialDir);
        if (picked.cancelled || !picked.path) return;
        const res = await api.relinkDownload(Number(item.id), picked.path);
        replaceItem(res.item);
        downloads.refresh();
        notify('已关联本地视频文件。', 'success');
      } catch (reason) {
        notify(errorMessage(reason), 'error');
      } finally {
        pending.current.delete(key);
      }
    },
  };
  const compact = useSyncExternalStore(subscribeRail, compactRail, () => false);
  const hidden = useSyncExternalStore(subscribeVisibility, documentHidden, () => true);
  const systemReduced = useSyncExternalStore(subscribeMotion, systemReducedMotion, () => true);
  const reduceMotion = Boolean(systemReduced || settings?.settings.reduced_motion !== false);
  const [gridHighlight, setGridHighlight] = useState('');
  const readGridColor = useCallback((grid: HTMLDivElement | null) => {
    // Canvas needs a concrete paint color for both the pointer and click cascade.
    if (grid) setGridHighlight(`color-mix(in srgb, ${getComputedStyle(grid).color} 60%, transparent)`);
  }, []);
  return <MotionConfig reducedMotion={reduceMotion ? 'always' : 'user'} skipAnimations={reduceMotion || hidden}>
    <BeamPaletteContext.Provider value={beamPaletteCtx}>
    <DialogNoticeHost.Provider value={setNoticeHost}><div className="clean-shell" onClick={openOriginal} data-reduce-motion={reduceMotion || hidden}>
      {settings?.settings.glow_enabled && <div ref={readGridColor} className="clean-shape-grid" aria-hidden="true">
        {gridHighlight && <ShapeGrid shape="square" cellSize={28} lineWidth={1} lineColor="#242426" opacity={0.32}
          direction="diagonal" speed={0.08} fade={0} rainbow={false} tiltX={0} tiltY={0}
          hoverColor={gridHighlight} trail={0.28} radius={1.8} fillOpacity={0.22} glow={0}
          clickCascade={!reduceMotion && !hidden} intro={false}
          paused={reduceMotion || hidden} dpr={1} />}
      </div>}
      <aside className="clean-rail">
        <div className="clean-brand">
          <BrandMark />
          <span className="clean-brand-text">
            <span>FrameTrace</span>
            <span className="clean-brand-zh">帧迹</span>
          </span>
        </div>
        <nav aria-label="主导航" className="clean-nav">
          {pages.map(({value, label, icon: Icon}) =>
            <BeamHover key={value} inline={false} radius={8}>
              <Button variant="ghost" ref={view === value ? currentNav : undefined}
                type="button" aria-current={view === value ? 'page' : undefined} className="clean-nav-action w-full justify-center md:justify-start focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring"
                onClick={() => { focusNav.current = view !== value; navigate(value); }}>
                {view === value && <motion.span aria-hidden="true" className="clean-nav-selection"
                  layoutId={reduceMotion || hidden ? undefined : 'current-page'} transition={{ type: 'spring', duration: .28, bounce: 0 }} />}
                <Icon aria-hidden="true" size={16} /><span>{label}</span>
              </Button>
            </BeamHover>)}
        </nav>
        <div className="clean-rail-search">
          <BeamHover inline={false} radius={8}>
            <Button type="button" variant="outline" className="clean-control clean-search-trigger w-full justify-start rounded-lg px-2.5"
              aria-label="全库全文检索 (Ctrl+K)" title="全库检索收藏、报告章节与语音转录 (Ctrl+K)"
              onClick={() => setSearchOpen(true)}>
              <Search aria-hidden="true" size={15} className="shrink-0" />
              <span className="truncate">全库检索</span>
              <kbd className="clean-search-kbd">Ctrl K</kbd>
            </Button>
          </BeamHover>
        </div>
        <div className="clean-rail-docks">
          <CleanDownloadDock open={showTasks} onOpenChange={next => { setShowTasks(next); if (next) setShowAnalysisTasks(false); }}
            downloads={downloads} bookmarks={bookmarks} compact={compact} health={health} actions={actions} reduced={reduceMotion} />
          <CleanAnalysisDock open={showAnalysisTasks} onOpenChange={next => { setShowAnalysisTasks(next); if (next) setShowTasks(false); }}
            tasks={pipelineTasks} bookmarks={bookmarks} compact={compact} reduced={reduceMotion}
            onCancel={id => void cancelAnalysis(id).catch(reason => notify(errorMessage(reason), 'error'))}
            onInspect={bookmark => { setShowAnalysisTasks(false); setAnalyzeBookmark(bookmark); }}
            onOpenReport={reportId => { setShowAnalysisTasks(false); navigate('reports', reportId); }} />
        </div>
        <div className="clean-rail-footer">
          <BeamHover inline={false} radius={8}>
            <Button type="button" variant="outline" size="sm" className="h-8 w-full justify-start text-xs text-muted-foreground max-md:px-2"
              disabled={Boolean(updates.busy)} aria-label="检查更新" title="检查更新"
              onClick={async () => {
                const message = await updates.run({ action: 'check' });
                if (message) notify(message, 'info');
              }}>
              <RefreshCw aria-hidden="true" className="size-3.5" />
              <span className="max-md:sr-only">{updates.busy === 'check' ? '正在检查…' : '检查更新'}</span>
            </Button>
          </BeamHover>
          <BeamHover inline={false} radius={8}>
            <button type="button" className="clean-beam-toggle" data-palette={beamPalette}
              title="点击切换卡片悬停流光边配色（彩虹流光 / 冰青冷光）"
              aria-label={`卡片流光边配色：${beamPalette === 'colorful' ? '彩虹流光' : '冰青冷光'}，点击切换`}
              onClick={() => setBeamPalette(beamPalette === 'colorful' ? 'ice' : 'colorful')}>
              <span aria-hidden="true" className="clean-beam-dot" />
              <span>光边：{beamPalette === 'colorful' ? '彩虹' : '冰青'}</span>
            </button>
          </BeamHover>
          {release?.notify ? <Button type="button" size="xs" variant="ghost" className="clean-rail-status justify-start"
            aria-label={'查看新版本 ' + release.version} title={'发现新版本 ' + release.version} onClick={() => updates.setOpen(true)}>
            <Circle aria-hidden="true" className="size-2 fill-current" />
            <span>本地服务 {release.current}</span>
          </Button> : <div className="clean-rail-status" role="status">
            <Activity aria-hidden="true" size={14} />
            <span>{health?.ok ? `本地服务 ${health.version}` : '服务状态待确认'}</span>
          </div>}
        </div>
      </aside>
      <main className="min-w-0">
        {runningPipelines.length > 0 && <header className="clean-task-header">
          <div className="clean-topbar">
            {runningPipelines.map(task => <BeamHover key={task.id} radius={8}><Button type="button" variant="outline" size="sm" className="clean-control rounded-lg tabular-nums"
              onClick={() => {
                const target = bookmarks.find(bookmark => bookmark.id === task.bookmark_id);
                if (target) setAnalyzeBookmark(target);
              }}>
              <Sparkles aria-hidden="true" size={14} />深度分析中 {task.percent}% · {task.bookmark_title}
            </Button></BeamHover>)}
          </div>
        </header>}
        {/* Library remains alive across navigation as well as filter changes. */}
        <div hidden={view !== 'library'}><CleanLibrary ref={library} replaceItem={replaceItem} items={bookmarks} folders={folders} tags={tags} tasks={downloads.tasks} actions={actions} changed={changed} onOpenReport={id => navigate('reports', id)} notify={notify} loading={loading} error={error} /></div>
        <div hidden={view !== 'discover'}><CleanDiscover active={view === 'discover'} openBookmark={item => {
          focusNav.current = true; navigate('library'); library.current?.openBookmark(item);
        }} onNavigate={target => { focusNav.current = true; navigate(target); }} onOpenReport={id => navigate('reports', id)} onOpenSearch={() => setSearchOpen(true)} reportsRevision={reportsRevision} bookmarks={bookmarks} folders={folders} tasks={downloads.tasks} actions={actions} replaceItem={replaceItem} notify={notify} /></div>
        {view === 'reports' && <CleanReports bookmarks={bookmarks} folders={folders} selected={report} onSelect={id => { setReportFocus(null); navigate('reports', id); }} onAnalyze={bookmark => setAnalyzeBookmark(bookmark)} onLocateBookmark={locateBookmark} onAdoptTag={adoptReportTag} onReportsChanged={changed} notify={notify} revision={reportsRevision} focusTarget={reportFocus} onConsumeFocus={() => setReportFocus(null)} exportPdfSupported={health?.capabilities.export_pdf !== false} />}
        {view === 'settings' && <CleanSettings openGuide={() => setGuide({})} updates={updates} settings={settings} onSaved={next => {
          const dirChanged = next.settings.download_directory !== settings?.settings.download_directory;
          setSettings(next);
          if (dirChanged) {
            changed();
            downloads.refresh();
          }
        }} notify={notify} reload={changed} />}
      </main>
      <AnimatePresence initial={false}>{updates.open && release?.version && <CleanDialog compact title={'发现新版本 ' + release.version}
        onClose={() => updates.setOpen(false)} busy={Boolean(updates.busy)}>
        <p className="text-sm text-muted-foreground">当前版本 {release.current} · 下载后请手动安装。</p>
        <p className="clean-selectable whitespace-pre-wrap break-words text-sm">{release.notes || '此版本暂无更新说明。'}</p>
        {updates.message && <p role="alert">{updates.message}</p>}
        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button size="sm" variant="ghost" disabled={Boolean(updates.busy)} onClick={() => void updates.run({ action: 'skip', version: release.version! })}>跳过此版本</Button>
          <Button size="sm" variant="outline" disabled={Boolean(updates.busy)} onClick={() => void updates.run({ action: 'later', version: release.version! })}>稍后提醒</Button>
          <Button asChild size="sm"><a href={release.url} target="_blank" rel="noopener noreferrer">{release.platform ? '下载 ' + release.platform + ' 版' : '查看发布页'}</a></Button>
        </div>
      </CleanDialog>}</AnimatePresence>
      {guide && <PlatformGuide request={guide} health={health} close={() => setGuide(null)} />}
      {manualSource && <CleanDialog title="未能打开系统默认浏览器" compact onClose={() => setManualSource(undefined)}>
        <Button asChild variant="outline"><a href={manualSource} target="_blank" rel="noopener noreferrer">在当前浏览器打开原链接 ↗</a></Button>
      </CleanDialog>}
      {retryUrl && <RetryDownloadDialog key={retryUrl} url={retryUrl} download={actions.download} close={() => setRetryUrl(null)} />}
      <AnimatePresence initial={false}>{searchOpen && <CleanSearchDialog
        onClose={() => setSearchOpen(false)}
        onLocateBookmark={locateBookmark}
        onOpenReport={openReportWithFocus}
        notify={notify}
      />}</AnimatePresence>
      <AnimatePresence initial={false}>{analyzeBookmark && <CleanAnalyzeDialog
        key={analyzeBookmark.id}
        bookmark={bookmarks.find(item => item.id === analyzeBookmark.id) ?? analyzeBookmark}
        activeTasks={pipelineTasks}
        reportsRevision={reportsRevision}
        onStart={startAnalysis}
        onCancelTask={cancelAnalysis}
        onOpenSettings={() => navigate('settings')}
        onOpenLocalAISettings={() => {
          navigate('settings');
          window.setTimeout(() => {
            document.getElementById('clean-local-ai-settings')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
          }, 120);
        }}
        onDownload={item => void actions.download(item)}
        onClose={() => setAnalyzeBookmark(null)}
        notify={notify}
      />}</AnimatePresence>
      {createPortal(<section className="clean-notices" aria-label="通知"
        onFocusCapture={event => {
          if (event.relatedTarget instanceof HTMLElement && !event.currentTarget.contains(event.relatedTarget)) {
            returnFocus.current = event.relatedTarget;
          }
          setNoticeFocused(true);
        }}
        onBlurCapture={event => { if (!event.currentTarget.contains(event.relatedTarget)) setNoticeFocused(false); }}
        onKeyDown={event => {
          if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); dismissNotice(); }
        }}>
        {notice && <HaloPolishedNotification title={notice.message} messageKey={String(notice.id)}
          politeness={notice.kind === 'error' ? 'alert' : 'status'}
          rimVariant={notice.kind === 'error' ? 'destructive' : notice.kind === 'success' ? 'success' : 'default'}
          onDismiss={dismissNotice} />}
      </section>, noticeHost ?? document.body)}
    </div></DialogNoticeHost.Provider>
    </BeamPaletteContext.Provider>
  </MotionConfig>;
}
