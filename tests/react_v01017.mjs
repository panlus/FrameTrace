import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
const require=createRequire(resolve('react-ui/package.json'));
const read=p=>readFileSync('react-ui/src/'+p,'utf8');
const css=require('postcss').parse(read('halo-theme.css'));
const rules=[];css.walkRules(r=>rules.push(r));
const decl=(r,k)=>r.nodes.find(d=>d.prop===k)?.value;

test('ambient creation is fail-closed for Glow OFF, app reduced motion, and missing settings',()=>{
 const boundary=read('components/HaloControls.tsx');
 assert.match(boundary,/glow && !reduced && !systemReduced/);
 assert.match(boundary,/skipAnimations=\{!effects\}/);
 assert.match(read('App.tsx'),/glow=\{settings\?\.settings.glow_enabled \?\? false\} reduced=\{settings\?\.settings.reduced_motion \?\? true\}/);
 assert.ok(rules.some(r=>r.selector.includes("html[data-glow='off']")&&decl(r,'animation')==='none'));
});
test('search aura is retired in favor of the installed component',()=>{
 assert.doesNotMatch(read('styles.css'),/ft-aura-(?:search|tide|return)/);
 assert.match(read('components/SearchBox.tsx'),/import \{ HaloInput \}/);
});
test('normal cards use official Halo without a scanning beam and legacy simulated aura is disabled',()=>{
 for(const file of ['components/VideoCard.tsx','views/Reports.tsx']){
  assert.match(read(file),/import \{ HaloCard \} from/);
  assert.match(read(file),/<HaloCard padding="none" translucent=\{false\} interactive(?:=\{true\})?[ >]/);
  assert.doesNotMatch(read(file),/<BorderBeam/);
 }
 assert.doesNotMatch(read('styles.css'),/\.ft-video-card::(?:before|after)/);
 assert.ok(rules.some(r=>r.selector.includes("[data-slot='halo-card']:is(:hover,:focus-within)")&&decl(r,'opacity')==='.5'));
 assert.match(read('components/HaloControls.tsx'),/skipAnimations=\{!effects\}/);
 assert.match(read('components/HaloControls.tsx'),/active \? <MotionConfig[\s\S]*<BorderBeamCard active=\{effects\}/);
});
test('mobile layouts retain their responsive grid and system reduced motion stops animation while retaining focus feedback',()=>{
 assert.match(read('library.css'),/@container\(max-width:850px\)/);
 assert.match(read('library.css'),/@container\(max-width:615px\)/);
 assert.ok(rules.some(r=>r.parent.params==='(prefers-reduced-motion:reduce)'&&decl(r,'animation')==='none'));
 assert.doesNotMatch(read('halo-theme.css'),/conic-gradient|@keyframes/);
});
