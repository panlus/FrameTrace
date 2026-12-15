// Static rendering contracts and mathematical coverage, not browser visual QA.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
const read = path => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');
const beam = read('frontend/beam-adapter.css');
const base = read('frontend/styles.css');
const glow = read('frontend/glow.css');
const html = read('frontend/index.html');
const block = selector => {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return [...beam.matchAll(new RegExp(`${escaped}\\s*\\{([^}]+)\\}`, 'g'))].map(match => match[1]).join(';');
};

test('native full-perimeter model uses inherited registered angle and exactly one search instance', () => {
  assert.match(beam, /@property --ft-beam-angle\s*\{\s*syntax: "<angle>";\s*inherits: true;/);
  assert.match(beam, /@keyframes frametrace-beam-rotate\s*\{\s*from \{ --ft-beam-angle:0deg; \}\s*to \{ --ft-beam-angle:360deg; \}/);
  assert.match(block('.search-box .search-border-beam'), /inset:-1px/);
  assert.match(block('.search-box .search-border-beam'), /6s linear infinite/);
  assert.equal((html.match(/class="search-border-beam"/g) || []).length, 1);
  assert.doesNotMatch(base + glow, /@keyframes (?:border-beam|search-perimeter-beam)|stroke-dasharray|--beam-angle/);
  assert.doesNotMatch(beam, /(?:\.video-card|\.report-card)[^{]*\{[^}]*animation:/);
});

test('ellipse palette, rounded 1px ring and externally blurred halo stay separate', () => {
  assert.equal((block('.search-border-beam .beam-ring::before').match(/radial-gradient\(ellipse/g) || []).length, 4);
  assert.match(block('.search-border-beam .beam-ring::before'), /padding:1px/);
  assert.match(block('.search-border-beam .beam-ring::before'), /mask-composite:exclude/);
  assert.match(block('.search-border-beam .beam-ring::before'), /border-radius:inherit/);
  assert.match(block('.search-border-beam .beam-halo'), /filter:blur\(6px\)/);
  assert.match(block('.search-border-beam .beam-halo .beam-ring::before'), /padding:3px/);
  assert.equal((html.match(/class="beam-ring"/g) || []).length, 2);
  assert.match(block('.search-border-beam .beam-ring'), /mask-image:conic-gradient/);
});

test('angular window reaches top right bottom left and corners over a complete cycle', () => {
  // Evaluate the opaque interval defined in the real CSS at sample edge angles.
  const interval = /transparent 0deg (\d+)deg,#000 (\d+)deg (\d+)deg,transparent (\d+)deg/.exec(beam);
  assert.ok(interval);
  const [start, opaqueStart, opaqueEnd, end] = interval.slice(1).map(Number);
  assert.deepEqual([start, opaqueStart, opaqueEnd, end], [225, 265, 315, 360]);
  const alpha = (edge, rotation) => {
    const a = (edge - rotation + 720) % 360;
    if (a <= start) return 0;
    if (a < opaqueStart) return (a - start) / (opaqueStart - start);
    if (a <= opaqueEnd) return 1;
    return (end - a) / (end - opaqueEnd);
  };
  // Wide desktop and compact mobile rectangles. atan2(x,-y) matches conic CSS.
  for (const [w, h] of [[1000, 68], [320, 90]]) {
    const points = [[0,-h/2],[w/2,0],[0,h/2],[-w/2,0],[-w/2,-h/2],[w/2,-h/2],[w/2,h/2],[-w/2,h/2]];
    for (const [x,y] of points) {
      const angle = (Math.atan2(x, -y) * 180 / Math.PI + 360) % 360;
      const states = Array.from({ length: 360 }, (_, step) => alpha(angle, step));
      assert.ok(Math.max(...states) >= .99, `${w}x${h}: edge ${x},${y} illuminates`);
      assert.ok(Math.min(...states) === 0, `${w}x${h}: edge ${x},${y} also goes dark`);
    }
  }
});

test('decorations cannot capture clicks or crop outer glow and content has higher z order', () => {
  assert.match(block('.search-box'), /overflow:visible/);
  assert.match(block('.search-box .search-border-beam'), /overflow:visible/);
  assert.match(block('.search-box .search-border-beam'), /pointer-events:none/);
  assert.match(block('.search-box .search-border-beam'), /z-index:0/);
  assert.match(block('.search-box > :not(.search-border-beam):not(.sr-only)'), /z-index:1/);
  assert.doesNotMatch(beam, /overflow:hidden|bottom:\s*-?\d|height:\s*[12]px/);
  assert.match(html, /id="search-input"[^>]*type="search"/);
  assert.match(html, /id="search-submit"[^>]*type="submit"/);
});

test('static fallback and both motion preferences retain a visible ordinary rim', () => {
  assert.match(block('.search-box'), /border:1px solid #[0-9a-f]+/);
  assert.match(beam, /@supports not \(\(mask-composite:exclude\) or \(-webkit-mask-composite:xor\)\)/);
  assert.match(beam, /:root\[data-reduced-motion="true"\] \.search-border-beam \{ display:none; animation:none; \}/);
  assert.match(beam, /@media \(prefers-reduced-motion:reduce\) \{\s*\.search-box \.search-border-beam \{ display:none; animation:none; \}/);
  assert.doesNotMatch(beam, /data-reduced-motion[^}]+search-box::before/);
  assert.match(beam, /data-glow="off"[^}]+display:none; animation:none/);
});

test('attribution identifies an offline adapter and preserves MIT permission and warranty', () => {
  const notice = read('THIRD-PARTY-NOTICES.md');
  assert.match(notice, /https:\/\/github\.com\/Jakubantalik\/border-beam/);
  assert.match(notice, /adapter/);
  assert.match(beam, /NOT the original React component or an installed npm package/);
  assert.match(notice, /Permission is hereby granted, free of charge/);
  assert.match(notice, /The above copyright notice and this permission notice shall be included/);
  assert.match(notice, /THE SOFTWARE IS PROVIDED "AS IS"/);
});
