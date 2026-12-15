// Stage first: TypeScript runs before this script via npm run build.
// Never ask Vite to clean the working frontend/dist on Windows.
import { spawnSync } from 'node:child_process';
import { existsSync, lstatSync, mkdirSync, realpathSync, renameSync } from 'node:fs';
import { dirname, isAbsolute, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const script = fileURLToPath(import.meta.url);
const project = resolve(dirname(script), '..', '..');
function within(root, path) {
  const rel = relative(root, path);
  return rel !== '' && rel !== '..' && !rel.startsWith(`..${sep}`) && !isAbsolute(rel);
}
function assertDirectory(root, path) {
  if (!within(root, path) || lstatSync(path).isSymbolicLink() || !lstatSync(path).isDirectory() || !within(realpathSync(root), realpathSync(path))) {
    throw new Error('Build directory escapes its workspace or is not a regular directory');
  }
}

export function publishVerifiedBuild(root, stage, dist, backup, move = renameSync) {
  const frontend = resolve(root, 'frontend');
  assertDirectory(root, frontend);
  assertDirectory(frontend, stage);
  if (resolve(dist) !== resolve(frontend, 'dist') || !within(frontend, backup) || existsSync(backup)) {
    throw new Error('Unsafe build publication destination');
  }
  if (!existsSync(resolve(stage, '.frametrace-build.json'))) throw new Error('Staged build is not verified');
  const hadPrevious = existsSync(dist);
  if (hadPrevious) assertDirectory(frontend, dist);
  // Both directories are on the same volume. Never remove the previous build.
  if (hadPrevious) move(dist, backup);
  try {
    move(stage, dist);
  } catch (error) {
    if (hadPrevious && !existsSync(dist)) {
      try { move(backup, dist); }
      catch (rollbackError) {
        throw new AggregateError([error, rollbackError], `Publication failed; previous verified build retained at ${backup}. Restore it to ${dist}.`);
      }
    }
    throw error;
  }
  return hadPrevious ? backup : null;
}

function run(entry, args) {
  const result = spawnSync(process.execPath, [entry, ...args], {
    cwd: resolve(project, 'react-ui'), stdio: 'inherit', windowsHide: true,
  });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`Build step failed (${result.status ?? result.signal}): ${entry}`);
}

function main() {
  const frontend = resolve(project, 'frontend');
  assertDirectory(project, frontend);
  const id = `${new Date().toISOString().replace(/[:.]/g, '-')}-${process.pid}`;
  const stage = resolve(frontend, `.dist-stage-${id}`);
  const dist = resolve(frontend, 'dist');
  const backup = resolve(frontend, `.dist-previous-${id}`);
  mkdirSync(stage); // Fails closed if an unexpected path already exists.
  run(resolve(project, 'react-ui/node_modules/vite/bin/vite.js'), ['build', '--outDir', stage]);
  run(resolve(project, 'react-ui/scripts/verify-build.mjs'), [stage]);
  const retained = publishVerifiedBuild(project, stage, dist, backup);
  console.log(`Published verified React build: ${dist}`);
  if (retained) console.log(`Previous build retained: ${retained}`);
}

if (process.argv[1] && resolve(process.argv[1]) === resolve(script)) {
  try { main(); }
  catch (error) { console.error(error); process.exitCode = 1; }
}
