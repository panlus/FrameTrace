import { discoveryMessage, localizedMessage, msg, plural, t, uiError, videoTitle } from './i18n';
import { ArrowRight, ChevronRight, FileText, Film, Link2, NotebookText, Scissors, Search, Sparkles } from 'lucide-react';
import { motion } from 'motion/react';
import { sortBookmarks } from '../librarySort';
import { cardThumbnail } from '../thumbnails';
import { taskForUrl } from '../taskPresentation';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ApiError, api, isAbort, safeExternalUrl } from '../api';
import { mergeDiscoveredBookmark, youtubePreview } from '../metadata';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { BrandMark } from '../components/BrandMark';
import type { Bookmark, DiscoverResponse, DownloadTask, Folder, CleanNotify, ReportSummary, VideoItem, View } from '../types';
import { CleanCard, needsDouyinGuide, type CardActions } from './CleanCard';
import { BeamHover, HaloButton, MediaCard, SearchField, providers } from './CleanControls';
import { formatLocalShortTime } from './formatTime';
import { guideSource, isNoteShort } from './PlatformGuide';
import { SupportedPlatformStrip } from './PlatformIcons';
import { cleanModelName } from './reportGrouping';

function templateBadgeLabel(value?: string | null): string {
  switch (value) {
    case 'visual': return t('视觉影像', 'Visuals');
    case 'tutorial': return t('技术管线', 'Workflow');
    case 'interview': return t('访谈观点', 'Interview');
    case 'research':
    case 'auto':
    default: return t('深度研究', 'Research');
  }
}

const linkHint = '请粘贴视频链接或含链接的分享文案。查找本地资料请按 Ctrl + K。';


function discoveryError(error: string) {
  if (error === linkHint) return t(linkHint, 'Paste a video link or share text. Press Ctrl + K to search your library.');
  if (error === 'request_failed') return t('暂时无法连接本地服务，请稍后重试。', 'Could not reach FrameTrace. Try again in a moment.');
  const translated = localizedMessage(error);
  return t(error, translated !== error ? translated : 'Check the link and paste the full URL of a supported video or post.');
}

function CompactThumb({
  sources,
  kind = 'video',
  className = 'h-12 w-16',
}: {
  sources: (string | null | undefined)[];
  kind?: 'video' | 'report';
  className?: string;
}) {
  const candidates = sources.filter((src): src is string => Boolean(src));
  const signature = candidates.join('|');
  const [index, setIndex] = useState(0);
  useEffect(() => { setIndex(0); }, [signature]);
  const activeSrc = candidates[index];
  if (!activeSrc) {
    return <span aria-hidden="true" className={`clean-recent-thumb-empty ${className} shrink-0 rounded`}>
      {kind === 'report' ? <NotebookText size={15} /> : <Film size={16} />}
    </span>;
  }
  return <img
    key={activeSrc}
    className={`clean-card-cover-img ${className} shrink-0 rounded object-cover`}
    src={activeSrc}
    alt=""
    loading="lazy"
    referrerPolicy="no-referrer"
    onError={() => setIndex(current => current + 1)}
  />;
}

function workflowSteps() { return [
  {
    step: '01',
    key: 'capture',
    icon: Link2,
    title: t('粘贴链接并收藏', 'Bookmark a video'),
    body: t('粘贴视频链接或含链接的分享文案，点击「解析链接」查看信息，再点「收藏」。', 'Paste a video link or share text, click “Resolve link”, then choose “Bookmark”.'),
  },
  {
    step: '02',
    key: 'library',
    icon: Scissors,
    title: t('下载与本地切帧', 'Download and extract frames'),
    body: t('在资料库下载原片，由本机 GPU 自动完成镜头切分、关键帧抽样与语音歌词转录。', 'Download the original in Library. Your computer detects shots, extracts keyframes and transcribes speech or lyrics.'),
  },
  {
    step: '03',
    key: 'reports',
    icon: Sparkles,
    title: t('AI 深度图文拆解', 'Analyze with AI'),
    body: t('调用已配置模型结合关键帧与联网背景检索，生成可多版本对比的结构化研究报告。', 'Combine keyframes and web research to generate illustrated reports and compare versions.'),
  },
  {
    step: '04',
    key: 'search',
    icon: FileText,
    title: t('全库检索与论文导出', 'Search and export'),
    body: t('按 Ctrl + K 穿透检索收藏、章节与转录时间码，导出离线 .zip 图文包或论文级 .pdf。', 'Press Ctrl + K to search bookmarks, chapters and transcripts. Export a ZIP with images or a PDF.'),
  },
] as const; }

export function CleanDiscover({
  active,
  openBookmark,
  onNavigate,
  onOpenReport,
  onOpenSearch,
  reportsRevision,
  bookmarks,
  folders,
  tasks,
  actions,
  replaceItem,
  notify,
}: {
  active: boolean;
  openBookmark: (item: Bookmark) => void;
  onNavigate: (view: View) => void;
  onOpenReport: (reportId: string) => void;
  onOpenSearch: () => void;
  reportsRevision: number;
  bookmarks: Bookmark[];
  folders: Folder[];
  tasks: DownloadTask[];
  actions: CardActions;
  replaceItem: (item: Bookmark) => void;
  notify: CleanNotify;
}) {
  const [query, setQuery] = useState('');
  const [lookup, setResult] = useState<(DiscoverResponse & { youtubeCheckAt?: string | null }) | null>(null);
  // Library stays mounted alongside Discover and may have resolved the same card.
  const recovered = lookup?.error_code === 'youtube_bot_check' && lookup.youtubeCheckAt !== undefined
    && bookmarks.find(item => item.url === lookup.items[0]?.url && item.verified
      && item.metadata_resolved_at !== lookup.youtubeCheckAt);
  const result: DiscoverResponse | null = recovered
    ? { ...lookup, status: 'resolved', items: [recovered], error_code: undefined,
        message: '已获取视频信息。', can_download: actions.downloadSources?.includes('youtube') }
    : lookup;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState<string[]>([]);
  const [recentReports, setRecentReports] = useState<ReportSummary[]>([]);
  const pending = useRef(new Set<string>());
  const request = useRef<AbortController | null>(null);
  const form = useRef<HTMLFormElement>(null);

  useEffect(() => () => request.current?.abort(), []);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    void api.reports({}, controller.signal)
      .then(res => {
        if (!controller.signal.aborted) setRecentReports(res.reports);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [active, reportsRevision, bookmarks.length]);

  function resetSearch() {
    request.current?.abort();
    setBusy(false);
    setResult(null);
    setError('');
  }

  function returnToExplore() {
    resetSearch();
    setQuery('');
    form.current?.querySelector('input')?.focus();
  }

  async function search(term = query) {
    if (!term.trim()) {
      form.current?.querySelector('input')?.focus({ preventScroll: true });
      return;
    }
    if (!/https?:\/\//i.test(term)) {
      resetSearch();
      setError(linkHint);
      form.current?.querySelector('input')?.focus({ preventScroll: true });
      return;
    }
    setError('');
    const previous = term === query && result?.status === 'unverified' && result.items[0]?.source === 'youtube'
      ? result.items[0] : undefined;
    const savedId = previous && (bookmarks.find(bookmark => bookmark.url === previous.url)?.id ?? previous.bookmark_id);
    if (previous && savedId) return save(previous, savedId);
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setQuery(term);
    setBusy(true);
    if (!previous) setResult(null);
    try {
      const response = await api.discover(term.trim(), 'youtube', controller.signal);
      if (controller.signal.aborted) return;
      const next = response.items[0];
      const saved = response.error_code === 'youtube_bot_check' && bookmarks.find(item => item.url === next?.url);
      const outcome = saved ? { ...response, youtubeCheckAt: saved.metadata_resolved_at ?? null } : response;
      if (previous && response.status === 'unverified' && next?.url === previous.url) {
        const preview = youtubePreview(next, previous);
        const status = previous.metadata_status === 'partial' ? 'partial' : next.metadata_status;
        setResult({ ...outcome, items: [{ ...next, ...preview, metadata_status: status }] });
      } else setResult(outcome);
    } catch (reason) {
      if (!isAbort(reason) && !controller.signal.aborted) {
        setError(reason instanceof ApiError && reason.code === 'invalid_input' ? reason.message : 'request_failed');
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function save(item: VideoItem, resolveId?: number) {
    if (pending.current.has(item.url)) return;
    pending.current.add(item.url);
    setSaving([...pending.current]);
    try {
      const response = resolveId ? await api.resolveBookmark(resolveId) : await api.saveBookmark(item);
      setResult(old => old ? {
        ...old,
        ...(old.error_code === 'youtube_bot_check' && old.items[0]?.url === item.url
          ? { youtubeCheckAt: response.item.metadata_resolved_at ?? null } : {}),
        ...(resolveId && old.items.some(current => current.url === item.url)
          ? { status: 'resolved' as const, message: '已获取视频信息。', error_code: undefined,
              ...('discovery' in response ? response.discovery : {}) } : {}),
        items: old.items.map(current => {
          if (current.url !== item.url) return current;
          const merged = mergeDiscoveredBookmark(current, response.item);
          if ('missing_fields' in response) merged.missing_fields = response.missing_fields;
          return merged;
        }),
      } : old);
      replaceItem(response.item);
      notify(msg('收藏已同步；笔记、标签和收藏夹保留。', 'Bookmark synced. Notes, tags and folder preserved.'), 'success');
    } catch (reason) {
      if (resolveId && reason instanceof ApiError && reason.discovery) {
        const verdict = reason.discovery;
        if (reason.item?.id === resolveId && reason.item.url === item.url) replaceItem(reason.item);
        setResult(old => old && old.items.some(current => current.url === item.url)
          ? { ...old, ...verdict, youtubeCheckAt: reason.item?.metadata_resolved_at ?? null,
              items: verdict.status === 'unavailable' ? [] : old.items }
          : old);
      }
      notify(uiError(reason), 'error');
    } finally {
      pending.current.delete(item.url);
      setSaving([...pending.current]);
    }
  }

  const douyinItem = result?.status === 'unverified' && result.items[0]?.source === 'douyin' ? result.items[0] : null;
  function retryDouyin() {
    if (!douyinItem) return;
    const id = bookmarks.find(bookmark => bookmark.url === douyinItem.url)?.id ?? douyinItem.bookmark_id;
    if (id) void save(douyinItem, id);
    else void search(douyinItem.url);
  }

  const external = result?.status === 'resolved' || result?.status === 'unverified' || result?.status === 'unavailable' ? safeExternalUrl(result.external_url) : undefined;
  const exploring = active && !busy && !error && !result;
  const sortedBookmarks = useMemo(() => sortBookmarks(bookmarks, 'newest'), [bookmarks]);
  const recent = useMemo(() => (exploring ? sortedBookmarks.slice(0, 3) : []), [exploring, sortedBookmarks]);
  const downloadedCount = useMemo(
    () => bookmarks.filter(item => Boolean(item.downloaded || item.download?.status === 'completed')).length,
    [bookmarks],
  );
  // Prefer downloaded-unanalyzed videos that aren't already duplicated in the "最近收藏" row.
  const readyToAnalyze = useMemo(() => {
    if (!exploring) return [];
    const recentIds = new Set(recent.map(item => item.id));
    const candidates = sortedBookmarks.filter(
      item => Boolean(item.downloaded || item.download?.status === 'completed') && (item.report_count ?? 0) === 0,
    );
    const distinct = candidates.filter(item => !recentIds.has(item.id));
    const overlap = candidates.filter(item => recentIds.has(item.id));
    return [...distinct, ...overlap].slice(0, 3);
  }, [exploring, sortedBookmarks, recent]);

  // Deduplicate recent reports by bookmark_id so multi-version reports of the same video never duplicate side-by-side.
  const topReports = useMemo(() => {
    if (!exploring) return [];
    const counts = new Map<number, number>();
    for (const item of recentReports) {
      counts.set(item.bookmark_id, (counts.get(item.bookmark_id) ?? 0) + 1);
    }
    const seen = new Set<number>();
    const unique: { report: ReportSummary; versionCount: number }[] = [];
    for (const item of recentReports) {
      if (seen.has(item.bookmark_id)) continue;
      seen.add(item.bookmark_id);
      unique.push({ report: item, versionCount: counts.get(item.bookmark_id) ?? 1 });
      if (unique.length >= 4) break;
    }
    return unique;
  }, [exploring, recentReports]);

  const bookmarkMap = useMemo(() => new Map(bookmarks.map(item => [item.id, item])), [bookmarks]);
  const platform = guideSource(query);
  const checkingDouyin = busy && platform === 'douyin';
  const shortNote = result?.status === 'unverified' && result.items[0]?.source === 'xiaohongshu' && isNoteShort(result.items[0].url);
  const youtubeBotCheck = result?.error_code === 'youtube_bot_check';
  const failedSource = youtubeBotCheck ? undefined : result?.status === 'unverified' ? result.items[0]?.source
    : result?.error_code === 'login_required' ? platform : undefined;

  function bookmarkThumbSources(item: Bookmark): (string | null | undefined)[] {
    const isDownloaded = Boolean(item.downloaded || item.download?.status === 'completed');
    return [
      cardThumbnail(item),
      item.thumbnail_url,
      isDownloaded ? `/api/library/${item.id}/thumbnail/local` : undefined,
    ];
  }

  function handleStepClick(stepKey: ReturnType<typeof workflowSteps>[number]['key']) {
    if (stepKey === 'capture') {
      const input = form.current?.querySelector('input');
      input?.focus();
      input?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    } else if (stepKey === 'library') {
      onNavigate('library');
    } else if (stepKey === 'reports') {
      onNavigate('reports');
    } else {
      onOpenSearch();
    }
  }

  return <section className="clean-page clean-discover-page" aria-label={t("发现", 'Discover')}>
    <header className="clean-heading clean-home-hero-head">
      <div className="clean-home-brand-title">
        <BrandMark />
        <h1>
          <span className="clean-brand-accent">{t("发现", 'Discover')}</span>
          <span>{t("视频", '\u00a0videos')}</span>
        </h1>
      </div>
    </header>
    <BeamHover inline={false} radius={12} mono alwaysActive restingStrength={0.62} engagedStrength={0.86} duration={5.8}>
      <div className="clean-tool-panel clean-discover-panel">
        <div className="clean-discover-workbench">
          <div className="clean-discover-left">
            <form ref={form} className="clean-discover-form" onSubmit={event => { event.preventDefault(); void search(); }}>
              <SearchField
                shellClassName="clean-capture-field min-w-0 flex-1"
                monoBeam
                alwaysActiveBeam
                restingStrength={0.92}
                engagedStrength={1}
                beamDuration={3.8}
                aria-label={t("视频链接或分享文案", 'Video link or share text')}
                placeholder={t("粘贴视频链接或含链接的分享文案…", 'Paste a video link or share text…')}
                value={query}
                onChange={event => {
                  setQuery(event.target.value);
                  if (busy || error || result) resetSearch();
                }}
                onClear={returnToExplore}
              />
              <HaloButton type="submit" className="clean-capture-cta" isLoading={busy}>
                {t("解析链接", 'Resolve link')}
              </HaloButton>
              {busy && <BeamHover><Button className="clean-control rounded-lg" type="button" variant="outline" onClick={() => resetSearch()}>{t("取消解析", 'Cancel')}</Button></BeamHover>}
            </form>
            {checkingDouyin && <p className="m-0 text-sm" role="status">{t("正在获取抖音公开作品信息…", 'Fetching public Douyin details…')}</p>}
            <div className="clean-capture-platforms">
              <Button type="button" variant="ghost" size="sm" className="px-1 text-xs"
                onClick={() => actions.platformHelp?.({ source: platform })}>{t("支持的平台与设置", 'Platforms & settings')}</Button>
              <span className="clean-capture-platforms-label">{t("可识别链接", 'Supported links')}</span>
              <SupportedPlatformStrip />
            </div>
          </div>
          <aside className="clean-discover-aside" aria-label={t("资料库概览", 'Library overview')}>
            <div className="clean-home-stats">
              <button type="button" className="clean-home-stat" onClick={() => onNavigate('library')}>
                <strong className="tabular-nums">{bookmarks.length}</strong>
                <span>{t("收藏视频", 'Bookmarks')}</span>
              </button>
              <button type="button" className="clean-home-stat" onClick={() => onNavigate('library')}>
                <strong className="tabular-nums">{downloadedCount}</strong>
                <span>{t("已下载", 'Downloaded')}</span>
              </button>
              <button type="button" className="clean-home-stat" onClick={() => onNavigate('reports')}>
                <strong className="tabular-nums">{recentReports.length}</strong>
                <span>{t("研究报告", 'Reports')}</span>
              </button>
            </div>
            <div className="clean-home-aside-foot">
              <span className="text-xs text-muted-foreground">
                {t("全库支持", 'Press')} <strong className="font-medium text-primary">Ctrl + K</strong> {t("穿透正文与转录检索", 'to search reports and transcripts')}
              </span>
              <BeamHover radius={8}>
                <Button type="button" variant="outline" size="xs" className="rounded-lg px-2.5" onClick={onOpenSearch}>
                  <Search aria-hidden="true" size={13} className="text-primary" />{t("全库检索", 'Search')}
                </Button>
              </BeamHover>
            </div>
          </aside>
        </div>
      </div>
    </BeamHover>

    {exploring && <>
      {recent.length > 0 && <section aria-labelledby="recent-title" className="grid gap-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="recent-title" className="m-0 text-base font-semibold">{t("最近收藏", 'Recent bookmarks')}</h2>
          <Button type="button" variant="ghost" size="xs" className="rounded-md text-muted-foreground" onClick={() => onNavigate('library')}>
            {t("进入资料库", 'Open library')} <span className="text-primary tabular-nums">({bookmarks.length})</span><ArrowRight aria-hidden="true" size={13} className="text-primary" />
          </Button>
        </div>
        <div className="grid min-w-0 gap-2.5 lg:grid-cols-3">
          {recent.map(item => <BeamHover key={item.id} inline={false} radius={12}><Button type="button" variant="outline"
            className="h-auto w-full min-w-0 justify-start gap-3 rounded-xl bg-card p-2 text-left dark:border-border dark:bg-card" onClick={() => openBookmark(item)}>
            <CompactThumb sources={bookmarkThumbSources(item)} />
            <span className="grid min-w-0 flex-1 gap-0.5">
              <span className="truncate text-sm font-medium">{videoTitle(item)}</span>
              <span className="truncate text-xs font-normal text-muted-foreground">
                {providers.find(p => p.value === item.source)?.label ?? item.source}{item.author && ` · ${item.author}`}
              </span>
            </span>
            <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
          </Button></BeamHover>)}
        </div>
      </section>}

      {topReports.length > 0 && <section aria-labelledby="home-reports-title" className="grid gap-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="home-reports-title" className="m-0 text-base font-semibold">{t("最近研究报告", 'Recent reports')}</h2>
          <Button type="button" variant="ghost" size="xs" className="rounded-md text-muted-foreground" onClick={() => onNavigate('reports')}>
            {t("查看全部报告", 'All reports')} <span className="text-primary tabular-nums">({recentReports.length})</span><ArrowRight aria-hidden="true" size={13} className="text-primary" />
          </Button>
        </div>
        <div className="grid min-w-0 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {topReports.map(({ report: item, versionCount }, index) => {
            const linked = bookmarkMap.get(item.bookmark_id);
            const thumbSources = [
              ...(linked ? bookmarkThumbSources(linked) : [`/api/library/${item.bookmark_id}/thumbnail`]),
              item.cover_keyframe_url,
            ];
            return <motion.div
              key={item.id}
              className="min-w-0"
              initial={{ opacity: 0, y: 5 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: .2, delay: index * .025 }}
            >
              <MediaCard aria-label={item.title}>
                <button
                  type="button"
                  className="clean-home-report-compact"
                  onClick={() => onOpenReport(`r-${item.id}`)}
                >
                  <div className="clean-home-report-compact-head">
                    <CompactThumb sources={thumbSources} kind="report" className="h-10 w-16" />
                    <div className="grid min-w-0 flex-1 gap-1">
                      <div className="flex flex-wrap items-center gap-1">
                        <Badge variant="secondary" className="px-1.5 py-0 text-xs">{templateBadgeLabel(item.template)}</Badge>
                        {versionCount > 1 && <Badge variant="outline" className="clean-badge-ai px-1.5 py-0 text-xs tabular-nums">{t(`共 ${versionCount} 版`, `${versionCount} ${plural(versionCount, 'version')}`)}</Badge>}
                      </div>
                      <span className="truncate text-xs text-muted-foreground tabular-nums">
                        {cleanModelName(item.model) || item.provider_name} · {formatLocalShortTime(item.created_at)}
                      </span>
                    </div>
                  </div>
                  <strong className="line-clamp-2 text-sm font-semibold leading-snug text-foreground">{item.title}</strong>
                  {item.abstract && <p className="m-0 line-clamp-2 text-xs leading-5 text-muted-foreground">{item.abstract}</p>}
                </button>
              </MediaCard>
            </motion.div>;
          })}
        </div>
      </section>}

      {readyToAnalyze.length > 0 && <section aria-labelledby="home-pending-title" className="grid gap-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="home-pending-title" className="m-0 text-base font-semibold">{t("已下载 · 待深度分析", 'Ready for analysis')}</h2>
          <span className="text-xs text-muted-foreground">{t("本地片源已就绪，点击右侧按钮直接发起 AI 拆解", 'Start an AI analysis from your downloaded files')}</span>
        </div>
        <div className="grid min-w-0 gap-2.5 lg:grid-cols-3">
          {readyToAnalyze.map(item => <div key={item.id} className="clean-home-queue-row">
            <button type="button" className="clean-home-queue-main" onClick={() => openBookmark(item)}>
              <CompactThumb sources={bookmarkThumbSources(item)} />
              <span className="grid min-w-0 flex-1 gap-0.5 text-left">
                <span className="truncate text-sm font-medium text-foreground">{videoTitle(item)}</span>
                <span className="truncate text-xs text-muted-foreground">
                  {providers.find(p => p.value === item.source)?.label ?? item.source}{item.author && ` · ${item.author}`}
                </span>
              </span>
            </button>
            <BeamHover radius={8}>
              <Button type="button" variant="secondary" size="xs" className="h-8 shrink-0 rounded-lg px-2.5" onClick={() => actions.analyze(item)}>
                <Sparkles aria-hidden="true" size={13} className="text-primary" />{t("分析", 'Analyze')}
              </Button>
            </BeamHover>
          </div>)}
        </div>
      </section>}

      <section aria-labelledby="workflow-guide-title" className="grid gap-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="workflow-guide-title" className="m-0 text-base font-semibold">{t("核心使用流程", 'How it works')}</h2>
          <span className="text-xs text-muted-foreground">{t("点击任意环节快速进入对应工作区", 'Choose a step to get started')}</span>
        </div>
        <div className="grid min-w-0 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {workflowSteps().map(({ step, key, icon: Icon, title, body }) => <BeamHover key={key} inline={false} radius={12}>
            <button type="button" className="clean-workflow-card" onClick={() => handleStepClick(key)}>
              <div className="clean-workflow-head">
                <span className="clean-workflow-icon" aria-hidden="true"><Icon size={16} /></span>
                <span className="clean-workflow-step">{step}</span>
              </div>
              <strong className="text-sm font-semibold text-foreground">{title}</strong>
              <p className="m-0 text-xs leading-5 text-muted-foreground">{body}</p>
            </button>
          </BeamHover>)}
        </div>
      </section>
    </>}

    {(error || result) && <div className="flex flex-wrap items-center gap-3">
      <p className="m-0 text-sm" role={error || result?.status === 'unavailable' || result?.status === 'error' ? 'alert' : 'status'}>
        {shortNote ? t('这条小红书短链未能解析，可先点「收藏」。用浏览器打开，复制跳转后的完整笔记链接再试。', 'This RedNote short link could not be resolved. Bookmark it or open the link and paste the full post URL.') : error ? discoveryError(error) : result && discoveryMessage(result)} {external && <a className="whitespace-nowrap" data-ft-original href={external} target="_blank" rel="noopener noreferrer">{shortNote ? t('打开原链接', 'Open link') : t('在原平台查看', 'View original')} ↗</a>}
      </p>
      {failedSource && <Button type="button" variant={needsDouyinGuide(result?.error_code) ? 'default' : 'outline'}
        onClick={() => actions.platformHelp?.({ source: failedSource, url: douyinItem?.url, code: result?.error_code ?? 'failed',
          operation: '解析', retry: shortNote ? undefined : douyinItem ? retryDouyin : () => void search() })}>
        {needsDouyinGuide(result?.error_code) ? t('验证与重试', 'Verify and retry') : t('查看平台设置', 'Platform settings')}</Button>}
      {shortNote && <Button type="button" variant="secondary" onClick={() => form.current?.querySelector('input')?.select()}>{t("选中原链接", 'Select link')}</Button>}
      {douyinItem && !needsDouyinGuide(result?.error_code) && <Button type="button" disabled={saving.includes(douyinItem.url)} onClick={retryDouyin}>{t("重试解析", 'Retry')}</Button>}
      {(error === 'request_failed' || result?.status === 'error' || (result?.status === 'unverified' && !shortNote && !douyinItem)) && <BeamHover><Button className="clean-control rounded-lg" type="button" variant="secondary" disabled={busy || saving.includes(result?.items[0]?.url ?? '')} onClick={() => void search()}>{t("重试", 'Retry')}</Button></BeamHover>}
      <BeamHover><Button className="clean-control rounded-lg" type="button" variant="outline" onClick={returnToExplore}>{t("返回首页", 'Back to Discover')}</Button></BeamHover>
    </div>}

    <div aria-busy={busy} className="clean-media-grid grid min-w-0 gap-4">{result?.items.map(item => {
      const saved = bookmarks.find(bookmark => bookmark.url === item.url);
      const video = saved ? mergeDiscoveredBookmark(item, saved) : item;
      const id = saved?.id ?? item.bookmark_id ?? item.id;
      return <CleanCard key={item.url} item={video} shortNote={shortNote} youtubeBotCheck={youtubeBotCheck} downloadAllowed={result.can_download} folders={folders} task={taskForUrl(tasks, item.url)} actions={actions} busy={busy || saving.includes(item.url)} onSave={() => void save(item, item.source === 'douyin' && !item.verified ? id : undefined)} onResolve={id ? () => void save(item, id) : undefined} />;
    })}</div>
  </section>;
}
