import { englishMessage, localizedMessage, msg, plural, t, uiError, useLanguage } from './i18n';
import { AnimatePresence } from 'motion/react';
import { DropdownMenu } from 'radix-ui';
import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, Check, ChevronDown, Download, ExternalLink, FileArchive, FileDown, FileText, Layers, LayoutGrid, List, LocateFixed, MoreHorizontal, NotebookText, Plus, Printer, SlidersHorizontal, Sparkles, Trash2 } from 'lucide-react';
import { api, isAbort, safeExternalUrl } from '../api';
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
  Bookmark, Folder, CleanNotify, ReaderEmphasis, ReaderFontSize,
  ReportDetail, ReportExportFormat, ReportFocusTarget, ReportSummary, TranscriptDetail, UiMessage,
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
    case 'tutorial': return t('技术管线', 'Technical workflow');
    case 'interview': return t('访谈观点', 'Interview insights');
    case 'visual': return t('视觉影像', 'Visual analysis');
    default: return t('深度研究', 'Deep research');
  }
}

function reasoningEffortLabel(effort?: string | null, thinkingEnabled?: boolean): string | null {
  switch ((effort || '').trim().toLowerCase()) {
    case 'off': return t('关闭', 'Off');
    case 'low': return t('轻量 (low)', 'Low');
    case 'medium': return t('标准 (medium)', 'Medium');
    case 'high': return t('深度 (high)', 'High');
    case 'xhigh': return t('极致 (xhigh)', 'Extra high');
    default: return thinkingEnabled ? t('已开启', 'On') : null;
  }
}

function formatTokenCount(n: number): string {
  return n.toLocaleString(t('zh-CN', 'en-US'));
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
  if (total > 0) parts.push(t(`总计 ${formatTokenCount(total)}`, `Total ${formatTokenCount(total)}`));
  if (prompt > 0) parts.push(t(`输入 ${formatTokenCount(prompt)}`, `Input ${formatTokenCount(prompt)}`));
  if (completion > 0) parts.push(t(`输出 ${formatTokenCount(completion)}`, `Output ${formatTokenCount(completion)}`));
  if (reasoning > 0) {
    const note = usage.reasoning_in_output === true ? t('已计入输出', 'included in output')
      : usage.reasoning_in_output === false ? t('未计入输出', 'excluded from output') : t('计入口径未注明', 'counting method unspecified');
    parts.push(t(`思考 ${formatTokenCount(reasoning)}（${note}）`, `Reasoning ${formatTokenCount(reasoning)} (${note})`));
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
  const sizeLabel = size === 'sm' ? t('小', 'S') : size === 'lg' ? t('大', 'L') : t('中', 'M');
  const emphasisLabel = emphasis === 'accent' ? t('主题色', 'Accent') : t('高亮白', 'White');
  return <div className="clean-outline-prefs" role="group" aria-label={t('阅读排版选项', 'Reading preferences')}>
    <div className="hidden lg:flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
      <SlidersHorizontal aria-hidden="true" size={13} />
      <span>{t('阅读排版', 'Reading')}</span>
    </div>
    <Button type="button" variant="outline" size="sm" className="clean-control justify-between rounded-lg lg:hidden"
      aria-expanded={compactOpen} onClick={() => setCompactOpen(open => !open)}>
      <span className="flex items-center gap-1.5"><SlidersHorizontal aria-hidden="true" size={14} />{t('阅读排版', 'Reading')}</span>
      <span className="text-xs text-muted-foreground">{sizeLabel} · {emphasisLabel}</span>
    </Button>
    <div className="clean-outline-prefs-body" data-open={compactOpen ? 'true' : undefined}>
      <div className="clean-reader-pref-row">
        <span className="clean-reader-prefs-label">{t('字号', 'Text size')}</span>
        <SegmentedStrip
          ariaLabel={t('正文字号', 'Body text size')}
          fullWidth className="box-border"
          value={size}
          onValueChange={next => onSizeChange(next as ReaderFontSize)}
          items={[
            { value: 'sm', label: t('小', 'S') },
            { value: 'md', label: t('中', 'M') },
            { value: 'lg', label: t('大', 'L') },
          ]}
        />
      </div>
      <div className="clean-reader-pref-row">
        <span className="clean-reader-prefs-label">{t('重点', 'Emphasis')}</span>
        <SegmentedStrip
          ariaLabel={t('重点强调颜色', 'Emphasis color')}
          fullWidth className="box-border"
          value={emphasis}
          onValueChange={next => onEmphasisChange(next as ReaderEmphasis)}
          items={[
            { value: 'contrast', label: t('高亮白', 'White') },
            { value: 'accent', label: t('主题色', 'Accent') },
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
      <img src={kf.url} alt={t(`${title} 图 ${figureNo}（${timecode(Math.round(kf.timestamp_seconds))}）`, `${title} · Fig. ${figureNo} (${timecode(Math.round(kf.timestamp_seconds))})`)} width={kf.width || 960} height={kf.height || 540} loading="lazy" className="h-auto w-full rounded-lg" />
      <figcaption className="clean-figure-label"><strong>{t('图 ', 'Fig. ')}{figureNo}</strong><span>{timecode(Math.round(kf.timestamp_seconds))}</span></figcaption>
    </figure>;
  }
  return <figure>
    <div className="grid gap-3 sm:grid-cols-2">
      {frames.map(({ kf, figureNo }) => <div key={kf.id} className="grid gap-1">
        <img src={kf.url} alt={t(`${title} 图 ${figureNo}（${timecode(Math.round(kf.timestamp_seconds))}）`, `${title} · Fig. ${figureNo} (${timecode(Math.round(kf.timestamp_seconds))})`)} width={kf.width || 960} height={kf.height || 540} loading="lazy" className="h-auto w-full rounded-lg" />
        <span className="clean-figure-label"><strong>{t('图 ', 'Fig. ')}{figureNo}</strong><span>{timecode(Math.round(kf.timestamp_seconds))}</span></span>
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
    return <span className="flex h-full w-full items-center justify-center text-xs text-muted-foreground">{t('暂无封面', 'No cover')}</span>;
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
  const language = useLanguage();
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
        <span>V{entry.version}{t(' / 共 ', ' of ')}{entry.total}{t(' 版', '')}</span>
      </span>
      <span className="clean-report-stack-model">{modelShort}</span>
      <span className="clean-report-stack-hint">{t('拖拽或点封面翻版', 'Click or drag to switch')}</span>
      <time className="clean-timecode">{formatDuration(entry.report.facts?.duration_seconds)}</time>
    </div>;
  }), [ordered, language]);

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
      </div> : <button type="button" className="clean-report-single-cover" onClick={() => onSelect(`r-${item.id}`)} aria-label={t(`阅读报告：${item.title}`, `Read report · ${item.title}`)}>
        <ReportCardCover bookmarkId={item.bookmark_id} fallbackUrl={item.cover_keyframe_url} title={item.title} />
        {current.total > 1 && <span className="clean-report-thumb-tag">V{current.version}</span>}
        <time className="clean-timecode">{durationText}</time>
      </button>}
    </div>
    <div className="clean-report-card-content">
      <div className="clean-meta">
        <Badge variant="outline">{templateBadgeLabel(item.template)}</Badge>
        <Badge variant="secondary">{cleanModel}</Badge>
        {item.facts?.native_video_used && <Badge variant="outline">{t('原生音视频', 'Native video')}</Badge>}
        {hasWeb && <Badge variant="outline">{t('联网检索', 'Web search')}</Badge>}
        {folder && <span className="clean-report-folder-chip"><FolderIdentity folder={folder} /></span>}
      </div>
      <h2 className="clean-report-card-title">
        <button type="button" className="clean-report-title-btn" onClick={() => onSelect(`r-${item.id}`)}>{item.title}</button>
      </h2>
      <p className="m-0 line-clamp-2 text-xs leading-5 text-muted-foreground">{item.abstract}</p>
      <p className="m-0 truncate text-xs text-muted-foreground tabular-nums">
        {item.bookmark_title} · {item.chapter_count}{t(' 章 · ', item.chapter_count === 1 ? ' chapter · ' : ' chapters · ')}<time dateTime={item.created_at} title={formatLocalFullTime(item.created_at)}>{formatLocalShortTime(item.created_at)}</time>
      </p>
      <div className="clean-report-card-foot">
        <BeamHover inline={false} radius={8} className="min-w-0 flex-1"><Button size="xs" type="button" variant="outline" className="clean-report-ready-btn h-9 w-full rounded-lg font-medium" onClick={() => onSelect(`r-${item.id}`)}>
          <NotebookText className="size-3.5 shrink-0" />
          <span className="truncate">{isStacked ? t(`阅读 V${current.version}`, `Read V${current.version}`) : t('阅读报告', 'Read report')}</span>
        </Button></BeamHover>
        <div className="clean-report-card-tools" role="group" aria-label={t('报告快捷操作', 'Report actions')}>
          {linkedBookmark && onLocateBookmark && <BeamHover radius={8}><Button size="icon-sm" type="button" variant="outline" className="h-9 w-9 rounded-lg" aria-label={t(`定位原视频：${item.bookmark_title}`, `Locate video · ${item.bookmark_title}`)} title={t('在资料库定位原视频', 'Find video in Library')} onClick={() => onLocateBookmark(linkedBookmark.id)}><LocateFixed size={15} /></Button></BeamHover>}
          {linkedBookmark && onAnalyze && <BeamHover radius={8}><Button size="icon-sm" type="button" variant="outline" className="h-9 w-9 rounded-lg" aria-label={t(`重新分析：${item.bookmark_title}`, `Analyze again · ${item.bookmark_title}`)} title={t('换模型重新分析', 'Analyze with another model')} onClick={() => onAnalyze(linkedBookmark)}><Sparkles size={15} /></Button></BeamHover>}
          <Button size="icon-sm" type="button" variant="ghost" className="h-9 w-9 rounded-lg text-destructive" aria-label={t(`删除报告：${item.title}`, `Delete report · ${item.title}`)} title={t('删除当前版本报告', 'Delete this version')} onClick={() => onDelete({ id: item.id, title: item.title, fromReader: false })}><Trash2 size={15} /></Button>
        </div>
      </div>
    </div>
  </MediaCard>;
}

function reportDeletionMessage(removed: boolean, versions: number) {
  if (versions > 1) return <>{t('仅删除这个版本，保留其余 ', 'Only this version will be deleted. FrameTrace will keep the other ')}<strong className="font-bold text-primary">{versions - 1}{t(' 份报告', ` ${versions === 2 ? 'report' : 'reports'}`)}</strong>{t('及其配图。', ' and their images.')}</>;
  if (!removed) return <>{t('保留', 'FrameTrace will keep the ')}<strong className="font-bold text-primary">{t('视频收藏和可复用的分析缓存', 'saved video and reusable analysis cache')}</strong>{t('。', '.')}</>;
  return <>{t('视频已移出收藏。删除', 'This video has been removed from the library. Deleting the ')}<strong className="text-destructive">{t('最后一份报告', 'last report')}</strong>{t('后，将清理剩余分析数据。', ' also removes the remaining analysis data.')}</>;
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
  notify?: CleanNotify;
  revision?: number;
  focusTarget?: ReportFocusTarget | null;
  onConsumeFocus?: () => void;
  exportPdfSupported?: boolean;
}) {
  const language = useLanguage();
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
  const [listError, setListError] = useState<UiMessage>('');
  const [localRev, setLocalRev] = useState(0);

  const [readerSize, setReaderSize] = useState<ReaderFontSize>(loadReaderSize);
  const [readerEmphasis, setReaderEmphasis] = useState<ReaderEmphasis>(loadReaderEmphasis);

  const realId = parseRealReportId(selected);
  const [realReport, setRealReport] = useState<ReportDetail | null>(null);
  const [realLoading, setRealLoading] = useState(false);
  const [realError, setRealError] = useState<UiMessage>('');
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
        if (!controller.signal.aborted && !isAbort(reason)) setListError(uiError(reason));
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
          setRealError(uiError(reason));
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
    return [{ value: 'all', label: t('全部模型', 'All models') }, ...names.map(name => ({ value: name, label: name }))];
  }, [realReports, language]);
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
          && !window.confirm(t('部分报告图片尚未加载。仍要继续打印吗？', 'Some images are still loading. Print anyway?'))) return;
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
        notify?.(msg(`已导出：${result.filename}`, `Exported ${result.filename}`), 'success');
      }
    } catch (reason) {
      if (format === 'pdf') setPrintFallback(realReport.id);
      notify?.(uiError(reason), 'error');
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
      if (warnings.length) notify?.(msg(warnings.join(' '), warnings.map(line => englishMessage(line)).join(' ')), 'error');
      else notify?.(msg('已删除该份分析报告。', 'Report deleted.'), 'success');
      if (target.fromReader) onSelect(null);
    } catch (reason) {
      notify?.(uiError(reason), 'error');
    } finally {
      setDeleting(false);
    }
  }

  const deletingReport = deletingTarget && (realReports.find(item => item.id === deletingTarget.id)
    ?? (realReport?.id === deletingTarget.id ? realReport : null));
  const deletingVersions = deletingReport && (listVersions.get(deletingReport.id)?.total
    ?? siblings.filter(item => item.bookmark_id === deletingReport.bookmark_id).length);
  const deleteDialog = <AnimatePresence initial={false}>{deletingTarget && <CleanDialog title={t('删除分析报告', 'Delete report')} compact busy={deleting} onClose={() => setDeletingTarget(null)}>
    <p className="m-0 text-sm text-muted-foreground">{t('确定删除「', 'Delete “')}<strong className="font-bold text-primary">{deletingTarget.title}</strong>{t('」吗？', '”?')}<br />
      {deletingReport && reportDeletionMessage(deletingReport.bookmark_removed ?? !bookmarkMap.has(deletingReport.bookmark_id), deletingVersions ?? 0)}
      <br />{t('不会删除本地视频文件。', 'Local video files will be kept.')}</p>
    <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
      <Button className="clean-control rounded-lg" type="button" variant="outline" disabled={deleting} onClick={() => setDeletingTarget(null)}>{t('取消', 'Cancel')}</Button>
      <Button className="clean-danger-btn rounded-lg px-4" type="button" variant="destructive" disabled={deleting} onClick={() => void handleConfirmDelete()}>{t('确认删除', 'Delete')}</Button>
    </footer>
  </CleanDialog>}</AnimatePresence>;

  if (realId !== null) {
    if (realLoading && !realReport) {
      return <section className="clean-page"><header className="clean-heading"><h1>{t('正在加载分析报告…', 'Loading report…')}</h1></header><p role="status" className="text-sm text-muted-foreground">{t('正在读取章节与真实关键帧。', 'Loading chapters and keyframes.')}</p></section>;
    }
    if (realError || !realReport) {
      return <section className="clean-page"><header className="clean-heading"><h1>{t('报告不存在或无法读取', 'Report missing or unreadable')}</h1></header>{realError && <p role="alert" className="text-sm text-destructive">{localizedMessage(realError)}</p>}<Button className="clean-control w-fit rounded-lg" type="button" variant="outline" onClick={() => onSelect(null)}>{t('返回报告列表', 'Back to reports')}</Button></section>;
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

    return <article ref={reader} key={realReport.id} className="clean-page" aria-label={t('报告阅读器', 'Report reader')}>
      <div className="clean-reader-grid">
        <div className="clean-reader-tools">
          <BeamHover radius={8}><Button className="clean-control rounded-lg px-3.5" type="button" variant="outline" onClick={() => onSelect(null)}><ArrowLeft size={15} />{t('返回报告列表', 'Back to reports')}</Button></BeamHover>
          <div className="clean-reader-tools-right">
            {(printFallback === realReport.id || !exportPdfSupported) && <Button type="button" variant="outline" disabled={printing}
              onClick={() => void printReport()}><Printer size={14} />{printing ? t('正在准备图片…', 'Preparing images…') : t('浏览器打印', 'Print')}</Button>}
            {linkedBookmark && onAnalyze && <HaloButton type="button" onClick={() => onAnalyze(linkedBookmark)}><span className="flex items-center gap-1.5"><Sparkles aria-hidden="true" size={15} />{t('换模型再解读', 'Analyze again')}</span></HaloButton>}
            <BeamHover radius={8}><DropdownMenu.Root modal={false}>
              <DropdownMenu.Trigger asChild>
                <Button className="clean-control rounded-lg px-3.5" type="button" variant="outline" disabled={exportingFormat !== null} aria-busy={exportingFormat !== null || undefined}>
                  <Download size={15} />
                  <span>{exportingFormat === 'pdf' ? t('正在生成 PDF…', 'Creating PDF…') : exportingFormat ? t('正在导出…', 'Exporting…') : t('导出报告', 'Export report')}</span>
                  <ChevronDown aria-hidden="true" size={13} />
                </Button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content asChild side="bottom" align="end" sideOffset={6} collisionPadding={12} aria-label={t('导出报告格式', 'Export format')}>
                  <Card className="clean-action-menu z-50 min-w-56 gap-1 border-border p-1">
                    <DropdownMenu.Item asChild onSelect={() => void handleExportReport('md_zip')}>
                      <Button type="button" variant="ghost" size="sm" className="clean-menu-item w-full justify-start rounded-md">
                        <FileArchive size={14} />{t('导出 Markdown 图文包 (.zip)', 'Markdown with images (.zip)')}
                      </Button>
                    </DropdownMenu.Item>
                    <DropdownMenu.Item asChild onSelect={() => void handleExportReport('md')}>
                      <Button type="button" variant="ghost" size="sm" className="clean-menu-item w-full justify-start rounded-md">
                        <FileText size={14} />{t('导出纯 Markdown (.md)', 'Markdown only (.md)')}
                      </Button>
                    </DropdownMenu.Item>
                    <DropdownMenu.Item asChild disabled={!exportPdfSupported} onSelect={() => void handleExportReport('pdf')}>
                      <Button type="button" variant="ghost" size="sm" disabled={!exportPdfSupported} title={exportPdfSupported ? t('离线生成排版一致的 PDF 文件', 'Create a PDF offline with the same layout') : t('未检测到本机 Edge/Chrome，请使用浏览器打印', 'Edge or Chrome was not detected. Use Print instead.')} className="clean-menu-item w-full justify-start rounded-md">
                        <FileDown size={14} />{t('导出 PDF 文件 (.pdf)', 'PDF (.pdf)')}
                      </Button>
                    </DropdownMenu.Item>
                    <Separator className="my-1" />
                    <DropdownMenu.Item asChild disabled={printing} onSelect={() => void printReport()}>
                      <Button type="button" variant="ghost" size="sm" className="clean-menu-item w-full justify-start rounded-md">
                        <Printer size={14} />{t('浏览器打印', 'Print')}
                      </Button>
                    </DropdownMenu.Item>
                  </Card>
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root></BeamHover>
            <BeamHover radius={8}><DropdownMenu.Root modal={false}>
              <DropdownMenu.Trigger asChild>
                <Button className="clean-control rounded-lg px-3" type="button" variant="outline" aria-label={t('更多报告操作', 'More report actions')} title={t('更多操作', 'More actions')}><MoreHorizontal size={16} />{t('更多', 'More')}</Button>
              </DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content asChild side="bottom" align="end" sideOffset={6} collisionPadding={12} aria-label={t('更多报告操作', 'More report actions')}>
                  <Card className="clean-action-menu z-50 min-w-44 gap-1 border-border p-1">
                    {linkedBookmark && onLocateBookmark && <DropdownMenu.Item asChild onSelect={() => onLocateBookmark(linkedBookmark.id)}>
                      <Button type="button" variant="ghost" size="sm" className="clean-menu-item w-full justify-start rounded-md"><LocateFixed size={14} />{t('定位原视频', 'Find video in Library')}</Button>
                    </DropdownMenu.Item>}
                    {externalUrl && <DropdownMenu.Item asChild>
                      <Button asChild variant="ghost" size="sm" className="clean-menu-item w-full justify-start rounded-md">
                        <a data-ft-original href={externalUrl} target="_blank" rel="noopener noreferrer" title={t(`在原站打开：${realReport.bookmark_title}`, `Open original · ${realReport.bookmark_title}`)}><ExternalLink size={14} />{t('原站打开', 'Open original')}</a>
                      </Button>
                    </DropdownMenu.Item>}
                    {(linkedBookmark && onLocateBookmark || externalUrl) && <Separator className="my-1" />}
                    <DropdownMenu.Item asChild onSelect={() => setDeletingTarget({ id: realReport.id, title: realReport.title, fromReader: true })}>
                      <Button type="button" variant="ghost" size="sm" className="clean-menu-danger w-full justify-start rounded-md"><Trash2 size={14} />{t('删除该份报告', 'Delete report')}</Button>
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
            <Badge variant="outline" className="clean-badge-ai">{t('AI 解读', 'AI analysis')}</Badge>
            {currentVersion && siblings.length <= 1 && currentVersion.total > 1 && <Badge variant="secondary">V{currentVersion.version}</Badge>}
            <Badge variant="outline">{templateBadgeLabel(realReport.template)}</Badge>
            <Badge variant="secondary">{realReport.provider_name} · {cleanModel}</Badge>
            {facts?.native_video_used && <Badge variant="outline">{t('原生音视频', 'Native video')}</Badge>}
            {webSearchUsed && <Badge variant="outline">{t('联网检索', 'Web search')}</Badge>}
            {realReport.pipeline_mode === 'two_stage' && cleanVisionModel && <Badge variant="outline">{t('视觉眼：', 'Vision model · ')}{cleanVisionModel}</Badge>}
            {realReport.pipeline_mode === 'text_only' && <Badge variant="outline">{t('纯文本模式', 'Text only')}</Badge>}
            <span>{realReport.category || t('影像研究', 'Video research')} · <time dateTime={realReport.created_at} title={formatLocalFullTime(realReport.created_at)}>{formatLocalShortTime(realReport.created_at)}</time></span>
          </div>
          {orderedSiblings.length > 1 && <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t('报告版本切换', 'Switch report version')} aria-busy={switchingVersion || undefined}>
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
            {switchingVersion && <span role="status" className="text-xs text-muted-foreground">{t('切换中…', 'Switching…')}</span>}
          </div>}
          <p className="break-words text-sm text-muted-foreground">{[realReport.bookmark_source, realReport.bookmark_author, realReport.bookmark_title].filter(Boolean).join(' · ')}</p>
          <p>{realReport.abstract}</p>
          <details className="clean-report-facts" aria-label={t('视频技术参数', 'Video specifications')}>
            <summary>
              <span>{t('视频参数：', 'Video · ')}{formatDuration(facts?.duration_seconds)}</span>
              {facts?.width && facts?.height && <span>· {facts.width}×{facts.height}</span>}
              {facts?.shot_count > 0 && <span>· {facts.shot_count}{t(' 镜头', ` ${plural(facts.shot_count, 'shot')}`)}</span>}
              {facts?.transcript_segment_count ? <span>· {facts.transcript_segment_count}{t(' 段转录', ` transcript ${plural(facts.transcript_segment_count, 'segment')}`)}</span> : null}
              <span className="ml-auto text-xs"><span className="clean-facts-expand">{t('展开详情', 'Show details')}</span><span className="clean-facts-collapse">{t('收起详情', 'Hide details')}</span></span>
            </summary>
            <div className="flex flex-wrap gap-x-4 gap-y-1 pt-1 tabular-nums">
              <span>{t('时长：', 'Duration · ')}{formatDuration(facts?.duration_seconds)}</span>
              {facts?.width && facts?.height && <span>{t('画面：', 'Resolution · ')}{facts.width}×{facts.height}{facts.aspect_ratio ? ` (${facts.aspect_ratio})` : ''}</span>}
              {facts?.fps && <span>{t('帧率：', 'Frame rate · ')}{Number(facts.fps).toFixed(2)} fps</span>}
              {facts?.shot_count > 0 && <span>{t('镜头 / 关键帧：', 'Shots / keyframes · ')}{facts.shot_count}{t(' 镜头 / ', ` ${plural(facts.shot_count, 'shot')} / `)}{facts.frame_count}{t(' 帧', ` ${plural(facts.frame_count, 'frame')}`)}</span>}
              {facts?.pacing && <span>{t('节奏：平均 ', 'Average shot length · ')}{facts.pacing.avg_shot_seconds.toFixed(1)}{t('s · 约 ', 's · ≈ ')}{facts.pacing.cuts_per_minute}{t(' 切/分', ' cuts/min')}</span>}
              {facts?.transcript_segment_count ? <span>{t('转录：', 'Transcript · ')}{facts.transcript_language || t('自动', 'Auto')} · {facts.transcript_segment_count}{t(' 段', ` ${plural(facts.transcript_segment_count, 'segment')}`)}</span> : null}
              {facts?.native_video_used ? <span>{t('画面输入：原生音视频流', 'Visual input · Native audio and video')}</span> : (facts?.model_options?.vision_mode_requested === 'native_video' ? <span>{t('画面输入：关键帧序列（已从原生视频流回退）', 'Visual input · Keyframes (native video fallback)')}</span> : null)}
              {effortText && <span>{t('思考深度：', 'Reasoning · ')}{effortText}</span>}
              {usageSummary && <span>{t('用量：', 'Tokens · ')}{usageSummary}</span>}
              {facts?.timings && (facts.timings.preprocess_seconds != null || facts.timings.transcribe_stage_seconds != null || facts.timings.total_before_analyze_seconds != null) && <span>{t('耗时：', 'Time · ')}{[
                facts.timings.preprocess_seconds != null ? t(`切镜 ${facts.timings.preprocess_seconds}s`, `Shot detection ${facts.timings.preprocess_seconds}s`) : '',
                facts.timings.transcribe_stage_seconds != null ? t(`转录 ${facts.timings.transcribe_stage_seconds}s${facts.timings.transcribe_device === 'cpu' ? ' (CPU)' : facts.timings.transcribe_device === 'cuda' ? ' (GPU)' : ''}`, `Transcription ${facts.timings.transcribe_stage_seconds}s${facts.timings.transcribe_device === 'cpu' ? ' (CPU)' : facts.timings.transcribe_device === 'cuda' ? ' (GPU)' : ''}`) : '',
                facts.timings.model_download_seconds ? t(`下载模型 ${facts.timings.model_download_seconds}s`, `Model download ${facts.timings.model_download_seconds}s`) : '',
              ].filter(Boolean).join(' · ')}</span>}
            </div>
          </details>
          {realReport.suggested_tags.length > 0 && <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground" role="group" aria-label={t('AI 建议标签', 'Suggested tags')}>
            <span>{t('AI 建议标签：', 'Suggested tags ')}</span>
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
                title={adopted ? t('已加入原视频标签', 'Already added to this video') : t(`点击将「${tag}」加入原视频标签`, `Add “${tag}” to the video`)}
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
        <nav aria-label={t('报告章节', 'Report chapters')} className="clean-outline">
          <ReaderPrefsBar size={readerSize} emphasis={readerEmphasis} onSizeChange={updateReaderSize} onEmphasisChange={updateReaderEmphasis} />
          <h2>{t('章节目录', 'Contents')}</h2>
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
            {realReport.question && <><h2>{t('研究问题', 'Research question')}</h2><CleanMarkdown content={realReport.question} /></>}
            {realReport.prompt_focus && <p className="text-sm text-muted-foreground">{t('指定分析焦点：', 'Analysis focus · ')}{realReport.prompt_focus}</p>}
          </header>}
          {realReport.highlights && <section className="clean-chapter-text" aria-label={t('核心速览', 'Highlights')}>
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
            const obsLabel = realReport.section_labels?.observation || t('观察', 'Observation');
            const methodLabel = realReport.section_labels?.method || t('方法', 'Method');
            const takeLabel = realReport.section_labels?.takeaway || t('启发', 'Takeaway');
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
          {validWebSources.length > 0 && <section className="clean-chapter-text" aria-label={t('联网检索参考来源', 'Web sources')}>
            <details className="grid gap-2">
              <summary className="cursor-pointer font-medium">{t('查看联网检索参考来源（', 'Web sources (')}{validWebSources.length}{t(' 条外部网页）', ')')}</summary>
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
              <summary className="cursor-pointer font-medium">{t('查看语音 / 歌词转录全文（', 'Full speech / lyrics transcript (')}{transcript.segments.length}{t(' 段 · ', ` ${plural(transcript.segments.length, 'segment')} · `)}{transcript.language || t('自动', 'Auto')} · {transcript.model}{t('）', ')')}</summary>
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

  if (selected) return <section className="clean-page"><header className="clean-heading"><h1>{t('报告不存在', 'Report not found')}</h1></header><Button className="clean-control w-fit rounded-lg" variant="outline" onClick={() => onSelect(null)}>{t('返回报告列表', 'Back to reports')}</Button></section>;

  const q = query.trim().toLowerCase();
  const hasFacetFilter = folderFilter !== 'all' || templateFilter !== 'all' || modelFilter !== 'all';
  const matchedReal = filteredByFacets.filter(item => matchesReportQuery(item, query) || Boolean(serverMatchedIds?.has(item.id)));
  const totalVisible = viewMode === 'grouped' ? reportGroups.length : matchedReal.length;
  const statusSummary = listLoading
    ? t('读取中…', 'Loading…')
    : viewMode === 'grouped'
      ? t(`${reportGroups.length} 条原片 · ${matchedReal.length} 份报告`, `${reportGroups.length} ${reportGroups.length === 1 ? 'video' : 'videos'} · ${matchedReal.length} ${matchedReal.length === 1 ? 'report' : 'reports'}`)
      : t(`${matchedReal.length} 份 AI 报告`, `${matchedReal.length} AI ${matchedReal.length === 1 ? 'report' : 'reports'}`);

  return <section className="clean-page clean-reports-page">
    <header className="clean-heading">
      <h1>{t('报告', 'Reports')}</h1>
      <p>{realReports.length > 0 ? t('同视频多版本以 3D 卡片堆叠呈现，拖拽或点击封面即可翻看版本，支持按收藏夹、模板与模型筛选。', 'Drag or click a cover to browse report versions for the same video. Filter by folder, template or model.') : t('在「设置」填写 AI API 后，可于「资料库」点击任意已下载视频的「分析 / 报告」生成图文报告。', 'Configure an AI provider in Settings, then select Analysis on a downloaded video in Library to create an illustrated report.')}</p>
    </header>
    {listError && <p role="alert" className="text-sm text-destructive">{localizedMessage(listError)}</p>}
    <div className="clean-tool-panel">
      <div className="clean-report-toolbar">
        <SearchField shellClassName="min-w-0 grow basis-64 max-w-xl" aria-label={t('搜索报告', 'Search reports')} placeholder={t('搜索标题、正文、模型、原片或摘要', 'Search reports, models or videos')} value={query} onChange={event => setQuery(event.target.value)} onClear={() => setQuery('')} />
        <div className="clean-report-toolbar-right">
          {realReports.length > 0 && <SegmentedStrip
            ariaLabel={t('报告归组模式', 'Group reports')}
            value={viewMode}
            onValueChange={next => updateViewMode(next as ReportsViewMode)}
            items={[
              { value: 'grouped', label: t('按视频叠卡', 'By video') },
              { value: 'flat', label: t('全部展开', 'Show all') },
            ]}
          />}
          {realReports.length > 0 && <div className="clean-seg-group" role="group" aria-label={t('报告排版视图', 'Report layout')}>
            <BeamHover radius={6}><button type="button" className="clean-seg-item inline-flex items-center gap-1" aria-pressed={layoutMode === 'grid'} onClick={() => updateLayoutMode('grid')}><LayoutGrid size={13} />{t('网格', 'Grid')}</button></BeamHover>
            <BeamHover radius={6}><button type="button" className="clean-seg-item inline-flex items-center gap-1" aria-pressed={layoutMode === 'list'} onClick={() => updateLayoutMode('list')}><List size={13} />{t('列表', 'List')}</button></BeamHover>
          </div>}
        </div>
      </div>
      {realReports.length > 0 && <div className="flex min-w-0 flex-wrap items-center gap-2">
        <div className="min-w-0"><Choice neutral identity compact label={t('按收藏夹筛选', 'Filter by folder')} value={folderFilter} options={[{ value: 'all', label: t('全部收藏', 'All folders') }, { value: 'unclassified', label: t('未分类', 'Unfiled') }, ...folders.map(folder => ({ value: String(folder.id), label: folder.name, folder }))]} onChange={setFolderFilter} /></div>
        <div className="min-w-0"><Choice neutral compact label={t('按模板筛选', 'Filter by template')} value={templateFilter} options={[{ value: 'all', label: t('全部模板', 'All templates') }, { value: 'research', label: t('深度研究', 'Deep research') }, { value: 'visual', label: t('视觉影像', 'Visual analysis') }, { value: 'tutorial', label: t('技术管线', 'Technical workflow') }, { value: 'interview', label: t('访谈观点', 'Interview insights') }]} onChange={setTemplateFilter} /></div>
        {modelOptions.length > 2 && <div className="min-w-0"><Choice neutral compact label={t('按模型筛选', 'Filter by model')} value={modelFilter} options={modelOptions} onChange={setModelFilter} /></div>}
        {(hasFacetFilter || Boolean(q)) && <BeamHover radius={8}><Button className="clean-control rounded-lg px-3.5" type="button" variant="outline" onClick={() => { setQuery(''); setFolderFilter('all'); setTemplateFilter('all'); setModelFilter('all'); }}>{t('清除筛选', 'Clear filters')}</Button></BeamHover>}
        <span className="clean-count ml-auto" role="status">{statusSummary}</span>
      </div>}
    </div>

    {!listLoading && realReports.length === 0 && !q && <Card className="clean-report-empty">
      <div className="grid gap-1.5">
        <h2 className="m-0 text-base font-semibold">{t('还没有生成 AI 研究报告', 'No AI reports yet')}</h2>
        <p className="m-0 text-sm text-muted-foreground">{t('前往「资料库」选择任意已下载视频点击「分析 / 报告」即可生成图文拆解。', 'Select Analysis on a downloaded video in Library to create an illustrated report.')}</p>
      </div>
    </Card>}

    {!listLoading && realReports.length > 0 && totalVisible === 0 && <p className="m-0 text-sm text-muted-foreground">{t('没有匹配的报告。可清除筛选条件或尝试其他关键词。', 'No matching reports. Clear the filters or try other keywords.')}</p>}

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
