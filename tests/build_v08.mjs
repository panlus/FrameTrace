// Exercise publication failures with isolated directories; never touch live dist.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync, existsSync } from 'node:fs';
import { dirname, resolve, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { publishVerifiedBuild } from '../react-ui/scripts/build.mjs';

const workspace = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const temporary = resolve(workspace, 'tests/.tmp');
mkdirSync(temporary, { recursive: true });
function fixture(t) {
  const root = mkdtempSync(resolve(temporary, 'v08-publish-'));
  const dist = resolve(root, 'frontend/dist');
  const stage = resolve(root, 'frontend/.stage');
  const backup = resolve(root, 'frontend/.previous');
  for (const path of [dist, stage]) mkdirSync(path, { recursive: true });
  writeFileSync(resolve(dist, 'index.html'), 'previous-working-ui');
  writeFileSync(resolve(stage, 'index.html'), 'new-verified-ui');
  writeFileSync(resolve(stage, '.frametrace-build.json'), '{}');
  t.after(() => {
    assert.ok(relative(temporary, root) && !relative(temporary, root).startsWith(`..${sep}`));
    rmSync(root, { recursive: true });
  });
  return { root, dist, stage, backup };
}

test('successful publication retains the complete previous build', t => {
  const f = fixture(t);
  assert.equal(publishVerifiedBuild(f.root, f.stage, f.dist, f.backup), f.backup);
  assert.equal(readFileSync(resolve(f.dist, 'index.html'), 'utf8'), 'new-verified-ui');
  assert.equal(readFileSync(resolve(f.backup, 'index.html'), 'utf8'), 'previous-working-ui');
});

test('locked live directory fails safely before modifying it', t => {
  const f = fixture(t);
  const locked = () => { throw Object.assign(new Error('simulated Windows lock'), { code: 'EPERM' }); };
  assert.throws(() => publishVerifiedBuild(f.root, f.stage, f.dist, f.backup, locked), /Windows lock/);
  assert.equal(readFileSync(resolve(f.dist, 'index.html'), 'utf8'), 'previous-working-ui');
  assert.ok(existsSync(f.stage));
});

test('failed second rename restores previous working dist', t => {
  const f = fixture(t);
  const failStage = (from, to) => {
    if (from === f.stage) throw Object.assign(new Error('simulated stage lock'), { code: 'EPERM' });
    renameSync(from, to);
  };
  assert.throws(() => publishVerifiedBuild(f.root, f.stage, f.dist, f.backup, failStage), /stage lock/);
  assert.equal(readFileSync(resolve(f.dist, 'index.html'), 'utf8'), 'previous-working-ui');
  assert.ok(existsSync(f.stage));
  assert.ok(!existsSync(f.backup));
});

test('unverified stage cannot displace the previous build', t => {
  const f = fixture(t);
  rmSync(resolve(f.stage, '.frametrace-build.json'));
  assert.throws(() => publishVerifiedBuild(f.root, f.stage, f.dist, f.backup), /not verified/);
  assert.equal(readFileSync(resolve(f.dist, 'index.html'), 'utf8'), 'previous-working-ui');
});

test('publication destination cannot escape frontend', t => {
  const f = fixture(t);
  assert.throws(() => publishVerifiedBuild(f.root, f.stage, f.dist, resolve(f.root, 'outside')), /Unsafe/);
  assert.equal(readFileSync(resolve(f.dist, 'index.html'), 'utf8'), 'previous-working-ui');
});
