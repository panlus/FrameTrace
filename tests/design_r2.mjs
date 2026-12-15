import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import vm from 'node:vm';
const require=createRequire(resolve('react-ui/package.json'));
const React=require('react');
const read=p=>readFileSync(p,'utf8');
const css=require('postcss').parse(read('react-ui/src/halo-theme.css'));
const rules=[];css.walkRules(r=>rules.push(r));
const has=(selector,prop,value)=>rules.some(r=>r.selector.includes(selector)&&r.nodes.some(d=>d.prop===prop&&d.value===value));
const built=await require('esbuild').build({stdin:{contents:"export {VideoCard} from './components/VideoCard'; export {FolderPicker} from './components/FolderPicker'; export {Choice} from './components/HaloControls';",resolveDir:resolve('react-ui/src'),loader:'tsx'},bundle:true,write:false,platform:'node',format:'cjs',packages:'external'});
const ctx={module:{exports:{}},require,URL};vm.runInNewContext(built.outputFiles[0].text,ctx);
const {VideoCard,FolderPicker,Choice}=ctx.module.exports;
const nodes=t=>Array.isArray(t)?t.flatMap(nodes):!t||typeof t!=='object'?[]:[t,...nodes(t.props?.children)];
const item={id:1,url:'https://vimeo.com/123',source:'vimeo',title:'Long English title / reference',tags:[],verified:true};
test('R2 saved status is visible text and download/analyze/edit/delete keep exact callbacks and disabled semantics',()=>{
 for(const busy of [false,true]){
  const calls=[];const tree=VideoCard({item,busy,onDownload:()=>calls.push('download'),onAnalyze:()=>calls.push('analyze'),onEdit:()=>calls.push('edit'),onDelete:()=>calls.push('delete')});
  const all=nodes(tree),status=all.find(n=>n.props?.className==='ft-saved-status');
  assert.ok(status);assert.equal(status.type,'span');assert.equal(status.props.hidden,undefined);assert.equal(status.props['aria-hidden'],undefined);
  assert.ok(React.Children.toArray(status.props.children).includes('\u5df2\u6536\u85cf'));
  const controls=all.filter(n=>n.type?.name==='Action');
  const download=controls.find(n=>n.props.className?.includes('ft-download-state'));
  const analyze=controls.find(n=>n.props['aria-label']==='\u5206\u6790\u89c6\u9891');
  const edit=controls.find(n=>n.props['aria-label']?.startsWith('\u7f16\u8f91\u8d44\u6599'));
  const remove=controls.find(n=>n.props['aria-label']?.startsWith('\u79fb\u9664\u6536\u85cf'));
  for(const c of [download,analyze,edit,remove]){assert.ok(c);assert.equal(c.props.disabled,busy);if(!busy)c.props.onClick();}
  assert.deepEqual(calls,busy?[]:['download','analyze','edit','delete']);
  assert.equal(controls.some(n=>n.props.className==='is-saved'),false);
  const html=require('react-dom/server').renderToStaticMarkup(tree);assert.match(html,/ft-saved-status[\s\S]*?\u5df2\u6536\u85cf/);
 }
});
test('R2 folder choice preserves selected value, unclassified action, disabled propagation and unknown-value rejection',()=>{
 const changes=[];const tree=FolderPicker({folders:[{id:7,name:'Folder',color:'blue',icon:'folder'}],value:7,onChange:v=>changes.push(v),disabled:true});
 const choice=nodes(tree).find(n=>n.type===Choice);assert.equal(choice.props.value,'7');assert.equal(choice.props.disabled,true);assert.match(choice.props.label,/Folder/);
 const select=Choice(choice.props);assert.equal(select.props.disabled,true);assert.equal(select.props.value,'7');
 select.props.onValueChange('bad');assert.equal(changes.length,0);
 select.props.onValueChange('unclassified');select.props.onValueChange('7');assert.deepEqual(changes,[null,7]);
});
test('R2 fonts unify local Latin and CJK fallback across Radix and Tailwind without network imports',()=>{
 const token=read('react-ui/src/design-tokens.css');
 assert.match(token,/'Inter', 'Segoe UI', Arial, 'Noto Sans SC', 'Microsoft YaHei', sans-serif/);
 assert.match(token,/--default-font-family: var\(--font-ui\)/);
 assert.match(read('react-ui/src/cult-tailwind.css'),/--font-sans: var\(--font-ui\)/);
 for(const file of ['styles.css','halo-theme.css','design-tokens.css','cult-tailwind.css','library.css','reports.css','settings.css']){
  const source=read('react-ui/src/'+file);assert.doesNotMatch(source,/Poppins|HarmonyOS|fonts\.google|font-size:\s*(?:[7-9]|10)px/);
 }
});
test('R2 platform filters cannot wrap/shrink; card tracks and right rail reserve content space',()=>{
 assert.ok(has('.ft-source-scroll button','white-space','nowrap'));assert.ok(has('.ft-source-scroll button','flex','0 0 auto'));
 assert.ok(has('.ft-source-scroll','overflow-x','auto'));
 assert.match(read('react-ui/src/library.css'),/repeat\(var\(--ft-card-columns,3\),minmax\(0,1fr\)\)/);
 assert.ok(has('.ft-folder-entry','grid-template-columns','minmax(0,1fr) auto'));
 assert.ok(has('.ft-folder-filter.ft-action button>span>span','grid-template-columns','16px minmax(0,1fr) auto'));
 assert.ok(has('.ft-card-actions-saved','grid-template-columns','repeat(2,minmax(0,1fr))'));
 assert.ok(has('.ft-card-content h3','font-size','16px'));
});
test('R3 motion preferences stop animation without hiding official color or focus',()=>{
 assert.match(read('react-ui/src/components/HaloControls.tsx'),/skipAnimations=\{!effects\}/);
 assert.ok(has("[data-slot='halo-card']:is(:hover,:focus-within)",'opacity','.5'));
 assert.ok(has("html[data-glow='off']",'animation','none'));
 assert.ok(has("html[data-reduced-motion='on']",'animation','none'));
 assert.ok(has("[data-effect-level='2'][data-effect-active='true']",'opacity','1'));
 assert.doesNotMatch(read('react-ui/src/halo-theme.css'),/conic-gradient|@keyframes|display:none!important/);
});
test('R2 Reports and reader use official solid cards with readable bounded paragraphs',()=>{
 for(const file of ['views/Reports.tsx','components/ReportReader.tsx','views/Settings.tsx'])assert.match(read('react-ui/src/'+file),/<HaloCard[^>]*translucent=\{false\} interactive=\{false\}/);
 assert.ok(has('.report-card h2','font-size','16px'));assert.ok(has('.report-paper p','font-size','15px'));
 assert.ok(has('.report-paper p','line-height','1.7'));assert.ok(has('.report-paper :is(p,blockquote,dl)','max-width','72ch'));
});
test('R3 Cult has only the authorized select forwarding exception; API/backend/dependencies and UTF8 stay protected',()=>{
 const baseline=JSON.parse(read('tests/evidence-design-r2/baseline.json'));
 for(const [path,hash] of Object.entries(baseline.files)){
  const bytes=readFileSync(path),current=createHash('sha256').update(bytes).digest('hex');
  if(path==='react-ui/src/components/ui/halo-select.tsx'){
   const restored=bytes.toString('utf8').replace('alignItemWithTrigger={props.alignItemWithTrigger ?? true}','alignItemWithTrigger={true}');
   assert.equal(createHash('sha256').update(restored).digest('hex'),hash,path);
  }else if(path.startsWith('react-ui/src/components/ui/')||path.startsWith('frametrace/')||path==='server.py'||/react-ui\/(package.*json|src\/api.ts|src\/hooks.ts|scripts\/)/.test(path))assert.equal(current,hash,path);
  if(current!==hash&&/\.(tsx?|mjs|css)$/.test(path)){
   const s=new TextDecoder('utf-8',{fatal:true}).decode(bytes);assert.doesNotMatch(s,/\?{3,}|\uFFFD|\u951F\u65A4\u62F7/,path);
  }
 }
});
