import { englishMessage, localizedMessage, msg, plural, t, uiError } from './i18n';
import { AnimatePresence, motion } from 'motion/react';
import { Checkbox } from 'radix-ui';
import { storageSize } from './storageSize';
import { Check, Pencil, Trash2, FolderPlus, ChevronDown } from 'lucide-react';
import { FolderAppearance, FolderIdentity } from './FolderIdentity';
import { taskForUrl } from '../taskPresentation';
import { useImperativeHandle, type Ref, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ApiError, api } from '../api';
import { Button } from '../components/ui/button';
import { Card, CardContent } from '../components/ui/card';
import { sortBookmarks, type LibrarySort } from '../librarySort';
import type { Orders } from './useLibraryCollection';
import { refreshDraftTitle } from '../metadata';
import { folderColor, folderIcon } from '../folderPalette';
import type { StorageUsage, Bookmark, DownloadTask, Folder, FolderColor, FolderIcon, CleanNotify, UiMessage } from '../types';
import { CleanCard, type CardActions } from './CleanCard';
import { BeamHover, HaloButton, SearchField, SegmentedStrip, Choice, FolderChoice, CleanDialog, DialogFormActions, normalizedTags, providers, TagChip, TagsEditor } from './CleanControls';
import { VirtualLibraryGrid } from './VirtualLibraryGrid';
import { defaultTuning, LibraryDragPanel } from './LibraryDragPanel';
import { matchesFilters, restoreFilterContext, type Filters } from './filtering';

// Enable only while tuning the grid locally. Normal builds use the approved defaults.
const SHOW_DRAG_TUNING = false;

type Dialog = { kind: 'edit'; item: Bookmark } | { kind: 'delete'; item: Bookmark; usage: StorageUsage; removeFile: boolean } | { kind: 'folder'; folder?: Folder } | { kind: 'delete-folder'; folder: Folder };

function removalMessage({ reports, images, cache_bytes }: StorageUsage) {
  return <>
    {reports > 0 && <p className="m-0">{t("保留", 'Keep')} <strong className="font-bold text-primary">{reports} {t("份研究报告", plural(reports, 'report'))}</strong>{images > 0 && <>{t("和", ' and')} <strong className="font-bold text-primary">{images} {t("张配图", plural(images, 'image'))}</strong>{t("（含封面）", ' (including covers)')}</>}{t("。", '.')}</p>}
    {cache_bytes > 0 && <p className="m-0">{t("清理约", 'Clear about')} <strong className="font-bold text-primary">{storageSize(cache_bytes)}</strong> {t("冗余分析缓存。", 'of cached analysis data.')}</p>}
  </>;
}

export function CleanLibrary({ ref, refresh, active, reduced, systemReduced, items, orders, reorder, folders, tags: catalogTags, tasks, actions, changed, replaceItem, onOpenReport, notify, loading, error }: {
  active: boolean; reduced: boolean; systemReduced: boolean;
  orders?: Orders; reorder: (folder: string, ids: number[]) => void;
  ref?: Ref<{ openBookmark: (item: Bookmark) => void; focusBookmark: (bookmarkId: number) => void }>;
  items: Bookmark[]; folders: Folder[]; tags: string[]; tasks: DownloadTask[]; actions: CardActions;
  refresh: () => void; changed: () => void; replaceItem: (item: Bookmark) => void; onOpenReport?: (reportId: string) => void; notify: CleanNotify; loading: boolean; error: string;
}) {
  const [filters, setFilters] = useState<Filters>({ source: 'all', folder: 'all', tag: '', query: '' });
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [manageOpen, setManageOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [sorts, setSorts] = useState<Record<string, LibrarySort | 'custom'>>({});
  const results = useRef<HTMLElement>(null); const scroll = useRef<number | null>(null);
  const grid = useRef<HTMLDivElement>(null);
  const jumpTo = useRef<((id: number) => boolean) | null>(null);
  const [pendingIds, setPendingIds] = useState<number[]>([]);
  const [highlightedId, setHighlightedId] = useState<number | null>(null);
  const pendingLocate = useRef<number | null>(null);
  const highlightTimer = useRef<number | null>(null);
  const movedCard = useRef<number | null>(null);
  const [dialog, setDialog] = useState<Dialog | null>(null); const [dialogBusy, setBusy] = useState(false); const lock = useRef(false);
  // A retried resolve can outlive the edit dialog that launched it.
  const editor = useRef<Bookmark | null>(null);
  useLayoutEffect(() => { editor.current = dialog?.kind === 'edit' ? dialog.item : null; }, [dialog]);
  const [dialogError, setDialogError] = useState<UiMessage>('');
  const [editResolve, setEditResolve] = useState<'idle' | 'pending' | 'done'>('idle');
  const [draft, setDraft] = useState({ title: '', notes: '', tags: [] as string[], folder_id: null as number | null });
  const [folderDraft, setFolderDraft] = useState({ name: '', color: 'blue' as FolderColor, icon: 'folder' as FolderIcon });
  function filter(patch: Partial<Filters>) {
    if (Object.entries(patch).every(([key, value]) => filters[key as keyof Filters] === value)) return;
    scroll.current = window.scrollY;
    setFilters(current => ({ ...current, ...patch }));
  }
  useLayoutEffect(() => {
    if (scroll.current === null || !results.current) return;
    restoreFilterContext(results.current, scroll.current); scroll.current = null;
  }, [filters]);
  useLayoutEffect(() => {
    const id = movedCard.current;
    if (id === null || pendingIds.includes(id)) return;
    movedCard.current = null;
    const list = results.current;
    if (!list?.offsetWidth) return;
    const selector = `[data-clean-card="${id}"]`;
    const origin = list.querySelector<HTMLElement>(selector);
    if (!origin) {
      if (document.activeElement === document.body) {
        (list.querySelector<HTMLButtonElement>(t('[data-clean-card] button[aria-label="收藏夹"]:not(:disabled)', '[data-clean-card] button[aria-label="Folder"]:not(:disabled)')) ?? list).focus({ preventScroll: true });
      }
      return;
    }
    if (document.activeElement !== document.body && !origin.contains(document.activeElement)) return;
    // Base UI commits the trigger's enabled state after the parent layout effect.
    const frame = requestAnimationFrame(() => {
      if (origin.isConnected && document.activeElement === document.body) {
        origin.querySelector<HTMLButtonElement>(t('button[aria-label="收藏夹"]:not(:disabled)', 'button[aria-label="Folder"]:not(:disabled)'))?.focus({ preventScroll: true });
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [items, pendingIds]);
  function scrollToCard(bookmarkId: number) {
    const node = grid.current?.querySelector<HTMLElement>(`[data-clean-card="${bookmarkId}"]`);
    if (!node?.offsetWidth) return jumpTo.current?.(bookmarkId) ?? false;
    const top = Math.max(0, window.scrollY + node.getBoundingClientRect().top - 96);
    window.scrollTo({ top, behavior: 'smooth' });
    return true;
  }
  useLayoutEffect(() => {
    const targetId = pendingLocate.current;
    if (targetId === null) return;
    if (scrollToCard(targetId)) {
      pendingLocate.current = null;
      return;
    }
    const frame = requestAnimationFrame(() => {
      if (pendingLocate.current === targetId && scrollToCard(targetId)) {
        pendingLocate.current = null;
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [filters, items, highlightedId]);
  function open(next: Dialog) {
    setDialogError(''); setEditResolve('idle'); setDialog(next);
    if (next.kind === 'edit') setDraft({ title: next.item.title, notes: next.item.notes, tags: [...next.item.tags], folder_id: next.item.folder_id });
    if (next.kind === 'folder') setFolderDraft(next.folder ? { name: next.folder.name, color: folderColor(next.folder.color), icon: folderIcon(next.folder.icon) } : { name: '', color: 'blue', icon: 'folder' });
  }
  useImperativeHandle(ref, () => ({
    openBookmark: item => open({ kind: 'edit', item }),
    focusBookmark: bookmarkId => {
      const target = items.find(entry => entry.id === bookmarkId);
      if (target && !matchesFilters(target, filters)) {
        setQuery('');
        setFilters({ source: 'all', folder: 'all', tag: '', query: '' });
      }
      pendingLocate.current = bookmarkId;
      setHighlightedId(bookmarkId);
      if (highlightTimer.current !== null) window.clearTimeout(highlightTimer.current);
      highlightTimer.current = window.setTimeout(() => {
        setHighlightedId(current => current === bookmarkId ? null : current);
      }, 3200);
      requestAnimationFrame(() => {
        if (pendingLocate.current === bookmarkId && scrollToCard(bookmarkId)) {
          pendingLocate.current = null;
        }
      });
    },
  }));
  async function mutate(action: () => Promise<unknown>, close = false) {
    if (lock.current) return; lock.current = true; setBusy(true); setDialogError('');
    try {
      const result = await action();
      changed();
      if (close) setDialog(null);
      const warnings = result && typeof result === 'object' && 'warnings' in result && Array.isArray(result.warnings)
        ? result.warnings : [];
      if (warnings.length) notify(msg(warnings.join(' '), warnings.map(englishMessage).join(' ')), 'error');
      else notify(dialog?.kind === 'delete' ? msg('已移除收藏。', 'Bookmark removed.') : msg('已保存。', 'Saved.'), 'success');
    }
    catch (reason) {
      const message = uiError(reason);
      setDialogError(message);
      notify(message, 'error');
    }
    finally { lock.current = false; setBusy(false); }
  }
  const locks = useRef(new Set<number>());
  const [cardErrors, setCardErrors] = useState<Record<number, {
    message: UiMessage; youtubeCheck?: Pick<Bookmark, 'verified' | 'metadata_resolved_at'>;
  } | undefined>>({});
  function cardError(item: Bookmark) {
    const error = cardErrors[item.id];
    // Discover can resolve the same bookmark while Library stays mounted.
    const before = error?.youtubeCheck;
    if (before && item.verified && (!before.verified || before.metadata_resolved_at !== item.metadata_resolved_at)) return;
    return error?.message;
  }
  const busy = dialogBusy || Boolean(dialog?.kind === 'edit' && pendingIds.includes(dialog.item.id));
  const tags = useMemo(() => {
    const usedTags = new Set(items.flatMap(item => item.tags));
    return [...new Set([...catalogTags.filter(tag => usedTags.has(tag)), ...usedTags])];
  }, [items, catalogTags]);
  async function updateItem<T extends { item: Bookmark }>(id: number, action: () => Promise<T>, after?: (item: Bookmark, response: T) => void, announceSuccess = true, retryResolve?: () => void) {
    if (locks.current.has(id)) return;
    locks.current.add(id);
    setPendingIds([...locks.current]);
    setCardErrors(current => ({ ...current, [id]: undefined }));
    try {
      const response = await action();
      const { item } = response;
      replaceItem(item);
      after?.(item, response);
      if (announceSuccess) notify(msg('已保存。', 'Saved.'), 'success');
    } catch (reason) {
      const message = uiError(reason);
      const failed = items.find(item => item.id === id);
      const saved = reason instanceof ApiError && reason.code === 'youtube_bot_check' ? reason.item ?? failed : undefined;
      const youtubeCheck = saved && { verified: saved.verified, metadata_resolved_at: saved.metadata_resolved_at };
      setCardErrors(current => ({ ...current, [id]: { message, youtubeCheck } }));
      if (failed && retryResolve && reason instanceof ApiError
          && !['images_only', 'text_only', 'quoted_video', 'deleted', 'invalid_media_index', 'youtube_bot_check'].includes(reason.code)) {
        actions.platformHelp?.({ source: failed.source, url: failed.url, code: reason.code, operation: '解析', retry: retryResolve });
      }
      notify(message, 'error');
    } finally {
      locks.current.delete(id);
      setPendingIds([...locks.current]);
    }
  }
  function resolve(item: Bookmark) {
    const editing = editor.current;
    const inEditor = editing?.id === item.id;
    if (locks.current.has(item.id)) return;
    if (inEditor) setEditResolve('pending');
    function refreshEditor(updated: Bookmark, complete: boolean) {
      if (editing?.id === item.id && editor.current === editing) {
        setDraft(current => refreshDraftTitle(current, editing.title, updated.title));
        setDialog({ kind: 'edit', item: updated });
        setEditResolve(complete ? 'done' : 'idle');
      }
    }
    void updateItem(item.id, async () => {
      try { return await api.resolveBookmark(item.id); }
      catch (reason) {
        // YouTube can return a saved public preview without verifying the video.
        if (reason instanceof ApiError && reason.code === 'youtube_bot_check' && reason.item?.id === item.id) {
          replaceItem(reason.item);
          refreshEditor(reason.item, false);
        }
        throw reason;
      }
    }, updated => refreshEditor(updated, true), !inEditor, () => resolve(item)).finally(() => {
      if (inEditor && editor.current === editing) setEditResolve(current => current === 'pending' ? 'idle' : current);
    });
  }
  const tuning = useRef(defaultTuning);
  const [tryMotion, setTryMotion] = useState(false);
  const limitMotion = systemReduced || (reduced && !(SHOW_DRAG_TUNING && tryMotion));
  const extraFilters = Boolean(filters.query || filters.tag || filters.source !== 'all');
  const order = orders?.[filters.folder];
  const sort = order ? sorts[filters.folder] ?? 'custom' : 'newest';
  const timeView = sort !== 'custom';
  const blocked = !active || extraFilters || timeView || !order || Boolean(dialog);
  // Keep the card content and handlers stable across drops and save responses.
  const matching = useMemo(() => {
    const visible = items.filter(item => matchesFilters(item, filters));
    return sort === 'custom' ? visible : sortBookmarks(visible, sort);
  }, [items, filters, sort]);
  const cells = useMemo(() => matching.map(item => ({
    id: item.id, highlighted: highlightedId === item.id,
    content: <CleanCard library item={item} folders={folders} actions={actions} busy={pendingIds.includes(item.id)} task={taskForUrl(tasks, item.url)} cardError={cardError(item)}
      onOpenReport={onOpenReport}
      onEdit={() => open({ kind: 'edit', item })} onResolve={() => resolve(item)}
      onDelete={() => void updateItem(item.id, () => api.removal(item.id), (fresh, { usage }) => open({ kind: 'delete', item: fresh, usage, removeFile: false }), false)}
      onFolder={folder_id => {
        void updateItem(item.id, () => api.updateBookmark(item.id, { folder_id }), () => { movedCard.current = item.id; });
      }} onTag={tag => filter({ tag })} />
  })), [matching, highlightedId, folders, actions, pendingIds, tasks, cardErrors, onOpenReport, replaceItem, notify]);
  const gallery = useMemo(() => {
    if (!order || timeView) return cells;
    const byId = new Map(cells.map(cell => [cell.id, cell]));
    const arranged = [];
    for (const id of order.ids) {
      const cell = byId.get(id);
      if (cell) {
        arranged.push(cell);
        byId.delete(id);
      }
    }
    // Even a partial order from an older server must not hide an active bookmark.
    return arranged.concat([...byId.values()]);
  }, [cells, order?.ids, timeView]);
  function chooseSort(value: string) {
    if (value === 'custom' || value === 'newest' || value === 'oldest') {
      setSorts(current => ({ ...current, [filters.folder]: value }));
    }
  }
  function clearFilters() {
    setQuery('');
    filter({ source: 'all', tag: '', query: '', folder: extraFilters ? filters.folder : 'all' });
  }
  const count = cells.length;
  const activeDialogError = dialogError || (dialog?.kind === 'edit' && cardError(dialog.item));
  return <section className="clean-page" aria-label={t("资料库", 'Library')}>
    <header className="clean-page-head"><div className="clean-heading"><h1>{t("资料库", 'Library')}</h1></div></header>
    {SHOW_DRAG_TUNING && <LibraryDragPanel tuning={tuning} reduced={limitMotion}
      onToggle={reduced && !systemReduced ? () => setTryMotion(value => !value) : undefined} />}
    <div className="clean-tool-panel clean-library-filters">
    <div className="clean-library-workbench">
      <div className="clean-library-left">
        <motion.form layout layoutRoot className="clean-library-search-row" onSubmit={event => { event.preventDefault(); filter({ query: query.trim() }); }}>
          <SearchField shellClassName="min-w-0 flex-1" aria-label={t("搜索资料", 'Search library')} placeholder={t("搜索标题、作者、笔记或标签", 'Search title, creator, notes or tags')} title={t("按标题、作者、笔记或标签搜索", 'Search by title, creator, notes or tags')} value={query} onChange={event => setQuery(event.target.value)} onClear={() => { setQuery(''); filter({ query: '' }); }} />
          <BeamHover><Button className="clean-control rounded-lg px-4" type="submit" variant="secondary">{t("搜索", 'Search')}</Button></BeamHover>
          <BeamHover><Button className="clean-control rounded-lg px-3.5" type="button" variant="outline" onClick={refresh}>{t("刷新", 'Refresh')}</Button></BeamHover>
        </motion.form>
        <div className="min-w-0 max-w-full overflow-x-auto"><SegmentedStrip ariaLabel={t("平台筛选", 'Filter by platform')} className="w-max max-w-none" items={[{ value: 'all', label: t('全部平台', 'All') }, ...providers]} value={filters.source} onValueChange={source => filter({ source })} /></div>
      </div>
      <div className="clean-library-right">
        <div className="clean-library-right-top">
          <Button type="button" variant="outline" className="clean-control rounded-lg md:hidden" aria-expanded={filtersOpen} aria-controls="clean-library-filters" onClick={() => setFiltersOpen(open => !open)}>
            {t("筛选", 'Filters')} {filtersOpen ? '▴' : '▾'}
          </Button>
          <BeamHover><Button type="button" variant="outline" className="clean-control clean-manage-toggle rounded-lg px-3.5" aria-expanded={manageOpen} aria-controls="clean-library-management" onClick={() => setManageOpen(open => !open)}>
            <span>{t("收藏夹与标签管理", 'Folders & tags')}</span>
            <ChevronDown aria-hidden="true" size={14} className={manageOpen ? 'rotate-180' : undefined} />
          </Button></BeamHover>
          <HaloButton type="button" onClick={() => open({ kind: 'folder' })}><span className="flex items-center gap-1.5"><FolderPlus size={15} />{t("新建收藏夹", 'New folder')}</span></HaloButton>
        </div>
        <div className={`${filtersOpen ? 'flex' : 'hidden'} clean-library-right-filters md:flex`} id="clean-library-filters">
          <div className="min-w-0"><Choice neutral identity compact label={t("分类筛选", 'Filter by folder')} value={filters.folder} options={[{ value: 'all', label: t('全部收藏', 'All folders') }, { value: 'unclassified', label: t('未分类', 'Unfiled') }, ...folders.map(folder => ({ value: String(folder.id), label: folder.name, folder }))]} onChange={folder => filter({ folder })} /></div>
          <div className="min-w-0"><Choice neutral compact label={t("标签筛选", 'Filter by tag')} value={filters.tag ? `tag:${filters.tag}` : 'all'} options={[{ value: 'all', label: t('全部标签', 'All tags') }, ...tags.map(tag => ({ value: `tag:${tag}`, label: tag }))]} onChange={tag => filter({ tag: tag === 'all' ? '' : tag.slice(4) })} /></div>
          <div className="min-w-0"><Choice neutral compact label={t("排序", 'Sort')} value={sort} disabled={!order}
            options={[{ value: 'custom', label: t('自定义', 'Custom') }, { value: 'newest', label: t('最近添加', 'Newest first') }, { value: 'oldest', label: t('最早添加', 'Oldest first') }]} onChange={chooseSort} /></div>
          <BeamHover><Button className="clean-control rounded-lg px-3" type="button" variant="outline" onClick={clearFilters}>{extraFilters ? t('清除附加筛选', 'Clear extra filters') : t('清除筛选', 'Clear filters')}</Button></BeamHover>
          {filters.tag && <BeamHover><Button className="clean-control rounded-lg px-3" type="button" variant="outline" onClick={() => filter({ tag: '' })}>{t("清除标签 ×", 'Clear tag ×')}</Button></BeamHover>}
        </div>
      </div>
    </div>
    {manageOpen && <div id="clean-library-management" className="clean-management-panel">
      {folders.length > 0 && <div className="grid gap-2">
        <span className="text-xs font-medium text-muted-foreground">{t("收藏夹（点击即可筛选）", 'Folders (select to filter)')}</span>
        <div className="clean-folder-grid">
          {folders.map(folder => <div key={folder.id} className="clean-folder-row">
            <Button className="h-8 min-w-0 justify-start px-2" type="button" variant="ghost" onClick={() => filter({ folder: String(folder.id) })}>
              <FolderIdentity folder={folder} /><span className="ml-auto pl-2 text-xs text-muted-foreground tabular-nums">{items.filter(item => item.folder_id === folder.id).length}</span>
            </Button>
            <Button type="button" size="icon-sm" variant="ghost" className="h-8 w-8 rounded-md" aria-label={t(`编辑收藏夹：${folder.name}`, `Edit folder: ${folder.name}`)} title={t("编辑收藏夹", 'Edit folder')} onClick={() => open({ kind: 'folder', folder })}><Pencil size={14} /></Button>
            <Button type="button" size="icon-sm" variant="ghost" className="h-8 w-8 rounded-md text-destructive" aria-label={t(`删除收藏夹：${folder.name}`, `Delete folder: ${folder.name}`)} title={t("删除收藏夹", 'Delete folder')} onClick={() => open({ kind: 'delete-folder', folder })}><Trash2 size={14} /></Button>
          </div>)}
        </div>
      </div>}
      {tags.length > 0 && <div className="grid gap-2">
        <span className="text-xs font-medium text-muted-foreground">{t("全部标签", 'All tags')}</span>
        <div className="flex flex-wrap gap-1.5">{tags.map(tag => <TagChip tag={tag} key={tag} selected={filters.tag === tag} onClick={() => filter({ tag: filters.tag === tag ? '' : tag })} />)}</div>
      </div>}
      {folders.length === 0 && tags.length === 0 && <p className="m-0 text-xs text-muted-foreground">{t("暂无收藏夹或标签，可点击上方「新建收藏夹」。", 'No folders or tags yet. Click “New folder” to get started.')}</p>}
    </div>}
    {!filtersOpen && <div className="flex flex-wrap gap-2 text-sm text-muted-foreground empty:hidden md:hidden">
      {filters.source !== 'all' && <span>{providers.find(item => item.value === filters.source)?.label}</span>}
      {filters.folder !== 'all' && <FolderIdentity folder={folders.find(item => String(item.id) === filters.folder)} fallback={t("未分类", 'Unfiled')} />}
      {filters.tag && <TagChip tag={filters.tag} selected onClick={() => filter({ tag: '' })} />}
    </div>}
    </div>
    <section ref={results} tabIndex={-1} aria-label={t("资料结果", 'Library results')} className="grid min-w-0 gap-2.5" aria-busy={loading}>
      <h2 className="sr-only">{t("收藏视频列表", 'Bookmarked videos')}</h2>
      <div className="flex min-h-6 flex-wrap items-center gap-x-3 gap-y-1">
        <p className="clean-count" role="status">{loading ? t('正在读取… · ', 'Loading… · ') : ''}{count} {t("条匹配 /", count === 1 ? 'match /' : 'matches /')} {items.length} {t("条收藏", items.length === 1 ? 'bookmark' : 'bookmarks')}</p>
        {order?.pending && <span role="status" className="text-xs text-muted-foreground">{t('正在保存自定义顺序…', 'Saving custom order…')}</span>}
        {order?.failed && <span role="alert" className="text-xs text-destructive">{t('自定义顺序未保存，请刷新重试。', 'Custom order not saved. Refresh to retry.')}</span>}
        {!orders && items.length > 0 && !loading && <span className="text-xs text-muted-foreground">{t('请退出并重新启动帧迹以启用排序。', 'Quit and restart FrameTrace to enable reordering.')}</span>}
        {order && timeView && <span className="text-xs text-muted-foreground">{t('切回「自定义」可查看手动排序。', 'Switch to Custom to see your arrangement.')}</span>}
        {extraFilters && !timeView && <div className="flex flex-wrap items-center gap-1 text-xs text-muted-foreground">
          {t("已暂停拖拽，清除附加筛选后可继续。", 'Dragging paused. Clear extra filters to reorder.')}
          <Button type="button" size="xs" variant="link" className="md:hidden" onClick={clearFilters}>{t("清除附加筛选", 'Clear extra filters')}</Button>
        </div>}
      </div>
      {error && <p role="alert">{error} <Button className="clean-control rounded-lg" type="button" variant="secondary" onClick={refresh}>{t("重试", 'Retry')}</Button></p>}
      {!loading && count === 0 && <Card><CardContent>{t("没有匹配资料。可清除筛选或前往发现收藏视频。", 'No matches. Clear filters or bookmark a video in Discover.')}</CardContent></Card>}
      <VirtualLibraryGrid grid={grid} tuning={tuning} reduced={limitMotion || !active} jumpTo={jumpTo}
        disabled={blocked}
        onDrop={ids => { if (!blocked) reorder(filters.folder, ids); }}
        cells={gallery} />
    </section>
    <AnimatePresence initial={false}>{dialog && <CleanDialog title={dialog.kind === 'edit' ? t('编辑资料', 'Edit details') : dialog.kind === 'folder' ? (dialog.folder ? t('编辑收藏夹', 'Edit folder') : t('新建收藏夹', 'New folder')) : t('确认移除', 'Confirm removal')} compact={dialog.kind === 'folder' || dialog.kind === 'delete' || dialog.kind === 'delete-folder'} busy={busy} onClose={() => setDialog(null)}>
      {activeDialogError && <p role="alert">{localizedMessage(activeDialogError)}</p>}
      {dialog.kind === 'edit' && <form className="grid gap-4" onSubmit={event => { event.preventDefault(); void updateItem(dialog.item.id, () => api.updateBookmark(dialog.item.id, { ...draft, title: draft.title.trim(), tags: normalizedTags(draft.tags) }), () => setDialog(null)); }}>
        <label className="clean-field">{t("标题", 'Title')}<input className="clean-editor-input" value={draft.title} required maxLength={500} disabled={busy} onChange={event => setDraft(current => ({ ...current, title: event.target.value }))} /></label>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-2">
            <Button type="button" variant="outline" className="clean-control rounded-lg" disabled={busy} aria-describedby="clean-resolve-hint" onClick={() => resolve(dialog.item)}>{t("补全信息", 'Get metadata')}</Button>
            <span role="status" className="text-xs text-muted-foreground">{editResolve === 'pending' ? t('正在补全…', 'Fetching…') : editResolve === 'done' ? t('元数据已补全', 'Metadata updated') : ''}</span>
          </div>
          <p id="clean-resolve-hint" className="m-0 text-xs leading-relaxed text-muted-foreground">{t("仅更新视频元数据。", 'Only video metadata will change.')}</p>
        </div>
        <FolderChoice neutral inDialog folders={folders} value={draft.folder_id} disabled={busy} onChange={folder_id => setDraft(current => ({ ...current, folder_id }))} />
        <TagsEditor value={draft.tags} suggestions={tags} disabled={busy} onChange={tags => setDraft(current => ({ ...current, tags }))} />
        <label className="clean-field">{t("研究笔记", 'Research notes')}<textarea className="clean-editor-input resize-y" rows={4} maxLength={20000} value={draft.notes} disabled={busy} onChange={event => setDraft(current => ({ ...current, notes: event.target.value }))} /></label>
        <DialogFormActions label={t("保存修改", 'Save changes')} busy={busy} loading={busy && editResolve !== 'pending'} valid={Boolean(draft.title.trim())} onCancel={() => setDialog(null)} />
      </form>}
      {dialog.kind === 'folder' && <form className="grid gap-4" onSubmit={event => { event.preventDefault(); const payload = { ...folderDraft, name: folderDraft.name.trim() }; void mutate(() => dialog.folder ? api.updateFolder(dialog.folder.id, payload) : api.createFolder(payload), true); }}>
        <label className="clean-field">{t("名称", 'Name')}<input className="clean-editor-input" value={folderDraft.name} required maxLength={80} disabled={busy} onChange={event => setFolderDraft(current => ({ ...current, name: event.target.value }))} /></label>
        <FolderAppearance draft={folderDraft} disabled={busy} onChange={patch => setFolderDraft(current => ({ ...current, ...patch }))} />
        <DialogFormActions label={t("保存收藏夹", 'Save folder')} busy={busy} valid={Boolean(folderDraft.name.trim())} onCancel={() => setDialog(null)} />
      </form>}
      {dialog.kind === 'delete' && <>
        <div className="grid gap-2 text-sm text-muted-foreground">
          <p className="m-0 break-all">{t("确定移除「", 'Remove the bookmark for “')}<strong className="font-bold text-primary">{dialog.item.title}</strong>{t("」的收藏吗？", '”?')}</p>
          {removalMessage(dialog.usage)}
        </div>
        {dialog.usage.video && <div className="grid gap-2 text-sm">
          <label className="flex cursor-pointer items-center gap-2">
            <Checkbox.Root className="inline-flex size-4 shrink-0 items-center justify-center rounded border border-current p-0 text-destructive"
              checked={dialog.removeFile} disabled={busy} onCheckedChange={checked => setDialog({ ...dialog, removeFile: checked === true })}>
              <Checkbox.Indicator className="flex items-center justify-center"><Check size={14} /></Checkbox.Indicator>
            </Checkbox.Root>
            <strong className="text-destructive">{t("同时删除本地视频文件", 'Also delete the local video')}</strong>
            <strong className="font-bold text-primary">{storageSize(dialog.usage.video.bytes)}</strong>
          </label>
          <p className="clean-selectable m-0 break-all text-xs text-muted-foreground">{dialog.usage.video.path}</p>
          {dialog.removeFile && <p className="m-0 text-xs text-destructive">{t("优先移至系统回收站，部分磁盘可能会永久删除文件。", 'Files go to the Recycle Bin when possible. Some drives delete files permanently.')}</p>}
        </div>}
        <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
          <Button className="clean-control rounded-lg" type="button" variant="outline" disabled={busy} onClick={() => setDialog(null)}>{t("取消", 'Cancel')}</Button>
          <Button className="clean-danger-btn rounded-lg px-4" type="button" variant="destructive" disabled={busy} onClick={() => void mutate(() => api.deleteBookmark(dialog.item.id, dialog.removeFile ? dialog.usage.video?.token : undefined), true)}>{t("确认移除收藏", 'Remove bookmark')}</Button>
        </footer>
      </>}
      {dialog.kind === 'delete-folder' && <>
        <p className="m-0 text-sm text-muted-foreground">{t("确定删除「", 'Delete “')}{dialog.folder.name}{t("」吗？其中资料会完整保留并移至未分类。", '”? Its bookmarks will move to Unfiled.')}</p>
        <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
          <Button className="clean-control rounded-lg" type="button" variant="outline" disabled={busy} onClick={() => setDialog(null)}>{t("取消", 'Cancel')}</Button>
          <Button className="clean-danger-btn rounded-lg px-4" type="button" variant="destructive" disabled={busy} onClick={() => void mutate(async () => { await api.deleteFolder(dialog.folder.id); if (filters.folder === String(dialog.folder.id)) filter({ folder: 'all' }); }, true)}>{t("确认删除收藏夹", 'Delete folder')}</Button>
        </footer>
      </>}
    </CleanDialog>}</AnimatePresence>
  </section>;
}
