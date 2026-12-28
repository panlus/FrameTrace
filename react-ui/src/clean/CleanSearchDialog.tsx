import { localizedMessage, t, uiError, useLanguage } from './i18n';
import { useEffect, useState } from 'react';
import { BookOpenText, Film, FileText, MessageSquareText, Search } from 'lucide-react';
import { api, isAbort } from '../api';
import { timecode } from './formatTime';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { BeamHover, CleanDialog, SearchField, SegmentedStrip } from './CleanControls';
import type { GlobalSearchResponse, CleanNotify, UiMessage, ReportFocusTarget, SearchHit, SearchScope } from '../types';

function kindMeta(kind: SearchHit['kind']): { label: string; icon: typeof Film } {
  switch (kind) {
    case 'bookmark': return { label: t('收藏资料', 'Saved video'), icon: Film };
    case 'report_meta': return { label: t('报告总览', 'Report overview'), icon: FileText };
    case 'report_chapter': return { label: t('报告章节', 'Report chapters'), icon: BookOpenText };
    case 'transcript_segment': return { label: t('语音转录', 'Transcript'), icon: MessageSquareText };
  }
}

export function CleanSearchDialog({
  onClose,
  onLocateBookmark,
  onOpenReport,
  notify,
}: {
  onClose: () => void;
  onLocateBookmark: (bookmarkId: number) => void;
  onOpenReport: (reportId: number, focus?: Omit<ReportFocusTarget, 'nonce'>) => void;
  notify?: CleanNotify;
}) {
  useLanguage();
  const [query, setQuery] = useState('');
  const [scope, setScope] = useState<SearchScope>('all');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<UiMessage>('');
  const [data, setData] = useState<GlobalSearchResponse | null>(null);

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setData(null);
      setError('');
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError('');
    const timer = window.setTimeout(() => {
      void api.search(trimmed, { scope, limit: 60 }, controller.signal)
        .then(result => {
          if (!controller.signal.aborted) setData(result);
        })
        .catch(reason => {
          if (!controller.signal.aborted && !isAbort(reason)) {
            setError(uiError(reason));
          }
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 180);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [query, scope]);

  function handleSelectHit(hit: SearchHit) {
    if (hit.kind === 'bookmark') {
      onClose();
      onLocateBookmark(hit.bookmark_id);
      return;
    }
    if (hit.kind === 'report_meta' && hit.report_id) {
      onClose();
      onOpenReport(hit.report_id);
      return;
    }
    if (hit.kind === 'report_chapter' && hit.report_id) {
      onClose();
      onOpenReport(hit.report_id, {
        reportId: hit.report_id,
        chapterId: hit.chapter_id,
        startSeconds: hit.start_seconds,
      });
      return;
    }
    if (hit.kind === 'transcript_segment') {
      const target = hit.report_id ?? hit.latest_report_id;
      if (target) {
        onClose();
        onOpenReport(target, {
          reportId: target,
          segmentId: hit.segment_id,
          startSeconds: hit.start_seconds,
        });
      } else {
        onClose();
        onLocateBookmark(hit.bookmark_id);
        notify?.(t('该视频尚未生成分析报告，已为您定位到资料库原视频。', 'This video has no report yet. Opened it in Library.'), 'info');
      }
    }
  }

  const counts = data?.counts;
  const trimmed = query.trim();

  return <CleanDialog title={t('全库全文检索', 'Search library')} onClose={onClose}>
    <div className="grid gap-3">
      <SearchField
        autoFocus
        aria-label={t('全库检索关键词', 'Search keywords')}
        placeholder={t('搜索收藏标题/笔记、报告章节正文、或语音/歌词转录…', 'Search videos, reports or speech…')}
        value={query}
        onChange={event => setQuery(event.target.value)}
        onClear={() => setQuery('')}
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <SegmentedStrip
          className="flex-wrap" ariaLabel={t('检索范围', 'Search scope')}
          value={scope}
          onValueChange={next => setScope(next as SearchScope)}
          items={[
            { value: 'all', label: counts ? t(`全部 (${counts.total})`, `All (${counts.total})`) : t('全部', 'All') },
            { value: 'bookmarks', label: counts ? t(`收藏 (${counts.bookmarks})`, `Saved (${counts.bookmarks})`) : t('收藏', 'Saved') },
            { value: 'reports', label: counts ? t(`报告 (${counts.reports})`, `Reports (${counts.reports})`) : t('报告', 'Reports') },
            { value: 'transcripts', label: counts ? t(`转录 (${counts.transcripts})`, `Transcripts (${counts.transcripts})`) : t('转录', 'Transcripts') },
          ]}
        />
        <span className="text-xs text-muted-foreground tabular-nums" role="status">
          {loading ? t('正在检索…', 'Searching…') : trimmed && data ? t(`命中 ${data.results.length} 条${data.counts.total > data.results.length ? ` / 共 ${data.counts.total} 条` : ''}`, `${data.results.length}${data.counts.total > data.results.length ? ` of ${data.counts.total}` : ''} ${data.counts.total === 1 ? 'result' : 'results'}`) : t('支持中文短词与多词组合（空格分隔）', 'Separate keywords with spaces. Short Chinese terms are supported.')}
        </span>
      </div>

      {error && <p role="alert" className="m-0 text-sm text-destructive">{localizedMessage(error)}</p>}

      {!trimmed && <div className="clean-search-empty">
        <Search aria-hidden="true" size={20} className="text-muted-foreground" />
        <p className="m-0 text-sm text-muted-foreground">{t('输入技法术语、镜头风格、台词/歌词或模型名称，一键直达对应收藏、报告章节或时间码句段。', 'Enter a technique, shot style, line of dialogue, lyric or model name to jump to a video, chapter or timecode.')}</p>
      </div>}

      {trimmed && !loading && data && data.results.length === 0 && <div className="clean-search-empty">
        <p className="m-0 text-sm text-muted-foreground">{t('未找到与「', 'No results for “')}{trimmed}{t('」匹配的内容，可切换范围或更换关键词。', '”. Change the scope or try another keyword.')}</p>
      </div>}

      {data && data.results.length > 0 && <div className="clean-search-results" role="list" aria-label={t('全库检索结果', 'Search results')}>
        {data.results.map(hit => {
          const meta = kindMeta(hit.kind);
          const Icon = meta.icon;
          const heading = hit.kind === 'report_chapter'
            ? t(`${hit.chapter_title || `第 ${hit.chapter_index ?? ''} 章`} · ${hit.report_title || hit.bookmark_title}`, `${hit.chapter_title || `Chapter ${hit.chapter_index ?? ''}`} · ${hit.report_title || hit.bookmark_title}`)
            : hit.kind === 'report_meta' || hit.report_id
              ? (hit.report_title || hit.bookmark_title)
              : hit.bookmark_title;
          const actionHint = hit.kind === 'bookmark'
            ? t('定位原视频', 'Find video in Library')
            : hit.kind === 'report_chapter'
              ? t('直达章节', 'Open chapter')
              : hit.kind === 'report_meta'
                ? t('阅读报告', 'Read report')
                : hit.latest_report_id
                  ? t('定位转录时间码', 'Jump to timecode')
                  : t('定位原视频', 'Find video in Library');
          return <BeamHover key={`${hit.kind}-${hit.id}`} inline={false} radius={10}>
            <button type="button" role="listitem" className="clean-search-hit" onClick={() => handleSelectHit(hit)}>
              <div className="flex flex-wrap items-center gap-1.5 text-xs">
                <Badge variant="outline"><Icon aria-hidden="true" size={12} />{meta.label}</Badge>
                {hit.start_seconds !== null && hit.start_seconds !== undefined && (
                  <time className="clean-timecode">{timecode(Math.round(hit.start_seconds))}</time>
                )}
                {hit.report_model && <Badge variant="secondary">{hit.report_model}</Badge>}
                <span className="ml-auto text-xs text-muted-foreground">{actionHint}</span>
              </div>
              <div className="clean-search-hit-title">{heading}</div>
              {hit.kind !== 'bookmark' && <div className="truncate text-xs text-muted-foreground">{t('原片：', 'Video · ')}{hit.bookmark_title}</div>}
              {hit.snippet_parts.length > 0 && <p className="clean-search-hit-snippet">
                {hit.snippet_parts.map((part, idx) => part.hit
                  ? <mark key={idx} className="clean-search-mark">{part.text}</mark>
                  : <span key={idx}>{part.text}</span>)}
              </p>}
            </button>
          </BeamHover>;
        })}
      </div>}

      <footer className="clean-dialog-actions flex items-center justify-between gap-3 border-t border-border pt-3">
        <span className="text-xs text-muted-foreground">{t('快捷键：Ctrl + K 随时呼出全库检索', 'Press Ctrl + K to search from any page')}</span>
        <Button className="clean-control rounded-lg" type="button" variant="outline" onClick={onClose}>{t('关闭', 'Close')}</Button>
      </footer>
    </div>
  </CleanDialog>;
}
