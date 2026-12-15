import type { ReportSummary } from '../types';

export type ReportsViewMode = 'grouped' | 'flat';

export interface VersionedReport {
  report: ReportSummary;
  version: number;
  total: number;
}

export interface VideoReportGroup {
  bookmarkId: number;
  bookmarkTitle: string;
  latestCreatedAt: string;
  /** All versions for this bookmark ordered newest-first (e.g. V3, V2, V1). */
  versions: VersionedReport[];
  /** Report IDs within this group that match the active search query. */
  matchedIds: number[];
  /** Default active report to display on the grouped card (latest matched version, or latest overall). */
  defaultReportId: number;
}

export function cleanModelName(model?: string | null): string {
  const raw = (model || '').trim();
  return raw.toLowerCase().startsWith('models/') ? raw.slice(7) : raw;
}

export function computeVersionMap(items: ReportSummary[]): Map<number, { version: number; total: number }> {
  const groups = new Map<number, ReportSummary[]>();
  for (const item of items) {
    const list = groups.get(item.bookmark_id) ?? [];
    list.push(item);
    groups.set(item.bookmark_id, list);
  }
  const map = new Map<number, { version: number; total: number }>();
  for (const list of groups.values()) {
    const chronological = [...list].sort((a, b) => a.created_at.localeCompare(b.created_at) || a.id - b.id);
    chronological.forEach((item, index) => {
      map.set(item.id, { version: index + 1, total: chronological.length });
    });
  }
  return map;
}

export function matchesReportQuery(item: ReportSummary, rawQuery: string): boolean {
  const q = rawQuery.trim().toLowerCase();
  if (!q) return true;
  const haystack = `${item.title} ${item.category} ${cleanModelName(item.model)} ${item.provider_name} ${item.bookmark_title} ${item.abstract} ${item.prompt_focus ?? ''}`.toLowerCase();
  return haystack.includes(q);
}

/**
 * Group reports by bookmark_id for M5.4 horizontal editorial cards.
 * - Preserves global V1/V2/V3 numbering based on all reports for each video.
 * - Filters out groups where zero versions match the query.
 * - When a query hits a historical version, auto-selects the newest matched version.
 * - Orders groups by their latest report created_at descending (ties broken by id desc).
 */
export function buildReportGroups(
  items: ReportSummary[],
  rawQuery: string,
  extraMatchedIds?: ReadonlySet<number> | null,
): VideoReportGroup[] {
  const versionMap = computeVersionMap(items);
  const byBookmark = new Map<number, ReportSummary[]>();
  for (const item of items) {
    const list = byBookmark.get(item.bookmark_id) ?? [];
    list.push(item);
    byBookmark.set(item.bookmark_id, list);
  }

  const q = rawQuery.trim();
  const result: VideoReportGroup[] = [];
  for (const [bookmarkId, list] of byBookmark.entries()) {
    const newestFirst = [...list].sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id);
    const versions: VersionedReport[] = newestFirst.map(report => {
      const info = versionMap.get(report.id) ?? { version: 1, total: newestFirst.length };
      return { report, version: info.version, total: info.total };
    });
    const matched = q
      ? versions.filter(entry => matchesReportQuery(entry.report, q) || Boolean(extraMatchedIds?.has(entry.report.id)))
      : versions;
    if (matched.length === 0) continue;

    result.push({
      bookmarkId,
      bookmarkTitle: newestFirst[0].bookmark_title,
      latestCreatedAt: newestFirst[0].created_at,
      versions,
      matchedIds: matched.map(entry => entry.report.id),
      defaultReportId: matched[0].report.id,
    });
  }

  result.sort((a, b) => b.latestCreatedAt.localeCompare(a.latestCreatedAt) || b.versions[0].report.id - a.versions[0].report.id);
  return result;
}
