import type { Bookmark } from './types';

export type LibrarySort = 'newest' | 'oldest';

// The API returns the full filtered collection (no pagination). Never mutate it
// or use published_at/updated_at: edits must not change the addition order.
export function sortBookmarks(items: readonly Bookmark[], order: LibrarySort): Bookmark[] {
  const direction = order === 'oldest' ? 1 : -1;
  return [...items].sort((a, b) => {
    const time = (Date.parse(a.created_at) || 0) - (Date.parse(b.created_at) || 0);
    return direction * (time || a.id - b.id);
  });
}
