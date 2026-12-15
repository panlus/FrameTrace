// Offline SSR and event contracts. These are not browser layout/visual acceptance.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';
import vm from 'node:vm';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const require = createRequire(resolve(root, 'react-ui/package.json'));
const { build } = require('esbuild');
const {Button, DropdownMenu, Theme}=require('@radix-ui/themes');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const bundle = await build({
  stdin: { contents: `
    export {VideoCard} from './components/VideoCard';
    export {AppShell, Nav} from './components/AppShell';
    export {Library} from './views/Library';
    export {SearchBox} from './components/SearchBox';
    export {demoCards, interleaveDemoCards} from './demoCards';
    export {folderColors, folderIcons} from './folderPalette';
  `, resolveDir: resolve(root, 'react-ui/src'), loader: 'tsx' },
  bundle: true, write: false, platform: 'node', format: 'cjs', packages: 'external', loader: {'.css':'empty'},
});
const module = {exports:{}};
vm.runInNewContext(bundle.outputFiles[0].text, {module, exports:module.exports, require, URL, console});
const ui = module.exports;
const render = (Component, props) => renderToStaticMarkup(React.createElement(Component, props));
const noop = () => {};
const source = path => readFileSync(resolve(root, 'react-ui/src', path), 'utf8');
const folders = [{id:1,name:'test01',color:'amber',icon:'folder'}, {id:2,name:'test02',color:'purple',icon:'star'}];
const item = {id:1,url:'https://vimeo.com/123',source:'vimeo',title:'镜头研究',author:'Creator',thumbnail_url:null,duration:60,verified:true,folder_id:2,notes:'保留笔记',tags:['构图'],created_at:'2026-01-01',updated_at:'2026-01-01'};
const props = {item,folders,onSave:noop,onDownload:noop,onAnalyze:noop,onEdit:noop,onDelete:noop,onTag:noop,onFolderChange:noop};
function nodes(tree) {
  if (!tree || typeof tree !== 'object') return [];
  if (Array.isArray(tree)) return tree.flatMap(nodes);
  return [tree, ...nodes(tree.props?.children)];
}
const classNode = (tree, name) => nodes(tree).find(node => node.props?.className?.split(' ').includes(name));

test('Library renders gallery before the right rail, with separate collection and tag sections', () => {
  const html = render(ui.Library, {revision:0,onChanged:noop,notify:noop,onAnalyze:noop,tasks:[],onDownload:async()=>{}});
  assert.ok(html.indexOf('class="ft-library-results"') < html.indexOf('class="ft-library-rail"'));
  assert.match(html, /<aside class="ft-library-rail" aria-label="资料库索引">/);
  assert.match(html, /<section class="ft-folder-panel" aria-label="收藏夹管理">/);
  assert.match(html, /<section class="ft-sidebar-tags" aria-label="标签索引">/);
  assert.doesNotMatch(html, /排版测试|混合预览/);
  assert.match(html, /最近添加/); assert.match(source('views/Library.tsx'), /value:'oldest',label:'最早添加'/); // Closed Base UI popup renders only the selected value.
  assert.doesNotMatch(html, /<input[^>]*type="checkbox"[^>]*checked/);
  assert.doesNotMatch(html, /data-demo=/);
  const nav = render(ui.Nav, {view:'library',onNavigate:noop,total:3});
  assert.equal((nav.match(/href="#\//g) || []).length, 4);
  assert.match(nav, /发现/);
  assert.doesNotMatch(nav, /Discover|收藏夹|标签索引/);
});

test('Typography has ordered Chinese fallbacks, local English font and preserved original F SVG', () => {
  const css = source('design-tokens.css');
  assert.match(css, /'Inter', 'Segoe UI', Arial, 'Noto Sans SC', 'Microsoft YaHei', sans-serif/);
  assert.doesNotMatch(css + source('styles.css'), /Poppins|HarmonyOS|@import\s+url|src:\s*url\(https?:/);
  assert.match(css, /font-weight:\s*600/);
  const old = execFileSync('python', ['-c', "import zipfile; z=zipfile.ZipFile('snapshots/frametrace-react-v0.8-source.zip'); print(z.read('react-ui/src/components/AppShell.tsx').decode('utf-8'))"], {cwd:root,encoding:'utf8',windowsHide:true});
  const logo = text => text.match(/<svg className="brand-mark"[\s\S]*?<\/svg>/)?.[0];
  assert.ok(logo(old));
  assert.equal(logo(source('components/AppShell.tsx')), logo(old));
  const shell = render(ui.AppShell, {view:'library',onNavigate:noop,total:3,health:null,children:null});
  assert.match(shell, /帧迹/);
  assert.match(shell, /by Panlus/);
  assert.match(shell, /v0\.10\.18/);
  assert.doesNotMatch(shell, /真迹/);
});

test('Folder color wins for every source and missing or invalid folders remain neutral', () => {
  for (const sourceName of ['youtube','bilibili','vimeo','douyin','xiaohongshu']) {
    for (const [color] of ui.folderColors) {
      const html = render(ui.VideoCard, {...props,item:{...item,source:sourceName},folders:[{...folders[1],color}]});
      assert.match(html, new RegExp(`<article class="ft-video-card folder-color-${color}"`));
      assert.match(html, new RegExp(`ft-source-badge source-${sourceName}`));
      assert.match(html, new RegExp(`ft-folder-picker folder-color-${color}`));
      assert.doesNotMatch(html, /ft-cover-youtube|ft-cover-vimeo|ft-cover-bilibili/);
    }
    for (const folder_id of [null,999]) {
      assert.match(render(ui.VideoCard, {...props,item:{...item,source:sourceName,folder_id}}), /<article class="ft-video-card folder-color-cyan"/);
    }
  }
  assert.match(render(ui.VideoCard, {...props,folders:[{...folders[1],color:'purple injected-class'}]}), /<article class="ft-video-card folder-color-cyan"/);
  assert.match(render(ui.VideoCard, {...props,item:{...item,source:'youtube',folder_id:1}}), /<article class="ft-video-card folder-color-amber"/);
  assert.equal(ui.folderColors.length,6); assert.equal(ui.folderIcons.length,8);
});

test('Folder pill shares a row with edit/delete and exactly three bottom actions remain', () => {
  const tree = ui.VideoCard(props);
  const organization = classNode(tree,'ft-card-organization');
  assert.ok(organization);
  assert.ok(nodes(organization).some(node => typeof node.type === 'function' && node.type.name === 'FolderPicker'));
  const tools = classNode(organization,'ft-card-tools');
  assert.equal(nodes(tools).filter(node => node.type?.name === 'Action').length,2);
  const actions = classNode(tree,'ft-card-actions');
  assert.ok(classNode(tree,'ft-saved-status'));
  const footer=nodes(actions).filter(node=>node.type?.name==='Action');
  assert.ok(footer.some(n=>n.props.className?.includes('ft-download-state')));
  assert.ok(footer.some(n=>n.props['aria-label']==='分析视频'));
  assert.equal(footer.some(n=>n.props.className==='is-saved'),false);
  const html = render(ui.VideoCard, props);
  assert.doesNotMatch(html, /ft-card-utilities|本地资料/);
  assert.match(html, /已收藏/);
  assert.match(html, /aria-label="筛选标签 构图"/);
  assert.match(render(ui.VideoCard, {...props,task:{id:'x',status:'running',url:item.url,message:'处理中',files:[]}}), /disabled=""[^]*?下载中/);
});

test('Three mock variants interleave without changing real items and OFF restores only the real cards', () => {
  const real = [item, {...item,id:2,source:'youtube'}, {...item,id:3,source:'bilibili'}];
  const before = JSON.stringify(real);
  const mixed = ui.interleaveDemoCards(real,true);
  assert.equal(mixed.length,6);
  assert.equal(mixed.map(entry=>entry.kind).join(','),'real,demo,real,demo,real,demo');
  assert.equal(mixed.filter(entry=>entry.kind==='demo').map(entry=>entry.variant).join(','),'rich,sparse,report');
  assert.equal(ui.interleaveDemoCards([],true).length,3);
  assert.equal(ui.interleaveDemoCards([item],true).length,4);
  const off = ui.interleaveDemoCards(real,false);
  assert.equal(off.length,3);
  off.forEach((entry,index)=>{assert.equal(entry.kind,'real');assert.equal(entry.item,real[index]);});
  assert.equal(JSON.stringify(real),before);
  assert.doesNotMatch(source('demoCards.ts'), /\bfetch\s*\(|\bapi\.\w+\s*\(|localStorage|sessionStorage|indexedDB/);
});

test('Rich, sparse and report-ready mocks use the real card with one DEMO marker and complete disabled isolation', () => {
  assert.equal(ui.demoCards.length,3);
  const [rich,sparse,report] = ui.demoCards;
  assert.ok(rich.item.tags.length>=4 && rich.item.tags.length<=6);
  assert.ok(rich.item.title.length>40 && rich.item.duration>0 && rich.item.author && rich.item.published_at);
  assert.match(rich.item.thumbnail_url,/^data:image\/svg\+xml,/);
  assert.equal(sparse.item.thumbnail_url,null); assert.equal(sparse.item.tags.length,0); assert.equal(sparse.item.author,'');
  assert.match(report.item.thumbnail_url,/^data:image\/svg\+xml,/);
  assert.ok(report.item.author && report.item.published_at && report.item.duration>0);
  for (const entry of ui.demoCards) {
    assert.equal(entry.item.id,undefined); assert.equal(entry.item.bookmark_id,undefined); assert.equal(entry.item.url,'');
    let mutations = 0;
    const spy = () => { mutations++; };
    const options = {...props,item:{...entry.item,url:item.url},demo:entry.variant,demoFolder:entry.folder,onSave:spy,onEdit:spy,onDelete:spy,onDownload:spy,onAnalyze:spy,onFolderChange:spy,onTag:spy,task:{id:'bad',status:'completed',message:'must not appear'}};
    const tree = ui.VideoCard(options);
    for (const node of nodes(tree)) {
      if (node.type?.name==='Action') assert.equal(node.props.disabled,true);
      if (typeof node.props?.onClick === 'function') node.props.onClick();
      if (typeof node.props?.onChange === 'function') node.props.onChange();
    }
    assert.equal(mutations,0,`${entry.variant} cannot invoke even accidentally supplied action callbacks`);
    const html = render(ui.VideoCard, options);
    assert.equal((html.match(/>DEMO</g)||[]).length,1);
    assert.doesNotMatch(html, /<a\b|ft-card-task|must not appear|aria-haspopup="listbox"/);
    const footer=nodes(classNode(tree,'ft-card-actions')).filter(node=>node.type?.name==='Action');
    assert.ok(footer.some(n=>n.props.className?.includes('ft-download-state')));
    assert.ok(footer.some(n=>n.props['aria-label']=== (entry.variant==='report'?'打开示例报告':'分析视频')));
    assert.ok(footer.every(n=>n.props.disabled));
    assert.match(html,/data-demo=/);
    if (entry.variant==='report') assert.match(html,/示例报告/);
  }
});

test('Brightest effects use installed BorderBeam and remain inactive under server/reduced-motion rendering', () => {
  const sourceText = source('components/SearchBox.tsx');
  assert.match(sourceText,/import\s*\{\s*BorderBeam\s*\}\s*from\s*['"]border-beam['"]/);
  assert.equal((sourceText.match(/<BorderBeam\b/g)||[]).length,1);
  assert.match(sourceText,/glow && !reducedMotion && !prefersReducedMotion/);
  assert.match(sourceText,/prefers-reduced-motion: reduce/);
  for (const flags of [{glow:false,reducedMotion:false},{glow:true,reducedMotion:true}]) {
    const html = render(ui.SearchBox,{value:'study',onChange:noop,onSubmit:noop,...flags});
    assert.match(html,/role="search"/);
    assert.doesNotMatch(html,/data-active=""/);
  }
});
