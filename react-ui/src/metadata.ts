import type { Bookmark, VideoItem } from './types';
import { safeThumbnailUrl } from './thumbnails';

export type BookmarkDraft = Pick<Bookmark, 'title' | 'notes' | 'tags' | 'folder_id'>;

// The parser refreshes metadata while an editor can contain unsaved research.
// Adopt a returned title only when the title input still matches its saved value.
export function refreshDraftTitle(draft: BookmarkDraft, previousTitle: string, refreshedTitle: string): BookmarkDraft {
  return draft.title === previousTitle ? { ...draft, title: refreshedTitle } : draft;
}

// Display merge only. Verification remains server-owned; API saves use the
// original discovery item and the backend's confirmed-metadata cache.
export function mergeDiscoveredBookmark(item: VideoItem, saved: Bookmark): VideoItem {
  const merged = { ...item, ...saved, saved: true, bookmark_id: saved.id };
  merged.author = saved.verified && saved.author.trim() ? saved.author : item.verified ? item.author : '';
  for (const field of ['published_at', 'description_snippet', 'metadata_resolved_at'] as const) {
    merged[field] = saved.verified && saved[field]?.trim() ? saved[field] : item.verified ? item[field] : null;
  }
  merged.thumbnail_url = saved.verified && safeThumbnailUrl(saved.thumbnail_url)
    ? saved.thumbnail_url : item.verified ? item.thumbnail_url : null;
  merged.duration = saved.verified && saved.duration != null && Number.isFinite(saved.duration) && saved.duration >= 0
    ? saved.duration : item.verified ? item.duration : null;
  // A saved title may be a deliberate user edit. Keep it even when unverified.
  merged.title = saved.title.trim() ? saved.title : item.title;
  merged.verified = item.verified || saved.verified;
  return merged;
}
