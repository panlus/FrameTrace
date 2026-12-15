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
async function load(entry,extra={}) {
 const built=await build({entryPoints:[resolve(entry)],bundle:true,write:false,platform:'node',format:'cjs',packages:'external'});
 const context=vm.createContext({module:{exports:{}},require,URL,...extra});
 vm.runInContext(built.outputFiles[0].text,context);return context.module.exports;
}
const {VideoCard}=await load('react-ui/src/components/VideoCard.tsx');
const item={url:'https://www.bilibili.com/video/BV1xx411c7mD/',source:'bilibili',title:'Fixture',author:'Fixture',thumbnail_url:null,verified:false};
function nodes(el){return !el||typeof el!=='object'?[]:[el,...React.Children.toArray(el.props?.children).flatMap(nodes)];}
test('Bili and YouTube discovered/saved cards have three actions and anonymous download',()=>{
 for(const source of ['bilibili','youtube'])for(const saved of [false,true]){
  const calls=[];const tree=VideoCard({item:{...item,source,saved},onDownload:options=>calls.push(options),onAnalyze:()=>{},onSave:()=>{}});
  const html=renderToStaticMarkup(React.createElement(Theme,null,tree));
  assert.doesNotMatch(html,/下载选项|Chrome|Edge|Firefox|登录状态下载|Cookie|class="ft-download-options"/);
  const actions=nodes(tree).find(n=>n.props?.className?.split(' ').includes('ft-card-actions'));
  const slots=React.Children.toArray(actions.props.children);
  assert.ok(slots.every(n=>n.props.className==='ft-card-action-slot'));
  const buttons=slots.flatMap(n=>React.Children.toArray(n.props.children));
  assert.equal(buttons.length,saved?2:3);if(saved){assert.match(html,/ft-saved-status/);assert.match(html,/已收藏/);}assert.ok(buttons.every(n=>n.type?.name === 'Action'));
  const download=buttons.find(n=>n.props.className?.includes('ft-download-state'));assert.ok(download);assert.equal(download.props.disabled,false);download.props.onClick();
  const analyze=buttons.find(n=>n.props['aria-label']==='分析视频');assert.ok(analyze);assert.equal(analyze.props.disabled,false);
  assert.deepEqual(calls,[undefined]);
 }
 const css=readFileSync('react-ui/src/styles.css','utf8');
 assert.doesNotMatch(css,/:has\(\.ft-download-options/);
 assert.match(readFileSync('react-ui/src/library.css','utf8'),/\.ft-card-actions\{[^}]*grid-template-columns:repeat\(3,minmax\(0,1fr\)\)/);
});

test('all card states omit auth; busy/running download disabled; completed menu retained',()=>{
 for(const source of ['bilibili','youtube','vimeo','douyin','xiaohongshu'])for(const props of [{},{demo:'rich'},{busy:true},{task:{status:'running',message:'',files:[]}},{task:{status:'queued',message:'',files:[]}},{task:{id:'a'.repeat(32),status:'completed',message:'',files:['fixture.mp4']}}]){
  const tree=VideoCard({item:{...item,source},onDownload:()=>{},onOpenDownload:()=>{},...props});
  const html=renderToStaticMarkup(React.createElement(Theme,null,tree));
  assert.doesNotMatch(html,/下载选项|Chrome|Edge|Firefox|登录状态下载|Cookie/);
  const actions=nodes(tree).find(n=>n.props?.className?.split(' ').includes('ft-card-actions'));
  assert.equal(React.Children.toArray(actions.props.children).length,3);
  if(props.task?.status==='completed'){assert.match(html,/aria-haspopup="menu"/);assert.equal(nodes(tree).filter(n=>n.type===DropdownMenu.Item).length,3);assert.doesNotMatch(html,/ft-downloaded-menu|<details/);}
  else if(props.busy||props.demo||props.task)assert.equal(React.Children.toArray(React.Children.toArray(actions.props.children)[1].props.children)[0].props.disabled,true);
 }
});

test('API serializes exactly one choice and defaults next call to null',async()=>{
 const calls=[];const {api}=await load('react-ui/src/api.ts',{fetch:async(path,options)=>{calls.push({path,body:JSON.parse(options.body)});return {ok:true,json:async()=>({task:{}})};}});
 for(const browser of ['chrome','edge','firefox'])await api.download(item.url,{browser_cookies:browser});
 await api.download(item.url);
 assert.deepEqual(calls.map(c=>c.body.browser_cookies),['chrome','edge','firefox',null]);
 assert.ok(calls.every(c=>c.path==='/api/downloads'&&c.body.url===item.url));
});
test('Discover Library and App forward per-click options without persistence',()=>{
 for(const path of ['App.tsx','views/Discover.tsx','views/Library.tsx']){
  const text=readFileSync('react-ui/src/'+path,'utf8');
  assert.match(text,/item(?:\.url)?, options/);assert.doesNotMatch(text,/localStorage|sessionStorage/);
 }
});
