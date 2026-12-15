import type { Bookmark, Folder, VideoItem } from './types';

export type DemoVariant = 'rich' | 'sparse' | 'report';
export interface DemoCard {
  kind: 'demo';
  variant: DemoVariant;
  item: VideoItem;
  folder?: Folder;
}
export type GalleryEntry = { kind: 'real'; item: Bookmark } | DemoCard;

// Original, self-contained vector compositions. These are not remote thumbnails.
const cover = (variant: 'rich' | 'report') => `data:image/svg+xml,${encodeURIComponent(variant === 'rich'
  ? '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 450"><defs><linearGradient id="sky" x2="1" y2="1"><stop stop-color="#111c39"/><stop offset="1" stop-color="#291652"/></linearGradient><linearGradient id="ribbon"><stop stop-color="#36d5e8"/><stop offset="1" stop-color="#ad8bfa"/></linearGradient></defs><path fill="url(#sky)" d="M0 0h800v450H0z"/><circle cx="567" cy="166" r="101" fill="#7e58b3" opacity=".24"/><circle cx="567" cy="166" r="72" fill="none" stroke="#bea5fa" stroke-width="2"/><path d="M-60 367Q215 93 440 295T860 90" fill="none" stroke="url(#ribbon)" stroke-width="53"/><path d="M-20 407Q250 135 472 337T870 130" fill="none" stroke="#a7ecf6" stroke-width="2" opacity=".7"/><path d="M49 55h80m-80 0v45M751 395h-80m80 0v-45" fill="none" stroke="#b5b3e8" stroke-width="2"/><g fill="#d9e7ff"><circle cx="183" cy="153" r="5"/><circle cx="222" cy="124" r="3"/><circle cx="155" cy="111" r="2"/></g></svg>'
  : '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 450"><defs><linearGradient id="night" x2="0" y2="1"><stop stop-color="#12263e"/><stop offset="1" stop-color="#0b1226"/></linearGradient></defs><path fill="url(#night)" d="M0 0h800v450H0z"/><circle cx="592" cy="126" r="66" fill="#ffcc88"/><path d="M0 345 165 187 270 286 407 158 581 336 677 228 800 330v120H0z" fill="#28455c"/><path d="M0 396 192 300 334 377 495 268 670 369 800 309v141H0z" fill="#142d42"/><path d="M0 403h800M0 419h800" stroke="#63bfda" opacity=".35"/><rect x="47" y="49" width="120" height="71" rx="7" fill="none" stroke="#6cbed7" stroke-width="2"/><path d="M65 98V75m25 23V65m25 33V80m25 18V71" stroke="#b8d9e2" stroke-width="5"/></svg>')}`;

// UI-only stress fixtures: no real URLs/IDs, persistence, tag registration, or reports.
export const demoCards: DemoCard[] = [
  {
    kind: 'demo', variant: 'rich',
    folder: { id: -901, name: '构图与色彩研究', color: 'purple', icon: 'image' },
    item: {
      url: '', source: 'vimeo', title: '从抽象光轨到城市叙事：在复杂画面中建立视觉秩序，让每一次转场都服务于故事的情绪与节奏',
      author: '林序 · 虚构影像工作室', thumbnail_url: cover('rich'), duration: 782,
      verified: false, saved: true, folder_id: -901, published_at: '2026-08-18',
      summary: '虚构作品练习：比较冷暖色彩、负空间与运动方向，在长标题、多标签和较长摘要下观察卡片的层次与截断。',
      tags: ['视觉叙事', '构图', '色彩研究', '长镜头', '声音设计', '转场节奏'],
    },
  },
  {
    kind: 'demo', variant: 'sparse',
    item: { url: '', source: 'bilibili', title: '一段尚未整理的灵感', author: '', thumbnail_url: null, duration: null, verified: false, saved: true, tags: [] },
  },
  {
    kind: 'demo', variant: 'report',
    folder: { id: -903, name: '镜头语言', color: 'blue', icon: 'film' },
    item: {
      url: '', source: 'youtube', title: '山谷的最后一束光：三个景别，一次情绪递进',
      author: '遥山影像社 · 虚构作者', thumbnail_url: cover('report'), duration: 324,
      verified: false, saved: true, folder_id: -903, published_at: '2026-09-06',
      summary: '以虚构短片展示报告就绪按钮的排版。预览不包含可打开的真实分析报告。',
      tags: ['景别', '光线', '叙事节奏'],
    },
  },
];

export function interleaveDemoCards(items: Bookmark[], enabled: boolean): GalleryEntry[] {
  const real: GalleryEntry[] = items.map(item => ({ kind: 'real', item }));
  if (!enabled) return real;
  const mixed: GalleryEntry[] = [];
  for (let index = 0; index < Math.max(real.length, demoCards.length); index += 1) {
    if (real[index]) mixed.push(real[index]);
    if (demoCards[index]) mixed.push(demoCards[index]);
  }
  return mixed;
}
