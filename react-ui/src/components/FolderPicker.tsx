import type { Folder } from '../types';
import { folderColor, folderIcon } from '../folderPalette';
import { Icon } from './Icon';
import { Choice } from './HaloControls';

export function FolderPicker({ folders, value, onChange, disabled = false, label = '收藏夹' }: {
  folders: Folder[]; value: number | null; onChange: (value: number | null) => void;
  disabled?: boolean; label?: string;
}) {
  const current = folders.find(folder => folder.id === value);
  const choices = [{ id: null, name: '未分类', color: 'cyan', icon: 'folder' }, ...folders];
  return <div className={`ft-folder-picker folder-color-${folderColor(current?.color)}`}>
    <Choice label={`${label}：${current?.name ?? '未分类'}，更改收藏夹`} disabled={disabled}
      value={current ? String(current.id) : 'unclassified'}
      onValueChange={next => onChange(next === 'unclassified' ? null : Number(next))}
      options={choices.map(folder => ({ value: folder.id === null ? 'unclassified' : String(folder.id), label: folder.name,
        icon: <Icon name={folderIcon(folder.icon)} /> }))} />
  </div>;
}
