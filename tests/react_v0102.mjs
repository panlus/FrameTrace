// Offline component events and display merges; no network or browser claims.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import vm from 'node:vm';
const root = process.cwd();
const require = createRequire(resolve(root, 'react-ui/package.json'));
const { build } = require('esbuild');
const bundle = await build({stdin:{contents:"export { VideoCard } from './components/VideoCard'; export { mergeDiscoveredBookmark } from './metadata';",resolveDir:resolve(root,'react-ui/src'),loader:'tsx'},bundle:true,write:false,platform:'node',format:'cjs',packages:'external'});
const module = {exports:{}};
vm.runInNewContext(bundle.outputFiles[0].text,{module,exports:module.exports,require,URL});
const {VideoCard,mergeDiscoveredBookmark} = module.exports;
function nodes(tree) {if(!tree || typeof tree !== 'object')return []; if(Array.isArray(tree))return tree.flatMap(nodes); return [tree,...nodes(tree.props?.children)];}
const cover = item => nodes(VideoCard({item})).find(n=>n.type==='img');
for(const [source,url,thumbnail_url] of [['bilibili','https://www.bilibili.com/video/BV1xx411c7mD/','https://i0.hdslb.com/bfs/archive/a.jpg'],['vimeo','https://vimeo.com/1237757917','https://i.vimeocdn.com/video/a.jpg']]) {
 const search={source,url,thumbnail_url,title:'Search title',author:'Creator',duration:42,verified:true};
 const saved={...search,id:10,thumbnail_url:null,author:'',duration:null,verified:false,title:'User title',notes:'Keep',tags:['Keep'],folder_id:4};
 test(`${source}: search -> saved -> library proxy failure falls back once then placeholder`,()=>{
  assert.equal(cover(search).props.src,thumbnail_url);
  const merged=mergeDiscoveredBookmark(search,saved);
  assert.equal(merged.thumbnail_url,thumbnail_url);
  for(const key of ['title','notes','tags','folder_id'])assert.equal(merged[key],saved[key]);
  const image=cover(merged);assert.equal(image.props.src,'/api/library/10/thumbnail');assert.equal(image.props.referrerPolicy,'no-referrer');
  let writes=0;const target={hidden:false,dataset:{},set src(value){assert.equal(value,thumbnail_url);writes++;}};
  image.props.onError({currentTarget:target});assert.equal(target.hidden,false);assert.equal(writes,1);
  image.props.onError({currentTarget:target});assert.equal(target.hidden,true);
  for(let i=0;i<10;i++)image.props.onError({currentTarget:target});assert.equal(writes,1);
  assert.equal(cover({...saved,thumbnail_url}).props.src,image.props.src);
  for(const change of [{url:url+'/different'},{id:11},{thumbnail_url:thumbnail_url+'?v=2'},{metadata_resolved_at:'new'}])assert.notEqual(cover({...merged,...change}).key,image.key);
  const direct=cover(search);const directTarget={hidden:false,dataset:{},set src(_){throw Error('Direct CDN must not retry');}};
  direct.props.onError({currentTarget:directTarget});assert.equal(directTarget.hidden,true);
 });
 test(`${source}: empty or unsafe saved metadata cannot erase current search; unverified fields are not promoted`,()=>{
  const result=mergeDiscoveredBookmark(search,{...saved,verified:true,thumbnail_url:'https://evil.invalid/a',duration:NaN});
  assert.equal(result.thumbnail_url,thumbnail_url);assert.equal(result.author,'Creator');assert.equal(result.duration,42);
  const untrusted=mergeDiscoveredBookmark({...search,verified:false},{...saved,verified:true});
  assert.equal(untrusted.author,'');assert.equal(untrusted.thumbnail_url,null);assert.equal(untrusted.duration,null);
  const reliable=mergeDiscoveredBookmark(search,{...saved,verified:true,thumbnail_url:thumbnail_url+'?new=1',author:'Saved creator',duration:0});
  assert.equal(reliable.thumbnail_url,thumbnail_url+'?new=1');assert.equal(reliable.duration,0);
  for(const bad of ['https://127.0.0.1/a','https://hdslb.com.evil/a','data:image/png,a','https://user@i.vimeocdn.com/a'])assert.equal(cover({...saved,thumbnail_url:bad}),undefined);
 });
}
