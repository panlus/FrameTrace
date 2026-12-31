import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { runInNewContext } from 'node:vm';
import { resolve } from 'node:path';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
const read=p=>readFileSync(p,'utf8');
const require=createRequire(resolve('react-ui/package.json'));
const evidence=JSON.parse(read('tests/evidence-halo-input-preinstall/config-verification.json'));
test('Tailwind plugin and ESM alias preserve staged build and loopback proxy',()=>{
 const vite=read('react-ui/vite.config.ts');
 assert.match(vite,/plugins: \[react\(\), tailwindcss\(\)\]/);
 assert.match(vite,/fileURLToPath\(new URL\('\.\/src', import.meta.url\)\)/);
 assert.match(vite,/emptyOutDir: false/);assert.match(vite,/http:\/\/127\.0\.0\.1:8765/);
 const ts=JSON.parse(read('react-ui/tsconfig.json'));assert.equal(ts.compilerOptions.baseUrl,'.');assert.deepEqual(ts.compilerOptions.paths['@/*'],['./src/*']);
});
test('registry config targets existing Vite project and official Cult endpoint',()=>{
 const c=JSON.parse(read('react-ui/components.json'));
 assert.equal(c.$schema,'https://ui.shadcn.com/schema.json');assert.equal(c.style,'new-york');assert.equal(c.rsc,false);assert.equal(c.tsx,true);assert.equal(c.iconLibrary,'lucide');
 assert.deepEqual(c.tailwind,{config:'',css:'src/cult-tailwind.css',baseColor:'neutral',cssVariables:true});
 assert.deepEqual(c.aliases,{components:'@/components',ui:'@/components/ui',utils:'@/lib/utils',lib:'@/lib',hooks:'@/hooks'});
 assert.equal(c.registries['@cult-ui'],'https://www.cult-ui.com/r/{name}.json');
});
test('Tailwind excludes preflight and shares the approved Halo tokens across the app and portals',()=>{
 const css=require('postcss').parse(read('react-ui/src/cult-tailwind.css'));
 const imports=[];css.walkAtRules('import',r=>imports.push(r.params));
 assert.deepEqual(imports,['"tailwindcss/theme.css" layer(theme)','"tailwindcss/utilities.css" layer(utilities)','"tw-animate-css"']);
 const scope=css.nodes.find(r=>r.selector===':root, .ft-cult-halo-scope');
 assert.ok(scope);
 assert.ok(scope.nodes.some(d=>d.prop==='--background'&&d.value==='var(--bg)'));
 // Shared SVG rules may size and tint the mark. Interactive rules belong to Clean.
 const brandProperties = new Set(['flex', 'width', 'height', 'color', '--brand-mark-size']);
 const selfStates = new Set([
  '&:active:enabled', '&:hover:enabled', '&:focus-visible', '&[aria-pressed="true"]',
  '&:enabled:is(:hover, :focus-visible, :active)', '&:enabled:active',
 ]);
 css.walkAtRules('utility', rule => assert.match(rule.params, /^clean-[\w-]+$/));
 css.walkRules(rule => {
  if (rule === scope || rule.parent.params === 'base') return;
  if (rule.parent.name === 'utility') {
   for (const selector of rule.selectors) assert.ok(selfStates.has(selector), selector);
   return;
  }
  let layer = rule.parent;
  while (layer && layer.name !== 'layer') layer = layer.parent;
  assert.equal(layer?.params, 'components');
  for (const selector of rule.selectors) {
   if (selector === '.brand-mark') {
    for (const decl of rule.nodes) {
     assert.equal(decl.type, 'decl');
     assert.ok(brandProperties.has(decl.prop) && !decl.important, decl.toString());
    }
   } else if (selector !== ':is(.clean-report-cover, .clean-report-title):focus-visible') {
    assert.match(selector, /^\.(?:clean-[\w-]+|ft-clean-theme)(?=[\s.:\[]|$)/, selector);
   }
  }
 });
 assert.match(read('react-ui/src/components/BrandMark.tsx'), /<svg className="brand-mark"/);
 for (const shell of ['clean/CleanApp.tsx', 'components/AppShell.tsx']) {
  assert.match(read('react-ui/src/'+shell), /<BrandMark\s*\/>/);
 }
 for(const prop of ['--background','--foreground','--muted','--accent','--input','--border','--ring'])assert.ok(scope.nodes.some(d=>d.prop===prop));
});
test('cn runs clsx conditional composition and Tailwind conflict resolution',()=>{
 const ts=require('typescript');const code=ts.transpileModule(read('react-ui/src/lib/utils.ts'),{compilerOptions:{module:ts.ModuleKind.CommonJS}}).outputText;
 const exports={};new Function('require','exports',code)(require,exports);
 assert.equal(exports.cn('px-2',false,['px-4'],{hidden:false,block:true}),'px-4 block');
});
test('root Theme and API/build safety sources remain intact through the authorized UI migration',()=>{
 const main=read('react-ui/src/legacy-entry.tsx');
 assert.match(main,/<Theme className="ft-theme"/);
 assert.match(main,/import '\.\/halo-theme.css'/);
 const manifest=JSON.parse(read('snapshots/halo-ui-20261028-172242/manifest.json'));
 // Reviewed cancellation, multi-platform CDN allowlist, M5/M5.2/M6 analysis/AI-provider/reports/search/export, v1.1 native picker/relink and 1.1.7 removal, storage usage and cache API changes. 1.2.0 sends a per-scope order revision and shares the keepalive budget across pending drops. All other protected pins stay historical.
 const cancellationPins = {
  // 1.2.1 #11 preview errors and #13 language-only PATCH via the existing settings route.
  'react-ui/src/api.ts': '575c3dfa7a128d57268c604007b7190c89b94059d2af32ca478fb7a2c39cde6b',
  'react-ui/src/metadata.ts': '788eb34238a4d847b8ddfcceba3cefaac7f8d1c55ddb1cdceaf2f3b952708c5c',
  'react-ui/src/hooks.ts': 'f32329c1c3f215307be4396ab20247c1876cc645613ff1692d44312fa1b0d424',
  // 3C-3: Clean supplies the localized fallback and generated title formatter.
  'react-ui/src/taskPresentation.ts': 'c02a125d90f77f9f3d37df8e08af0538541e3b85e1788843739dce769dedd547',
  'react-ui/src/thumbnails.ts': 'a837481114d24e5f7bf0e6c04e3fb5a20a2d98df67d06adc8b9bd3b010686ede',
 };
 for(const p of [...Object.keys(cancellationPins),'react-ui/scripts/build.mjs','react-ui/scripts/verify-build.mjs']){
  assert.equal(createHash('sha256').update(readFileSync(p)).digest('hex'),cancellationPins[p] ?? manifest[p],p);
 }
 for(const [p,hash] of Object.entries(manifest).filter(([p])=>p.startsWith('react-ui/src/components/ui/'))){
  if(p.endsWith('/halo-toast.tsx')){
   const before=execFileSync('python',['-B','-c','import zipfile,sys; sys.stdout.buffer.write(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]))','snapshots/halo-ui-20261028-172242/source.zip',p],{windowsHide:true});
   assert.equal(read(p),before.toString('utf8').replace('<style global jsx>','<style>'));
  }else if(p.endsWith('/halo-select.tsx')){
   const restored=read(p).replace('alignItemWithTrigger={props.alignItemWithTrigger ?? true}','alignItemWithTrigger={true}');
   assert.equal(createHash('sha256').update(restored).digest('hex'),hash,p);
  }else assert.equal(createHash('sha256').update(readFileSync(p)).digest('hex'),hash,p);
 }
});

test('cancel posts only the encoded task id with same-origin credentials and propagates service errors', async () => {
 const exports = {};
 const calls = [];
 const fixtureFetch = async (path, options) => {
  calls.push({path, options});
  if (calls.length === 1) return Response.json({ task: { id: 'QA / 1', status: 'cancelling' } });
  return Response.json({ error: { code: 'fixture_error', message: 'Fixture conflict' } }, { status: 409 });
 };
 const {code} = require('esbuild').transformSync(read('react-ui/src/api.ts'), {loader:'ts', format:'cjs'});
 const sandbox = {module:{exports}, fetch:fixtureFetch};
 runInNewContext(code, sandbox);
 const {api, ApiError} = sandbox.module.exports;
 assert.equal((await api.cancelDownload('QA / 1')).task.status, 'cancelling');
 await assert.rejects(api.cancelDownload('QA / 1'), e =>
  e instanceof ApiError && e.status === 409 && e.code === 'fixture_error' && e.message === 'Fixture conflict');
 assert.equal(calls.length, 2);
 for (const {path, options} of calls) {
  assert.equal(path, '/api/downloads/QA%20%2F%201/cancel');
  assert.equal(options.method, 'POST');
  assert.equal(options.credentials, 'same-origin');
  assert.equal(options.body, '{}');
  assert.equal(options.headers['Content-Type'], 'application/json');
 }
});

test('integration preserves baseline packages and allows only approved markdown and library drag dependencies',()=>{
 const snapshot={path:'snapshots/halo-ui-20261028-172242/source.zip'};
 const dragDeps={'@dnd-kit/dom':'0.5.4','@dnd-kit/react':'0.5.4','@tanstack/react-virtual':'3.15.4'};
 const authorizedDeps=new Set(['react-markdown','remark-gfm',...Object.keys(dragDeps)]);
 const oldPkg=JSON.parse(execFileSync('python',['-B','-c','import zipfile,sys; print(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]).decode())',snapshot.path,'react-ui/package.json'],{encoding:'utf8',windowsHide:true}));
 const curPkg=JSON.parse(read('react-ui/package.json'));
 assert.equal(curPkg.version,oldPkg.version);
 assert.deepEqual(curPkg.scripts,oldPkg.scripts);
 assert.deepEqual(curPkg.devDependencies,oldPkg.devDependencies);
 for(const [dep,ver] of Object.entries(oldPkg.dependencies)) assert.equal(curPkg.dependencies[dep],ver,dep);
 for(const dep of Object.keys(curPkg.dependencies)){
  if(!(dep in oldPkg.dependencies)) assert.ok(authorizedDeps.has(dep),`unexpected dep ${dep}`);
 }
 for(const dep of authorizedDeps) assert.ok(dep in curPkg.dependencies,`missing authorized dep ${dep}`);
 const oldLock=JSON.parse(execFileSync('python',['-B','-c','import zipfile,sys; print(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]).decode())',snapshot.path,'react-ui/package-lock.json'],{encoding:'utf8',windowsHide:true}));
 const curLock=JSON.parse(read('react-ui/package-lock.json'));
 assert.equal(curLock.version,oldLock.version);
 assert.equal(curLock.packages[''].version,oldLock.packages[''].version);
 for(const [dep,ver] of Object.entries(oldLock.packages[''].dependencies)) assert.equal(curLock.packages[''].dependencies[dep],ver,dep);
 assert.deepEqual(curLock.packages[''].dependencies,curPkg.dependencies);
 for(const [dep,ver] of Object.entries(dragDeps)){
  assert.equal(curPkg.dependencies[dep],ver,dep);
  assert.equal(curLock.packages['node_modules/'+dep]?.version,ver,dep);
 }
});

test('entry defaults to Clean and keeps the legacy fallback',()=>{
 const entry=read('react-ui/src/main.tsx');
 assert.match(entry,/get\('ui'\) \?\? 'clean'\) === 'clean'/);
 assert.match(entry,/else\s*\{\s*void import\('\.\/legacy-entry'\)/);
 assert.doesNotMatch(read('react-ui/src/clean/entry.tsx'),/radix|halo-theme|styles\.css|design-tokens/);
});
