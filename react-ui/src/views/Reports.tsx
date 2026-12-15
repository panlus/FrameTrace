import { HaloCard } from '../components/ui/halo-card';
import { Button as PlainButton } from '@base-ui/react/button';
import { HaloBadge } from '../components/ui/halo-badge';
import { Action } from '../components/HaloControls';
import type { Bookmark } from '../types';
import { DEMO_REPORTS, reportForVideo } from '../demoReports';
import { ReportReader, SampleFrame } from '../components/ReportReader';
import '../reports.css';

export function Reports({ bookmarks, selected, onSelect }: { bookmarks: Bookmark[]; selected: string | null; onSelect: (id: string | null) => void }) {
  const report = DEMO_REPORTS.find(item => item.id === selected);
  if (report) return <ReportReader key={report.id} report={report} bookmark={bookmarks.find(item => reportForVideo(item)?.id === report.id)} onBack={() => onSelect(null)} />;
  return <section className="reports-view">
    <header className="page-heading"><p className="eyebrow">FROM FRAMES TO INSIGHT</p><h1>分析报告</h1><p>把观看中的灵感，整理成可复用的创作方法。</p></header>
    <div className="report-demo-notice">2 份前端演示报告 · 真实分析尚未接入。示例通过稳定视频链接关联现有收藏，不创建数据库记录，不计入已分析数量。</div>
    {selected && <p role="status">此报告不存在，已显示报告列表。</p>}
    <div className="report-list-heading"><h2>概念研究</h2><span>02 UI DEMOS / 00 REAL REPORTS</span></div>
    <div className="report-grid">{DEMO_REPORTS.map(item => {
      const bookmark = bookmarks.find(video => reportForVideo(video)?.id === item.id);
      return <HaloCard padding="none" translucent={false} interactive role="article" className="report-card" key={item.id}>
        <PlainButton type="button" className="report-cover" onClick={() => onSelect(item.id)} aria-label={`阅读示例：${item.title}`}><SampleFrame kind={item.cover} /><HaloBadge className="report-cover-badge">UI DEMO · 非真实分析</HaloBadge></PlainButton>
        <div className="report-card-copy"><div className="report-card-meta"><span>{item.category} · V1</span><span>{item.chapters.length} 章</span></div><h2><PlainButton type="button" onClick={() => onSelect(item.id)}>{item.title}</PlainButton></h2><p className="report-card-summary">{item.abstract}</p><p className="report-linked" title={bookmark?.title}>{bookmark ? `已关联收藏 · ${bookmark.title}` : `${item.source} · 关联收藏当前不在资料库中`}</p><div className="report-card-footer"><span>{item.date}</span><Action type="button" className="report-read-action ft-primary-glow" onClick={() => onSelect(item.id)}>阅读示例 →</Action></div></div>
      </HaloCard>;
    })}</div>
    <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><section className="report-next"><h2>从收藏，到真正的研究</h2><p>当前可保存视频链接、组织标签和笔记，并查看下载任务。真实转写、关键帧提取与报告生成将在后续接入；其他视频的分析操作会如实显示尚未实现。</p></section></HaloCard>
  </section>;
}
