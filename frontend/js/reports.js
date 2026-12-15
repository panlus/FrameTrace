/* UI-only concept studies. Never written to SQLite or counted as analyzed videos. */
import { el, icon, safeWebUrl } from './components.js';
const spaceChapters = [
  { id: 'line', time: '00:00', end: '00:42', title: '一条线，建立观看方向', kind: 0,
    summary: '用稀疏线条在深色空间中建立方向。示例把注意力放在线的出现次序、留白和视觉重心，而不是具体物体。',
    observation: '先出现的水平线提供参照；随后偏离中心的斜线改变观看方向。线的数量保持有限，让每次新增都能被察觉。',
    annotation: '标注 A · 主线指向右上；标注 B · 大面积留白保留呼吸。',
    method: '制作设想：两组矢量路径按顺序显现；将长度、透明度与位移分开控制，避免所有变化同时发生。',
    takeaway: '可迁移原则：先给观看者一个稳定的参照，再引入变化。' },
  { id: 'space', time: '00:42', end: '01:34', title: '从线框，走向空间层次', kind: 1,
    summary: '重复的框架产生纵深暗示。这个段落用尺度与遮挡关系说明“空间感”如何由简单的二维形状构成。',
    observation: '外层框架承担边界，内层框架逐级缩小。紫色偏移面制造前后关系，青色边缘作为持续的视觉锚点。',
    annotation: '标注 A · 框架尺度递减；标注 B · 偏移色面提示前后层次。',
    method: '制作设想：复用同一矩形路径，按固定比例缩放；错开透明度与位移的关键帧。无需假设使用了特定三维软件。',
    takeaway: '可迁移原则：让尺度、遮挡与节奏共同描述空间。' },
  { id: 'rhythm', time: '01:34', end: '02:18', title: '聚合与留白，完成节奏回收', kind: 2,
    summary: '从分散到聚合，再让画面恢复疏朗。示例展示结束段如何回应开头的视觉元素，而非不断叠加新信息。',
    observation: '线条以不同间距排列，汇向同一视觉中心。末段回收高亮区域，仅留下少数明确的方向线。',
    annotation: '标注 A · 汇聚位置成为注意力中心；标注 B · 外围稀疏线段降低密度。',
    method: '制作设想：用同一个进度参数驱动多个元素，但加入少量时间偏移；最后降低密度与亮度，让结尾有停留空间。',
    takeaway: '可迁移原则：结尾的清晰度来自信息回收，而非元素堆叠。' },
];
const editChapters = [
  { id: 'direction', time: '00:00', end: '00:24', title: '建立方向，让第一眼有所停留', kind: 3,
    summary: '以一个稳定的主景建立空间，再用一处高亮引导视线。让观众先理解画面关系，是这份镜头设计的起点。',
    observation: '构图设想：主体位于画面右侧，左侧保持低信息密度。斜向引导线把入口与主体连起来，亮部面积保持克制。',
    annotation: '标注 A · 主体落在右侧视觉支点；标注 B · 前景边界引导视线。',
    method: '制作设想：先确定主光与主体位置，再决定是否加入缓慢推进。运动应增强已有方向，避免一开始就使用多个竞争焦点。',
    takeaway: '可迁移原则：先让构图明确，再让运动发生。' },
  { id: 'cut', time: '00:24', end: '00:58', title: '承接视线，组织镜头之间的关系', kind: 4,
    summary: '用相邻镜头的重心与运动方向建立联系。即使景别改变，也为视线保留一个可接续的位置。',
    observation: '剪辑设想：从较宽的环境构图切到细节构图，关键形状保持相近位置。色彩和方向承担连续性，不要求所有画面元素一致。',
    annotation: '标注 A · 两个镜头共享重心；标注 B · 相近轮廓形成形状呼应。',
    method: '制作设想：将候选镜头并排比较，在切点前后检查焦点的位置。先判断形状与视线，再微调剪辑时刻。',
    takeaway: '可迁移原则：切换信息时，保留一个容易跟随的线索。' },
  { id: 'release', time: '00:58', end: '01:26', title: '由密到疏，为结尾留下停顿', kind: 5,
    summary: '以变化较密的中段建立推进感，再通过更长的停留完成回收。把最后一个画面留给主题，而不是继续增加信息。',
    observation: '节奏设想：镜头组由短到长逐渐放缓，最终回到开头的视觉支点。停顿长度应在取得真实音轨后重新判断。',
    annotation: '标注 A · 短镜头形成推进；标注 B · 末段延长停留。',
    method: '制作设想：先用无声版本检查画面节奏，再试听音乐与环境声，分别记录画面切点与声音转折。',
    takeaway: '可迁移原则：让停顿参与叙事，给主题一个被记住的时刻。' },
];

// An array registry intentionally permits multiple report versions for one URL.
// Source URLs are saved normalized links; titles, timecodes and drawings are authored concepts.
export const REPORTS = [
  { id: 'youtube-direction-v1', videoUrl: 'https://www.youtube.com/watch?v=k2OVPycHNfA', source: 'YouTube',
    videoTitle: '待核实的 YouTube 链接', title: '视觉引导与镜头节奏', category: '镜头语言', version: 1,
    date: '2026-10-26', duration: '01:26', cover: 3, chapters: editChapters,
    abstract: '从第一眼的视觉支点，到镜头间的视线承接，再到结尾的停顿：组织一条清晰的观看路径。',
    question: '如何用构图、剪辑衔接与停顿，把分散镜头组织成有方向的叙事？',
    summary: '本篇设计路线分为建立方向、承接视线与节奏收束三个阶段。围绕这一条收藏链接，先提出可复用的观察框架，再为后续核验保留空间。',
    findings: [['先让构图明确', '主体、亮部与引导线共同建立第一眼的方向。'], ['为切换保留线索', '用位置、形状或运动延续镜头之间的观看关系。'], ['让停顿参与叙事', '减少末段信息密度，用更长停留完成主题回收。']] },
  { id: 'vimeo-space-v1', videoUrl: 'https://vimeo.com/20351423', source: 'Vimeo',
    videoTitle: '待核实的 Vimeo 链接', title: '线条与空间形态', category: '动态设计', version: 1,
    date: '2026-10-26', duration: '02:18', cover: 1, chapters: spaceChapters,
    abstract: '以线条、框架与留白为线索，推演二维形状如何表达方向、空间层次与聚合节奏。',
    question: '只使用少量抽象线条，如何让观众感到方向、深度与节奏的变化？',
    summary: '本篇以建立方向、构造层次、聚合与回收为三段设计路线。用同一套几何元素贯穿始终，探索少量形状的组织潜力。',
    findings: [['先建立参照', '用稳定主线与明确留白，让后续变化更容易被辨认。'], ['用关系描述空间', '尺度递减与遮挡，比增加形状数量更有效地表现纵深。'], ['让结尾回收信息', '从聚合回到疏朗，使开头的视觉元素得到回应。']] },
];

export function reportsForVideo(itemOrUrl, registry = REPORTS) {
  const url = typeof itemOrUrl === 'string' ? itemOrUrl : itemOrUrl?.url;
  if (!url) return [];
  return registry.filter(report => report.videoUrl === url)
    .sort((a, b) => b.version - a.version || b.date.localeCompare(a.date));
}

function button(label, action, className = 'report-button') {
  const node = el('button', className, label); node.type = 'button';
  if (action) node.addEventListener('click', action); return node;
}
function badge(report) { return el('span', 'report-category', `${report.category} · V${report.version}`); }
function artwork(kind = 0) {
  const node = el('div', `report-art report-art-${kind}`);
  // Only fixed authored SVG enters innerHTML; no API/user content does.
  const compositions = [
    '<path d="M60 248H555M80 285L475 82M153 304L520 91" stroke="#62e6ff" stroke-width="2"/><path d="M235 278L496 127M260 297L520 149" stroke="#b69bff" stroke-width="8" opacity=".65"/><path d="M55 66h48m-24-24v48M547 278h28m-14-14v28" stroke="#5b7299"/><circle cx="408" cy="126" r="11" fill="#081428" stroke="#8dedff" stroke-width="2"/><text x="430" y="122">A</text><text x="160" y="135">B</text>',
    '<path d="M89 68h382v232H89zM135 96h290v176H135zM180 124h198v120H180zM217 148h124v72H217z" stroke="#65dfff" stroke-width="2"/><path d="M89 68l128 80M471 68l-130 80M89 300l128-80M471 300l-130-80" stroke="#5397e4" opacity=".6"/><path d="M378 124l145-52v202l-145-30Z" fill="#9671f8" opacity=".22" stroke="#b9a1ff" stroke-width="2"/><circle cx="280" cy="185" r="13" stroke="#b79aff" stroke-width="2"/><text x="239" y="110">A</text><text x="490" y="181">B</text>',
    '<path d="M60 82l276 102M50 128l286 56M45 188l291-4M61 248l275-64M88 300l248-116M150 44l186 140M248 32l88 152M401 48l-65 136M517 87L336 184M568 159l-232 25M535 252l-199-68M428 306l-92-122" stroke="#62e6ff" stroke-width="2" opacity=".75"/><path d="M72 112l264 72M113 280l223-96M464 282l-128-98" stroke="#b598ff" stroke-width="4"/><circle cx="336" cy="184" r="34" fill="#122542" stroke="#9deaff" stroke-width="2"/><circle cx="336" cy="184" r="8" fill="#a5f0ff"/><text x="384" y="180">A</text><text x="105" y="54">B</text>',
    '<path d="M42 287L426 178M78 63L426 178M42 287H598M426 178L598 287" stroke="#5c91b5" stroke-width="2"/><path d="M432 82h78v175h-78z" fill="#6fe1ed" fill-opacity=".09" stroke="#80dcea" stroke-width="2"/><path d="M98 222l327-43" stroke="#a899ed" stroke-width="3"/><circle cx="466" cy="148" r="20" stroke="#b9edf5" stroke-width="2"/><path d="M451 170v55m30-55v55" stroke="#b9edf5" stroke-width="2"/><text x="516" y="110">A</text><text x="142" y="246">B</text>',
    '<path d="M34 65h252v226H34zM354 65h252v226H354z" stroke="#588ca9" stroke-width="2"/><path d="M70 248l144-125 50 125M400 248l111-125 71 125" stroke="#8de2ec" stroke-width="3"/><circle cx="214" cy="123" r="17" stroke="#b9a5ed" stroke-width="3"/><circle cx="511" cy="123" r="17" stroke="#b9a5ed" stroke-width="3"/><path d="M286 123h68m-14-8 14 8-14 8" stroke="#b9a5ed" stroke-width="2"/><text x="220" y="98">A</text><text x="536" y="248">B</text>',
    '<path d="M55 95h47v165H55zM115 95h47v165h-47zM175 95h65v165h-65zM253 95h99v165h-99zM365 95h220v165H365z" stroke="#85d5e5" stroke-width="2"/><path d="M55 293h530M55 283v20m530-20v20" stroke="#637d9d"/><path d="M70 177h17m43 0h17m42 0h37m41 0h72m41 0h189" stroke="#b6a2ec" stroke-width="3"/><text x="96" y="75">A</text><text x="466" y="75">B</text>',
  ];
  node.innerHTML = `<svg viewBox="0 0 640 360" role="img" aria-label="原创构图草图，非视频截图"><rect width="640" height="360" fill="#081122"/><path d="M0 60h640M0 120h640M0 180h640M0 240h640M0 300h640M80 0v360M160 0v360M240 0v360M320 0v360M400 0v360M480 0v360M560 0v360" stroke="#1c2f4d" opacity=".32"/>${compositions[kind]}</svg>`;
  return node;
}
function figure(kind, caption) {
  const node = el('figure', 'report-figure');
  node.append(artwork(kind), el('figcaption', '', `构图草图 · ${caption}`)); return node;
}
function conceptHint() {
  return el('p', 'report-concept-hint', '概念研究 · 章节、时间码与画面为设计推演，未解析原视频。');
}
function metadata(report) {
  const node = el('dl', 'report-metadata');
  [['关联平台', report.source], ['收藏视频', report.videoTitle], ['章节 / 版本', `${report.chapters.length} 章 · V${report.version}`], ['整理日期', report.date]].forEach(([label, value]) => {
    const entry = el('div'); entry.append(el('dt', '', label), el('dd', '', value)); node.append(entry);
  }); return node;
}
function sourceLink(report, className = 'report-button') {
  const link = el('a', className, '打开原视频');
  link.href = safeWebUrl(report.videoUrl); link.target = '_blank'; link.rel = 'noopener noreferrer';
  link.append(icon('external')); return link;
}
export function mountReports(container, { initialReportId = null, onOpenVideo = () => {} } = {}) {
  container.classList.add('reports-host');
  let observer = null;
  let disposed = false;
  const release = () => { observer?.disconnect(); observer = null; document.body.classList.remove('report-print-ready'); };
  function begin(mode) {
    release(); container.replaceChildren(); container.dataset.reportLevel = mode;
    const shell = el('div', `report-shell report-${mode}`); container.append(shell); return shell;
  }
  function focusHeading() {
    container.querySelector('[data-report-heading]')?.focus({ preventScroll: true });
    container.scrollIntoView({ block: 'start', behavior: 'instant' });
  }
  function heading(text) { const node = el('h2', 'report-title', text); node.tabIndex = -1; node.dataset.reportHeading = ''; return node; }
  function openVideo(report) { return onOpenVideo(report.videoUrl); }
  function breadcrumbs(shell, report) {
    const nav = el('nav', 'report-breadcrumbs'); nav.setAttribute('aria-label', '报告层级导航');
    nav.append(button('← 分析报告', () => { list(); focusHeading(); }, 'report-text-button'), el('span', '', '/'));
    const here = el('span', '', report.title); here.setAttribute('aria-current', 'page'); nav.append(here); shell.append(nav);
  }
  function list() {
    const shell = begin('list');
    const head = el('div', 'report-list-heading');
    head.append(el('p', 'eyebrow', 'ANALYSIS / REPORTS'), heading('分析报告'), el('p', 'report-lead', '从一个画面，到一套可以复用的创作思路。')); shell.append(head);
    const counts = el('div', 'report-list-meta'); counts.append(el('span', '', '已生成报告 0'), el('span', '', `${REPORTS.length} 篇概念研究`)); shell.append(counts, conceptHint());
    const grid = el('div', 'report-grid cards-grid');
    REPORTS.forEach(report => {
      const card = el('article', 'report-card video-card'); card.dataset.reportId = report.id;
      const cover = button('', () => { reader(report); focusHeading(); }, 'report-card-cover');
      cover.setAttribute('aria-label', `阅读报告：${report.title}`); cover.append(artwork(report.cover));
      cover.append(el('span', 'report-cover-label', `${report.source} / STUDY ${String(REPORTS.indexOf(report) + 1).padStart(2, '0')}`));
      const content = el('div', 'report-card-content');
      const title = el('h3'); title.append(button(report.title, () => { reader(report); focusHeading(); }, 'report-card-title'));
      content.append(badge(report), title, el('p', 'report-card-source', `${report.source} · ${report.videoTitle}`), el('p', 'report-card-abstract', report.abstract));
      const facts = el('div', 'report-card-facts'); facts.append(el('span', '', `${report.chapters.length} 章 · ${report.chapters.length} 幅构图`), el('time', '', report.date)); facts.lastChild.dateTime = report.date;
      content.append(facts);
      const actions = el('div', 'report-card-actions card-actions');
      const view = button('阅读报告', () => { reader(report); focusHeading(); }, 'card-action'); view.prepend(icon('book'));
      const library = button('关联收藏', () => openVideo(report), 'card-action'); library.prepend(icon('bookmark')); library.setAttribute('aria-label', `查看关联收藏：${report.videoTitle}`);
      actions.append(view, library); card.append(cover, content, actions); grid.append(card);
    });
    shell.append(grid);
  }
  function reader(report, initialId) {
    const chapters = report.chapters;
    const shell = begin('reader'); shell.dataset.reportId = report.id;
    document.body.classList.add('report-print-ready'); breadcrumbs(shell, report);
    const header = el('header', 'report-reader-header');
    const titleWrap = el('div'); titleWrap.append(badge(report), heading(report.title), el('p', 'report-lead', report.abstract));
    const actions = el('div', 'report-reader-actions');
    actions.append(button('打印 / 另存 PDF', () => window.print(), 'primary-button'), button('查看关联收藏', () => openVideo(report)), sourceLink(report));
    header.append(titleWrap, actions); shell.append(header, conceptHint(), metadata(report));
    const layout = el('div', 'report-reader-layout');
    const rail = el('aside', 'report-rail'); rail.setAttribute('aria-label', '章节目录');
    rail.append(el('p', 'report-rail-title', '本篇目录'), el('p', 'report-rail-note', '时间码仅跳转章节，不播放视频。'));
    const toc = el('nav', 'report-toc'); toc.setAttribute('aria-label', '报告章节'); rail.append(toc);
    const article = el('article', 'report-article'); const targets = new Map();
    function jump(id) {
      const target = targets.get(id); if (!target) return;
      const reduced = document.documentElement.dataset.reducedMotion === 'true' || matchMedia('(prefers-reduced-motion: reduce)').matches;
      target.scrollIntoView({ behavior: reduced ? 'instant' : 'smooth', block: 'start' }); target.focus({ preventScroll: true });
      toc.querySelectorAll('button').forEach(node => node.setAttribute('aria-current', node.dataset.target === id ? 'location' : 'false'));
    }
    function section(id, title, kicker) {
      const node = el('section', 'report-section'); node.id = `${report.id}-${id}`; node.tabIndex = -1; targets.set(id, node);
      if (kicker) node.append(el('p', 'report-section-kicker', kicker)); node.append(el('h3', '', title)); article.append(node);
      const link = button(title, () => jump(id), 'report-toc-link'); link.dataset.target = id; toc.append(link); return node;
    }
    const executive = section('summary', '执行概览', '01 / EXECUTIVE OVERVIEW');
    executive.append(el('p', 'report-body-large', report.question), el('p', '', report.summary));
    const findings = el('div', 'report-findings');
    report.findings.forEach(([title, text], index) => {
      const item = el('div'); item.append(el('span', 'report-index', `0${index + 1}`), el('h4', '', title), el('p', '', text)); findings.append(item);
    }); executive.append(el('h4', 'report-subheading', '设计要点'), findings);
    const timeline = section('timeline', '时间线导航', '02 / CHAPTER MAP'); timeline.append(el('p', '', '点击时间段可定位到相应章节，沿设计路线逐段阅读。'));
    const timebar = el('div', 'report-timeline');
    chapters.forEach((chapter, index) => { const item = button('', () => jump(chapter.id), 'report-time-segment'); item.append(el('span', '', `${chapter.time} — ${chapter.end}`), el('strong', '', `0${index + 1} ${chapter.title}`)); timebar.append(item); }); timeline.append(timebar);
    chapters.forEach((chapter, index) => {
      const chapterSection = section(chapter.id, chapter.title, `0${index + 3} / CHAPTER ${index + 1}`);
      chapterSection.append(button(`${chapter.time} — ${chapter.end} · 章节定位`, () => jump(chapter.id), 'report-timestamp'), el('p', 'report-body-large', chapter.summary), figure(chapter.kind, `${chapter.time} · ${chapter.title}`));
      const annotation = el('div', 'report-annotation'); annotation.append(el('strong', '', '画面标注'), el('p', '', chapter.annotation)); chapterSection.append(annotation);
      chapterSection.append(el('h4', 'report-subheading', '构图与节奏'), el('p', '', chapter.observation), el('p', 'report-production-note', chapter.method));
      const takeaway = el('blockquote', 'report-takeaway'); takeaway.append(el('p', '', chapter.takeaway)); chapterSection.append(takeaway);
    });
    const concepts = section('concepts', '重要概念', '06 / CONCEPTS'); const glossary = el('dl', 'report-glossary');
    [['视觉锚点', '在变化中维持相对稳定的元素，帮助观看者持续定位。'], ['负空间 / 留白', '没有显著视觉信息的区域；它的比例和位置同样参与构图。'], ['相位差', '相似运动在时间上略微错开，使一组元素呈现先后呼应。'], ['信息密度', '某一时刻需要被辨认的元素、对比和变化的总量。']].forEach(([term, explanation]) => { const row = el('div'); row.append(el('dt', '', term), el('dd', '', explanation)); glossary.append(row); }); concepts.append(glossary);
    const methods = section('methods', '方法与制作笔记', '07 / PROCESS NOTES');
    methods.append(el('p', '', '把视觉问题拆成可执行的记录步骤，为下一次真实素材研究保留一致的观察方法。'));
    const steps = el('ol', 'report-methods'); ['先记录来源与创作目标，明确希望通过这条材料回答的问题。', '按视觉变化组织章节，分别记录方向、尺度、遮挡、色彩与信息密度。', '用简单草图整理画面关系，在需要核验的地方留下精确时间码的位置。', '将制作假设转化为小实验，比较不同构图与节奏对观看感受的影响。'].forEach(text => steps.append(el('li', '', text))); methods.append(steps);
    const followup = section('followup', '后续研究', '08 / NEXT STUDY');
    followup.append(el('p', '', '回到关联收藏补充笔记，下一版可结合原片的实际镜头、声音与作者资料修订章节。每条视频可保留多个版本，让研究过程也能被回看。'));
    followup.append(button('回到关联视频，整理笔记 →', () => openVideo(report), 'report-text-button'));
    const end = el('footer', 'report-reader-end'); end.append(el('span', '', `${report.source} · V${report.version} · ${report.date}`), button('返回报告列表', () => { list(); focusHeading(); })); article.append(end); layout.append(rail, article); shell.append(layout);
    if ('IntersectionObserver' in window) {
      observer = new IntersectionObserver(entries => {
        const visible = entries.filter(entry => entry.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0]; if (!visible || disposed) return;
        const active = [...targets.entries()].find(([, node]) => node === visible.target)?.[0]; toc.querySelectorAll('button').forEach(node => node.setAttribute('aria-current', node.dataset.target === active ? 'location' : 'false'));
      }, { rootMargin: '-6% 0px -65% 0px', threshold: 0 }); targets.forEach(node => observer.observe(node));
    }
    if (initialId) jump(initialId);
  }
  const initial = REPORTS.find(report => report.id === initialReportId);
  if (initial) reader(initial); else list();
  return () => { disposed = true; release(); container.replaceChildren(); };
}
