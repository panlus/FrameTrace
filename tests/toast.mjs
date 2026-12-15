// Execute the real Toast component with deterministic hook/timer adapters.
// SSR checks use real React; event/lifecycle checks are not browser or React DOM QA.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import vm from 'node:vm';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const require = createRequire(resolve(root, 'react-ui/package.json'));
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { build } = require('esbuild');
const bundle = await build({
  entryPoints: [resolve(root, 'react-ui/src/components/Toast.tsx')],
  bundle: true, write: false, platform: 'node', format: 'cjs', packages: 'external',
});

function load(react = React, clock = {}) {
  const module = { exports: {} };
  vm.runInNewContext(bundle.outputFiles[0].text, {
    module, exports: module.exports,
    require: name => name === 'react' ? react : require(name),
    window: clock, performance: { now: () => clock.now },
  });
  return module.exports;
}

function harness(kind = 'error') {
  let cursor = 0, nextTimer = 0, tree, mounted = true;
  const cells = [], effects = [], pending = [], timers = new Map(), closed = [];
  const clock = {
    now: 0,
    setTimeout(callback, delay) {
      const id = ++nextTimer;
      timers.set(id, { at: clock.now + delay, callback });
      return id;
    },
    clearTimeout(id) { timers.delete(id); },
  };
  const react = { ...React,
    useRef(initial) { const index = cursor++; return cells[index] ?? (cells[index] = { current: initial }); },
    useState(initial) {
      const index = cursor++;
      if (!(index in cells)) cells[index] = typeof initial === 'function' ? initial() : initial;
      return [cells[index], value => { cells[index] = typeof value === 'function' ? value(cells[index]) : value; }];
    },
    useEffect(callback, deps) {
      const index = cursor++, previous = effects[index];
      if (previous && deps?.length === previous.deps?.length && deps.every((value, i) => Object.is(value, previous.deps[i]))) return;
      pending.push(() => {
        previous?.cleanup?.();
        effects[index] = { callback, deps, cleanup: callback() };
      });
    },
  };
  const { Toast } = load(react, clock);
  const props = { items: [{ id: 7, message: 'Readable notification', kind }], onClose: id => closed.push(id) };
  const h = {
    props, closed, timers,
    render() {
      assert.equal(mounted, true);
      cursor = 0;
      const child = Toast(props).props.children[0];
      tree = child.type(child.props);
      while (pending.length) pending.shift()();
      return tree;
    },
    fire(name, event) { tree.props[name](event); return h.render(); },
    advance(milliseconds) {
      const until = clock.now + milliseconds;
      while (true) {
        const next = [...timers].filter(([, timer]) => timer.at <= until).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
        if (!next) break;
        const [id, timer] = next;
        clock.now = timer.at;
        timers.delete(id);
        timer.callback();
      }
      clock.now = until;
    },
    replayEffects() {
      effects.forEach(effect => effect?.cleanup?.());
      effects.forEach(effect => { if (effect) effect.cleanup = effect.callback(); });
    },
    unmount() { effects.forEach(effect => effect?.cleanup?.()); mounted = false; },
  };
  h.render();
  return h;
}

const blurOutside = () => ({ currentTarget: { contains: () => false }, relatedTarget: null });

for (const [kind, duration] of [['error', 20000], ['success', 15000], ['info', 15000]]) {
  test(`${kind} toast dismisses once at exactly ${duration} ms`, () => {
    const h = harness(kind);
    h.advance(duration - 1);
    assert.deepEqual(h.closed, []);
    h.advance(1);
    assert.deepEqual(h.closed, [7]);
    assert.equal(h.timers.size, 0);
    h.advance(60000);
    assert.deepEqual(h.closed, [7]);
    h.unmount();
  });
}

test('hover pauses an error toast and resumes its remaining 14000 ms', () => {
  const h = harness();
  h.advance(6000);
  h.fire('onMouseEnter');
  assert.equal(h.timers.size, 0);
  h.advance(40000);
  assert.deepEqual(h.closed, []);
  h.fire('onMouseLeave');
  h.advance(13999);
  assert.deepEqual(h.closed, []);
  h.advance(1);
  assert.deepEqual(h.closed, [7]);
  h.unmount();
});

test('repeated hover cycles deduct only elapsed running time', () => {
  const h = harness('success');
  h.advance(4000);
  h.fire('onMouseEnter'); h.advance(60000); h.fire('onMouseLeave');
  h.advance(3000);
  h.fire('onMouseEnter'); h.advance(60000); h.fire('onMouseLeave');
  h.advance(7999);
  assert.deepEqual(h.closed, []);
  h.advance(1);
  assert.deepEqual(h.closed, [7]);
  h.unmount();
});

test('keyboard focus pauses countdown and leaving focus resumes remaining time', () => {
  const h = harness('info');
  h.advance(5000);
  h.fire('onFocus');
  h.advance(30000);
  assert.deepEqual(h.closed, []);
  h.fire('onBlur', blurOutside());
  h.advance(9999);
  assert.deepEqual(h.closed, []);
  h.advance(1);
  assert.deepEqual(h.closed, [7]);
  h.unmount();
});

test('overlapping hover and focus remain paused until both leave', () => {
  const h = harness();
  h.advance(5000);
  h.fire('onMouseEnter'); h.fire('onFocus');
  h.advance(30000);
  h.fire('onMouseLeave');
  h.advance(30000);
  assert.equal(h.timers.size, 0);
  h.fire('onMouseEnter'); h.fire('onBlur', blurOutside());
  h.advance(30000);
  assert.deepEqual(h.closed, []);
  assert.equal(h.timers.size, 0);
  h.fire('onMouseLeave');
  h.advance(14999);
  assert.deepEqual(h.closed, []);
  h.advance(1);
  assert.deepEqual(h.closed, [7]);
  h.unmount();
});

test('focus moving within the toast does not resume countdown', () => {
  const h = harness();
  h.advance(2000);
  h.fire('onFocus');
  const child = {};
  h.fire('onBlur', { currentTarget: { contains: target => target === child }, relatedTarget: child });
  h.advance(25000);
  assert.deepEqual(h.closed, []);
  assert.equal(h.timers.size, 0);
  h.fire('onBlur', blurOutside());
  h.advance(18000);
  assert.deepEqual(h.closed, [7]);
  h.unmount();
});

test('parent rerender preserves expiry and invokes the latest close callback', () => {
  const h = harness();
  const latest = [];
  h.advance(6000);
  const timer = [...h.timers.keys()][0];
  h.props.onClose = id => latest.push(id);
  h.render();
  assert.deepEqual([...h.timers.keys()], [timer]);
  h.advance(13999);
  assert.deepEqual(latest, []);
  h.advance(1);
  assert.deepEqual(latest, [7]);
  assert.deepEqual(h.closed, []);
  h.unmount();
});

test('unmount clears active timers and paused toasts leave no delayed callback', () => {
  for (const paused of [false, true]) {
    const h = harness();
    h.advance(4000);
    if (paused) h.fire('onMouseEnter');
    h.unmount();
    assert.equal(h.timers.size, 0);
    h.advance(100000);
    assert.deepEqual(h.closed, []);
  }
});

test('StrictMode effect setup-cleanup-setup simulation leaves one timer and one dismissal', () => {
  const h = harness();
  const firstTimer = [...h.timers.keys()][0];
  h.replayEffects();
  assert.equal(h.timers.size, 1);
  assert.equal(h.timers.has(firstTimer), false);
  h.advance(19999);
  assert.deepEqual(h.closed, []);
  h.advance(1);
  assert.deepEqual(h.closed, [7]);
  h.unmount();
  h.advance(50000);
  assert.deepEqual(h.closed, [7]);
});

test('manual close remains available while paused and parent removal clears its timer', () => {
  const h = harness();
  h.advance(3000);
  const tree = h.fire('onMouseEnter');
  const surface = tree.props.children;
  assert.equal(surface.type.name, 'HaloPolishedToastSurface');
  assert.equal(typeof surface.props.onDismiss, 'function');
  surface.props.onDismiss();
  assert.deepEqual(h.closed, [7]);
  h.unmount();
  h.advance(50000);
  assert.deepEqual(h.closed, [7]);
  assert.equal(h.timers.size, 0);
});

test('real React SSR retains live region, severity roles, safe message and close controls', () => {
  const { Toast } = load();
  const html = renderToStaticMarkup(React.createElement(Toast, {
    items: ['error', 'success', 'info'].map((kind, id) => ({ id, kind, message: '<read me>' })),
    onClose() {},
  }));
  assert.match(html, /class="ft-toasts"/);
  assert.equal((html.match(/aria-live="assertive"/g) || []).length, 1);
  assert.equal((html.match(/aria-live="polite"/g) || []).length, 2);
  assert.equal((html.match(/role="alert"/g) || []).length, 1);
  assert.equal((html.match(/role="status"/g) || []).length, 2);
  assert.equal((html.match(/aria-label="Dismiss notification"/g) || []).length, 3);
  assert.equal((html.replace(/<[^>]+>/g, '').match(/&lt;read me&gt;/g) || []).length, 3);
});
