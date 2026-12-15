import type { VideoItem } from './types';

export interface DemoChapter {
  id: string; seconds: number; end: string; title: string; kind: number;
  summary: string; observation: string; method: string; takeaway: string;
}
export interface DemoReport {
  id: string; videoUrl: string; source: string; title: string; category: string;
  date: string; duration: string; cover: number; abstract: string; question: string;
  chapters: DemoChapter[];
}

// Authored UI-only concept studies carried over from v0.6. No API analysis or DB records.
export const DEMO_REPORTS: DemoReport[] = [
  {
    id: 'youtube-direction-v1', videoUrl: 'https://www.youtube.com/watch?v=k2OVPycHNfA',
    source: 'YouTube', title: '视觉引导与镜头节奏', category: '镜头语言',
    date: '2026-10-26', duration: '01:26', cover: 3,
    abstract: '从第一眼的视觉支点，到镜头之间的视线承接，再到结尾的停顿，组织一条清晰的观看路径。',
    question: '如何用构图、剪辑衔接与停顿，把分散镜头组织成有方向的叙事？',
    chapters: [
      { id: 'direction', seconds: 0, end: '00:24', title: '建立方向，让第一眼有所停留', kind: 3,
        summary: '以一个稳定的主景建立空间，再用一处高亮引导视线。让观众先理解画面关系，是这份设计推演的起点。',
        observation: '构图设想：主体位于右侧，左侧保持低信息密度。斜向引导线连接入口与主体，亮部面积保持克制。',
        method: '先确定主光与主体位置，再决定是否加入缓慢推进。运动应增强已有方向，避免同时出现多个竞争焦点。',
        takeaway: '先让构图明确，再让运动发生。' },
      { id: 'cut', seconds: 24, end: '00:58', title: '承接视线，组织镜头之间的关系', kind: 4,
        summary: '用相邻镜头的重心与运动方向建立联系。即使景别改变，也为视线保留一个可接续的位置。',
        observation: '剪辑设想：从环境构图切到细节，关键形状保持相近位置。色彩和方向承担连续性。',
        method: '并排比较候选镜头，在切点前后检查焦点的位置。先判断形状与视线，再微调剪辑时刻。',
        takeaway: '切换信息时，保留一个容易跟随的线索。' },
      { id: 'release', seconds: 58, end: '01:26', title: '由密到疏，为结尾留下停顿', kind: 5,
        summary: '以变化较密的中段建立推进感，再通过更长的停留完成回收。把最后一个画面留给主题。',
        observation: '节奏设想：镜头组由短到长逐渐放缓，最后回到开头的视觉支点。时间码仅作示范，需取得真实音轨后核验。',
        method: '先用无声版本检查画面节奏，再试听音乐与环境声，分别记录画面切点与声音转折。',
        takeaway: '让停顿参与叙事，给主题一个被记住的时刻。' },
    ],
  },
  {
    id: 'vimeo-space-v1', videoUrl: 'https://vimeo.com/20351423', source: 'Vimeo',
    title: '线条与空间形态', category: '动态设计', date: '2026-10-26', duration: '02:18', cover: 1,
    abstract: '以线条、框架与留白为线索，推演二维形状如何表达方向、空间层次与聚合节奏。',
    question: '只使用少量抽象线条，如何表达方向、深度与节奏的变化？',
    chapters: [
      { id: 'line', seconds: 0, end: '00:42', title: '一条线，建立观看方向', kind: 0,
        summary: '用稀疏线条在深色空间中建立方向。关注线的出现次序、留白和视觉重心。',
        observation: '水平线提供参照，偏离中心的斜线改变观看方向。控制线的数量，让每次新增都能被察觉。',
        method: '两组矢量路径按顺序显现；将长度、透明度与位移分开控制，避免所有变化同时发生。',
        takeaway: '先给观看者稳定的参照，再引入变化。' },
      { id: 'space', seconds: 42, end: '01:34', title: '从线框，走向空间层次', kind: 1,
        summary: '重复的框架产生纵深暗示。用尺度与遮挡关系说明空间感如何由简单二维形状构成。',
        observation: '外层框架承担边界，内层逐级缩小。紫色偏移面制造前后关系，青色边缘保留视觉锚点。',
        method: '复用矩形路径，按比例缩放，错开透明度与位移关键帧。这是制作设想，不推断原片使用的软件。',
        takeaway: '让尺度、遮挡与节奏共同描述空间。' },
      { id: 'rhythm', seconds: 94, end: '02:18', title: '聚合与留白，完成节奏回收', kind: 2,
        summary: '从分散到聚合，再恢复疏朗。让结束段回应开头的视觉元素。',
        observation: '线条以不同间距排列，汇向同一中心。末段回收高亮区域，仅保留少数方向线。',
        method: '用一个进度参数驱动元素，加入少量时间偏移；最后降低密度与亮度，让结尾有停留空间。',
        takeaway: '结尾的清晰度来自信息回收。' },
    ],
  },
];

function videoKey(value: string): string | undefined {
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return;
    const host = url.hostname.toLowerCase().replace(/^www\./, '');
    if (host === 'youtube.com' || host === 'm.youtube.com') {
      const id = url.searchParams.get('v') || (/^\/(?:shorts|embed)\/([^/]+)/.exec(url.pathname)?.[1]);
      return id ? `youtube:${id}` : undefined;
    }
    if (host === 'youtu.be') return `youtube:${url.pathname.split('/')[1]}`;
    if (host === 'vimeo.com' || host === 'player.vimeo.com') {
      const id = /(?:^|\/)(\d+)(?:\/|$)/.exec(url.pathname)?.[1];
      return id ? `vimeo:${id}` : undefined;
    }
  } catch { /* An invalid or unsupported URL cannot acquire a demo report. */ }
}

export function reportForVideo(item: Pick<VideoItem, 'url'>): DemoReport | undefined {
  const key = videoKey(item.url);
  return key ? DEMO_REPORTS.find(report => videoKey(report.videoUrl) === key) : undefined;
}

export function timecode(seconds: number): string {
  return `${Math.floor(seconds / 60).toString().padStart(2, '0')}:${(seconds % 60).toString().padStart(2, '0')}`;
}

export function chapterLink(report: DemoReport, seconds: number): string {
  const url = new URL(report.videoUrl);
  if (report.source === 'YouTube') url.searchParams.set('t', `${seconds}s`);
  else url.hash = `t=${Math.floor(seconds / 60)}m${seconds % 60}s`;
  return url.toString();
}
