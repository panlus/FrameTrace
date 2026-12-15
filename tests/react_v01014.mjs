import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(p,'utf8');
const css=read('react-ui/src/styles.css');
test('Radix menu is portaled with collision padding and viewport constraints',()=>{
 const card=read('react-ui/src/components/VideoCard.tsx');
 assert.match(card, /DropdownMenu.Content size="1" variant="soft" side="top" align="center" collisionPadding=\{12\}/);
 assert.match(css,/\.ft-download-menu\{z-index:100;width:min\(220px,calc\(100vw - 24px\)\)/);
 assert.match(css,/max-height:var\(--radix-dropdown-menu-content-available-height\)/);
 assert.doesNotMatch(card,/<details|<summary|ft-downloaded-menu/);
});
test('existing search beams and card grid contract stay unchanged',()=>{
 const search=read('react-ui/src/components/SearchBox.tsx');
 assert.equal((search.match(/<BorderBeam\b/g)||[]).length,1);
 assert.equal(JSON.parse(read('react-ui/package.json')).dependencies['border-beam'],'1.4.1');
 assert.equal(JSON.parse(read('react-ui/package-lock.json')).packages['node_modules/border-beam'].version,'1.4.1');
 assert.doesNotMatch(read('react-ui/src/components/VideoCard.tsx'),/BorderBeam/);
 const library=read('react-ui/src/library.css');
 assert.ok(library.includes('grid-template-columns:repeat(var(--ft-card-columns,3),minmax(0,1fr))'));
 assert.ok(library.includes('@container(max-width:850px){.ft-video-grid{--ft-card-columns:2}}'));
 assert.ok(library.includes('@container(max-width:615px){.ft-video-grid{--ft-card-columns:1}}'));
});
