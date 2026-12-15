import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import vm from 'node:vm';
const require=createRequire(resolve('react-ui/package.json'));
const {build}=require('esbuild');
const React=require('react');
const {renderToStaticMarkup}=require('react-dom/server');
const built=await build({entryPoints:[resolve('react-ui/src/components/DownloadProgress.tsx')],bundle:true,write:false,platform:'node',format:'cjs',packages:'external'});
const context=vm.createContext({module:{exports:{}},require});vm.runInContext(built.outputFiles[0].text,context);
const Component=context.module.exports.DownloadProgress;
const render=overrides=>renderToStaticMarkup(React.createElement(Component,{task:{status:'running',phase:'downloading',...overrides}}));
test('current stream renders real value, speed and estimate with accessible scope',()=>{
 const html=render({percent:25,speed_bps:2097152,is_estimate:true});
 assert.match(html,/aria-valuenow="25"/);assert.match(html,/aria-valuemax="100"/);assert.match(html,/2.0 MB\/s/);
 assert.match(html,/约 25.0%/);assert.match(html,/非整体任务进度/);
 assert.match(render({percent:0,speed_bps:1024}),/1.0 KB\/s/);
});
test('unknown and invalid percentages never render a fabricated bar',()=>{
 for(const percent of [undefined,null,NaN,Infinity,-1,101,'25']){
  const html=render({percent,speed_bps:2048});assert.match(html,/role="progressbar"/);assert.doesNotMatch(html,/aria-valuenow=/);assert.match(html,/2.0 KB\/s/);
 }
 for(const speed_bps of [NaN,Infinity,-1,'2048',Number.MAX_SAFE_INTEGER+1])assert.doesNotMatch(render({speed_bps}),/[KM]B\/s/);
});
test('processing, merging, finalizing and terminal states cannot show stale 100 percent',()=>{
 for(const phase of ['processing','merging','finalizing']){
  const html=render({phase,percent:100,speed_bps:4096});assert.match(html,/role="progressbar"/);assert.doesNotMatch(html,/aria-valuenow=/);assert.doesNotMatch(html.replace(/<[^>]+>/g,''),/100(?:\.0)?%|KB\/s/);assert.match(html,/正在/);
 }
 for(const status of ['completed','failed','missing'])assert.equal(render({status,percent:100}),'');
 assert.match(render({percent:100}),/当前文件\/分轨进度/);
});
