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
const source=read('react-ui/src/components/SearchBox.tsx');
const built=await require('esbuild').build({entryPoints:['react-ui/src/components/SearchBox.tsx'],bundle:true,write:false,platform:'node',format:'cjs',packages:'external'});
let system=false, focused=false, effects=[], refs=[], cursor=0, subscription;
const hooks={...React,useId:()=> 'search-test',useState:()=>[focused,v=>{focused=v;}],useSyncExternalStore:(subscribe,get)=>{subscription=subscribe;return get();},useRef:v=>refs[cursor++]??(refs[cursor-1]={current:v}),useLayoutEffect:fn=>effects.push(fn)};
const context={module:{exports:{}},exports:{},require:n=>n==='react'?hooks:require(n),window:{matchMedia:()=>({matches:system,addEventListener:(name,cb)=>{context.change=cb;},removeEventListener:()=>{context.removed=true;}})}};
context.exports=context.module.exports;vm.runInNewContext(built.outputFiles[0].text,context);
const SearchBox=context.module.exports.SearchBox;
const nodes=t=>!t||typeof t!=='object'?[]:Array.isArray(t)?t.flatMap(nodes):[t,...nodes(t.props?.children)];
const render=props=>{cursor=0;effects=[];return nodes(SearchBox({value:'study',onChange:()=>{},onSubmit:()=>{},glow:true,...props}));};
const inputOf=ns=>ns.find(n=>n.type==='input'||n.type?.displayName==='HaloInput');
test('installed original source remains byte-identical, including Motion loops and Base UI',()=>{
 const baseline=JSON.parse(read('tests/evidence-v0.10.18/official-before.json'));
 assert.equal(createHash('sha256').update(readFileSync(baseline.path)).digest('hex'),baseline.sha256);
 const official=read(baseline.path);assert.match(official,/@base-ui\/react\/input/);assert.match(official,/duration: reduceMotion \? 0.01 : 6/);assert.match(official,/duration: reduceMotion \? 0.01 : 5/);
 assert.match(source,/import \{ HaloInput \} from '.\/ui\/halo-input'/);
});
test('all Glow/app/system combinations select genuine Halo or unmounted native fallback',()=>{
 for(const glow of [false,true])for(const reducedMotion of [false,true])for(system of [false,true]){
  const ns=render({glow,reducedMotion});const input=inputOf(ns);
  assert.equal(input.type?.displayName==='HaloInput',glow&&!reducedMotion&&!system);
  assert.equal(ns.filter(n=>n.type==='input'||n.type?.displayName==='HaloInput').length,1);
  assert.equal(ns.filter(n=>n.props?.name==='search').length+(input.props.leadingSlot?1:0),1);
 }
 const unsubscribe=subscription(()=>{});assert.equal(typeof context.change,'function');unsubscribe();assert.equal(context.removed,true);
});
test('both input branches share controlled semantics, label, editable busy state and submit prevention',()=>{
 system=false;
 for(const glow of [false,true])for(const busy of [false,true])for(const allowEmpty of [false,true])for(const value of ['', 'query']){
  let changed,submitted=0,prevented=0;
  const ns=render({glow,busy,allowEmpty,value,onChange:v=>changed=v,onSubmit:()=>submitted++});
  const input=inputOf(ns),form=ns.find(n=>n.type==='form'),button=ns.find(n=>n.type==='button');
  assert.equal(input.props.value,value);assert.equal(input.props.disabled,undefined);
  assert.equal(input.props.type,'search');assert.equal(input.props.maxLength,4096);
  assert.equal(input.props.id,ns.find(n=>n.type==='label').props.htmlFor);
  assert.ok(input.props['aria-label']);assert.ok(input.props.placeholder);
  input.props.onChange({target:{value:'edited'}});assert.equal(changed,'edited');
  assert.equal(button.props.disabled,busy||(!allowEmpty&&!value.trim()));
  assert.equal(form.props.role,'search');assert.equal(form.props['aria-busy'],busy);
  form.props.onSubmit({preventDefault:()=>prevented++});assert.equal(prevented,1);assert.equal(submitted,1);
 }
});
test('focus is restored across branch replacement and CTA retains its exact beam settings',()=>{
 system=false;refs=[];focused=false;let ns=render({});inputOf(ns).props.onFocus();
 let restores=0;refs[0].current={focus:options=>{assert.equal(options.preventScroll,true);restores++;}};
 system=true;render({});effects.forEach(fn=>fn());assert.equal(restores,1);
 inputOf(render({})).props.onBlur();effects.forEach(fn=>fn());assert.equal(restores,1);
 system=false;ns=render({});const form=ns.find(n=>n.type==='form');form.props.onFocusCapture();
 ns=render({});let beam=ns.find(n=>n.props?.className==='ft-original-beam ft-cta-beam');
 assert.equal(beam.props.active,true);assert.equal(beam.props.strength,.85);assert.equal(beam.props.saturation,1.4);assert.equal(beam.props.duration,8);
 form.props.onBlurCapture({currentTarget:{contains:()=>true},relatedTarget:{}});assert.equal(focused,true);
 form.props.onBlurCapture({currentTarget:{contains:()=>false},relatedTarget:null});assert.equal(focused,false);
 assert.equal((source.match(/<BorderBeam\b/g)||[]).length,1);
 assert.equal(render({busy:true}).find(n=>n.props?.className==='ft-original-beam ft-cta-beam').props.active,false);
});
test('CSS isolates official utility styles and preserves Radix and both search view integrations',()=>{
 const css=read('react-ui/src/styles.css');assert.doesNotMatch(css,/\.ft-search input|ft-search-frame(?::focus-within)?::(?:before|after)|ft-aura-(?:search|tide|return)/);
 assert.match(css,/\.ft-cult-halo-field\{flex:1;min-width:0;max-width:100%\}/);
 assert.match(css,/input:not\(\.ft-cult-halo-scope input\)/);
 assert.doesNotMatch(read('react-ui/src/cult-tailwind.css'),/@import[^;]*preflight/);
 assert.match(read('react-ui/src/legacy-entry.tsx'),/<Theme className="ft-theme"/);
 for(const view of ['Discover','Library'])assert.match(read(`react-ui/src/views/${view}.tsx`),/<SearchBox/);
});

test('entry defaults to Clean and keeps the legacy fallback',()=>{
 const entry=read('react-ui/src/main.tsx');
 assert.match(entry,/get\('ui'\) \?\? 'clean'\) === 'clean'/);
 assert.match(entry,/else\s*\{\s*void import\('\.\/legacy-entry'\)/);
 assert.doesNotMatch(read('react-ui/src/clean/entry.tsx'),/radix|halo-theme|styles\.css|design-tokens/);
});
