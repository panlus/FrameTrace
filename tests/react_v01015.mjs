import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import vm from 'node:vm';
const require=createRequire(resolve('react-ui/package.json'));
const React=require('react');
const {renderToStaticMarkup}=require('react-dom/server');
const built=await require('esbuild').build({stdin:{contents:`export * from './taskPresentation'; export * from './components/DownloadTaskRow';`,resolveDir:resolve('react-ui/src'),loader:'tsx'},bundle:true,write:false,platform:'node',format:'cjs',packages:'external'});
let stored='[]';
const ctx=vm.createContext({module:{exports:{}},require,URL,localStorage:{getItem:()=>stored,setItem:(k,v)=>{stored=v;}}});
vm.runInContext(built.outputFiles[0].text,ctx);
const ui=ctx.module.exports;
const task={id:'a'.repeat(32),url:'https://youtube.com/watch?v=abc_123&secret=omit',status:'completed',files:['C:\\legacy\\id-folder\\A beautiful film.mp4'],message:'PRIVATE PATH',created_at:0};
test('task filenames handle Windows and legacy POSIX paths; fallback uses saved title or sanitized ID',()=>{
 assert.equal(ui.taskTitle(task,[]),'A beautiful film.mp4');
 assert.equal(ui.taskTitle({...task,files:['/legacy/id/film.mp4']},[]),'film.mp4');
 assert.equal(ui.taskTitle({...task,status:'running'},[{url:task.url,title:'Saved title'}]),'Saved title');
 assert.equal(ui.taskTitle({...task,status:'running'},[]),'abc_123');
});
test('dismissal is bounded, opaque, terminal-only and survives storage reads; active IDs always visible',()=>{
 stored='invalid';assert.equal(ui.readDismissedTasks().length,0);
 stored='["../../bad", "abc", "abc", 3]';assert.equal(JSON.stringify(ui.readDismissedTasks()),'["abc"]');
 let ids=ui.dismissTask(task,Array.from({length:300},(_,i)=>`id_${i}`));
 assert.equal(ids.length,256);assert.ok(ui.readDismissedTasks().includes(task.id));
 for(const status of ['running','queued']){assert.equal(ui.isTaskHidden({...task,status},ids),false);assert.equal(ui.dismissTask({...task,status},ids),ids);}
 assert.equal(ui.isTaskHidden(task,ids),true);
});
test('rows expose compact safe open actions, hide completed path, and never dismiss active tasks',()=>{
 for(const status of ['running','queued','completed','failed','missing','error']){
  const html=renderToStaticMarkup(React.createElement(ui.DownloadTaskRow,{task:{...task,status},bookmarks:[],onOpenDownload:()=>{},onDismiss:()=>{}}));
  assert.equal(html.includes('从任务列表移除（不删除视频）'),!['running','queued'].includes(status));
  if(status==='completed'){assert.ok(html.includes('A beautiful film.mp4'));assert.ok(html.includes('打开所在文件夹'));assert.ok(!html.includes('PRIVATE PATH'));}
 }
});
