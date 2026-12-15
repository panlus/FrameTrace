import { Action } from './HaloControls';
import { HaloCard } from './ui/halo-card';
import { HaloInput } from './ui/halo-input';
import { useEffect, useRef, useState } from 'react';
import type { Bookmark } from '../types';
import { chapterLink, timecode, type DemoReport } from '../demoReports';

import { SampleFrame } from './SampleFrame';
export { SampleFrame };

export function ReportReader({ report, bookmark, onBack }: { report: DemoReport; bookmark?: Bookmark; onBack: () => void }) {
  const [active, setActive] = useState(report.chapters[0].id);
  const chapters = useRef(new Map<string, HTMLElement>());
  const [jumpTime, setJumpTime] = useState('00:00');
  const [jumpError, setJumpError] = useState('');
  const [outlineOpen, setOutlineOpen] = useState(false);
  useEffect(() => {
    const media = window.matchMedia('(max-width: 1280px)');
    const update = () => setOutlineOpen(!media.matches);
    update();
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  useEffect(() => {
    if (!('IntersectionObserver' in window)) return;
    const observer = new IntersectionObserver(entries => {
      const visible = entries.filter(entry => entry.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
      if (visible) setActive((visible.target as HTMLElement).dataset.chapter || report.chapters[0].id);
    }, { rootMargin: '-12% 0px -60% 0px' });
    chapters.current.forEach(element => observer.observe(element));
    return () => observer.disconnect();
  }, [report]);
  function jump(id: string) {
    setActive(id);
    const target = chapters.current.get(id);
    target?.scrollIntoView({ behavior: 'auto', block: 'start' });
    target?.focus({ preventScroll: true });
    if (window.matchMedia('(max-width: 1280px)').matches) setOutlineOpen(false);
  }
  function jumpToTime() {
    const match = /^(\d{1,3}):([0-5]\d)$/.exec(jumpTime.trim());
    if (!match) { setJumpError('请输入 mm:ss 格式，例如 00:24。'); return; }
    const seconds = Number(match[1]) * 60 + Number(match[2]);
    const end = report.duration.split(':').map(Number);
    if (seconds > end[0] * 60 + end[1]) { setJumpError('时间超出这份示例的章节范围。'); return; }
    const chapter = [...report.chapters].reverse().find(item => item.seconds <= seconds);
    if (chapter) jump(chapter.id);
    setJumpError('');
  }
  return <article className="report-reader">
    <div className="report-toolbar no-print">
      <Action type="button" className="secondary" onClick={onBack}>← 所有分析报告</Action>
      <Action type="button" className="secondary" onClick={() => window.print()}>打印 / 保存 PDF</Action>
    </div>
    <div className="report-layout">
      <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><aside className="report-outline no-print" aria-label="报告章节">
        <details open={outlineOpen} onToggle={event => setOutlineOpen(event.currentTarget.open)}>
          <summary>阅读目录 <span>{report.chapters.length} 个章节</span></summary>
          <nav aria-label="章节定位">
        {report.chapters.map((chapter, index) => <Action type="button" key={chapter.id} aria-current={active === chapter.id ? 'location' : undefined} onClick={() => jump(chapter.id)}><span>0{index + 1} · {timecode(chapter.seconds)}</span>{chapter.title}</Action>)}
          </nav>
        <form className="report-time-jump" onSubmit={event => { event.preventDefault(); jumpToTime(); }}>
          <label htmlFor="report-time">按示例时间定位章节</label><HaloInput id="report-time" value={jumpTime} onChange={event => setJumpTime(event.target.value)} placeholder="00:24" maxLength={6} inputMode="numeric" /><Action type="submit">跳转</Action>
          {jumpError && <p role="alert">{jumpError}</p>}
        </form>
        </details>
      </aside></HaloCard>
      <div className="report-main">
    <header className="report-intro">
      <p className="eyebrow">CONCEPT STUDY / {report.category}</p>
      <h1>{report.title}</h1>
      <p>{report.abstract}</p>
      <div className="report-meta"><span>UI 示例 · V1</span><span>{report.chapters.length} 个章节</span><span>{report.date}</span></div>
    </header>
    <aside className="report-demo-notice">这是一份 UI 演示报告。章节、时间码与 SVG 构图草图均为人工设计推演，未解析原视频，不是视频截图或真实分析结果，也不会写入资料库。</aside>
      <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><div className="report-paper">
        <section className="report-summary"><h2>研究问题</h2><p>{report.question}</p><dl><div><dt>关联平台</dt><dd>{report.source}</dd></div><div><dt>当前收藏</dt><dd>{bookmark?.title || '当前资料库中未找到关联收藏'}</dd></div><div><dt>报告状态</dt><dd>仅前端示例 / 未完成真实分析</dd></div></dl><a href={report.videoUrl} target="_blank" rel="noopener noreferrer">打开关联原视频 ↗</a></section>
        {report.chapters.map((chapter, index) => <section key={chapter.id} className="report-chapter" data-chapter={chapter.id} tabIndex={-1} ref={node => { if (node) chapters.current.set(chapter.id, node); else chapters.current.delete(chapter.id); }}>
          <div className="report-chapter-kicker"><span>CHAPTER 0{index + 1}</span><span>{timecode(chapter.seconds)} — {chapter.end} · 示例时间</span></div>
          <h2>{chapter.title}</h2><p>{chapter.summary}</p>
          <figure><SampleFrame kind={chapter.kind} /><figcaption>原创 SVG 构图草图 · 仅示范分析版式，非原视频关键帧。</figcaption></figure>
          <h3>画面观察设想</h3><p>{chapter.observation}</p><h3>制作方法设想</h3><p>{chapter.method}</p><blockquote>{chapter.takeaway}</blockquote>
          <a className="report-source-jump no-print" href={chapterLink(report, chapter.seconds)} target="_blank" rel="noopener noreferrer">在原平台打开 {timecode(chapter.seconds)} ↗</a><small className="report-source-note">跳转使用平台时间参数；示例时间与原视频内容尚未核验。</small>
        </section>)}
        <footer className="report-end"><p>FrameTrace · 概念研究示例</p><p>真实转写、关键帧提取与 AI 分析尚未实现。此页面仅演示未来报告的阅读体验。</p><Action className="secondary no-print" type="button" onClick={onBack}>返回报告列表</Action></footer>
      </div></HaloCard>
      </div>
    </div>
  </article>;
}
