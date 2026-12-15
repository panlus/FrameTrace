// Fictional UI fixture. Never passed to library, discovery, tags or persistence APIs.
import { el, videoCard } from './components.js';
export const DEMO_VIDEO = Object.freeze({
  title: '城市光影｜程序化空间与动态纹理实验', author: 'Studio Example', source: 'bilibili',
  publish_date: '2026-09-18', duration: 522, source_domain: 'video.example.invalid',
  url: 'https://video.example.invalid/fictional-preview',
  tags: Object.freeze(['空间设计', '程序化动画']), verified: false,
});
function illustration() {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 640 360'); svg.setAttribute('class', 'demo-illustration');
  svg.setAttribute('aria-hidden', 'true');
  // Original geometric city illustration, generated only from these local shapes.
  const shape = (tag, attrs) => {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, value)); svg.append(node);
  };
  shape('rect', { width:640, height:360, fill:'#111b30' });
  shape('circle', { cx:486, cy:94, r:56, fill:'#294052' });
  for (let i=0; i<9; i++) shape('path', { d:`M${40+i*70} 360L320 138`, stroke:'#34506a', fill:'none' });
  [214,246,288,342].forEach(y => shape('path', { d:`M0 ${y}H640`, stroke:'#34506a' }));
  [['M110 254V105L219 65L272 98V248L163 288Z','#467286'],
   ['M110 105L163 137L272 98L219 65Z','#7cb5bd'],
   ['M110 105L163 137V288L110 254Z','#2b4c65'],
   ['M163 137L272 98V248L163 288Z','#3b667b'],
   ['M324 248V151L402 122L455 153V250L378 281Z','#605c8e'],
   ['M324 151L378 181L455 153L402 122Z','#a499c2'],
   ['M378 181V281L455 250V153Z','#424567']].forEach(([d,fill]) => shape('path',{d,fill}));
  for(let i=0;i<5;i++) shape('path',{ d:`M${178+i*17} ${146-i*6}V${262-i*6}`,stroke:'#8bd6db','stroke-width':2,opacity:.65 });
  shape('path',{d:'M72 306L284 228L529 305',stroke:'#b9dbe0','stroke-width':2,fill:'none'});
  shape('path',{d:'M74 46H158M74 46V61M566 314H482M566 314V299',stroke:'#a9bdce',fill:'none'});
  return svg;
}
export function mountParsedPreview(host) {
  const grid = el('div', 'cards-grid demo-preview-grid');
  grid.append(videoCard(DEMO_VIDEO, { preview:true, previewArtwork:illustration() }));
  host.replaceChildren(grid);
}
export function previewVisible({ view, query='', tag='', folder='all', librarySource='all' }) {
  return ['discover','library'].includes(view) && !query.trim() &&
    (view !== 'library' || (!tag && folder === 'all' && librarySource === 'all'));
}