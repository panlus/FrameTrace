import { useCallback, useRef, useState } from 'react';
import { api, ApiError } from '../api';
import type { Bookmark, LibraryOrder, LibraryResponse, CleanNotify } from '../types';
import { msg } from './i18n';

export type Orders = Record<string, LibraryOrder & { pending?: boolean; failed?: boolean }>;
type Collection = { items: Bookmark[]; orders?: Orders; dataId?: string };
type Draft = {
  previous: number[]; sent: number[]; target: number[];
  revision?: number; updatedAt: number; failed?: boolean;
  // A preceding tab may still commit its first drop during recovery.
  alternate?: number[];
};
type Queue = { draft: Draft; done: Promise<void>; key?: string };
const scopeOf = (item: Bookmark) => String(item.folder_id ?? 'unclassified');
const equal = (a: number[], b: number[]) => a.length === b.length && a.every((id, i) => id === b[i]);
const prefixFor = (dataId: string) => `ft_order_pending:${dataId}:`;
const recoveryWindow = 24 * 60 * 60 * 1000;

function sameMembers(ids: number[], target: number[]) {
  const members = new Set(target);
  return members.size === target.length && ids.length === target.length && ids.every(id => members.has(id));
}

// A later drop in another tab may already own this slot.
function checkpoint(queue: Queue, draft: Draft, first = false) {
  const { key } = queue;
  const previous = queue.draft;
  queue.draft = draft;
  if (!key) return true;
  try {
    if (first || window.localStorage.getItem(key) === JSON.stringify(previous)) {
      window.localStorage.setItem(key, JSON.stringify(draft));
    }
    return true;
  } catch { return false; }
}

function forget(key: string | undefined, draft: Draft) {
  if (!key) return;
  try {
    if (window.localStorage.getItem(key) === JSON.stringify(draft)) window.localStorage.removeItem(key);
  } catch { /* Storage may be unavailable in a private browser. */ }
}

function readDraft(key: string): Draft | null {
  try {
    const value = JSON.parse(window.localStorage.getItem(key) ?? 'null');
    if (value && [value.previous, value.sent, value.target, value.alternate ?? []].every(ids =>
      Array.isArray(ids) && ids.every(Number.isSafeInteger))) return value;
  } catch { /* No usable local snapshot. */ }
  return null;
}

// Mirror one membership edit in the visible order AND in both possible
// commit outcomes of an outstanding POST. Never rebase an unrelated edit.
function withMember(ids: number[], folder: string, item: Bookmark) {
  const belongs = folder === 'all' || folder === scopeOf(item);
  if (belongs === ids.includes(item.id)) return ids;
  return belongs ? [item.id, ...ids] : ids.filter(id => id !== item.id);
}

function replace(current: Collection, item: Bookmark): Collection {
  const old = current.items.find(entry => entry.id === item.id);
  const items = old ? current.items.map(entry => entry === old ? item : entry) : [item, ...current.items];
  if (!current.orders || (old && old.folder_id === item.folder_id)) return { ...current, items };
  const orders = { ...current.orders };
  for (const folder of [old ? scopeOf(old) : 'all', scopeOf(item)]) {
    const order = orders[folder];
    orders[folder] = { ...order, ids: withMember(order?.ids ?? [], folder, item) };
  }
  return { ...current, items, orders };
}

export function useLibraryCollection(changed: () => void, notify: CleanNotify) {
  const [collection, setCollection] = useState<Collection>({ items: [] });
  const writes = useRef(new Map<string, Queue>());
  const version = useRef(0);
  const loaded = useRef<string | undefined>(undefined);
  const retry = useRef(false);
  const refresh = useCallback(() => { retry.current = true; changed(); }, [changed]);
  const replaceItem = useCallback((item: Bookmark) => {
    version.current++;
    for (const [folder, queue] of writes.current) {
      const d = queue.draft;
      const previous = withMember(d.previous, folder, item);
      if (previous !== d.previous) {
        checkpoint(queue, { ...d, previous, sent: withMember(d.sent, folder, item), target: withMember(d.target, folder, item),
          alternate: d.alternate && withMember(d.alternate, folder, item) });
      }
    }
    setCollection(current => replace(current, item));
  }, []);

  const save = useCallback((dataId: string | undefined, folder: string, order: LibraryOrder, ids: number[], recovering?: Draft) => {
    const key = dataId && prefixFor(dataId) + folder;
    version.current++;
    function display(value: Orders[string]) {
      setCollection(current => ({ ...current, orders: { ...current.orders, [folder]: value } }));
    }
    const running = writes.current.get(folder);
    const draft: Draft = running
      ? { ...running.draft, target: ids, updatedAt: Date.now() }
      : { previous: order.ids, revision: order.revision, sent: ids, target: ids, updatedAt: Date.now() };
    if (!running && recovering && equal(order.ids, recovering.previous)) {
      draft.alternate = recovering.alternate ?? recovering.sent;
    }
    const queue = running ?? { draft, key, done: Promise.resolve() };
    if (!checkpoint(queue, draft, !running)) {
      notify(msg('暂存不可用，请等排序保存完成后再关闭。', 'Wait for the order to save before closing. Local recovery is unavailable.'), 'info');
    }
    display({ ids, pending: true });
    if (running) return queue.done;
    writes.current.set(folder, queue);
    queue.done = flush();
    // Normal drops start synchronously, even when closing. A second page
    // acquires an exclusive lock only for recovery, never for browsing.
    if (key && !recovering && window.navigator?.locks) {
      void window.navigator.locks.request(key, { mode: 'shared' }, () => queue.done).catch(() => {});
    }
    return queue.done;

    async function flush() {
      // Reload can reject fetch after pagehide while visibility is still "visible".
      // Keep that unfinished drop recoverable. Only a live page can report failure.
      let leaving = false;
      const onHide = () => { leaving = true; };
      window.addEventListener?.('pagehide', onHide);
      try {
        for (;;) {
          const attempt = queue.draft;
          let result: LibraryOrder;
          try {
            result = await api.reorder(folder, attempt.previous, attempt.sent, attempt.revision);
          } catch (reason) {
            if (!(reason instanceof ApiError && reason.status === 409)) throw reason;
            const d = queue.draft;
            if (attempt.previous !== d.previous) {
              // The move committed first. Retry the projected old order only.
              checkpoint(queue, { ...d, sent: d.target });
            } else if (d.alternate && !equal(d.alternate, d.sent)) {
              // The old tab's first write committed between our GET and POST.
              checkpoint(queue, { ...d, previous: d.alternate, alternate: undefined, sent: d.target,
                revision: d.revision === undefined ? undefined : d.revision + 1 });
            } else throw reason;
            continue;
          }
          const { sent, target } = queue.draft;
          if (equal(sent, target)) {
            forget(key, queue.draft);
            display({ ...result, ids: sent });
            return;
          }
          checkpoint(queue, { previous: sent, revision: result.revision, sent: target, target, updatedAt: Date.now() });
        }
      } catch (reason) {
        const d = queue.draft;
        const last = { ids: d.previous, revision: d.revision };
        if (reason instanceof ApiError && reason.status >= 400 && reason.status < 500) {
          forget(key, d);
          display(last);
          notify(reason.status === 409
            ? msg('收藏或顺序已变化，正在重新读取资料库。', 'Bookmarks or order changed. Reloading the library.')
            : msg('本次排序未保存，正在重新读取资料库。', 'Order not saved. Reloading the library.'), 'error');
          changed();
        } else if (!leaving) {
          checkpoint(queue, { ...d, failed: true });
          display({ ...last, failed: true });
          notify(msg('未能保存排序，请刷新资料库后重试。', 'Could not save the order. Refresh the library to retry.'), 'error');
        }
      } finally {
        window.removeEventListener?.('pagehide', onHide);
        writes.current.delete(folder);
      }
    }
  }, [changed, notify]);

  const load = useCallback(async (read: () => Promise<LibraryResponse>, signal: AbortSignal) => {
    while (!signal.aborted) {
      if (writes.current.size) {
        await Promise.allSettled([...writes.current.values()].map(queue => queue.done));
        continue;
      }
      const stamp = version.current;
      const { items, orders, data_id: dataId } = await read();
      if (stamp !== version.current) continue;
      if (signal.aborted) return;
      const explicit = retry.current;
      const recover = explicit || loaded.current !== dataId;
      loaded.current = dataId;
      retry.current = false;
      setCollection(current => {
        const next: Collection = { items, orders, dataId };
        if (!recover && orders && current.orders) {
          for (const [folder, before] of Object.entries(current.orders)) {
            const now = orders[folder];
            if (before.failed && now && before.revision === now.revision && equal(before.ids, now.ids)) {
              next.orders = { ...next.orders, [folder]: { ...now, failed: true } };
            }
          }
        }
        return next;
      });
      if (!recover || !orders || !dataId) return;
      const prefix = prefixFor(dataId);
      try {
        for (const key of Object.keys(window.localStorage)) {
          if (key.startsWith(prefix) && !Object.hasOwn(orders, key.slice(prefix.length))) window.localStorage.removeItem(key);
        }
      } catch { /* Storage disabled. */ }

      for (const [folder, order] of Object.entries(orders)) {
        const key = prefix + folder;
        const draft = readDraft(key);
        if (!draft) continue;
        const resume = () => {
          if (signal.aborted || writes.current.has(folder) || JSON.stringify(readDraft(key)) !== JSON.stringify(draft)) return;
          const { previous, sent, target, revision, updatedAt, alternate } = draft;
          const age = Date.now() - updatedAt;
          // 3B left no timestamp or revision. Offer a manual retry only on an untouched scope.
          const legacy = updatedAt === undefined && revision === undefined && order.revision === 0;
          const validTime = legacy || (age >= 0 && age <= recoveryWindow);
          const original = equal(order.ids, previous) && (legacy || order.revision === revision);
          const intermediate = (equal(order.ids, sent) || (alternate && equal(order.ids, alternate))) &&
            (legacy || (revision === undefined ? order.revision === undefined : order.revision === revision + 1));
          // A→B→A is not necessarily finished. A versioned no-op fences off
          // a late A→B request, or retries from B if that request won the race.
          const fence = original && revision !== undefined && (!equal(sent, target) || (alternate && !equal(alternate, target)));
          if (equal(order.ids, target) && !fence) {
            forget(key, draft);
          } else if (!validTime || !(original || intermediate) || !sameMembers(order.ids, target)) {
            forget(key, draft);
            notify(msg('暂存已过期或资料库已变化，保留了现有顺序。', 'The draft expired or the library changed. Its saved order was kept.'), 'info');
          } else if ((draft.failed || legacy) && !explicit) {
            setCollection(current => ({ ...current, orders: { ...current.orders, [folder]: { ...order, failed: true } } }));
          } else {
            return save(dataId, folder, order, target, draft);
          }
        };
        if (window.navigator?.locks) {
          void window.navigator.locks.request(key, { ifAvailable: true }, lock => lock ? resume() : undefined)
            .catch(() => notify(msg('无法恢复暂存，请刷新资料库。', 'Refresh the library to retry recovery.'), 'error'));
        } else {
          void resume();
        }
      }
      return;
    }
  }, [save, notify]);

  function reorder(folder: string, ids: number[]) {
    const order = collection.orders?.[folder];
    if (order && !equal(order.ids, ids)) save(collection.dataId, folder, order, ids);
  }
  return { ...collection, replaceItem, reorder, load, refresh };
}
