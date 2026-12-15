import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';
const require=createRequire(resolve('react-ui/package.json'));
const {Button, DropdownMenu, Theme}=require('@radix-ui/themes');
const React=require('react');
const {renderToStaticMarkup}=require('react-dom/server');
const result=await require('esbuild').build({stdin:{contents:`export {Library} from './views/Library'; export {VideoCard} from './components/VideoCard'; export {sortBookmarks} from './librarySort'; export {api} from './api';`,resolveDir:resolve('react-ui/src'),loader:'tsx'},bundle:true,write:false,platform:'node',format:'cjs',packages:'external',loader:{'.css':'empty'}});
function load(react=React){const ctx=vm.createContext({module:{exports:{}},require:n=>n==='react'?react:require(n),URL,URLSearchParams,AbortController,Error});vm.runInContext(result.outputFiles[0].text,ctx);return ctx.module.exports;}
const ui=load();
const noop=()=>{};
const item={id:1,url:'https://www.bilibili.com/video/BV1xx411c7mD',source:'bilibili',title:'Fixture',author:'A',thumbnail_url:null,duration:60,verified:true,tags:[],notes:'',folder_id:null,created_at:'2026-01-01T00:00:00+00:00',updated_at:'2099-01-01',published_at:'1900-01-01'};
const nodes=el=>Array.isArray(el)?el.flatMap(nodes):!el||typeof el!=='object'?[]:[el,...nodes(el.props?.children)];
const ids=items=>Array.from(items,x=>x.id);
test('three distinct download states use arrow / busy refresh / success check and accessible text',()=>{
 for(const source of ['youtube','bilibili'])for(const status of [null,'queued','running','completed']){
  const task=status?{id:'a'.repeat(32),url:item.url,status,message:'fixture',files:['fixture.mp4']}:undefined;
  const tree=ui.VideoCard({item:{...item,source},task,onDownload:noop,onOpenDownload:noop});
  const state=nodes(tree).find(n=>n.props?.className?.includes('ft-download-state'));
  const running=['queued','running'].includes(status);
  assert.ok(state.props.className.includes(running?'is-running':status==='completed'?'is-complete':'is-idle'));
  assert.equal(nodes(state).find(n=>n.props?.name).props.name,running?'refresh':status==='completed'?'check':'download');
  const html=renderToStaticMarkup(React.createElement(Theme,null,tree));
  assert.match(html,running?/下载中/:status==='completed'?/已下载/:/下载/);
  if(running){assert.equal(state.props['aria-busy'],true);assert.equal(state.props.disabled,true);}
  if(status==='completed'){assert.equal(state.type.name,'Action');assert.match(html,/aria-haspopup="menu"/);assert.equal(nodes(tree).filter(n=>n.type===DropdownMenu.Item).length,3);}
  assert.doesNotMatch(html,/下载选项|Chrome|Edge|Firefox|本次使用|登录状态下载|ft-card-task[^>]*>.*fixture.mp4/);
 }
 const fallback=ui.VideoCard({item:{...item,downloaded:true}});
 assert.equal(nodes(fallback).find(n=>n.props?.className?.includes('is-complete')).type.name,'Action');
 const css=readFileSync('react-ui/src/styles.css','utf8');
 assert.match(css,/is-complete\{color:var\(--ft-downloaded\);opacity:1/);
 assert.match(css,/prefers-reduced-motion:reduce/);assert.match(css,/data-reduced-motion='on'/);assert.match(css,/ft-download-state:focus-visible/);
});
test('addition order ignores publish/update, ties by numeric ID, input preserved',()=>{
 const values=[{...item,id:12},{...item,id:2},{...item,id:4,created_at:'2025-01-01',updated_at:'2100-01-01'},{...item,id:6,created_at:'2027-01-01',published_at:'1800-01-01'}];
 const before=JSON.stringify(values);
 assert.deepEqual(ids(ui.sortBookmarks(values,'newest')),[6,12,2,4]);
 assert.deepEqual(ids(ui.sortBookmarks(values,'oldest')),[4,2,12,6]);
 assert.equal(JSON.stringify(values),before);
 assert.deepEqual(ids(ui.sortBookmarks([...values].reverse(),'newest')),[6,12,2,4]);
});
test('Library renders all 24 saved cards, sort changes and combined filters persist with no preview cards',async()=>{
 let cursor=0,effects=[];const cells=[];
 const react={...React,useState(initial){const i=cursor++;if(!(i in cells))cells[i]=initial;return [cells[i],v=>cells[i]=typeof v==='function'?v(cells[i]):v];},useRef(initial){const i=cursor++;return cells[i]??(cells[i]={current:initial});},useEffect(fn){effects.push(fn);}};
 const {Library,VideoCard,api}=load(react);
 const fixtures=Array.from({length:24},(_,i)=>({...item,id:i+1,title:i%2?'Target':'Other',url:`https://vimeo.com/${10000+i}`,source:'vimeo',folder_id:i%2?1:2,tags:i%2?['keep']:['other'],created_at:`2026-01-${String(Math.floor(i/2)+1).padStart(2,'0')}T00:00:00Z`}));
 let received;
 api.library=async filters=>{received={...filters};const items=fixtures.filter(x=>(!filters.q||x.title.includes(filters.q))&&(filters.source==='all'||x.source===filters.source)&&(filters.folder==='all'||String(x.folder_id)===String(filters.folder))&&(!filters.tag||x.tags.includes(filters.tag)));return {items,total:24,filtered:items.length};};
 api.folders=async()=>({items:[1,2,3].map(id=>({id,name:`test0${id}`,color:'blue',icon:'folder',count:12})),unclassified:0});
 api.tags=async()=>({tags:[{name:'keep',count:12}]});
 const props={revision:0,onChanged:noop,notify:noop,onAnalyze:noop,tasks:[],onDownload:async()=>{},settings:null};
 const render=()=>{cursor=0;effects=[];return Library(props);};
 const fetchView=async()=>{render();effects.forEach(fn=>fn());await new Promise(resolve=>setImmediate(resolve));return render();};
 let tree=await fetchView();
 const cards=t=>nodes(t).filter(n=>n.type===VideoCard);
 assert.equal(cards(tree).length,24);assert.deepEqual(cards(tree).map(c=>c.props.item.id),Array.from({length:24},(_,i)=>24-i));
 let html=renderToStaticMarkup(React.createElement(Theme,null,tree));assert.match(html,/24 条匹配 · 24 条真实收藏/);
 assert.doesNotMatch(html,/排版测试|混合预览|data-demo|DEMO/);
 for(const name of ['test01','test02','test03'])assert.ok(html.includes(name));
 nodes(tree).find(n=>n.props?.label==='排序').props.onValueChange('oldest');
 tree=render();assert.deepEqual(cards(tree).map(c=>c.props.item.id),Array.from({length:24},(_,i)=>i+1));
 const search=nodes(tree).find(n=>n.props?.label==='搜索资料');search.props.onChange('Target');tree=render();nodes(tree).find(n=>n.props?.label==='搜索资料').props.onSubmit();
 nodes(tree).find(n=>n.type?.name==='Action'&&n.props.title==='test01').props.onClick();
 cards(tree)[0].props.onTag('keep');
 tree=await fetchView();assert.deepEqual(received,{q:'Target',source:'all',folder:'1',tag:'keep'});
 assert.deepEqual(cards(tree).map(c=>c.props.item.id),Array.from({length:12},(_,i)=>(i+1)*2));
 assert.match(renderToStaticMarkup(React.createElement(Theme,null,tree)),/12 条匹配 · 24 条真实收藏/);
 nodes(tree).find(n=>n.props?.label==='排序').props.onValueChange('newest');
 tree=render();assert.deepEqual(cards(tree).map(c=>c.props.item.id),Array.from({length:12},(_,i)=>24-i*2));
 assert.ok(cards(tree).every(c=>!c.props.demo));
 assert.doesNotMatch(readFileSync('react-ui/src/views/Library.tsx','utf8'),/demoCards|mixedPreview|interleaveDemo/);
});
