import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
const require=createRequire(resolve('react-ui/package.json'));
const React=require('react');
const {Theme,Button,IconButton,Badge,DropdownMenu,SegmentedControl}=require('@radix-ui/themes');
const {renderToStaticMarkup}=require('react-dom/server');
const read=p=>readFileSync(p,'utf8');
const built=await require('esbuild').build({stdin:{contents:`export * from './components/VideoCard'; export * from './components/DownloadTaskRow'; export * from './components/OpenDownloadButtons'; export * from './views/Discover'; export * from './views/Library'; export {api} from './api';`,resolveDir:resolve('react-ui/src'),loader:'tsx'},bundle:true,write:false,platform:'node',format:'cjs',packages:'external',loader:{'.css':'empty'}});
function load(react=React){const ctx=vm.createContext({module:{exports:{}},require:n=>n==='react'?react:require(n),URL,URLSearchParams,AbortController});vm.runInContext(built.outputFiles[0].text,ctx);return ctx.module.exports;}
const ui=load();
const nodes=el=>Array.isArray(el)?el.flatMap(nodes):!el||typeof el!=='object'?[]:[el,...nodes(el.props?.children)];
const task={id:'a'.repeat(32),status:'completed',url:'https://vimeo.com/123456',files:['C:\\fixture\\Film.mp4'],message:'private path',created_at:0};
const item={url:task.url,source:'vimeo',title:'Fixture',author:'QA',thumbnail_url:null,verified:true};
test('official Halo footer controls retain three full-width hit areas and escape legacy global CSS',()=>{
 const postcss=require('postcss');
 const css=postcss.parse(read('react-ui/src/styles.css'));
 css.walkRules(rule=>{if(rule.selector==='button'){
   let parent=rule.parent;while(parent&&parent.type!=='root'&&!(parent.type==='atrule'&&parent.name==='layer'))parent=parent.parent;
   assert.equal(parent?.params,'legacy');
 }});
 const layers=read('react-ui/src/cult-tailwind.css');
 assert.match(layers,/@layer theme, base, legacy, components, utilities/);
 const adapter=read('react-ui/src/halo-theme.css');
 assert.match(adapter,/ft-card-action-slot>\.ft-action button \{ width:100%/);
 assert.match(adapter,/min-height:40px/);
 const tree=ui.VideoCard({item,task,onDownload(){},onOpenDownload(){}});
 const slots=nodes(tree).find(n=>n.props?.className?.split(' ').includes('ft-card-actions')).props.children;
 assert.equal(slots.length,3);
 for(const slot of slots){
   const button=nodes(slot).find(n=>n.type?.name==='Action');assert.ok(button);
   const html=renderToStaticMarkup(button);
   assert.match(html,/<button/);assert.match(html,/rounded-full/);assert.doesNotMatch(html,/rt-Button|rt-variant-ghost/);
 }
 assert.match(read('react-ui/src/components/HaloControls.tsx'),/<HaloButton/);
});
test('exact installed Radix and lock agree; stylesheet precedes custom styles and real Theme wraps App',()=>{
 for(const path of ['react-ui/package.json','react-ui/package-lock.json','react-ui/node_modules/@radix-ui/themes/package.json']){const p=JSON.parse(read(path));assert.equal(p.dependencies?.['@radix-ui/themes']??p.packages?.['node_modules/@radix-ui/themes'].version??p.version,'3.3.0');}
 const main=read('react-ui/src/legacy-entry.tsx');assert.ok(main.indexOf('@radix-ui/themes/styles.css')<main.indexOf('./styles.css'));
 assert.match(main,/<Theme[^>]+accentColor="cyan" appearance="dark" grayColor="slate" radius="medium" hasBackground=\{false\} scaling="100%"><App \/><\/Theme>/);
 const css=read('react-ui/src/styles.css');assert.match(css,/\.ft-theme.radix-themes\{width:100%;min-height:100dvh/);assert.match(css,/\.ft-card-action-slot\+\.ft-card-action-slot\{border-left:1px solid var\(--line-soft\)/);
 assert.doesNotMatch(css,/ft-downloaded-menu|ft-provider-chips|ft-download-options-menu/);
});
test('real Radix trigger owns menu accessibility; selection uses safe IDs and anonymous retry, busy disables every action',()=>{
 for(const busy of [false,true]){
  const calls=[];const tree=ui.VideoCard({item,task,busy,onOpenDownload:(...a)=>calls.push(a),onDownload:(...a)=>calls.push(a)});
  const menu=nodes(tree).find(n=>n.type===DropdownMenu.Root);assert.ok(menu);
  const trigger=nodes(menu).find(n=>n.type===DropdownMenu.Trigger);assert.equal(trigger.props.children.type.name,'Action');assert.equal(trigger.props.children.props.disabled,busy);
  const html=renderToStaticMarkup(React.createElement(Theme,null,tree));assert.match(html,/aria-haspopup="menu" aria-expanded="false"/);assert.doesNotMatch(html,/<details|<summary/);
  const entries=nodes(menu).filter(n=>n.type===DropdownMenu.Item);assert.equal(entries.length,3);
  assert.deepEqual(entries.map(n=>React.Children.toArray(n.props.children).filter(x=>typeof x==='string').join('')),['打开文件','打开所在文件夹','重新下载']);
  for(const entry of entries){assert.equal(entry.props.disabled,busy);if(!busy)entry.props.onSelect();}
  assert.deepEqual(calls,busy?[]:[[task.id,'file'],[task.id,'folder'],[]]);
 }
});
test('task status is official HaloBadge and task actions are HaloButton adapters with filenames, tooltips and terminal-only dismissal',()=>{
 for(const status of ['completed','failed','missing','error','running','queued']){
  let dismissed=0;const calls=[];const current={...task,status};const tree=ui.DownloadTaskRow({task:current,bookmarks:[],onOpenDownload:(...a)=>calls.push(a),onDismiss:()=>dismissed++});
  assert.equal(nodes(tree).filter(n=>n.type?.name==='HaloBadge').length,1);
  const dismiss=nodes(tree).filter(n=>n.type?.name === 'Action');assert.equal(dismiss.length,['running','queued'].includes(status)?0:1);if(dismiss.length){assert.match(dismiss[0].props['aria-label'],/不删除视频/);dismiss[0].props.onClick();assert.equal(dismissed,1);}
  const open=ui.OpenDownloadButtons({task:current,onOpenDownload:(...a)=>calls.push(a),iconsOnly:true,busy:true});
  const controls=nodes(open).filter(n=>n.type?.name === 'Action');assert.equal(controls.length,status==='completed'?2:0);
  for(const c of controls){assert.equal(c.props.disabled,true);assert.equal(c.props.title,c.props['aria-label']);c.props.onClick();}
  if(status==='completed'){assert.deepEqual(calls,[[task.id,'file'],[task.id,'folder']]);assert.match(renderToStaticMarkup(tree),/title="Film.mp4"/);assert.doesNotMatch(renderToStaticMarkup(tree),/private path/);}
 }
});
test('controlled platform selectors reject unknown/empty values; Discover aborts and clears active request state',()=>{
 for(const view of ['Discover','Library']){
  let cursor=0;const cells=[];const react={...React,useState(initial){const i=cursor++;if(!(i in cells))cells[i]=initial;return[cells[i],v=>cells[i]=typeof v==='function'?v(cells[i]):v];},useRef(initial){const i=cursor++;return cells[i]??(cells[i]={current:initial});},useEffect(){}};
  const mod=load(react);const props={bookmarks:[],folders:[],tasks:[],settings:null,revision:0,onChanged(){},notify(){},onDownload:async()=>{},onAnalyze(){}};
  const render=()=>{cursor=0;return mod[view](props);};
  const selector=()=>nodes(render()).find(n=>n.type?.name==='HaloSegmented');
  assert.equal(selector().props.value,view==='Discover'?'youtube':'all');assert.ok(nodes(render()).some(n=>n.props?.role==='group'&&n.props['aria-label']));
  for(const bad of ['', 'chrome', '__proto__']){const before=JSON.stringify(cells);selector().props.onValueChange(bad);assert.equal(JSON.stringify(cells),before);}
  let aborted=0;
  if(view==='Discover'){cells[2]={items:[item]};cells[3]=true;cells[4]='old error';cells[6].current={abort:()=>aborted++};}
  selector().props.onValueChange('vimeo');assert.equal(selector().props.value,'vimeo');
  if(view==='Discover'){assert.equal(aborted,1);assert.equal(cells[2],null);assert.equal(cells[3],false);assert.equal(cells[4],'');}
  const html=renderToStaticMarkup(React.createElement(Theme,null,selector()));assert.match(html,/role="group"/);assert.match(html,/aria-pressed="true"/);
 }
});

test('entry defaults to Clean and keeps the legacy fallback',()=>{
 const entry=read('react-ui/src/main.tsx');
 assert.match(entry,/get\('ui'\) \?\? 'clean'\) === 'clean'/);
 assert.match(entry,/else\s*\{\s*void import\('\.\/legacy-entry'\)/);
 assert.doesNotMatch(read('react-ui/src/clean/entry.tsx'),/radix|halo-theme|styles\.css|design-tokens/);
});
