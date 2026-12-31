import { englishMessage, initializeLanguage, localizedMessage, msg, plural, uiError, setLanguage, t, useLanguage } from './i18n';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { Compass, Library, NotebookText, Settings2, Activity, Circle, RefreshCw, Search, Sparkles } from 'lucide-react';
import ShapeGrid from '../vendor/react-bits/ShapeGrid/ShapeGrid';
import { AnimatePresence, motion, MotionConfig } from 'motion/react';
import { ApiError, api, isAbort, safeExternalUrl } from '../api';
import { useDownloadTasks, useRoute } from '../hooks';
import { CleanDownloadDock } from './CleanDownloadDock';
import { CleanAnalysisDock } from './CleanAnalysisDock';
import { createPortal } from 'react-dom';
import { BrandMark } from '../components/BrandMark';
import { HaloPolishedNotification } from '../components/ui/halo-notification';
import type { AnalyzeOptions, Bookmark, Folder, Health, CleanNotify, UiMessage, PipelineTask, ReportFocusTarget, SettingsResponse, View } from '../types';
import type { CardActions } from './CleanCard';
import { PlatformGuide, guideSource, type GuideRequest } from './PlatformGuide';
import { Button } from '../components/ui/button';
import { BeamHover, BeamPaletteContext, Choice, CleanDialog, DialogFormActions, DialogNoticeHost, loadBeamPalette, saveBeamPalette, SegmentedStrip, type BeamPalette } from './CleanControls';
import { CleanAnalyzeDialog } from './CleanAnalyzeDialog';
import { CleanLibrary } from './CleanLibrary';
import { useLibraryCollection } from './useLibraryCollection';
import { CleanDiscover } from './CleanDiscover';
import { CleanReports } from './CleanReports';
import { CleanSearchDialog } from './CleanSearchDialog';
import { CleanMarkdown } from './CleanMarkdown';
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
  { value: 'discover', get label() { return t('发现', 'Discover'); }, icon: Compass },
  { value: 'library', get label() { return t('资料库', 'Library'); }, icon: Library },
  { value: 'reports', get label() { return t('报告', 'Reports'); }, icon: NotebookText },
  { value: 'settings', get label() { return t('设置', 'Settings'); }, icon: Settings2 },
] as const satisfies ReadonlyArray<{ value: View; label: string; icon: typeof Compass }>;

const retryModes = [
  { value: 'anonymous', get label() { return t('匿名下载', 'Download anonymously'); } }, { value: 'chrome', label: 'Chrome' },
  { value: 'edge', label: 'Edge' }, { value: 'firefox', label: 'Firefox' },
] satisfies { value: 'anonymous' | 'chrome' | 'edge' | 'firefox'; label: string }[];

function isTaskActive(task: PipelineTask): boolean {
  return task.status === 'queued' || task.status === 'running' || task.status === 'cancelling';
}

function RetryDownloadDialog({ url, download, close }: { url: string; download: CardActions['download']; close: () => void }) {
  const [selection, setSelection] = useState<string | null>(null);
  const mode = retryModes.find(option => option.value === selection)?.value;
  return <CleanDialog title={t("重新下载", 'Download again')} compact onClose={close}>
    <form className="grid gap-4" onSubmit={event => {
      event.preventDefault();
      if (!mode) return;
      download({ url }, { browser_cookies: mode === 'anonymous' ? null : mode });
      close();
    }}>
      <Choice neutral inDialog label={t("仅本次下载使用", 'For this download only')} placeholder={t("选择下载方式", 'Choose download method')} value={selection} onChange={setSelection} options={retryModes} />
      <DialogFormActions label={t("确认并下载", 'Confirm download')} valid={Boolean(mode)} busy={false} onCancel={close} />
    </form>
  </CleanDialog>;
}

export function CleanApp({ initialSettings, migration }: {
  initialSettings: SettingsResponse | null; migration: Promise<boolean>;
}) {
  const language = useLanguage();
  const [health, setHealth] = useState<Health | null>(null);
  const beta = health?.source_build === true;
  useLayoutEffect(() => {
    document.documentElement.lang = language === 'zh' ? 'zh-CN' : 'en';
    document.title = t('FrameTrace 帧迹', 'FrameTrace') + (beta ? ' · Beta' : '') + ' · by Panlus Jing';
  }, [language, beta]);
  const updates = useUpdates();
  const release = updates.state;
  const updateBusy = Boolean(updates.busy) || updates.handoff === 'opening';
  const updateLabel = release?.platform ? t('下载 ', 'Download ') + release.platform + t(' 版', '') : t('查看发布页', 'View release');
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
  const [folders, setFolders] = useState<Folder[]>([]); const [tags, setTags] = useState<string[]>([]);
  const [settings, setSettings] = useState(initialSettings);
  const [revision, setRevision] = useState(0); const [loading, setLoading] = useState(true); const [errors, setErrors] = useState<UiMessage[]>([]);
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
  const [notice, setNotice] = useState<{ id: number; message: UiMessage; kind: string } | null>(null);
  const [noticeHost, setNoticeHost] = useState<HTMLDivElement | null>(null);
  const [noticeFocused, setNoticeFocused] = useState(false);
  const returnFocus = useRef<HTMLElement | null>(null);
  const sequence = useRef(0);
  const notify: CleanNotify = useCallback((message, kind = 'info') => {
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
  const changed = useCallback(() => setRevision(current => current + 1), []);
  const { items: bookmarks, orders, reorder, replaceItem, load, refresh } = useLibraryCollection(changed, notify);
  const downloads = useDownloadTasks(changed);
  // Library is delivered independently: slow folders/tags must never gate thumbnails.
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setErrors([]);
    const fail = (reason: unknown) => { if (!controller.signal.aborted && !isAbort(reason)) setErrors(current => [...current, uiError(reason)]); };
    const service = api.health(controller.signal).then(result => {
      if (!controller.signal.aborted) setHealth(result);
      return result.data_id;
    }).catch(reason => {
      if (!controller.signal.aborted && !isAbort(reason)) notify(uiError(reason), 'error');
      return undefined;
    });
    void load(async () => {
      const result = await api.library({}, controller.signal);
      // An already-running server may still supply the library ID only in health.
      if (result.orders && !result.data_id) result.data_id = await service;
      return result;
    }, controller.signal).catch(fail).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    void api.folders(controller.signal).then(result => { if (!controller.signal.aborted) setFolders(result.items); }).catch(fail);
    void api.tags(controller.signal).then(result => { if (!controller.signal.aborted) setTags(result.tags.filter(tag => tag.count > 0).map(tag => tag.name)); }).catch(fail);
    return () => controller.abort();
  }, [revision, load, notify]);
  const languageSaveFailed = useCallback(() => {
    notify(msg('语言偏好未能保存，请检查设置目录后重试。', 'Could not save your language preference. Check the settings folder and try again.'), 'error');
  }, [notify]);
  useEffect(() => {
    let active = true;
    void migration.then(ok => { if (active && !ok) languageSaveFailed(); });
    return () => { active = false; };
  }, [migration, languageSaveFailed]);
  useEffect(() => {
    if (initialSettings && revision === 0) return;
    const controller = new AbortController();
    const fail = (reason: unknown) => { if (!controller.signal.aborted && !isAbort(reason)) notify(uiError(reason), 'error'); };
    void api.settings(controller.signal).then(result => {
      if (controller.signal.aborted) return;
      setSettings(result);
      if (!initialSettings) void initializeLanguage(result).catch(languageSaveFailed);
    }).catch(fail);
    return () => controller.abort();
  }, [initialSettings, revision, notify, languageSaveFailed]);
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
              notifyRef.current(task.warnings.length ? msg(`${task.message}（含 ${task.warnings.length} 条提示）`, `${englishMessage(task.message)} (${task.warnings.length} ${plural(task.warnings.length, 'notice')})`) : task.message, 'success');
              const stillRunningSameBookmark = relevant.some(
                other => other.id !== task.id && other.bookmark_id === task.bookmark_id && isTaskActive(other),
              );
              if (task.report_id && analyzeBookmarkRef.current?.id === task.bookmark_id && !stillRunningSameBookmark) {
                setAnalyzeBookmark(null);
                navigateRef.current('reports', `r-${task.report_id}`);
              }
            } else if (task.status === 'failed') {
              changedRef.current();
              notifyRef.current(msg(`${task.bookmark_title}：${task.message || '深度分析失败，请重试。'}`, `${task.bookmark_title}: ${englishMessage(task.message) || 'Analysis failed. Try again.'}`), 'error');
            } else if (task.status === 'cancelled') {
              notifyRef.current(task.message || msg('深度分析任务已取消。', 'Analysis cancelled.'), 'info');
            }
          }
          keepPolling = relevant.some(isTaskActive);
        }
      } catch (reason) {
        if (!cancelled && !isAbort(reason)) notifyRef.current(uiError(reason), 'error');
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
    notify(task.message || msg('深度分析流水线已启动。', 'Analysis started.'), 'info');
  }, [notify]);
  const cancelAnalysis = useCallback(async (taskId: string) => {
    const result = await api.cancelPipeline(taskId);
    const task = result.task;
    setPipelineTasks(current => current.map(item => item.id === task.id ? task : item));
    notify(msg('已请求取消深度分析任务。', 'Cancellation requested.'), 'info');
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
      notify(msg(`原视频已包含标签「${clean}」。`, `This video already has the tag “${clean}”.`), 'info');
      return;
    }
    try {
      const nextTags = [...bookmark.tags, clean];
      const result = await api.updateBookmark(bookmark.id, { tags: nextTags });
      replaceItem(result.item);
      changed();
      notify(msg(`已将标签「${clean}」加入原视频。`, `Added “${clean}” to the video.`), 'success');
    } catch (reason) {
      notify(uiError(reason), 'error');
    }
  }, [replaceItem, changed, notify]);
  // Event handlers can be retried later. Read the latest committed data without
  // invalidating every card when the task hook recreates its refresh function.
  const cardState = { bookmarks, refresh: downloads.refresh, directory: settings?.settings.download_directory };
  const cardStateRef = useRef(cardState);
  useLayoutEffect(() => { cardStateRef.current = cardState; });
  const openCardReport = useCallback((id: string) => navigateRef.current('reports', id), []);
  const actions = useMemo<CardActions>(() => ({
    downloadSources: health?.capabilities.download_sources,
    browserDownloads: health?.capabilities.yt_dlp,
    platformHelp: guide => {
      setShowTasks(false);
      const saved = guide.source === 'douyin' && cardStateRef.current.bookmarks.find(item => item.url === guide.url);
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
      try { const result = await api.download(item.url, options); cardStateRef.current.refresh(); setShowAnalysisTasks(false); setShowTasks(true); notify(result.task.message || msg('下载任务已提交。', 'Download queued.')); }
      catch (reason) {
        const source = guideSource(item.url);
        if (source && reason instanceof ApiError) {
          actions.platformHelp?.({ source, url: item.url, code: reason.code, operation: '下载', retry: () => actions.retryDownload(item) });
        }
        notify(uiError(reason), 'error');
      } finally { pending.current.delete(item.url); }
    },
    analyze: item => {
      const saved = cardStateRef.current.bookmarks.find(bookmark => bookmark.url === item.url);
      if (saved) setAnalyzeBookmark(saved);
      else notify(msg('请先点击「收藏」并下载该视频，再执行深度分析。', 'Bookmark and download this video first, then start analysis.'), 'info');
    },
    openDownload: (id, action) => {
      void api.openDownload(id, action).catch(reason => {
        notify(uiError(reason), 'error');
        if (reason instanceof ApiError && reason.code === 'media_unavailable') {
          changed();
          cardStateRef.current.refresh();
        }
      });
    },
    relinkDownload: async item => {
      if (!Number.isSafeInteger(item.id) || Number(item.id) <= 0) return;
      const key = `relink:${item.id}`;
      if (pending.current.has(key)) return;
      pending.current.add(key);
      try {
        const initialDir = item.missing_download?.directory || cardStateRef.current.directory;
        const picked = await api.pickMediaFile(initialDir);
        if (picked.cancelled || !picked.path) return;
        const res = await api.relinkDownload(Number(item.id), picked.path);
        replaceItem(res.item);
        cardStateRef.current.refresh();
        notify(msg('已关联本地视频文件。', 'Linked local video.'), 'success');
      } catch (reason) {
        notify(uiError(reason), 'error');
      } finally {
        pending.current.delete(key);
      }
    },
  }), [changed, notify, replaceItem, health]);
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
            <span>FrameTrace{beta && !compact && <sup className="ml-1 text-xs font-semibold tracking-normal text-primary">Beta</sup>}</span>
            {(language === 'zh' || (beta && compact)) && <span className="clean-brand-zh">
              {language === 'zh' && '帧迹'}
              {beta && compact && <span className="tracking-normal text-primary">{language === 'zh' && ' · '}Beta</span>}
            </span>}
          </span>
        </div>
        <nav aria-label={t("主导航", 'Main navigation')} className="clean-nav">
          {pages.map(({value, label, icon: Icon}) =>
            <BeamHover key={value} inline={false} radius={8}>
              <Button variant="ghost" ref={view === value ? currentNav : undefined}
                type="button" aria-current={view === value ? 'page' : undefined} className={`clean-nav-action w-full justify-center md:justify-start focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring ${language === 'en' ? 'max-sm:text-xs max-sm:gap-1' : ''}`}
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
              aria-label={t("全库全文检索 (Ctrl+K)", 'Search library (Ctrl+K)')} title={t("全库检索收藏、报告章节与语音转录 (Ctrl+K)", 'Search bookmarks, report sections and transcripts (Ctrl+K)')}
              onClick={() => setSearchOpen(true)}>
              <Search aria-hidden="true" size={15} className="shrink-0" />
              <span className="truncate">{t("全库检索", 'Search')}</span>
              <kbd className="clean-search-kbd">Ctrl K</kbd>
            </Button>
          </BeamHover>
        </div>
        <div className="clean-rail-docks">
          <CleanDownloadDock open={showTasks} onOpenChange={next => { setShowTasks(next); if (next) setShowAnalysisTasks(false); }}
            downloads={downloads} bookmarks={bookmarks} compact={compact} health={health} actions={actions} reduced={reduceMotion} />
          <CleanAnalysisDock open={showAnalysisTasks} onOpenChange={next => { setShowAnalysisTasks(next); if (next) setShowTasks(false); }}
            tasks={pipelineTasks} bookmarks={bookmarks} compact={compact} reduced={reduceMotion}
            onCancel={id => void cancelAnalysis(id).catch(reason => notify(uiError(reason), 'error'))}
            onInspect={bookmark => { setShowAnalysisTasks(false); setAnalyzeBookmark(bookmark); }}
            onOpenReport={reportId => { setShowAnalysisTasks(false); navigate('reports', reportId); }} />
        </div>
        <div className="clean-rail-footer">
          <SegmentedStrip className="box-border" ariaLabel="语言 / Language" fullWidth allowReselect value={language}
            onValueChange={next => void setLanguage(next).catch(languageSaveFailed)}
            items={[{ value: 'zh', label: '中文' }, { value: 'en', label: 'English' }]} />
          <BeamHover inline={false} radius={8}>
            <Button type="button" variant="outline" size="sm" className="h-8 w-full justify-start text-xs text-muted-foreground max-md:px-2"
              disabled={Boolean(updates.busy)} aria-label={t("检查更新", 'Check for updates')} title={t("检查更新", 'Check for updates')}
              onClick={async () => {
                const message = await updates.run({ action: 'check' });
                if (message) notify(message, 'info');
              }}>
              <RefreshCw aria-hidden="true" className={release?.notify && compact ? 'size-3.5 text-primary' : 'size-3.5'} />
              <span className="max-md:sr-only">{updates.busy === 'check' ? t('正在检查…', 'Checking…') : t('检查更新', 'Check for updates')}</span>
            </Button>
          </BeamHover>
          <BeamHover inline={false} radius={8}>
            <button type="button" className="clean-beam-toggle" data-palette={beamPalette}
              title={t("点击切换卡片悬停流光边配色（彩虹流光 / 冰青冷光）", 'Switch the card highlight between Rainbow and Ice')}
              aria-label={t(`卡片流光边配色：${beamPalette === 'colorful' ? '彩虹流光' : '冰青冷光'}，点击切换`, `Highlight: ${beamPalette === 'colorful' ? 'Rainbow' : 'Ice'}. Click to switch.`)}
              onClick={() => setBeamPalette(beamPalette === 'colorful' ? 'ice' : 'colorful')}>
              <span aria-hidden="true" className="clean-beam-dot" />
              <span>{t("光边：", 'Glow: ')}{beamPalette === 'colorful' ? t('彩虹', 'Rainbow') : t('冰青', 'Ice')}</span>
            </button>
          </BeamHover>
          {release?.notify ? <Button type="button" size="xs" variant="ghost" className="clean-rail-status justify-start max-md:hidden"
            aria-label={t('查看新版本 ', 'View update ') + release.version} title={t('发现新版本 ', 'New version ') + release.version} onClick={event => { updates.returnTo.current = event.currentTarget; updates.setOpen(true); }}>
            <Circle aria-hidden="true" className="size-2 fill-current" />
            <span>{t("本地服务", 'Local service')} {release.current}</span>
          </Button> : <div className="clean-rail-status" role="status">
            <Activity aria-hidden="true" size={14} />
            <span>{health?.ok ? t(`本地服务 ${health.version}`, `Local service ${health.version}`) : t('服务状态待确认', 'Service status unknown')}</span>
          </div>}
        </div>
      </aside>
      <main className="min-w-0">
        {runningPipelines.length > 0 && <header className="clean-task-header">
          <div className="clean-topbar">
            {runningPipelines.map(task => <BeamHover key={task.id} radius={8}><Button type="button" variant="outline" size="sm" className="clean-control min-w-0 max-w-full rounded-lg tabular-nums" title={task.bookmark_title || undefined}
              onClick={() => {
                const target = bookmarks.find(bookmark => bookmark.id === task.bookmark_id);
                if (target) setAnalyzeBookmark(target);
              }}>
              <Sparkles aria-hidden="true" size={14} />
              <span className="truncate">{t("深度分析中", 'Analyzing')} {task.percent}%{task.bookmark_title && ` · ${task.bookmark_title}`}</span>
            </Button></BeamHover>)}
          </div>
        </header>}
        {/* Library remains alive across navigation as well as filter changes. */}
        <div hidden={view !== 'library'}>
          <CleanLibrary ref={library} active={view === 'library' && !hidden && !searchOpen} systemReduced={systemReduced} reduced={reduceMotion}
            replaceItem={replaceItem} items={bookmarks} orders={orders} reorder={reorder} refresh={refresh} folders={folders} tags={tags} tasks={downloads.tasks}
            actions={actions} changed={changed} onOpenReport={openCardReport} notify={notify} loading={loading} error={errors.map(message => localizedMessage(message)).join(' · ')} />
        </div>
        <div hidden={view !== 'discover'}><CleanDiscover active={view === 'discover'} openBookmark={item => {
          focusNav.current = true; navigate('library'); library.current?.openBookmark(item);
        }} onNavigate={target => { focusNav.current = true; navigate(target); }} onOpenReport={openCardReport} onOpenSearch={() => setSearchOpen(true)} reportsRevision={reportsRevision} bookmarks={bookmarks} folders={folders} tasks={downloads.tasks} actions={actions} replaceItem={replaceItem} notify={notify} /></div>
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
      <AnimatePresence initial={false}>{updates.open && release?.version && <CleanDialog title={t('发现新版本 ', 'New version ') + release.version}
        onClose={() => updates.setOpen(false)} busy={updateBusy} returnTo={updates.returnTo.current}
        footer={<footer className="clean-update-footer shrink-0 overflow-y-auto border-t border-border px-4 py-3 sm:px-6">
          {updates.message && <p role="alert" className="mb-2 text-sm">{localizedMessage(updates.message)}</p>}
          {updates.handoff === 'failed' && <div role="alert" className="mb-2 text-sm">
            {t('未能确认浏览器已打开。请先检查下载记录，必要时复制链接。', 'Could not confirm the browser opened. Check downloads before copying the link.')}
            <p className="clean-selectable text-xs text-muted-foreground wrap-anywhere">{release.url}</p>
          </div>}
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button size="sm" variant="ghost" disabled={updateBusy} onClick={() => void updates.run({ action: 'skip', version: release.version! })}>{t("跳过此版本", 'Skip this version')}</Button>
            <Button size="sm" variant="outline" disabled={updateBusy} onClick={() => void updates.run({ action: 'later', version: release.version! })}>{t("稍后提醒", 'Remind me later')}</Button>
            {updates.desktop
              ? <Button size="sm" className="max-sm:w-full" disabled={updateBusy || updates.handoff === 'sent'} onClick={updates.openUpdate}>
                {updates.handoff === 'sent' ? t('已交给浏览器', 'Sent to browser') : updates.handoff === 'opening' ? t('正在打开…', 'Opening…') : updateLabel}
              </Button>
              : <Button asChild size="sm" className="box-border max-sm:w-full"><a href={release.url} target="_blank" rel="noopener noreferrer">{updateLabel}</a></Button>}
          </div>
        </footer>}>
        <p className="min-w-0 text-sm text-muted-foreground">{t("当前版本", 'Current version')} {release.current} {t('· 下载后请手动安装。', '· Install manually after downloading.')}</p>
        <CleanMarkdown release className="clean-selectable clean-update-notes min-w-0 text-sm leading-6" content={release.notes || t('此版本暂无更新说明。', 'No release notes available.')} />
      </CleanDialog>}</AnimatePresence>
      {guide && <PlatformGuide request={guide} health={health} close={() => setGuide(null)} />}
      {manualSource && <CleanDialog title={t("未能打开系统默认浏览器", 'Could not open your default browser')} compact onClose={() => setManualSource(undefined)}>
        <Button asChild variant="outline"><a href={manualSource} target="_blank" rel="noopener noreferrer">{t("在当前浏览器打开原链接 ↗", 'Open link in this browser ↗')}</a></Button>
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
      {createPortal(<section className="clean-notices" aria-label={t("通知", 'Notifications')}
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
        {notice && <HaloPolishedNotification title={localizedMessage(notice.message)} messageKey={String(notice.id)}
          politeness={notice.kind === 'error' ? 'alert' : 'status'}
          rimVariant={notice.kind === 'error' ? 'destructive' : notice.kind === 'success' ? 'success' : 'default'}
          onDismiss={dismissNotice} />}
      </section>, noticeHost ?? document.body)}
    </div></DialogNoticeHost.Provider>
    </BeamPaletteContext.Provider>
  </MotionConfig>;
}
