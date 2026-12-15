// Executes the real React hook through deterministic local module adapters.
// No browser, production database, or network calls are used by these tests.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath, URL } from 'node:url';
import { resolve, dirname } from 'node:path';
import vm from 'node:vm';
const root=resolve(dirname(fileURLToPath(import.meta.url)), '..');
const require=createRequire(resolve(root,'react-ui/package.json'));
const {build}=require('esbuild');
const hookBundle=await build({entryPoints:[resolve(root,'react-ui/src/hooks.ts')],bundle:true,write:false,platform:'node',format:'cjs',plugins:[{name:'deterministic-hook-io',setup(build){
  build.onResolve({filter:/^react$/},()=>({path:'react',namespace:'test'}));
  build.onResolve({filter:/^\.\/api$/},()=>({path:'api',namespace:'test'}));
  build.onLoad({filter:/.*/,namespace:'test'},({path})=>({contents:path==='react'?`
    export function useRef(value){return {current:value};}
    export function useState(value){let index=globalThis.h.states.length;globalThis.h.states.push(value);return [value,next=>{let old=globalThis.h.states[index];globalThis.h.states[index]=typeof next==='function'?next(old):next;}];}
    export function useEffect(fn){globalThis.h.cleanup=fn();}
  `:`export const api={downloads:async()=>({tasks:globalThis.h.next})};export const isAbort=e=>e.name==='AbortError';export const errorMessage=e=>String(e);`}));
}}]});
function harness(){
  const h={states:[],next:[],cleanup:null,timer:null,cancelled:false};
  const context=vm.createContext({h,module:{exports:{}},AbortController,setTimeout:fn=>{h.timer=fn;return 1;},clearTimeout:()=>{h.cancelled=true;h.timer=null;}});
  vm.runInContext(hookBundle.outputFiles[0].text,context);
  return {h,hook:context.module.exports.useDownloadTasks};
}
const flush=()=>new Promise(resolve=>setImmediate(resolve));
test('empty download polling settles without repeated library invalidation',async()=>{
  const {h,hook}=harness();let changes=0;hook(()=>changes++);await flush();const original=h.states[0];
  for(let i=0;i<6;i++){h.timer();await flush();}
  assert.equal(changes,0);assert.equal(h.states[0],original,'unchanged task arrays keep their identity');
  h.cleanup();assert.equal(h.cancelled,true);
});
test('one completion invalidates once; subsequent identical polls do not',async()=>{
  const {h,hook}=harness();let changes=0;hook(()=>changes++);await flush();
  h.next=[{id:'task-1',status:'running'}];h.timer();await flush();assert.equal(changes,0);
  h.next=[{id:'task-1',status:'completed'}];h.timer();await flush();assert.equal(changes,1);
  const completed=h.states[0];
  for(let i=0;i<4;i++){h.next=[{id:'task-1',status:'completed'}];h.timer();await flush();}
  assert.equal(changes,1);assert.equal(h.states[0],completed);
  h.cleanup();
});
test('aborted polling cannot publish a result or schedule another timer',async()=>{
  const {h,hook}=harness();let changes=0;hook(()=>changes++);h.cleanup();await flush();
  assert.equal(h.timer,null);assert.equal(h.states[0].length,0);assert.equal(changes,0);
});

const renderedBundle=await build({stdin:{contents:`
 export {SearchBox} from './components/SearchBox';
 export {VideoCard} from './components/VideoCard';
 export {FolderPicker} from './components/FolderPicker';
 export {folderColors,folderIcons,folderColor,folderIcon} from './folderPalette';
 export {Reports} from './views/Reports';
 export {DEMO_REPORTS} from './demoReports';
 `,resolveDir:resolve(root,'react-ui/src'),loader:'tsx'},bundle:true,write:false,platform:'node',format:'cjs',packages:'external',loader:{'.css':'empty'}});
const rendered={exports:{}};vm.runInNewContext(renderedBundle.outputFiles[0].text,{module:rendered,exports:rendered.exports,require,console,URL});
const ui=rendered.exports;const React=require('react');const {renderToStaticMarkup}=require('react-dom/server');
const render=(Component,props)=>renderToStaticMarkup(React.createElement(Component,props));
const noop=()=>{};
test('folder palette preserves six exact choices/eight icons and rejects unknown values',()=>{
 assert.equal(ui.folderColors.length,6);assert.equal(ui.folderIcons.length,8);
 assert.equal(ui.folderColor('purple'),'purple');assert.equal(ui.folderColor('blue'),'blue');
 assert.equal(ui.folderColor('red extra-class'),'cyan');assert.equal(ui.folderIcon('unknown'),'folder');
});
test('real card renderer follows selected folder for every approved color',()=>{
 for(const [color] of ui.folderColors){
  const html=render(ui.VideoCard,{item:{id:1,title:'Reference',url:'https://vimeo.com/1',source:'vimeo',folder_id:7},folders:[{id:7,name:'test folder',color,icon:'film'}],onFolderChange:noop,onDownload:noop,onAnalyze:noop});
  assert.ok(html.includes(`ft-video-card folder-color-${color}`));assert.ok(html.includes('aria-haspopup="listbox"'));assert.ok(!html.includes('<select'));assert.ok(html.includes('test folder'));
 }
 const neutral=render(ui.VideoCard,{item:{title:'Reference',url:'https://vimeo.com/1',source:'vimeo'},onDownload:noop,onAnalyze:noop});
 assert.ok(neutral.includes('ft-video-card folder-color-cyan'));
});
test('official beam keeps live search form mounted when glow is disabled',()=>{
 const html=render(ui.SearchBox,{value:'',onChange:noop,onSubmit:noop,glow:false,reducedMotion:true});
 assert.ok(html.includes('data-beam='));assert.ok(html.includes('role="search"'));assert.ok(html.includes('ft-primary-glow'));
 assert.ok(!html.includes('data-active=""'));
});
test('two reports remain explicitly UI-only and readers retain accessible chapters',()=>{
 const html=render(ui.Reports,{bookmarks:[],selected:null,onSelect:noop});
 assert.equal((html.match(/data-slot="halo-card" role="article"/g)||[]).length,2);assert.ok(html.includes('00 REAL REPORTS'));
 for(const report of ui.DEMO_REPORTS){
  const reader=render(ui.Reports,{bookmarks:[],selected:report.id,onSelect:noop});
  assert.ok(reader.includes('<details>'));assert.ok(reader.includes('class="report-main"'));assert.ok(reader.includes('aria-label="\u7ae0\u8282\u5b9a\u4f4d"'));
  assert.equal((reader.match(/class="report-chapter"/g)||[]).length,report.chapters.length);
 }
});
