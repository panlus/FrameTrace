import type { VideoItem } from './types';

// Mirror the backend's CDN policy for unsaved discovery cards.
export function safeThumbnailUrl(value?: string | null): string | undefined {
  if (!value || value.length > 4096 || /[\x00-\x20\x7f\\]/.test(value)) return undefined;
  try {
    const url = new URL(value);
    const domains = ['ytimg.com', 'ggpht.com', 'hdslb.com', 'biliimg.com', 'vimeocdn.com', 'xhscdn.com', 'tiktokcdn.com', 'tiktokcdn-us.com', 'tiktokcdn-eu.com', 'muscdn.com', 'douyinpic.com', 'byteimg.com', 'ibyteimg.com', 'twimg.com', 'pinimg.com', 'redd.it', 'redditmedia.com', 'cdninstagram.com', 'fbcdn.net', 'manamana.net'];
    const httpUpgradeDomains = ['ytimg.com', 'hdslb.com', 'biliimg.com', 'vimeocdn.com', 'xhscdn.com'];
    const matches = (domain: string) => url.hostname === domain || url.hostname.endsWith(`.${domain}`);
    if (url.username || url.password || url.port || !domains.some(matches)) return undefined;
    if (url.protocol === 'http:' && httpUpgradeDomains.some(matches)) url.protocol = 'https:';
    return url.protocol === 'https:' ? url.href : undefined;
  } catch { return undefined; }
}

export function cardThumbnail(item: VideoItem): string | undefined {
  const safe = safeThumbnailUrl(item.thumbnail_url);
  if (!safe) return undefined;
  const id = item.id ?? item.bookmark_id;
  return Number.isSafeInteger(id) && Number(id) > 0 ? `/api/library/${id}/thumbnail` : safe;
}
