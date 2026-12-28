import { t } from './i18n';
import { BookOpen, Bookmark, Check, Film, Folder as FolderGlyph, Image, Layers, Lightbulb, Star } from 'lucide-react';
import { folderColor, folderColors, folderIcon, folderIcons } from '../folderPalette';
import type { Folder, FolderColor, FolderIcon } from '../types';

type Identity = Pick<Folder, 'name' | 'icon' | 'color'>;
const glyphs = { folder: FolderGlyph, bookmark: Bookmark, star: Star, film: Film, book: BookOpen, lightbulb: Lightbulb, image: Image, layers: Layers };

export function FolderIdentity({ folder, fallback = t('未分类', 'Unfiled') }: { folder?: Identity; fallback?: string }) {
  const Glyph = glyphs[folderIcon(folder?.icon)];
  return <span className="inline-flex min-w-0 max-w-full items-center gap-2 align-middle">
    <Glyph aria-hidden="true" className="clean-folder-glyph size-4 shrink-0" data-color={folder && folderColor(folder.color)} />
    <span className="truncate whitespace-nowrap">{folder?.name || fallback}</span>
  </span>;
}

export function FolderAppearance({ draft, disabled, onChange }: {
  draft: Identity; disabled: boolean; onChange: (patch: { color?: FolderColor; icon?: FolderIcon }) => void;
}) {
  return <>
    <fieldset className="clean-palette" disabled={disabled}><legend>{t("颜色", 'Color')}</legend>
      <div className="flex flex-wrap gap-2">{folderColors.map(([value, label]) => <label key={value} title={t(label, value)}>
        <input className="sr-only" type="radio" name="folder-color" aria-label={t(label, value)} value={value} checked={draft.color === value} onChange={() => onChange({ color: value })} />
        <span className="clean-swatch" data-color={value}>{draft.color === value && <Check aria-hidden="true" size={16} />}</span>
      </label>)}</div>
    </fieldset>
    <fieldset className="clean-palette" disabled={disabled}><legend>{t("图标", 'Icon')}</legend>
      <div className="grid grid-cols-4 gap-2">{folderIcons.map(([value, label]) => {
        const Glyph = glyphs[value];
        return <label key={value} title={t(label, value)}>
          <input className="sr-only" type="radio" name="folder-icon" value={value} aria-label={t(label, value)} checked={draft.icon === value} onChange={() => onChange({ icon: value })} />
          <span className="clean-icon-option"><Glyph aria-hidden="true" size={19} /></span>
        </label>;
      })}</div>
    </fieldset>
    <div className="flex min-w-0 items-center gap-3 text-sm"><span className="text-muted-foreground">{t("预览", 'Preview')}</span><FolderIdentity folder={draft} fallback={t("收藏夹", 'Folder')} /></div>
  </>;
}
