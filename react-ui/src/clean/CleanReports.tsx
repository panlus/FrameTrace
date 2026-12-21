import { AnimatePresence } from 'motion/react';
import { DropdownMenu } from 'radix-ui';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, Check, ChevronDown, Download, ExternalLink, FileArchive, FileDown, FileText, Layers, LayoutGrid, List, LocateFixed, MoreHorizontal, NotebookText, Plus, Printer, SlidersHorizontal, Sparkles, Trash2 } from 'lucide-react';
import { api, errorMessage, isAbort, safeExternalUrl } from '../api';
import Stack from '../vendor/react-bits/Stack/Stack';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { Card } from '../components/ui/card';
import { Separator } from '../components/ui/separator';
import { BeamHover, Choice, CleanDialog, HaloButton, MediaCard, SearchField, SegmentedStrip } from './CleanControls';
import { FolderIdentity } from './FolderIdentity';
import { CleanMarkdown } from './CleanMarkdown';
import { formatLocalFullTime, formatLocalShortTime, timecode } from './formatTime';
import { exportReportFile } from './reportExport';
import { interleaveChapterFigures } from './reportFigures';
import { buildReportGroups, cleanModelName, computeVersionMap, matchesReportQuery, type VideoReportGroup, type ReportsViewMode } from './reportGrouping';
import type {
  Bookmark, Folder, Notify, ReaderEmphasis, ReaderFontSize,
  ReportDetail, ReportExportFormat, ReportFocusTarget, ReportSummary, TranscriptDetail,
} from '../types';

const READER_SIZE_KEY = 'ft_reader_size';
const READER_EMPHASIS_KEY = 'ft_reader_emphasis';
const REPORTS_VIEW_MODE_KEY = 'ft_reports_view_mode';
const REPORTS_LAYOUT_KEY = 'ft_reports_layout';
type ReportsLayoutMode = 'grid' | 'list';

function loadReaderSize(): ReaderFontSize {
  try {
    const stored = window.localStorage.getItem(READER_SIZE_KEY);
    if (stored === 'sm' || stored === 'md' || stored === 'lg') return stored;
  } catch { /* ignore storage restrictions */ }
  return 'md';
}

function loadReaderEmphasis(): ReaderEmphasis {
  try {
    const stored = window.localStorage.getItem(READER_EMPHASIS_KEY);
    if (stored === 'contrast' || stored === 'accent') return stored;
  } catch { /* ignore storage restrictions */ }
  return 'contrast';
}

function loadReportsViewMode(): ReportsViewMode {
  try {
    const stored = window.localStorage.getItem(REPORTS_VIEW_MODE_KEY);
    if (stored === 'grouped' || stored === 'flat') return stored;
  } catch { /* ignore storage restrictions */ }
  return 'grouped';
}

function loadReportsLayout(): ReportsLayoutMode {
  try {
    const stored = window.localStorage.getItem(REPORTS_LAYOUT_KEY);
    if (stored === 'grid' || stored === 'list') return stored;
  } catch { /* ignore storage restrictions */ }
  return 'grid';
}

function parseRealReportId(selected: string | null): number | null {
  if (!selected) return null;
  const match = /^r-([1-9][0-9]*)$/.exec(selected);
  return match ? Number(match[1]) : null;
}

function formatDuration(seconds?: number | null): string {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return '—';
  const total = Math.round(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h > 0
    ? `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
    : `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function templateBadgeLabel(template?: string): string {
  switch (template) {
    case 'tutorial': return '技术管线';
    case 'interview': return '访谈观点';
    case 'visual': return '视觉影像';
    default: return '深度研究';
  }
}

function reasoningEffortLabel(effort?: string | null, thinkingEnabled?: boolean): string | null {
  switch ((effort || '').trim().toLowerCase()) {
    case 'off': return '关闭';
    case 'low': return '轻量 (low)';
    case 'medium': return '标准 (medium)';
    case 'high': return '深度 (high)';
    case 'xhigh': return '极致 (xhigh)';
    default: return thinkingEnabled ? '已开启' : null;
  }
}

function formatTokenCount(n: number): string {
  return n.toLocaleString('zh-CN');
}

function formatUsageSummary(usage?: Record<string, unknown> | null): string | null {
  if (!usage || typeof usage !== 'object') return null;
  const num = (key: string) => {
    const val = usage[key];
    return typeof val === 'number' && Number.isSafeInteger(val) && val > 0 ? val : 0;
  };
  const prompt = num('prompt_tokens');
  const completion = num('completion_tokens');
  const total = num('total_tokens');
  const reasoning = num('reasoning_tokens');
  const parts: string[] = [];
  if (total > 0) parts.push(`总计 ${formatTokenCount(total)}`);
  if (prompt > 0) parts.push(`输入 ${formatTokenCount(prompt)}`);
  if (completion > 0) parts.push(`输出 ${formatTokenCount(completion)}`);
  if (reasoning > 0) {
    const note = usage.reasoning_in_output === true ? '已计入输出'
      : usage.reasoning_in_output === false ? '未计入输出' : '计入口径未注明';
    parts.push(`思考 ${formatTokenCount(reasoning)}（${note}）`);
  }
  return parts.length > 0 ? parts.join(' · ') : null;
}

function ReaderPrefsBar({
  size,
  emphasis,
  onSizeChange,
  onEmphasisChange,
}: {
  size: ReaderFontSize;
  emphasis: ReaderEmphasis;
  onSizeChange: (next: ReaderFontSize) => void;
  onEmphasisChange: (next: ReaderEmphasis) => void;
}) {
  const [compactOpen, setCompactOpen] = useState(false);
  const sizeLabel = size === 'sm' ? '小' : size === 'lg' ? '大' : '中';
  const emphasisLabel = emphasis === 'accent' ? '主题色' : '高亮白';
  return <div className="clean-outline-prefs" role="group" aria-label="阅读排版选项">
    <div className="hidden lg:flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
      <SlidersHorizontal aria-hidden="true" size={13} />
      <span>阅读排版</span>
    </div>
    <Button type="button" variant="outline" size="sm" className="clean-control justify-between rounded-lg lg:hidden"
      aria-expanded={compactOpen} onClick={() => setCompactOpen(open => !open)}>
      <span className="flex items-center gap-1.5"><SlidersHorizontal aria-hidden="true" size={14} />阅读排版</span>
      <span className="text-xs text-muted-foreground">{sizeLabel} · {emphasisLabel}</span>
    </Button>
    <div className="clean-outline-prefs-body" data-open={compactOpen ? 'true' : undefined}>
      <div className="clean-reader-pref-row">
        <span className="clean-reader-prefs-label">字号</span>
        <SegmentedStrip
          ariaLabel="正文字号"
          fullWidth
          value={size}
          onValueChange={next => onSizeChange(next as ReaderFontSize)}
          items={[
            { value: 'sm', label: '小' },
            { value: 'md', label: '中' },
            { value: 'lg', label: '大' },
          ]}
        />
      </div>
      <div className="clean-reader-pref-row">
        <span className="clean-reader-prefs-label">重点</span>
        <SegmentedStrip
          ariaLabel="重点强调颜色"
          fullWidth
          value={emphasis}
          onValueChange={next => onEmphasisChange(next as ReaderEmphasis)}
          items={[
            { value: 'contrast', label: '高亮白' },
            { value: 'accent', label: '主题色' },
          ]}
        />
      </div>
    </div>
  </div>;
}

function ChapterFigureGroup({
  title,
  frames,
}: {
  title: string;
  frames: { kf: ReportDetail['chapters'][number]['keyframes'][number]; figureNo: number }[];
}) {
  if (frames.length === 0) return null;
  if (frames.length === 1) {
    const { kf, figureNo } = frames[0];
    return <figure>
      <img src={kf.url} alt={`${title} 图 ${figureNo}（${timecode(Math.round(kf.timestamp_seconds))}）`} width={kf.width || 960} height={kf.height || 540} loading="lazy" className="h-auto w-full rounded-lg" />
      <figcaption className="clean-figure-label"><strong>图 {figureNo}</strong><span>{timecode(Math.round(kf.timestamp_seconds))}</span></figcaption>
    </figure>;
  }
  return <figure>
    <div className="grid gap-3 sm:grid-cols-2">
      {frames.map(({ kf, figureNo }) => <div key={kf.id} className="grid gap-1">
        <img src={kf.url} alt={`${title} 图 ${figureNo}（${timecode(Math.round(kf.timestamp_seconds))}）`} width={kf.width || 960} height={kf.height || 540} loading="lazy" className="h-auto w-full rounded-lg" />
        <span className="clean-figure-label"><strong>图 {figureNo}</strong><span>{timecode(Math.round(kf.timestamp_seconds))}</span></span>
      </div>)}
    </div>
  </figure>;
}

function ReportCardCover({
  bookmarkId,
  fallbackUrl,
  title,
}: {
  bookmarkId: number;
  fallbackUrl: string | null;
  title: string;
}) {
  const originalUrl = fallbackUrl || `/api/library/${bookmarkId}/thumbnail`;
  const [src, setSrc] = useState<string | null>(originalUrl);
  useEffect(() => { setSrc(originalUrl); }, [originalUrl]);
  if (!src) {
    return <span className="flex h-full w-full items-center justify-center text-xs text-muted-foreground">暂无封面</span>;
  }
  return <img
    src={src}
    alt={title}
    width="480"
    height="270"
    loading="lazy"
    referrerPolicy="no-referrer"
    className="h-full w-full object-cover"
    onError={() => {
      if (src === fallbackUrl) setSrc(`/api/library/${bookmarkId}/thumbnail`);
      else setSrc(null);
    }}
  />;
}

function ReportDeckCard({
  versions,
  defaultReportId,
  layout,
  linkedBookmark,
  folder,
  onSelect,
  onLocateBookmark,
  onAnalyze,
  onDelete,
}: {
  versions: VideoReportGroup['versions'];
  defaultReportId: number;
  layout: ReportsLayoutMode;
  linkedBookmark?: Bookmark;
  folder?: Folder;
  onSelect: (id: string) => void;
  onLocateBookmark?: (bookmarkId: number) => void;
  onAnalyze?: (bookmark: Bookmark) => void;
  onDelete: (target: { id: number; title: string; fromReader: boolean }) => void;
}) {
  const ordered = useMemo(() => {
    const idx = versions.findIndex(v => v.report.id === defaultReportId);
    if (idx <= 0) return versions;
    return [versions[idx], ...versions.slice(0, idx), ...versions.slice(idx + 1)];
  }, [versions, defaultReportId]);
  const [topIdx, setTopIdx] = useState(0);
  const stackKey = `${ordered[0]?.report.bookmark_id ?? 0}-${defaultReportId}-${ordered.length}`;
  useEffect(() => { setTopIdx(0); }, [stackKey]);
  const current = ordered[topIdx] ?? ordered[0];
  const item = current.report;
  const isStacked = ordered.length > 1;
  const cleanModel = cleanModelName(item.model);
  const hasWeb = Boolean(item.facts?.web_search_engine || (item.facts?.web_sources && item.facts.web_sources.length > 0));
  const durationText = formatDuration(item.facts?.duration_seconds);

  const stackNodes = useMemo(() => ordered.map(entry => {
    const modelShort = cleanModelName(entry.report.model);
    return <div key={entry.report.id} className="clean-stack-frame">
      <ReportCardCover bookmarkId={entry.report.bookmark_id} fallbackUrl={entry.report.cover_keyframe_url} title={entry.report.title} />
      <span className="clean-report-stack-pill">
        <Layers aria-hidden="true" size={12} />
        <span>V{entry.version} / 共 {entry.total} 版</span>
      </span>
      <span className="clean-report-stack-model">{modelShort}</span>
      <span className="clean-report-stack-hint">拖拽或点封面翻版</span>
      <time className="clean-timecode">{formatDuration(entry.report.facts?.duration_seconds)}</time>
    </div>;
  }), [ordered]);

  return <MediaCard
    aria-label={item.title}
    cardClassName={isStacked ? 'overflow-visible' : undefined}
    className={layout === 'list' ? 'clean-report-card-inner clean-report-card-list' : 'clean-report-card-inner'}
  >
    <div className={isStacked ? 'clean-report-stage clean-report-stage-stacked' : 'clean-report-stage'}>
      {isStacked ? <div className="clean-report-stack-box">
        <Stack
          key={stackKey}
          cards={stackNodes}
          layout="deck"
          visible={Math.min(3, ordered.length)}
          spread={0.34}
          depth={0.55}
          radius={10}
          shadow
          tilt={18}
          threshold={65}
          sendToBackOnClick
          onChange={setTopIdx}
        />
      </div> : <button type="button" className="clean-report-single-cover" onClick={() => onSelect(`r-${item.id}`)} aria-label={`阅读报告：${item.title}`}>
        <ReportCardCover bookmarkId={item.bookmark_id} fallbackUrl={item.cover_keyframe_url} title={item.title} />
        {current.total > 1 && <span className="clean-report-thumb-tag">V{current.version}</span>}
        <time className="clean-timecode">{durationText}</time>
      </button>}
    </div>
    <div className="clean-report-card-content">
      <div className="clean-meta">
        <Badge variant="outline">{templateBadgeLabel(item.template)}</Badge>
        <Badge variant="secondary">{cleanModel}</Badge>
        {item.facts?.native_video_used && <Badge variant="outline">原生音视频</Badge>}
        {hasWeb && <Badge variant="outline">联网检索</Badge>}
        {folder && <span className="clean-report-folder-chip"><FolderIdentity folder={folder} /></span>}
      </div>
      <h2 className="clean-report-card-title">
        <button type="button" className="clean-report-title-btn" onClick={() => onSelect(`r-${item.id}`)}>{item.title}</button>
      </h2>
      <p className="m-0 line-clamp-2 text-xs leading-5 text-muted-foreground">{item.abstract}</p>
      <p className="m-0 truncate text-xs text-muted-foreground tabular-nums">
        {item.bookmark_title} · {item.chapter_count} 章 · <time dateTime={item.created_at} title={formatLocalFullTime(item.created_at)}>{formatLocalShortTime(item.created_at)}</time>
      </p>
      <div className="clean-report-card-foot">
        <BeamHover inline={false} radius={8} className="min-w-0 flex-1"><Button size="xs" type="button" variant="outline" className="clean-report-ready-btn h-9 w-full rounded-lg font-medium" onClick={() => onSelect(`r-${item.id}`)}>
          <NotebookText className="size-3.5 shrink-0" />
          <span className="truncate">{isStacked ? `阅读 V${current.version}` : '阅读报告'}</span>
        </Button></BeamHover>
        <div className="clean-report-card-tools" role="group" aria-label="报告快捷操作">
          {linkedBookmark && onLocateBookmark && <BeamHover radius={8}><Button size="icon-sm" type="button" variant="outline" className="h-9 w-9 rounded-lg" aria-label={`定位原视频：${item.bookmark_title}`} title="在资料库定位原视频" onClick={() => onLocateBookmark(linkedBookmark.id)}><LocateFixed size={15} /></Button></BeamHover>}
          {linkedBookmark && onAnalyze && <BeamHover radius={8}><Button size="icon-sm" type="button" variant="outline" className="h-9 w-9 rounded-lg" aria-label={`重新分析：${item.bookmark_title}`} title="换模型重新分析" onClick={() => onAnalyze(linkedBookmark)}><Sparkles size={15} /></Button></BeamHover>}
          <Button size="icon-sm" type="button" variant="ghost" className="h-9 w-9 rounded-lg text-destructive" aria-label={`删除报告：${item.title}`} title="删除当前版本报告" onClick={() => onDelete({ id: item.id, title: item.title, fromReader: false })}><Trash2 size={15} /></Button>
        </div>
      </div>
    </div>
  </MediaCard>;
}

function reportDeletionMessage(removed: boolean, versions: number) {
  if (versions > 1) return <>仅删除这个版本，保留其余 <strong className="font-bold text-primary">{versions - 1} 份报告</strong>及其配图。</>;
  if (!removed) return <>保留<strong className="font-bold text-primary">视频收藏和可复用的分析缓存</strong>。</>;
  return <>视频已移出收藏。删除<strong className="text-destructive">最后一份报告</strong>后，将清理剩余分析数据。</>;
}

export function matchTranscriptSegment(segments: TranscriptDetail['segments'], id?: number | null, start?: number | null) {
  const byId = id != null ? segments.find(seg => seg.id === id) : undefined;
  if (byId || start == null) return byId;
  let best: (typeof segments)[number] | undefined;
  let distance = 1.5;
  for (const seg of segments) {
    const delta = Math.abs(seg.start_seconds - start);
    if (delta === 0) return seg;
    if (delta < distance) { best = seg; distance = delta; }
  }
  return best;
}

export function CleanReports({
  bookmarks,
  folders = [],
  selected,
  onSelect,
  onAnalyze,
  onLocateBookmark,
  onAdoptTag,
  onReportsChanged,
  notify,
  revision = 0,
  focusTarget = null,
  onConsumeFocus,
  exportPdfSupported = true,
}: {
  bookmarks: Bookmark[];
  folders?: Folder[];
  selected: string | null;
  onSelect: (id: string | null) => void;
  onAnalyze?: (bookmark: Bookmark) => void;
  onLocateBookmark?: (bookmarkId: number) => void;
  onAdoptTag?: (bookmark: Bookmark, tag: string) => Promise<void>;
  onReportsChanged?: () => void;
  notify?: Notify;
  revision?: number;
  focusTarget?: ReportFocusTarget | null;
  onConsumeFocus?: () => void;
  exportPdfSupported?: boolean;
}) {
  const [query, setQuery] = useState('');
  const [folderFilter, setFolderFilter] = useState('all');
  const [templateFilter, setTemplateFilter] = useState('all');
  const [modelFilter, setModelFilter] = useState('all');
  const [viewMode, setViewMode] = useState<ReportsViewMode>(loadReportsViewMode);
  const [layoutMode, setLayoutMode] = useState<ReportsLayoutMode>(loadReportsLayout);
  const chapters = useRef(new Map<string, HTMLElement>());
  const [active, setActive] = useState('');
  const [realReports, setRealReports] = useState<ReportSummary[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState('');
  const [localRev, setLocalRev] = useState(0);

  const [readerSize, setReaderSize] = useState<ReaderFontSize>(loadReaderSize);
  const [readerEmphasis, setReaderEmphasis] = useState<ReaderEmphasis>(loadReaderEmphasis);

  const realId = parseRealReportId(selected);
  const [realReport, setRealReport] = useState<ReportDetail | null>(null);
  const [realLoading, setRealLoading] = useState(false);
  const [realError, setRealError] = useState('');
  const [siblings, setSiblings] = useState<ReportSummary[]>([]);
  const [transcript, setTranscript] = useState<TranscriptDetail | null>(null);
  const [deletingTarget, setDeletingTarget] = useState<{ id: number; title: string; fromReader: boolean } | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [adoptingTag, setAdoptingTag] = useState<string | null>(null);
  const [serverMatchedIds, setServerMatchedIds] = useState<ReadonlySet<number> | null>(null);
  const reader = useRef<HTMLElement>(null);
  const [printFallback, setPrintFallback] = useState<number | null>(null);
  const [printing, setPrinting] = useState(false);
  const [exportingFormat, setExportingFormat] = useState<ReportExportFormat | null>(null);
  const [highlightedChapterId, setHighlightedChapterId] = useState<string | null>(null);
  const [transcriptOpen, setTranscriptOpen] = useState(false);
  const [highlightedSegmentKey, setHighlightedSegmentKey] = useState<string | null>(null);
  const highlightTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(highlightTimer.current), []);
  const transcriptRows = useRef(new Map<string, HTMLLIElement>());
  const transcriptDetailsRef = useRef<HTMLDetailsElement | null>(null);

  function updateReaderSize(next: ReaderFontSize) {
    setReaderSize(next);
    try { window.localStorage.setItem(READER_SIZE_KEY, next); } catch { /* ignore */ }
  }

  function updateReaderEmphasis(next: ReaderEmphasis) {
    setReaderEmphasis(next);
    try { window.localStorage.setItem(READER_EMPHASIS_KEY, next); } catch { /* ignore */ }
  }

  function updateViewMode(next: ReportsViewMode) {
    setViewMode(next);
    try { window.localStorage.setItem(REPORTS_VIEW_MODE_KEY, next); } catch { /* ignore */ }
  }

  function updateLayoutMode(next: ReportsLayoutMode) {
    setLayoutMode(next);
    try { window.localStorage.setItem(REPORTS_LAYOUT_KEY, next); } catch { /* ignore */ }
  }

  useEffect(() => {
    const controller = new AbortController();
    setListLoading(true);
    setListError('');
    void api.reports({}, controller.signal)
      .then(result => {
        if (!controller.signal.aborted) setRealReports(result.reports);
      })
      .catch(reason => {
        if (!controller.signal.aborted && !isAbort(reason)) setListError(errorMessage(reason));
      })
      .finally(() => {
        if (!controller.signal.aborted) setListLoading(false);
      });
    return () => controller.abort();
  }, [revision, localRev]);

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setServerMatchedIds(null);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void api.reports({ q: trimmed }, controller.signal)
        .then(result => {
          if (!controller.signal.aborted) {
            setServerMatchedIds(new Set(result.reports.map(item => item.id)));
          }
        })
        .catch(() => {});
    }, 180);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [query, revision, localRev]);

  useEffect(() => {
    if (realId === null) {
      setRealReport(null);
      setSiblings([]);
      setTranscript(null);
      setRealError('');
      setRealLoading(false);
      setTranscriptOpen(false);
      setHighlightedChapterId(null);
      setHighlightedSegmentKey(null);
      return;
    }
    const controller = new AbortController();
    setRealLoading(true);
    setRealError('');
    // Keep prior report mounted during version switch to prevent blank-screen flash.
    void api.report(realId, controller.signal)
      .then(result => {
        if (controller.signal.aborted) return;
        const loaded = result.report;
        setRealReport(loaded);
        void api.bookmarkReports(loaded.bookmark_id, controller.signal)
          .then(res => { if (!controller.signal.aborted) setSiblings(res.reports); })
          .catch(() => {});
        const snap = loaded.facts?.transcript_snapshot;
        setTranscript(snap && Array.isArray(snap.segments) && snap.segments.length > 0 ? snap : null);
      })
      .catch(reason => {
        if (!controller.signal.aborted && !isAbort(reason)) {
          setRealReport(null);
          setRealError(errorMessage(reason));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setRealLoading(false);
      });
    return () => controller.abort();
  }, [realId, revision]);

  const activeChapterFirstId = realReport?.chapters[0]?.id ?? '';
  const readerKey = realReport ? `r-${realReport.id}` : '';

  useEffect(() => {
    if (!readerKey) return;
    setActive(activeChapterFirstId);
    const observer = new IntersectionObserver(entries => {
      const visible = entries.find(entry => entry.isIntersecting);
      if (visible) setActive((visible.target as HTMLElement).dataset.chapter ?? '');
    }, { rootMargin: '0px 0px -65% 0px' });
    chapters.current.forEach(node => observer.observe(node));
    return () => observer.disconnect();
  }, [readerKey, activeChapterFirstId]);

  const siblingVersions = useMemo(() => computeVersionMap(siblings), [siblings]);
  const bookmarkMap = useMemo(() => new Map(bookmarks.map(item => [item.id, item])), [bookmarks]);
  const folderMap = useMemo(() => new Map(folders.map(item => [item.id, item])), [folders]);
  const modelOptions = useMemo(() => {
    const names = [...new Set(realReports.map(item => cleanModelName(item.model)).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    return [{ value: 'all', label: '全部模型' }, ...names.map(name => ({ value: name, label: name }))];
  }, [realReports]);
  const filteredByFacets = useMemo(() => realReports.filter(item => {
    if (templateFilter !== 'all' && (item.template || 'research') !== templateFilter) return false;
    if (modelFilter !== 'all' && cleanModelName(item.model) !== modelFilter) return false;
    if (folderFilter !== 'all') {
      const bm = bookmarkMap.get(item.bookmark_id);
      if (folderFilter === 'unclassified') {
        if (bm && bm.folder_id !== null) return false;
      } else if (!bm || String(bm.folder_id) !== folderFilter) {
        return false;
      }
    }
    return true;
  }), [realReports, templateFilter, modelFilter, folderFilter, bookmarkMap]);
  useEffect(() => {
    if (!focusTarget || !realReport || realReport.id !== focusTarget.reportId) return;
    if (focusTarget.chapterId) {
      const targetId = focusTarget.chapterId;
      const frame = requestAnimationFrame(() => {
        window.clearTimeout(highlightTimer.current);
        setHighlightedSegmentKey(null);
        onConsumeFocus?.();
        const node = chapters.current.get(targetId);
        if (node) {
          node.scrollIntoView({ block: 'start', behavior: 'smooth' });
          node.focus({ preventScroll: true });
          setActive(targetId);
          setHighlightedChapterId(targetId);
          highlightTimer.current = window.setTimeout(() => setHighlightedChapterId(null), 3400);
        }
      });
      return () => cancelAnimationFrame(frame);
    }
    if (focusTarget.segmentId != null || focusTarget.startSeconds != null) {
      if (!transcript) return;
      if (!transcriptOpen) { setTranscriptOpen(true); return; }
      const matchedSeg = matchTranscriptSegment(transcript.segments, focusTarget.segmentId, focusTarget.startSeconds);
      const segKey = matchedSeg ? String(matchedSeg.id ?? transcript.segments.indexOf(matchedSeg)) : null;
      const frame = requestAnimationFrame(() => {
        window.clearTimeout(highlightTimer.current);
        setHighlightedChapterId(null);
        onConsumeFocus?.();
        if (segKey) {
          const row = transcriptRows.current.get(segKey);
          row?.scrollIntoView({ block: 'center', behavior: 'instant' });
          setHighlightedSegmentKey(segKey);
          highlightTimer.current = window.setTimeout(() => setHighlightedSegmentKey(null), 3600);
        } else {
          transcriptDetailsRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' });
        }
      });
      return () => cancelAnimationFrame(frame);
    }
  }, [focusTarget, realReport, transcript, transcriptOpen, onConsumeFocus]);

  async function printReport() {
    const page = reader.current;
    if (!page || printing) return;
    setPrinting(true);
    let timer: number | undefined;
    try {
      const images = Array.from(page.querySelectorAll<HTMLImageElement>('.clean-paper img'));
      for (const image of images) image.loading = 'eager';
      await Promise.race([
        Promise.allSettled([...images.map(image => image.decode()), document.fonts.ready]),
        new Promise<void>(resolve => { timer = window.setTimeout(resolve, 12000); }),
      ]);
      if (reader.current !== page) return;
      if (images.some(image => !image.complete || !image.naturalWidth)
          && !window.confirm('部分报告图片尚未加载。仍要继续打印吗？')) return;
      window.print();
    } finally {
      window.clearTimeout(timer);
      setPrinting(false);
    }
  }

  async function handleExportReport(format: ReportExportFormat) {
    if (!realReport || exportingFormat) return;
    if (format === 'pdf') setPrintFallback(null);
    setExportingFormat(format);
    try {
      const result = await exportReportFile({ id: realReport.id, title: realReport.title }, format, true);
      if (result.saved) {
        notify?.(`已导出：${result.filename}`, 'success');
      }
    } catch (reason) {
      if (format === 'pdf') setPrintFallback(realReport.id);
      notify?.(errorMessage(reason), 'error');
    } finally {
      setExportingFormat(null);
    }
  }

  const listVersions = useMemo(() => computeVersionMap(realReports), [realReports]);
  const reportGroups = useMemo(() => buildReportGroups(filteredByFacets, query, serverMatchedIds), [filteredByFacets, query, serverMatchedIds]);

  async function handleConfirmDelete() {
    if (!deletingTarget || deleting) return;
    setDeleting(true);
    try {
      const target = deletingTarget;
      const { warnings } = await api.deleteReport(target.id);
      setDeletingTarget(null);
      setLocalRev(current => current + 1);
      onReportsChanged?.();
      if (warnings.length) notify?.(warnings.join(' '), 'error');
      else notify?.('已删除该份分析报告。', 'success');
      if (target.fromReader) onSelect(null);
    } catch (reason) {
      notify?.(errorMessage(reason), 'error');
    } finally {
      setDeleting(false);
    }
  }

  const deletingReport = deletingTarget && (realReports.find(item => item.id === deletingTarget.id)
    ?? (realReport?.id === deletingTarget.id ? realReport : null));
  const deletingVersions = deletingReport && (listVersions.get(deletingReport.id)?.total
    ?? siblings.filter(item => item.bookmark_id === deletingReport.bookmark_id).length);
  const deleteDialog = <AnimatePresence initial={false}>{deletingTarget && <CleanDialog title="删除分析报告" compact busy={deleting} onClose={() => setDeletingTarget(null)}>
    <p className="m-0 text-sm text-muted-foreground">确定删除「<strong className="font-bold text-primary">{deletingTarget.title}</strong>」吗？<br />
      {deletingReport && reportDeletionMessage(deletingReport.bookmark_removed ?? !bookmarkMap.has(deletingReport.bookmark_id), deletingVersions ?? 0)}
      <br />不会删除本地视频文件。</p>
    <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
      <Button className="clean-control rounded-lg" type="button" variant="outline" disabled={deleting} onClick={() => setDeletingTarget(null)}>取消</Button>
      <Button className="clean-danger-btn rounded-lg px-4" type="button" variant="destructive" disabled={deleting} onClick={() => void handleConfirmDelete()}>确认删除</Button>
    </footer>
  </CleanDialog>}</AnimatePresence>;

  if (realId !== null) {
    if (realLoading && !realReport) {
      return <section className="clean-page"><header className="clean-heading"><h1>正在加载分析报告…</h1></header><p role="status" className="text-sm text-muted-foreground">正在读取章节与真实关键帧。</p></section>;
    }
    if (realError || !realReport) {
      return <section className="clean-page"><header className="clean-heading"><h1>报告不存在或无法读取</h1></header>{realError && <p role="alert" className="text-sm text-destructive">{realError}</p>}<Button className="clean-control w-fit rounded-lg" type="button" variant="outline" onClick={() => onSelect(null)}>返回报告列表</Button></section>;
    }
    const linkedBookmark = bookmarks.find(bookmark => bookmark.id === realReport.bookmark_id);
    const facts = realReport.facts;
    const cleanModel = cleanModelName(realReport.model);
    const cleanVisionModel = cleanModelName(realReport.vision_model);
    const currentVersion = siblingVersions.get(realReport.id);
    let fallbackFigure = 1;
    const chaptersWithFigures = realReport.chapters.map(chapter => {
      const frames = chapter.keyframes.filter(kf => kf.available).map(kf => {
        const figureNo = typeof kf.figure_number === 'number' && kf.figure_number > 0 ? kf.figure_number : fallbackFigure;
        fallbackFigure = Math.max(fallbackFigure + 1, figureNo + 1);
        return { kf, figureNo };
      });
      return { chapter, frames };
    });

    const externalUrl = safeExternalUrl(realReport.bookmark_url);
    const orderedSiblings = [...siblings].sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id - b.id);
    const effortText = reasoningEffortLabel(facts?.model_options?.reasoning_effort, facts?.model_options?.thinking_enabled);
    const usageSummary = formatUsageSummary(realReport.usage);
    const validWebSources = (facts?.web_sources ?? [])
      .map(item => ({ title: (item.title || '').trim(), url: safeExternalUrl(item.url) }))
      .filter((item): item is { title: string; url: string } => Boolean(item.url));
    const webSearchUsed = Boolean(facts?.web_search_engine || validWebSources.length > 0);
    const switchingVersion = realLoading && realReport.id !== realId;

    return <article ref={reader} key={realReport.id} className="clean-page" aria-label="报告阅读器">
      <div className="clean-reader-grid">
        <div className="clean-reader-tools">
          <BeamHover radius={8}><Button className="clean-control rounded-lg px-3.5" type="button" variant="outline" onClick={() => onSelect(null)}><ArrowLeft size={15} />返回报告列表</Button></BeamHover>
          <div className="clean-reader-tools-right">
            {(printFallback === realReport.id || !exportPdfSupported) && <Button type="button" variant="outline" disabled={printing}
              onClick={() => void printReport()}><Printer size={14} />{printing ? '正在准备图片…' : '浏览器打印'}</Button>}
            {linkedBookmark && onAnalyze && <HaloButton type="button" onClick={() => onAnalyze(linkedBookmark)}><span className="flex items-center gap-1.5"><Sparkles aria-hidden="true" size={15} />换模型再解读</span></HaloButton>}
            <BeamHover radius={8}><DropdownMenu.Root modal={false}>
              <DropdownMenu.Trigger asChild>
                <Button className="clean-control rounded-lg px-3.5" type="button" variant="outline" disabled={exportingFormat !== null} aria-busy={exportingFormat !== null || undefined}>
                  <Download size={15} />
                  <span>{exportingFormat === 'pdf' ? '正在生成 PDF…' : exportingFormat ? '正在导出…' : '导出报告'}</span>
                  <ChevronDown aria-hidden="true" size={13} />
                </Button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content asChild side="bottom" align="end" sideOffset={6} collisionPadding={12} aria-label="导出报告格式">
                  <Card className="clean-action-menu z-50 min-w-56 gap-1 border-border p-1">
                    <DropdownMenu.Item asChild onSelect={() => void handleExportReport('md_zip')}>
                      <Button type="button" variant="ghost" size="sm" className="clean-menu-item w-full justify-start rounded-md">
                        <FileArchive size={14} />导出 Markdown 图文包 (.zip)
                      </Button>
                    </DropdownMenu.Item>
                    <DropdownMenu.Item asChild onSelect={() => void handleExportReport('md')}>
                      <Button type="button" variant="ghost" size="sm" className="clean-menu-item w-full justify-start rounded-md">
                        <FileText size={14} />导出纯 Markdown (.md)
                      </Button>
                    </DropdownMenu.Item>
                    <DropdownMenu.Item asChild disabled={!exportPdfSupported} onSelect={() => void handleExportReport('pdf')}>
                      <Button type="button" variant="ghost" size="sm" disabled={!exportPdfSupported} title={exportPdfSupported ? '离线生成排版一致的 PDF 文件' : '未检测到本机 Edge/Chrome，请使用浏览器打印'} className="clean-menu-item w-full justify-start rounded-md">
                        <FileDown size={14} />导出 PDF 文件 (.pdf)
                      </Button>
                    </DropdownMenu.Item>
                    <Separator className="my-1" />
                    <DropdownMenu.Item asChild disabled={printing} onSelect={() => void printReport()}>
                      <Button type="button" variant="ghost" size="sm" className="clean-menu-item w-full justify-start rounded-md">
                        <Printer size={14} />浏览器打印
                      </Button>
                    </DropdownMenu.Item>
                  </Card>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root></BeamHover>
            <BeamHover radius={8}><DropdownMenu.Root modal={false}>
              <DropdownMenu.Trigger asChild>
                <Button className="clean-control rounded-lg px-3" type="button" variant="outline" aria-label="更多报告操作" title="更多操作"><MoreHorizontal size={16} />更多</Button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content asChild side="bottom" align="end" sideOffset={6} collisionPadding={12} aria-label="更多报告操作">
                  <Card className="clean-action-menu z-50 min-w-44 gap-1 border-border p-1">
                    {linkedBookmark && onLocateBookmark && <DropdownMenu.Item asChild onSelect={() => onLocateBookmark(linkedBookmark.id)}>
                      <Button type="button" variant="ghost" size="sm" className="clean-menu-item w-full justify-start rounded-md"><LocateFixed size={14} />定位原视频</Button>
                    </DropdownMenu.Item>}
                    {externalUrl && <DropdownMenu.Item asChild>
                      <Button asChild variant="ghost" size="sm" className="clean-menu-item w-full justify-start rounded-md">
                        <a data-ft-original href={externalUrl} target="_blank" rel="noopener noreferrer" title={`在原站打开：${realReport.bookmark_title}`}><ExternalLink size={14} />原站打开</a>
                      </Button>
                    </DropdownMenu.Item>}
                    {(linkedBookmark && onLocateBookmark || externalUrl) && <Separator className="my-1" />}
                    <DropdownMenu.Item asChild onSelect={() => setDeletingTarget({ id: realReport.id, title: realReport.title, fromReader: true })}>
                      <Button type="button" variant="ghost" size="sm" className="clean-menu-danger w-full justify-start rounded-md"><Trash2 size={14} />删除该份报告</Button>
                    </DropdownMenu.Item>
                  </Card>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root></BeamHover>
          </div>
        </div>
        <header className="clean-heading clean-report-intro">
          <h1>{realReport.title}</h1>
          <div className="clean-meta">
            <Badge variant="outline" className="clean-badge-ai">AI 解读</Badge>
            {currentVersion && siblings.length <= 1 && currentVersion.total > 1 && <Badge variant="secondary">V{currentVersion.version}</Badge>}
            <Badge variant="outline">{templateBadgeLabel(realReport.template)}</Badge>
            <Badge variant="secondary">{realReport.provider_name} · {cleanModel}</Badge>
            {facts?.native_video_used && <Badge variant="outline">原生音视频</Badge>}
            {webSearchUsed && <Badge variant="outline">联网检索</Badge>}
            {realReport.pipeline_mode === 'two_stage' && cleanVisionModel && <Badge variant="outline">视觉眼：{cleanVisionModel}</Badge>}
            {realReport.pipeline_mode === 'text_only' && <Badge variant="outline">纯文本模式</Badge>}
            <span>{realReport.category || '影像研究'} · <time dateTime={realReport.created_at} title={formatLocalFullTime(realReport.created_at)}>{formatLocalShortTime(realReport.created_at)}</time></span>
          </div>
          {orderedSiblings.length > 1 && <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="报告版本切换" aria-busy={switchingVersion || undefined}>
            {orderedSiblings.map(item => {
              const isCurrent = item.id === realReport.id;
              const ver = siblingVersions.get(item.id)?.version ?? item.id;
              const modelText = cleanModelName(item.model);
              const focusText = item.prompt_focus ? ` · ${item.prompt_focus}` : '';
              return <BeamHover key={item.id} radius={8}><Button
                type="button"
                size="sm"
                variant={isCurrent ? 'default' : 'outline'}
                className={isCurrent ? 'clean-version-btn clean-version-active' : 'clean-version-btn'}
                aria-current={isCurrent ? 'page' : undefined}
                title={`V${ver} · ${item.provider_name} · ${modelText}${focusText} · ${formatLocalFullTime(item.created_at)}`}
                onClick={() => onSelect(`r-${item.id}`)}
              >
                {isCurrent && <Check aria-hidden="true" size={13} />}
                <span>V{ver}</span>
              </Button></BeamHover>;
            })}
            {switchingVersion && <span role="status" className="text-xs text-muted-foreground">切换中…</span>}
          </div>}
          <p className="break-words text-sm text-muted-foreground">{[realReport.bookmark_source, realReport.bookmark_author, realReport.bookmark_title].filter(Boolean).join(' · ')}</p>
          <p>{realReport.abstract}</p>
          <details className="clean-report-facts" aria-label="视频技术参数">
            <summary>
              <span>视频参数：{formatDuration(facts?.duration_seconds)}</span>
              {facts?.width && facts?.height && <span>· {facts.width}×{facts.height}</span>}
              {facts?.shot_count > 0 && <span>· {facts.shot_count} 镜头</span>}
              {facts?.transcript_segment_count ? <span>· {facts.transcript_segment_count} 段转录</span> : null}
              <span className="ml-auto text-xs"><span className="clean-facts-expand">展开详情</span><span className="clean-facts-collapse">收起详情</span></span>
            </summary>
            <div className="flex flex-wrap gap-x-4 gap-y-1 pt-1 tabular-nums">
              <span>时长：{formatDuration(facts?.duration_seconds)}</span>
              {facts?.width && facts?.height && <span>画面：{facts.width}×{facts.height}{facts.aspect_ratio ? ` (${facts.aspect_ratio})` : ''}</span>}
              {facts?.fps && <span>帧率：{Number(facts.fps).toFixed(2)} fps</span>}
              {facts?.shot_count > 0 && <span>镜头 / 关键帧：{facts.shot_count} 镜头 / {facts.frame_count} 帧</span>}
              {facts?.pacing && <span>节奏：平均 {facts.pacing.avg_shot_seconds.toFixed(1)}s · 约 {facts.pacing.cuts_per_minute} 切/分</span>}
              {facts?.transcript_segment_count ? <span>转录：{facts.transcript_language || '自动'} · {facts.transcript_segment_count} 段</span> : null}
              {facts?.native_video_used ? <span>画面输入：原生音视频流</span> : (facts?.model_options?.vision_mode_requested === 'native_video' ? <span>画面输入：关键帧序列（已从原生视频流回退）</span> : null)}
              {effortText && <span>思考深度：{effortText}</span>}
              {usageSummary && <span>用量：{usageSummary}</span>}
              {facts?.timings && (facts.timings.preprocess_seconds != null || facts.timings.transcribe_stage_seconds != null || facts.timings.total_before_analyze_seconds != null) && <span>耗时：{[
                facts.timings.preprocess_seconds != null ? `切镜 ${facts.timings.preprocess_seconds}s` : '',
                facts.timings.transcribe_stage_seconds != null ? `转录 ${facts.timings.transcribe_stage_seconds}s${facts.timings.transcribe_device === 'cpu' ? ' (CPU)' : facts.timings.transcribe_device === 'cuda' ? ' (GPU)' : ''}` : '',
                facts.timings.model_download_seconds ? `下载模型 ${facts.timings.model_download_seconds}s` : '',
              ].filter(Boolean).join(' · ')}</span>}
            </div>
          </details>
          {realReport.suggested_tags.length > 0 && <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground" role="group" aria-label="AI 建议标签">
            <span>AI 建议标签：</span>
            {realReport.suggested_tags.map(tag => {
              const adopted = Boolean(linkedBookmark?.tags?.includes(tag));
              if (!linkedBookmark || !onAdoptTag) {
                return <Badge key={tag} variant="outline">{tag}</Badge>;
              }
              return <Button
                key={tag}
                type="button"
                size="xs"
                variant={adopted ? 'secondary' : 'outline'}
                className="clean-hit-expand h-7 rounded-md px-2.5 text-xs"
                aria-pressed={adopted}
                disabled={adopted || adoptingTag === tag}
                title={adopted ? '已加入原视频标签' : `点击将「${tag}」加入原视频标签`}
                onClick={async () => {
                  setAdoptingTag(tag);
                  try { await onAdoptTag(linkedBookmark, tag); } finally { setAdoptingTag(null); }
                }}
              >
                {adopted ? <Check aria-hidden="true" size={12} /> : <Plus aria-hidden="true" size={12} />}
                <span>{tag}</span>
              </Button>;
            })}
          </div>}
        </header>
        <nav aria-label="报告章节" className="clean-outline">
          <ReaderPrefsBar size={readerSize} emphasis={readerEmphasis} onSizeChange={updateReaderSize} onEmphasisChange={updateReaderEmphasis} />
          <h2>章节目录</h2>
          <ol>{realReport.chapters.map(chapter => <li key={chapter.id}>
            <Button className="box-border h-auto w-full min-w-0 justify-start rounded-md px-2 py-2 text-left whitespace-normal" variant={active === chapter.id ? 'secondary' : 'ghost'} aria-current={active === chapter.id ? 'location' : undefined}
              onClick={() => {
                const node = chapters.current.get(chapter.id);
                node?.scrollIntoView({ block: 'start', behavior: 'instant' });
                node?.focus({ preventScroll: true });
                setActive(chapter.id);
              }}><time className="clean-timecode mt-0.5 shrink-0">{timecode(Math.round(chapter.start_seconds))}</time><span>{chapter.title}</span></Button>
          </li>)}</ol>
        </nav>
        <div className="clean-paper" data-reader-size={readerSize} data-reader-emphasis={readerEmphasis}>
          {(realReport.question || realReport.prompt_focus) && <header>
            {realReport.question && <><h2>研究问题</h2><CleanMarkdown content={realReport.question} /></>}
            {realReport.prompt_focus && <p className="text-sm text-muted-foreground">指定分析焦点：{realReport.prompt_focus}</p>}
          </header>}
          {realReport.highlights && <section className="clean-chapter-text" aria-label="核心速览">
            <h2>{realReport.highlights.heading}</h2>
            {realReport.highlights.core_thesis && <blockquote><CleanMarkdown content={realReport.highlights.core_thesis} /></blockquote>}
            {realReport.highlights.items.length > 0 && <dl className="grid gap-3 pt-2">
              {realReport.highlights.items.map((entry, idx) => <div key={idx} className="grid gap-1.5 rounded-lg border border-border p-3.5">
                <dt className="text-sm font-semibold text-foreground">{entry.label}</dt>
                <dd className="m-0"><CleanMarkdown content={entry.content} /></dd>
              </div>)}
            </dl>}
          </section>}
          {chaptersWithFigures.map(({ chapter, frames }) => {
            const hasFreeformBody = Boolean(chapter.body && chapter.body.trim());
            const obsLabel = realReport.section_labels?.observation || '观察';
            const methodLabel = realReport.section_labels?.method || '方法';
            const takeLabel = realReport.section_labels?.takeaway || '启发';
            const segments = hasFreeformBody ? interleaveChapterFigures(chapter.body!, frames) : [];
            return <section key={chapter.id} tabIndex={-1} data-chapter={chapter.id}
              className={highlightedChapterId === chapter.id ? 'clean-chapter-highlighted' : undefined}
              ref={node => { if (node) chapters.current.set(chapter.id, node); else chapters.current.delete(chapter.id); }}>
              <div className="clean-chapter-text">
                <time className="clean-timecode">{timecode(Math.round(chapter.start_seconds))} — {timecode(Math.round(chapter.end_seconds))}</time>
                <h2>{chapter.title}</h2>
                {chapter.summary && <CleanMarkdown content={chapter.summary} />}
              </div>
              {hasFreeformBody ? segments.map((seg, segIdx) => seg.kind === 'markdown'
                ? <div key={`md-${segIdx}`} className="clean-chapter-text"><CleanMarkdown content={seg.text} /></div>
                : <ChapterFigureGroup key={`fig-${segIdx}`} title={chapter.title} frames={seg.frames} />)
                : <>
                  <ChapterFigureGroup title={chapter.title} frames={frames} />
                  <div className="clean-chapter-text">
                    {chapter.observation && <><h3>{obsLabel}</h3><CleanMarkdown content={chapter.observation} /></>}
                    {chapter.method && <><h3>{methodLabel}</h3><CleanMarkdown content={chapter.method} /></>}
                    {chapter.takeaway && <><h3>{takeLabel}</h3><blockquote><CleanMarkdown content={chapter.takeaway} /></blockquote></>}
                  </div>
                </>}
            </section>;
          })}
          {validWebSources.length > 0 && <section className="clean-chapter-text" aria-label="联网检索参考来源">
            <details className="grid gap-2">
              <summary className="cursor-pointer font-medium">查看联网检索参考来源（{validWebSources.length} 条外部网页）</summary>
              <ul className="grid gap-1.5 pt-2 text-sm text-muted-foreground">
                {validWebSources.map((src, idx) => <li key={`${src.url}-${idx}`}>
                  <a href={src.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 break-all">
                    <span>{src.title || src.url}</span>
                    <ExternalLink aria-hidden="true" size={13} className="shrink-0" />
                  </a>
                </li>)}
              </ul>
            </details>
          </section>}
          {transcript && transcript.segments.length > 0 && <section className="clean-chapter-text">
            <details ref={transcriptDetailsRef} open={transcriptOpen} onToggle={event => setTranscriptOpen(event.currentTarget.open)} className="grid gap-2">
              <summary className="cursor-pointer font-medium">查看语音 / 歌词转录全文（{transcript.segments.length} 段 · {transcript.language || '自动'} · {transcript.model}）</summary>
              <ol className="clean-transcript-list grid gap-2 pt-2 text-sm text-muted-foreground">
                {transcript.segments.map((seg, idx) => {
                  const segKey = String(seg.id ?? idx);
                  return <li key={segKey}
                    ref={node => { if (node) transcriptRows.current.set(segKey, node); else transcriptRows.current.delete(segKey); }}
                    className={highlightedSegmentKey === segKey ? 'clean-transcript-highlighted flex gap-2' : 'flex gap-2'}>
                    <time className="clean-timecode shrink-0">{timecode(Math.round(seg.start_seconds))}</time>
                    <span>{seg.text}</span>
                  </li>;
                })}
              </ol>
            </details>
          </section>}
        </div>
      </div>
      {deleteDialog}
    </article>;
  }

  if (selected) return <section className="clean-page"><header className="clean-heading"><h1>报告不存在</h1></header><Button className="clean-control w-fit rounded-lg" variant="outline" onClick={() => onSelect(null)}>返回报告列表</Button></section>;

  const q = query.trim().toLowerCase();
  const hasFacetFilter = folderFilter !== 'all' || templateFilter !== 'all' || modelFilter !== 'all';
  const matchedReal = filteredByFacets.filter(item => matchesReportQuery(item, query) || Boolean(serverMatchedIds?.has(item.id)));
  const totalVisible = viewMode === 'grouped' ? reportGroups.length : matchedReal.length;
  const statusSummary = listLoading
    ? '读取中…'
    : viewMode === 'grouped'
      ? `${reportGroups.length} 条原片 · ${matchedReal.length} 份报告`
      : `${matchedReal.length} 份 AI 报告`;

  return <section className="clean-page clean-reports-page">
    <header className="clean-heading">
      <h1>报告</h1>
      <p>{realReports.length > 0 ? '同视频多版本以 3D 卡片堆叠呈现，拖拽或点击封面即可翻看版本，支持按收藏夹、模板与模型筛选。' : '在「设置」填写 AI API 后，可于「资料库」点击任意已下载视频的「分析 / 报告」生成图文报告。'}</p>
    </header>
    {listError && <p role="alert" className="text-sm text-destructive">{listError}</p>}
    <div className="clean-tool-panel">
      <div className="clean-report-toolbar">
        <SearchField shellClassName="min-w-0 flex-1 max-w-xl" aria-label="搜索报告" placeholder="搜索标题、正文、模型、原片或摘要" value={query} onChange={event => setQuery(event.target.value)} onClear={() => setQuery('')} />
        <div className="clean-report-toolbar-right">
          {realReports.length > 0 && <SegmentedStrip
            ariaLabel="报告归组模式"
            value={viewMode}
            onValueChange={next => updateViewMode(next as ReportsViewMode)}
            items={[
              { value: 'grouped', label: '按视频叠卡' },
              { value: 'flat', label: '全部展开' },
            ]}
          />}
          {realReports.length > 0 && <div className="clean-seg-group" role="group" aria-label="报告排版视图">
            <BeamHover radius={6}><button type="button" className="clean-seg-item inline-flex items-center gap-1" aria-pressed={layoutMode === 'grid'} onClick={() => updateLayoutMode('grid')}><LayoutGrid size={13} />网格</button></BeamHover>
            <BeamHover radius={6}><button type="button" className="clean-seg-item inline-flex items-center gap-1" aria-pressed={layoutMode === 'list'} onClick={() => updateLayoutMode('list')}><List size={13} />列表</button></BeamHover>
          </div>}
        </div>
      </div>
      {realReports.length > 0 && <div className="flex min-w-0 flex-wrap items-center gap-2">
        <div className="min-w-0"><Choice neutral identity compact label="按收藏夹筛选" value={folderFilter} options={[{ value: 'all', label: '全部收藏' }, { value: 'unclassified', label: '未分类' }, ...folders.map(folder => ({ value: String(folder.id), label: folder.name, folder }))]} onChange={setFolderFilter} /></div>
        <div className="min-w-0"><Choice neutral compact label="按模板筛选" value={templateFilter} options={[{ value: 'all', label: '全部模板' }, { value: 'research', label: '深度研究' }, { value: 'visual', label: '视觉影像' }, { value: 'tutorial', label: '技术管线' }, { value: 'interview', label: '访谈观点' }]} onChange={setTemplateFilter} /></div>
        {modelOptions.length > 2 && <div className="min-w-0"><Choice neutral compact label="按模型筛选" value={modelFilter} options={modelOptions} onChange={setModelFilter} /></div>}
        {(hasFacetFilter || Boolean(q)) && <BeamHover radius={8}><Button className="clean-control rounded-lg px-3.5" type="button" variant="outline" onClick={() => { setQuery(''); setFolderFilter('all'); setTemplateFilter('all'); setModelFilter('all'); }}>清除筛选</Button></BeamHover>}
        <span className="clean-count ml-auto" role="status">{statusSummary}</span>
      </div>}
    </div>

    {!listLoading && realReports.length === 0 && !q && <Card className="clean-report-empty">
      <div className="grid gap-1.5">
        <h2 className="m-0 text-base font-semibold">还没有生成 AI 研究报告</h2>
        <p className="m-0 text-sm text-muted-foreground">前往「资料库」选择任意已下载视频点击「分析 / 报告」即可生成图文拆解。</p>
      </div>
    </Card>}

    {!listLoading && realReports.length > 0 && totalVisible === 0 && <p className="m-0 text-sm text-muted-foreground">没有匹配的报告。可清除筛选条件或尝试其他关键词。</p>}

    {viewMode === 'grouped' && reportGroups.length > 0 && <div className={layoutMode === 'list' ? 'clean-report-list-grid' : 'clean-report-grid'}>
      {reportGroups.map(group => {
        const bm = bookmarkMap.get(group.bookmarkId);
        const folder = bm && bm.folder_id !== null ? folderMap.get(bm.folder_id) : undefined;
        return <ReportDeckCard
          key={`g-${group.bookmarkId}`}
          versions={group.versions}
          defaultReportId={group.defaultReportId}
          layout={layoutMode}
          linkedBookmark={bm}
          folder={folder}
          onSelect={onSelect}
          onLocateBookmark={onLocateBookmark}
          onAnalyze={onAnalyze}
          onDelete={setDeletingTarget}
        />;
      })}
    </div>}

    {viewMode === 'flat' && matchedReal.length > 0 && <div className={layoutMode === 'list' ? 'clean-report-list-grid' : 'clean-report-grid'}>
      {matchedReal.map(item => {
        const verInfo = listVersions.get(item.id) ?? { version: 1, total: 1 };
        const bm = bookmarkMap.get(item.bookmark_id);
        const folder = bm && bm.folder_id !== null ? folderMap.get(bm.folder_id) : undefined;
        return <ReportDeckCard
          key={`r-${item.id}`}
          versions={[{ report: item, version: verInfo.version, total: verInfo.total }]}
          defaultReportId={item.id}
          layout={layoutMode}
          linkedBookmark={bm}
          folder={folder}
          onSelect={onSelect}
          onLocateBookmark={onLocateBookmark}
          onAnalyze={onAnalyze}
          onDelete={setDeletingTarget}
        />;
      })}
    </div>}

    {deleteDialog}
  </section>;
}
