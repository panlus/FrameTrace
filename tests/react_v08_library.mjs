// Render the real React components offline; these are DOM-markup contracts, not browser visual QA.
import { buildSync } from '../react-ui/node_modules/esbuild/lib/main.js';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const result = buildSync({
  stdin: {
    contents: `
      import assert from 'node:assert/strict';
      import { createElement } from 'react';
      import { renderToStaticMarkup } from 'react-dom/server';
      import { folderColors, folderIcons, folderColor, folderIcon } from './folderPalette';
      import { VideoCard } from './components/VideoCard';
      import { FolderPicker } from './components/FolderPicker';

      assert.equal(folderColors.length, 6);
      assert.equal(folderIcons.length, 8);
      for (const [color] of folderColors) assert.equal(folderColor(color), color);
      for (const [icon] of folderIcons) assert.equal(folderIcon(icon), icon);
      for (const invalid of [null, undefined, '', 'Purple', '#b99cf3', 'purple unexpected', {}]) {
        assert.equal(folderColor(invalid), 'cyan');
        assert.equal(folderIcon(invalid), 'folder');
      }
      const folders = [
        {id: 1, name: 'test01', color: 'blue', icon: 'folder'},
        {id: 2, name: 'test02', color: 'purple', icon: 'star'},
      ];
      const base = {url:'https://vimeo.com/123', source:'vimeo', title:'Saved study', author:'Creator', duration:60, thumbnail_url:null, verified:true, id:1, notes:'Notes', tags:['tag'], folder_id:2};
      const noop = () => {};
      const renderCard = item => renderToStaticMarkup(createElement(VideoCard, {item, folders, onFolderChange:noop, onDownload:noop, onAnalyze:noop, onTag:noop}));
      const purple = renderCard(base);
      assert.match(purple, /<article class="ft-video-card folder-color-purple"/);
      assert.match(purple, /aria-label="收藏夹：test02，更改收藏夹"/);
      assert.match(purple, /aria-haspopup="listbox"/); assert.match(purple, /aria-expanded="false"/);
      assert.match(purple, /aria-label="筛选标签 tag"/);
      assert.match(purple, /ft-saved-status/); assert.match(purple, /已收藏/);
      assert.doesNotMatch(purple, /<select|归入收藏夹/);
      assert.match(renderCard({...base, source:'youtube', folder_id:1}), /ft-video-card folder-color-blue/);
      assert.match(renderCard({...base, folder_id:null}), /ft-video-card folder-color-cyan/);
      assert.match(renderCard({...base, folder_id:999}), /ft-video-card folder-color-cyan/);
      const picker = renderToStaticMarkup(createElement(FolderPicker, {folders, value:2, disabled:true, onChange:noop}));
      assert.match(picker, /data-slot="halo-select-trigger"/);
      assert.match(picker, /test02/); assert.match(picker, /disabled=""/);
      console.log('React v0.8 library: palette validation, purple/blue/neutral cards, accessible folder pill, saved/tag actions and disabled state passed.');
    `,
    resolveDir: fileURLToPath(new URL('../react-ui/src', import.meta.url)),
    loader: 'tsx',
  },
  bundle: true,
  platform: 'node',
  format: 'cjs',
  jsx: 'automatic',
  write: false,
});
new Function('require', result.outputFiles[0].text)(createRequire(import.meta.url));
