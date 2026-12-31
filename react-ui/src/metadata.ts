import type { Bookmark, VideoItem } from './types';
import { safeThumbnailUrl } from './thumbnails';

export type BookmarkDraft = Pick<Bookmark, 'title' | 'notes' | 'tags' | 'folder_id'>;

// The parser refreshes metadata while an editor can contain unsaved research.
// Adopt a returned title only when the title input still matches its saved value.
export function refreshDraftTitle(draft: BookmarkDraft, previousTitle: string, refreshedTitle: string): BookmarkDraft {
  return draft.title === previousTitle ? { ...draft, title: refreshedTitle } : draft;
}

// A retry can fail after YouTube already supplied a public preview. Carry only
// those three fields across attempts, never a verified status or a stream.
export function youtubePreview(item: VideoItem, previous: VideoItem) {
  const title = item.title.trim() && item.title !== '待核实的 YouTube 链接' && item.title !== item.url
    ? item.title : previous.title;
  return {
    title, author: item.author.trim() ? item.author : previous.author,
    thumbnail_url: safeThumbnailUrl(item.thumbnail_url) ?? safeThumbnailUrl(previous.thumbnail_url) ?? null,
  };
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
  if (item.source === 'youtube' && !saved.verified) {
    // Keep a custom title, but let real video details replace a placeholder.
    const preview = youtubePreview(saved, item);
    merged.title = preview.title;
    merged.author ||= preview.author;
    merged.thumbnail_url ??= preview.thumbnail_url;
  }
  merged.verified = item.verified || saved.verified;
  return merged;
}
