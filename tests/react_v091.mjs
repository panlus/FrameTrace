import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// Offline source contracts only; these checks do not measure browser geometry.
const read = path => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');
const library = read('react-ui/src/library.css');
const styles = read('react-ui/src/styles.css');
const card = read('react-ui/src/components/VideoCard.tsx');
const search = read('react-ui/src/components/SearchBox.tsx');
const rules = [...`${library}\n${styles}`.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/([^{}]+)\{([^{}]*)\}/g)]
  .map(([, selector, body]) => ({ selector: selector.trim(), body }));
const rule = selector => {
  const found = rules.filter(item => item.selector === selector);
  assert.ok(found.length, `Missing CSS rule: ${selector}`);
  return found.map(item => item.body).join(';');
};

test('Discover and Library share one capped grid and container breakpoints', () => {
  const grid = rules.filter(item => item.selector === '.ft-video-grid' && item.body.includes('grid-template-columns:'));
  assert.equal(grid.length, 1, 'Only the shared grid defines card tracks');
  assert.match(grid[0].body, /grid-template-columns:repeat\(var\(--ft-card-columns,3\),minmax\(0,1fr\)\)/);
  assert.match(grid[0].body, /gap:16px/);
  assert.match(grid[0].body, /align-items:stretch/);
  assert.match(grid[0].body, /justify-content:start/);
  assert.match(library, /\.ft-discover,\.ft-library-results\{container-type:inline-size\}/);
  assert.match(library, /@container\(max-width:850px\)\{\.ft-video-grid\{--ft-card-columns:2\}\}/);
  assert.match(library, /@container\(max-width:615px\)\{\.ft-video-grid\{--ft-card-columns:1\}\}/);
  assert.equal(rules.some(item => item.selector.includes('.ft-discover-grid') && /grid-template-columns|max-width:360px/.test(item.body)), false);
  for (const view of ['Discover', 'Library']) {
    const source = read(`react-ui/src/views/${view}.tsx`);
    assert.match(source, /import \{ VideoCard \} from '\.\.\/components\/VideoCard'/);
    assert.match(source, /className="ft-video-grid(?: ft-discover-grid)?"/);
    assert.match(source, /<VideoCard\b/);
  }
});

test('Shared card keeps thumbnail ratio, fixed content rows, and unclipped folder menus', () => {
  assert.match(rule('.ft-video-cover'), /aspect-ratio:16\/9/);
  assert.match(rule('.ft-video-card'), /min-width:0;width:100%/);
  assert.match(rule('.ft-card-content h3'), /font-size:15px/);
  assert.match(rule('.ft-card-content h3'), /-webkit-line-clamp:2/);
  assert.match(rule('.ft-card-content h3'), /height:46px;min-height:46px/);
  assert.match(rule('.ft-card-notes'), /height:39px;min-height:39px/);
  assert.match(rule('.ft-card-tags'), /height:49px;min-height:49px/);
  assert.match(rule('.ft-card-task'), /max-height:90px;overflow:auto/);
  assert.match(rule('.ft-video-card:has(.ft-folder-menu)'), /z-index:5/);
  assert.match(rule('.ft-folder-menu'), /position:absolute/);
  assert.equal(rules.some(item => ['.ft-video-card', '.ft-video-grid', '.ft-library-results', '.ft-discover'].includes(item.selector) && /overflow(?:-x|-y)?:\s*(?:hidden|clip)/.test(item.body)), false);
});

test('Six folder hues stay card-local with bounded static glow and motion safeguards', () => {
  for (const color of ['cyan', 'blue', 'purple', 'pink', 'amber', 'green']) {
    assert.match(rule(`.ft-video-card.folder-color-${color}`), /^--folder-color:#[0-9a-f]{6}$/i);
  }
  assert.match(card, /ft-video-card folder-color-\$\{folderColor\(selectedFolder\?\.color\)\}/);
  assert.match(read('react-ui/src/folderPalette.ts'), /: 'cyan'/);
  assert.equal(rules.some(item => item.selector.includes('source-') && item.body.includes('--folder-color:')), false);
  assert.equal(rules.some(item => item.selector.includes('.ft-video-card') && /animation\s*:\s*(?!none)/.test(item.body)), false);
  assert.match(rule("[data-glow='off'] .ft-video-card,[data-reduced-motion='on'] .ft-video-card"), /box-shadow:var\(--ft-inset\)!important/);
  assert.match(library, /@media\(prefers-reduced-motion:reduce\)\{\[data-glow='on'\] \.ft-video-card,\[data-glow='on'\] \.ft-video-card:hover\{box-shadow:none;transform:none\}\}/);
});

test('Official search beam uses restrained saturation with existing activation and glow gates', () => {
  assert.match(search, /import \{ BorderBeam \} from 'border-beam'/);
  assert.match(search, /const beamEnabled = glow && !reducedMotion && !prefersReducedMotion/);
  const beams = [...search.matchAll(/<BorderBeam\b([\s\S]*?)>/g)].map(match => match[1]);
  assert.equal(beams.length, 1);
  for (const beam of beams) {
    const saturation = Number(beam.match(/saturation=\{([\d.]+)\}/)?.[1]);
    const strength = Number(beam.match(/strength=\{([\d.]+)\}/)?.[1]);
    assert.ok(saturation > 1.2 && saturation <= 1.6);
    assert.ok(strength > 0.8 && strength <= 0.9);
    assert.match(beam, /staticColors/);
    assert.match(beam, /active=\{beamEnabled/);
  }
  assert.match(search, /active=\{beamEnabled && focused && !disabled\}/);
  assert.match(search, /import \{ HaloInput \} from '.\/ui\/halo-input'/);
  assert.doesNotMatch(styles, /ft-search-frame(?::focus-within)?::(?:before|after)|ft-aura-(?:search|tide|return)/);
});
