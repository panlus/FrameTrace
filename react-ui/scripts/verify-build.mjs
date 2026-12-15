// Invoked only after tsc and Vite succeed. The server independently verifies hashes.
import { createHash } from 'node:crypto';
import { existsSync, lstatSync, readFileSync, readdirSync, realpathSync, renameSync, unlinkSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
const project = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
// An explicit directory is used only by the staging build. Keep the verifier's
// asset and hash contract identical for both staged and published output.
const dist = process.argv[2] ? resolve(process.argv[2]) : resolve(project, 'frontend', 'dist');
const marker = resolve(dist, '.frametrace-build.json');
function within(root, path) { const rel = relative(root, path); return rel !== '..' && !rel.startsWith(`..${sep}`) && !isAbsolute(rel); }
function regular(path) { const stat = lstatSync(path); if (stat.isSymbolicLink() || !within(realpathSync(project), realpathSync(path))) throw new Error('Build path escapes workspace'); return stat; }
if (!within(resolve(project, 'frontend'), dist)) throw new Error('Build output must remain inside frontend');
if (!existsSync(dist) || !regular(dist).isDirectory()) throw new Error('Vite output is missing');
if (existsSync(marker)) unlinkSync(marker);
const index = resolve(dist, 'index.html');
if (!regular(index).isFile()) throw new Error('Missing index.html');
const html = readFileSync(index, 'utf8');
const entries = [...html.matchAll(/(?:src|href)=["']([^"']+)["']/g)].map(match => match[1]);
if (!entries.some(entry => /^\/assets\/[^?]+\.js$/.test(entry))) throw new Error('Missing built JavaScript entrypoint');
if (entries.some(entry => !entry.startsWith('/assets/') || /[?#\\]|\.\./.test(entry))) throw new Error('Unexpected or external build entrypoint');
const files = {};
function include(path) { if (!regular(path).isFile()) throw new Error('Expected regular output file'); files[relative(dist, path).split(sep).join('/')] = createHash('sha256').update(readFileSync(path)).digest('hex'); }
function walk(path) { if (!regular(path).isDirectory()) throw new Error('Expected assets directory'); for (const entry of readdirSync(path, { withFileTypes: true })) { const child=resolve(path,entry.name); if(entry.isDirectory())walk(child);else include(child); } }
include(index);walk(resolve(dist,'assets'));
for(const entry of entries)if(!files[entry.slice(1)])throw new Error('Referenced entrypoint was not emitted');
const temporary = `${marker}.tmp`;
writeFileSync(temporary, JSON.stringify({version:1,files},null,2)+'\n', { encoding:'utf8', flag:'wx' });
renameSync(temporary,marker);
console.log(`Verified React build: ${Object.keys(files).length} files. Next server start selects React.`);
