import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
const require=createRequire(resolve('react-ui/package.json'));
const {build}=require('esbuild');
const {Button, DropdownMenu, Theme}=require('@radix-ui/themes');
const React=require('react');
const {renderToStaticMarkup}=require('react-dom/server');
const bundle=await build({stdin:{contents:`export {VideoCard} from './components/VideoCard'; export {OpenDownloadButtons, completedTaskId} from './components/OpenDownloadButtons'; export {api} from './api'; export {App} from './App';`,resolveDir:resolve('react-ui/src'),loader:'tsx'},bundle:true,write:false,platform:'node',format:'cjs',packages:'external',loader:{'.css':'empty'}});
function load(extra={},react=React){const context=vm.createContext({module:{exports:{}},require:name=>name==='react'?react:require(name),URL,URLSearchParams,AbortController,Error,...extra});vm.runInContext(bundle.outputFiles[0].text,context);return context.module.exports;}
const {VideoCard,OpenDownloadButtons,completedTaskId}=load();
const item={id:1,url:'https://vimeo.com/123456',source:'vimeo',title:'Fixture',author:'Fixture',thumbnail_url:null,verified:true};
const task={id:'a'.repeat(32),url:item.url,status:'completed',message:'已下载，文件已核实保留在data/downloads',files:['fixture.mp4']};
function nodes(el){if(Array.isArray(el))return el.flatMap(nodes);return !el||typeof el!=='object'?[]:[el,...nodes(el.props?.children)];}
const html=props=>renderToStaticMarkup(React.createElement(Theme,null,React.createElement(VideoCard,{item,onDownload:()=>{},...props})));
test('completed card has actions, no footer path or slogan, persisted task ID fallback',()=>{
 for(const data of [task,{...task,id:undefined,task_id:task.id,persisted:true}]){
  const rendered=html({task:data,onOpenDownload:()=>{}});
  assert.match(rendered,/已下载/);assert.match(rendered,/aria-haspopup="menu"/);assert.equal(nodes(VideoCard({item,task:data,onDownload:()=>{},onOpenDownload:()=>{}})).filter(n=>n.type===DropdownMenu.Item).length,3);
  assert.doesNotMatch(rendered,/ft-card-task|data\/downloads|留下你的观察/);
  assert.equal(completedTaskId(data),task.id);
 }
 assert.match(html({item:{...item,download:task},onOpenDownload:()=>{}}),/aria-haspopup="menu"/);
});
test('no ID or unavailable task offers no inert open action',()=>{
 for(const data of [{...task,id:''},{...task,id:'../bad'},...['running','queued','failed','error','missing'].map(status=>({...task,status}))]){
  assert.equal(OpenDownloadButtons({task:data,onOpenDownload:()=>{}}),null);
  assert.doesNotMatch(html({task:data,onOpenDownload:()=>{}}),/打开所在文件夹|打开文件/);
 }
 assert.equal(nodes(VideoCard({item:{...item,downloaded:true},onDownload:()=>{},onOpenDownload:()=>{}})).filter(n=>n.type===DropdownMenu.Item).length,1);
 assert.doesNotMatch(html({item:{...item,downloaded:true},onOpenDownload:()=>{}}),/打开文件/);
});
test('open callbacks use only task ID and whitelist action, retry remains anonymous',()=>{
 const calls=[];const buttons=nodes(OpenDownloadButtons({task,onOpenDownload:(...args)=>calls.push(args)})).filter(n=>n.type?.name === 'Action');
 for(const button of buttons)button.props.onClick();
 assert.deepEqual(calls,[[task.id,'file'],[task.id,'folder']]);
 let options='unset';const tree=VideoCard({item,task,onDownload:value=>options=value});
 nodes(tree).find(n=>n.type===DropdownMenu.Item&&React.Children.toArray(n.props.children).includes('重新下载')).props.onSelect();
 assert.equal(options,undefined);
});
test('running shows true progress and speed, errors are short; notes and refresh remain',()=>{
 const rendered=html({task:{...task,status:'running',phase:'downloading',percent:42.5,speed_bps:1048576,message:'正在下载，完成后文件会...'}});
 assert.match(rendered,/42.5%/);assert.match(rendered,/1.0 MB\/s/);assert.doesNotMatch(rendered,/完成后文件会/);
 assert.doesNotMatch(html({task:{...task,status:'failed',message:'x'.repeat(200)}}),/x{81}/);
 let count=0;const tree=VideoCard({item:{...item,notes:'my notes'},onReparse:()=>count++});
 const meta=nodes(tree).find(n=>n.props?.className==='ft-card-meta');
 const refresh=nodes(meta).find(n=>n.type?.name==='Action');refresh.props.onClick();assert.equal(count,1);
 assert.match(refresh.props['aria-label'],/仅元数据/);assert.match(refresh.props.title,/不下载视频/);
 assert.match(renderToStaticMarkup(React.createElement(Theme,null,tree)),/my notes/);assert.doesNotMatch(renderToStaticMarkup(React.createElement(Theme,null,tree)),/ft-reparse-button/);
 assert.doesNotMatch(html({item:{...item,id:undefined}}),/ft-metadata-refresh/);
});
test('POST open API sends empty JSON; rejection retains safe server error',async()=>{
 const calls=[];const {api}=load({fetch:async(path,options)=>{calls.push({path,options});return {ok:true,json:async()=>({ok:true})};}});
 for(const action of ['file','folder'])await api.openDownload(task.id,action);
 assert.deepEqual(calls.map(c=>c.path),[`/api/downloads/${task.id}/open-file`,`/api/downloads/${task.id}/open-folder`]);
 assert.ok(calls.every(c=>c.options.method==='POST'&&c.options.body==='{}'));
 const failure=load({fetch:async()=>({ok:false,status:404,json:async()=>({error:{code:'media_unavailable',message:'safe failure'}})})});
 await assert.rejects(failure.api.openDownload(task.id,'file'),/safe failure/);
});
test('App forwards open failure to toast without changing download state',async()=>{
 let cursor=0;const cells=[];const effects=[];
 const react={...React,useState(initial){const i=cursor++;if(!(i in cells))cells[i]=typeof initial==='function'?initial():initial;return [cells[i],v=>cells[i]=typeof v==='function'?v(cells[i]):v];},useRef(initial){const i=cursor++;return cells[i]??(cells[i]={current:initial});},useCallback:fn=>fn,useEffect:fn=>effects.push(fn)};
 const {App,api}=load({window:{location:{hash:'#library'}}},react);
 cursor=0;const tree=App();
 // Only the mounted-ref effect; never run network/polling effects.
 effects[1]();
 const view=nodes(tree).find(n=>n.props?.onOpenDownload);
 assert.ok(view);api.openDownload=async()=>{throw Error('safe failure');};
 await view.props.onOpenDownload(task.id,'folder');
 assert.ok(cells.some(v=>Array.isArray(v)&&v.some(t=>t?.message==='safe failure'&&t.kind==='error')));
 api.openDownload=async()=>({ok:true});const before=JSON.stringify(cells);await view.props.onOpenDownload(task.id,'file');assert.equal(JSON.stringify(cells),before);
});
test('version and panel wiring match v0.10.18',()=>{
 assert.match(readFileSync('react-ui/src/components/AppShell.tsx','utf8'),/React UI v0\.10\.18/);
 assert.match(readFileSync('react-ui/src/components/DownloadTaskRow.tsx','utf8'),/<OpenDownloadButtons task=\{task\} onOpenDownload=\{onOpenDownload\} iconsOnly/);
 for(const view of ['Library','Discover'])assert.match(readFileSync(`react-ui/src/views/${view}.tsx`,'utf8'),/onOpenDownload=\{onOpenDownload\}/);
});
