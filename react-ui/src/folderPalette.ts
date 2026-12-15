import type { FolderColor, FolderIcon } from './types';

// The existing six colors and eight outline icons are shared by every folder UI.
export const folderColors: [FolderColor, string][] = [['cyan', '青色'], ['blue', '蓝色'], ['purple', '紫色'], ['pink', '粉色'], ['amber', '琥珀'], ['green', '绿色']];
export const folderIcons: [FolderIcon, string][] = [['folder', '文件夹'], ['bookmark', '书签'], ['star', '星标'], ['film', '影片'], ['book', '书籍'], ['lightbulb', '灵感'], ['image', '画面'], ['layers', '图层']];

export function folderColor(value: unknown): FolderColor {
  return folderColors.some(([color]) => color === value) ? value as FolderColor : 'cyan';
}

export function folderIcon(value: unknown): FolderIcon {
  return folderIcons.some(([icon]) => icon === value) ? value as FolderIcon : 'folder';
}
