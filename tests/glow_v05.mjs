import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = name => readFileSync(new URL(`../frontend/${name}`, import.meta.url), 'utf8');
const glow = read('glow.css');
const beam = read('beam-adapter.css');
const base = read('styles.css');
const organization = read('organization.css');
const html = read('index.html');
const declarations = (css, selector) => {
  const escape = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return [...css.matchAll(new RegExp(`${escape}\\s*\\{([^}]+)\\}`, 'g'))].map(match => match[1]).join(';');
};
const color = selector => declarations(glow, selector).match(/(?:^|;)\s*color:([^;]+)/)?.[1];

test('action colours require completion classes, with one neutral default', () => {
  assert.equal(color('.card-action.status-button'), '#aeb9c8');
  const states = ['is-saved', 'is-downloaded', 'is-report-ready'].map(state => color(`.card-action.status-button.${state}`));
  assert.deepEqual(states, ['#67e8f9', '#8dbbff', '#c8a2ff']);
  assert.equal(new Set(states).size, 3);
  for (const css of [base, glow]) assert.doesNotMatch(css, /\.card-action:(?:first|last)-child\s*\{[^}]*color\s*:/);
  assert.match(glow, /\.card-action\.status-button\[aria-busy="true"\]/);
  assert.match(glow, /\.card-action\.status-button:disabled\s*\{[^}]*opacity:/);
});

test('search has a fine static rim and a separately masked full-border adapter', () => {
  const rim = declarations(beam, '.search-box::before');
  assert.match(rim, /padding:1px/);
  assert.match(rim, /mask-composite:exclude/);
  assert.match(rim, /pointer-events:none/);
  assert.match(rim, /linear-gradient/);
  assert.match(html, /<span class="search-border-beam" aria-hidden="true">/);
  assert.doesNotMatch(html, /<svg[^>]*class="search-border-beam"/);
  assert.match(beam, /animation:frametrace-beam-rotate 6s linear infinite/);
  assert.match(beam, /mask-image:conic-gradient/);
  assert.match(declarations(beam, '.search-box .search-border-beam'), /pointer-events:none/);
});

test('glow off removes border light and reduced motion leaves only static rim', () => {
  assert.match(beam, /:root\[data-glow="off"\] \.search-border-beam \{ display:none; animation:none; \}/);
  assert.match(beam, /:root\[data-reduced-motion="true"\] \.search-border-beam \{ display:none; animation:none; \}/);
  assert.match(beam, /@media \(prefers-reduced-motion:reduce\) \{\s*\.search-box \.search-border-beam \{ display:none; animation:none; \}/);
  assert.match(beam, /:root\[data-glow="off"\] \.search-box \{ border-color:#54778f; box-shadow:none; \}/);
  assert.match(glow, /:root\[data-glow="off"\] :focus-visible \{ box-shadow:none; \}/);
});

test('hero decoration is absent and cards retain folder-colour selectors', () => {
  assert.doesNotMatch(base + glow + html, /note-decoration/);
  assert.match(glow, /\.intro::before,\.intro::after \{ content:none; display:none; \}/);
  assert.doesNotMatch(base + glow, /radial-gradient/);
  assert.match(glow, /\.video-card\[data-folder-color\]::before \{ background:var\(--folder-color/);
});

test('edit entry and tags stay visible independently of tag count', () => {
  assert.match(declarations(organization, '.card-edit-notes'), /display:inline-flex/);
  assert.match(declarations(organization, '.card-tags'), /height:auto/);
  assert.match(declarations(organization, '.card-tags'), /overflow:visible/);
  assert.match(organization, /\.tag-suggestion\[aria-pressed="true"\]/);
  assert.match(organization, /\.active-tag-chip/);
});
