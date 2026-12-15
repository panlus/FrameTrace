import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {createHash} from 'node:crypto';
import {resolve} from 'node:path';
import vm from 'node:vm';
const require=createRequire(resolve('react-ui/package.json'));
const React=require('react'),{renderToStaticMarkup:render}=require('react-dom/server');
const read=p=>readFileSync(p,'utf8');
const built=await require('esbuild').build({stdin:{contents:"export {HaloSegmented} from './components/ui/halo-segmented'; export {HaloSelect,HaloSelectItem,HaloSelectContent} from './components/ui/halo-select'; export {Choice} from './components/HaloControls'; export {VideoCard} from './components/VideoCard';",resolveDir:resolve('react-ui/src'),loader:'tsx'},bundle:true,write:false,platform:'node',format:'cjs',packages:'external'});
const ctx={module:{exports:{}},require,URL};vm.runInNewContext(built.outputFiles[0].text,ctx);
const {HaloSegmented,HaloSelect,HaloSelectItem,HaloSelectContent,Choice,VideoCard}=ctx.module.exports;
const css=require('postcss').parse(read('react-ui/src/halo-theme.css'));
const rules=[];css.walkRules(r=>rules.push(r));
const has=(s,p,v)=>rules.some(r=>r.selector.includes(s)&&r.nodes.some(d=>d.prop===p&&d.value===v));
const nodes=t=>Array.isArray(t)?t.flatMap(nodes):!t||typeof t!=='object'?[]:[t,...nodes(t.props?.children)];
test('R3 Choice false reaches the real Base UI Positioner; true and omitted retain the official default',()=>{
 const primitive=require('@base-ui/react/select').Select;
 const choice=Choice({value:'a',label:'folder',options:[{value:'a',label:'test01'}],onValueChange:()=>{}});
 const content=nodes(choice).find(n=>n.type===HaloSelectContent);
 for(const [props,expected] of [[content.props,false],[{alignItemWithTrigger:true},true],[{},true]]){
  // Execute both real, hook-free composition functions. No mocked primitives.
  const uiContent=HaloSelectContent(props);
  const portal=uiContent.type(uiContent.props);
  assert.equal(portal.type,primitive.Portal);
  const positioner=portal.props.children;
  assert.equal(positioner.type,primitive.Positioner);
  assert.equal(positioner.props.alignItemWithTrigger,expected);
  assert.equal(positioner.props.children.type,primitive.Popup);
  assert.equal(positioner.props.children.props['data-align-trigger'],expected);
  if(!expected){assert.equal(positioner.props.align,'start');assert.equal(positioner.props.sideOffset,8);}
 }
});
test('R3 official audit allows only the exact HaloSelect forwarding edit; other 20 files are unchanged',()=>{
 const baseline=JSON.parse(read('tests/evidence-halo-r3/baseline.json'));
 let unchanged=0,exceptions=0;
 for(const [path,hash] of Object.entries(baseline.files).filter(([p])=>p.startsWith('react-ui/src/components/ui/'))){
  let bytes=readFileSync(path);
  if(path.endsWith('/halo-select.tsx')){
   const source=bytes.toString('utf8');
   assert.equal(source.split('alignItemWithTrigger={props.alignItemWithTrigger ?? true}').length,2);
   bytes=Buffer.from(source.replace('alignItemWithTrigger={props.alignItemWithTrigger ?? true}','alignItemWithTrigger={true}'));
   exceptions++;
  }else unchanged++;
  assert.equal(createHash('sha256').update(bytes).digest('hex'),hash,path);
 }
 assert.equal(unchanged,20);assert.equal(exceptions,1);
});
test('R3 real segmented DOM retains Base UI pressed semantics, common pill radius and official spring slider',()=>{
 const html=render(React.createElement(HaloSegmented,{value:'all',items:[{value:'all',label:'\u5168\u90e8\u5e73\u53f0'},{value:'long',label:'A very long English platform label'}]}));
 assert.match(html,/aria-pressed="true"/);assert.match(html,/aria-pressed="false"/);
 assert.equal((html.match(/<button[^>]*rounded-full/g)||[]).length,2);
 assert.match(html,/pointer-events-none absolute top-1[^>]*rounded-full/);
 assert.ok(has('.ft-source-scroll button','border-radius','9999px'));
 assert.ok(has('.ft-source-scroll button','white-space','nowrap'));
 assert.ok(has('.ft-source-scroll button','background','transparent'));
 assert.ok(!rules.some(r=>r.selector.includes("button[aria-pressed='true']")&&r.nodes.some(d=>['background','border-radius'].includes(d.prop))));
 assert.match(read('react-ui/src/components/ui/halo-segmented.tsx'),/transition=\{reduceMotion \? \{ duration: 0 \} : layoutSpring\}/);
});
test('R3 real HaloSelect item DOM keeps full names, option semantics and reserved icon/check columns',()=>{
 const labels=['\u672a\u5206\u7c7b','test01','test02','test03'];
 const tree=Choice({value:'0',label:'folder',onValueChange:()=>{},options:labels.map((label,i)=>({label,value:String(i),icon:React.createElement('svg',{'aria-hidden':true})}))});
 const content=nodes(tree).find(n=>n.type===HaloSelectContent);
 assert.equal(content.props.alignItemWithTrigger,false);assert.equal(content.props.align,'start');assert.equal(content.props.sideOffset,8);
 const html=render(React.createElement(HaloSelect,{value:'0',items:tree.props.items},content.props.children));
 for(const label of labels)assert.ok(html.includes(label));
 assert.equal((html.match(/role="option"/g)||[]).length,4);
 assert.equal((html.match(/data-slot="halo-select-item"/g)||[]).length,4);
 assert.match(html,/ft-choice-label/);
 assert.ok(has('.ft-choice-popup','width','260px'));
 assert.ok(has('.ft-choice-popup','min-width','min(240px,calc(100vw - 24px))'));
 assert.ok(has('.ft-choice-popup','max-width','min(320px,calc(100vw - 24px))'));
 assert.ok(has('.ft-choice-popup','overflow-y','auto'));
 assert.ok(has('.ft-choice-popup svg','width','16px'));
 assert.ok(has('.ft-choice-label>span','white-space','nowrap'));
 assert.ok(has("[data-slot='halo-select-item']>div",'padding-right','24px'));
 const base=read('react-ui/src/components/ui/base-select.tsx');
 assert.match(base,/<SelectPrimitive.Portal>/);assert.match(base,/<SelectPrimitive.Positioner/);assert.match(base,/<SelectPrimitive.List>/);
});
test('R3 normal Cult surfaces are not forced matte and preference gates never hide focus/color',()=>{
 for(const selector of ["[data-slot='halo-badge']>span>span","[data-slot='halo-select-trigger']",'.ft-action button']){
  const rule=rules.find(r=>r.selector===selector);assert.ok(rule);
  assert.equal(rule.nodes.some(d=>d.prop==='background'&&d.important),false,selector);
 }
 assert.ok(!rules.some(r=>r.selector.includes('.ft-action')&&r.nodes.some(d=>d.prop==='background'&&d.value==='transparent'&&d.important)));
 assert.ok(!rules.some(r=>/data-glow|data-reduced-motion/.test(r.selector)&&r.nodes.some(d=>['display','opacity','color'].includes(d.prop))));
 assert.ok(has("[data-slot='halo-card']:is(:hover,:focus-within)",'opacity','.5'));
 assert.ok(has("[data-effect-level='2'][data-effect-active='true']",'opacity','1'));
});
test('R3 download states have different DOM classes, accessible labels, disabled behavior and functional analysis',()=>{
 const item={id:1,url:'https://vimeo.com/123',source:'vimeo',title:'fixture',tags:[]};
 for(const state of ['idle','running','completed']){
  let downloads=0,analyses=0;
  const tree=VideoCard({item,task:state==='idle'?undefined:{id:'a'.repeat(32),status:state,message:'fixture',percent:42},onDownload:()=>downloads++,onAnalyze:()=>analyses++});
  const controls=nodes(tree).filter(n=>n.type?.name==='Action');
  const dl=controls.find(n=>n.props.className?.includes('ft-download-state'));
  assert.match(dl.props.className,new RegExp(state==='completed'?'is-complete':`is-${state}`));
  const html=render(React.createElement(require('@radix-ui/themes').Theme,{},tree));assert.ok(html.includes(state==='idle'?'\u4e0b\u8f7d':state==='running'?'\u4e0b\u8f7d\u4e2d':'\u5df2\u4e0b\u8f7d'));
  if(state==='running'){assert.equal(dl.props.disabled,true);assert.equal(dl.props.isLoading,true);assert.match(html,/aria-busy="true"/);assert.match(html,/role="progressbar"/);}
  if(state==='idle'){assert.equal(dl.props.translucent,true);dl.props.onClick();assert.equal(downloads,1);}
  if(state==='completed'){assert.equal(dl.props.onClick,undefined);assert.match(html,/aria-haspopup="menu"/);}
  controls.find(n=>n.props['aria-label']==='\u5206\u6790\u89c6\u9891').props.onClick();assert.equal(analyses,1);
 }
 assert.ok(has('.ft-download-state.is-complete button','background','var(--surface)'));
 assert.ok(has('.ft-download-state.is-complete button svg:first-child','color','var(--success)'));
 assert.ok(has('.ft-download-state.is-idle>div>.pointer-events-none','opacity','.45'));
});
