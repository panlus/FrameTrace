import { useEffect, useState } from 'react';
import { BookOpenText, Film, FileText, MessageSquareText, Search } from 'lucide-react';
import { api, errorMessage, isAbort } from '../api';
import { timecode } from './formatTime';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { BeamHover, CleanDialog, SearchField, SegmentedStrip } from './CleanControls';
import type { GlobalSearchResponse, Notify, ReportFocusTarget, SearchHit, SearchScope } from '../types';

function kindMeta(kind: SearchHit['kind']): { label: string; icon: typeof Film } {
  switch (kind) {
    case 'bookmark': return { label: '收藏资料', icon: Film };
    case 'report_meta': return { label: '报告总览', icon: FileText };
    case 'report_chapter': return { label: '报告章节', icon: BookOpenText };
    case 'transcript_segment': return { label: '语音转录', icon: MessageSquareText };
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
  notify?: Notify;
}) {
  const [query, setQuery] = useState('');
  const [scope, setScope] = useState<SearchScope>('all');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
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
            setError(errorMessage(reason));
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
        notify?.('该视频尚未生成分析报告，已为您定位到资料库原视频。', 'info');
      }
    }
  }

  const counts = data?.counts;
  const trimmed = query.trim();

  return <CleanDialog title="全库全文检索" onClose={onClose}>
    <div className="grid gap-3">
      <SearchField
        autoFocus
        aria-label="全库检索关键词"
        placeholder="搜索收藏标题/笔记、报告章节正文、或语音/歌词转录…"
        value={query}
        onChange={event => setQuery(event.target.value)}
        onClear={() => setQuery('')}
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <SegmentedStrip
          ariaLabel="检索范围"
          value={scope}
          onValueChange={next => setScope(next as SearchScope)}
          items={[
            { value: 'all', label: counts ? `全部 (${counts.total})` : '全部' },
            { value: 'bookmarks', label: counts ? `收藏 (${counts.bookmarks})` : '收藏' },
            { value: 'reports', label: counts ? `报告 (${counts.reports})` : '报告' },
            { value: 'transcripts', label: counts ? `转录 (${counts.transcripts})` : '转录' },
          ]}
        />
        <span className="text-xs text-muted-foreground tabular-nums" role="status">
          {loading ? '正在检索…' : trimmed && data ? `命中 ${data.results.length} 条${data.counts.total > data.results.length ? ` / 共 ${data.counts.total} 条` : ''}` : '支持中文短词与多词组合（空格分隔）'}
        </span>
      </div>

      {error && <p role="alert" className="m-0 text-sm text-destructive">{error}</p>}

      {!trimmed && <div className="clean-search-empty">
        <Search aria-hidden="true" size={20} className="text-muted-foreground" />
        <p className="m-0 text-sm text-muted-foreground">输入技法术语、镜头风格、台词/歌词或模型名称，一键直达对应收藏、报告章节或时间码句段。</p>
      </div>}

      {trimmed && !loading && data && data.results.length === 0 && <div className="clean-search-empty">
        <p className="m-0 text-sm text-muted-foreground">未找到与「{trimmed}」匹配的内容，可切换范围或更换关键词。</p>
      </div>}

      {data && data.results.length > 0 && <div className="clean-search-results" role="list" aria-label="全库检索结果">
        {data.results.map(hit => {
          const meta = kindMeta(hit.kind);
          const Icon = meta.icon;
          const heading = hit.kind === 'report_chapter'
            ? `${hit.chapter_title || `第 ${hit.chapter_index ?? ''} 章`} · ${hit.report_title || hit.bookmark_title}`
            : hit.kind === 'report_meta' || hit.report_id
              ? (hit.report_title || hit.bookmark_title)
              : hit.bookmark_title;
          const actionHint = hit.kind === 'bookmark'
            ? '定位原视频'
            : hit.kind === 'report_chapter'
              ? '直达章节'
              : hit.kind === 'report_meta'
                ? '阅读报告'
                : hit.latest_report_id
                  ? '定位转录时间码'
                  : '定位原视频';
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
              {hit.kind !== 'bookmark' && <div className="truncate text-xs text-muted-foreground">原片：{hit.bookmark_title}</div>}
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
        <span className="text-xs text-muted-foreground">快捷键：Ctrl + K 随时呼出全库检索</span>
        <Button className="clean-control rounded-lg" type="button" variant="outline" onClick={onClose}>关闭</Button>
      </footer>
    </div>
  </CleanDialog>;
}
