import type { Bookmark } from '../types';
export interface Filters { source: string; folder: string; tag: string; query: string }
export function matchesFilters(item: Bookmark, filter: Filters) {
  return (filter.source === 'all' || item.source === filter.source)
    && (filter.folder === 'all' || (filter.folder === 'unclassified' ? item.folder_id === null : String(item.folder_id) === filter.folder))
    && (!filter.tag || item.tags.includes(filter.tag))
    && (!filter.query || [item.title, item.author, item.notes, ...item.tags].join(' ').toLocaleLowerCase().includes(filter.query.toLocaleLowerCase()));
}
export function restoreFilterContext(results: HTMLElement, previousY: number) {
  const top = results.getBoundingClientRect().top + window.scrollY;
  window.scrollTo({ top: Math.min(previousY, Math.max(0, top - 24)), behavior: 'instant' });
}
