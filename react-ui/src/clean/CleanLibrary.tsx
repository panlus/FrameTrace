import { AnimatePresence, motion } from 'motion/react';
import { Checkbox } from 'radix-ui';
import { storageSize } from './storageSize';
import { Check, Pencil, Trash2, FolderPlus, ChevronDown } from 'lucide-react';
import { FolderAppearance, FolderIdentity } from './FolderIdentity';
import { taskForUrl } from '../taskPresentation';
import { useImperativeHandle, type Ref, useLayoutEffect, useRef, useState } from 'react';
import { ApiError, api, errorMessage } from '../api';
import { Button } from '../components/ui/button';
import { Card, CardContent } from '../components/ui/card';
import { sortBookmarks, type LibrarySort } from '../librarySort';
import { refreshDraftTitle } from '../metadata';
import { folderColor, folderIcon } from '../folderPalette';
import type { StorageUsage, Bookmark, DownloadTask, Folder, FolderColor, FolderIcon, Notify } from '../types';
import { CleanCard, type CardActions } from './CleanCard';
import { BeamHover, HaloButton, SearchField, SegmentedStrip, Choice, FolderChoice, CleanDialog, DialogFormActions, normalizedTags, providers, TagChip, TagsEditor } from './CleanControls';
import { matchesFilters, restoreFilterContext, type Filters } from './filtering';

type Dialog = { kind: 'edit'; item: Bookmark } | { kind: 'delete'; item: Bookmark; usage: StorageUsage; removeFile: boolean } | { kind: 'folder'; folder?: Folder } | { kind: 'delete-folder'; folder: Folder };

function removalMessage({ reports, images, cache_bytes }: StorageUsage) {
  return <>
    {reports > 0 && <p className="m-0">保留 <strong className="font-bold text-primary">{reports} 份研究报告</strong>{images > 0 && <>和 <strong className="font-bold text-primary">{images} 张配图</strong>（含封面）</>}。</p>}
    {cache_bytes > 0 && <p className="m-0">清理约 <strong className="font-bold text-primary">{storageSize(cache_bytes)}</strong> 冗余分析缓存。</p>}
  </>;
}

export function CleanLibrary({ ref, items, folders, tags: catalogTags, tasks, actions, changed, replaceItem, onOpenReport, notify, loading, error }: {
  ref?: Ref<{ openBookmark: (item: Bookmark) => void; focusBookmark: (bookmarkId: number) => void }>;
  items: Bookmark[]; folders: Folder[]; tags: string[]; tasks: DownloadTask[]; actions: CardActions;
  changed: () => void; replaceItem: (item: Bookmark) => void; onOpenReport?: (reportId: string) => void; notify: Notify; loading: boolean; error: string;
}) {
  const [filters, setFilters] = useState<Filters>({ source: 'all', folder: 'all', tag: '', query: '' });
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [manageOpen, setManageOpen] = useState(false);
  const [query, setQuery] = useState(''); const [sort, setSort] = useState<LibrarySort>('newest');
  const results = useRef<HTMLElement>(null); const scroll = useRef<number | null>(null);
  const grid = useRef<HTMLDivElement>(null);
  const [pendingIds, setPendingIds] = useState<number[]>([]);
  const [highlightedId, setHighlightedId] = useState<number | null>(null);
  const pendingLocate = useRef<number | null>(null);
  const highlightTimer = useRef<number | null>(null);
  const movedCard = useRef<number | null>(null);
  const [dialog, setDialog] = useState<Dialog | null>(null); const [dialogBusy, setBusy] = useState(false); const lock = useRef(false);
  const [dialogError, setDialogError] = useState('');
  const [editResolve, setEditResolve] = useState<'idle' | 'pending' | 'done'>('idle');
  const [draft, setDraft] = useState({ title: '', notes: '', tags: [] as string[], folder_id: null as number | null });
  const [folderDraft, setFolderDraft] = useState({ name: '', color: 'blue' as FolderColor, icon: 'folder' as FolderIcon });
  // Preserve the intrinsic row height across a filtered reflow at this width.
  // New or longer content can still grow the tracks.
  function retainRowHeight(next: Filters) {
    const node = grid.current;
    if (!node) return;
    if (next.source === 'all' && next.folder === 'all' && !next.tag && !next.query) {
      delete node.dataset.rowMin;
      return;
    }
    const card = node.querySelector<HTMLElement>('[data-clean-card]:not([hidden])');
    if (card) node.dataset.rowMin = String(card.getBoundingClientRect().height);
  }
  useLayoutEffect(() => {
    const node = grid.current;
    if (!node) return;
    let width = node.clientWidth;
    const resize = new ResizeObserver(() => {
      if (node.clientWidth === width) return;
      width = node.clientWidth;
      delete node.dataset.rowMin;
    });
    resize.observe(node);
    return () => resize.disconnect();
  }, []);
  function filter(patch: Partial<Filters>) {
    if (Object.entries(patch).every(([key, value]) => filters[key as keyof Filters] === value)) return;
    retainRowHeight({ ...filters, ...patch });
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
    if (!origin || (document.activeElement !== document.body && !origin.contains(document.activeElement))) return;
    if (!origin.hidden) {
      // Base UI commits the trigger's enabled state after the parent layout effect.
      const frame = requestAnimationFrame(() => {
        if (origin.isConnected && !origin.hidden && document.activeElement === document.body) {
          origin.querySelector<HTMLButtonElement>('button[aria-label="收藏夹"]:not(:disabled)')?.focus({ preventScroll: true });
        }
      });
      return () => cancelAnimationFrame(frame);
    }
    const folderButton = '[data-clean-card]:not([hidden]) button[aria-label="收藏夹"]:not(:disabled)';
    const adjacent = list.querySelector<HTMLButtonElement>(`${selector} ~ ${folderButton}`)
      ?? Array.from(list.querySelectorAll<HTMLButtonElement>(folderButton)).at(-1);
    (adjacent ?? list).focus({ preventScroll: true });
  }, [items, pendingIds]);
  function scrollToCard(bookmarkId: number) {
    const node = grid.current?.querySelector<HTMLElement>(`[data-clean-card="${bookmarkId}"]`);
    if (!node || node.hidden || !node.offsetWidth) return false;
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
      const warning = result && typeof result === 'object' && 'warnings' in result && Array.isArray(result.warnings)
        ? result.warnings.join(' ') : '';
      if (warning) notify(warning, 'error');
      else notify(dialog?.kind === 'delete' ? '已移除收藏。' : '已保存。', 'success');
    }
    catch (reason) { setDialogError(errorMessage(reason)); notify(errorMessage(reason), 'error'); }
    finally { lock.current = false; setBusy(false); }
  }
  const locks = useRef(new Set<number>());
  const [cardErrors, setCardErrors] = useState<Record<number, string>>({});
  const busy = dialogBusy || Boolean(dialog?.kind === 'edit' && pendingIds.includes(dialog.item.id));
  const usedTags = new Set(items.flatMap(item => item.tags));
  const tags = [...new Set([...catalogTags.filter(tag => usedTags.has(tag)), ...usedTags])];
  async function updateItem<T extends { item: Bookmark }>(id: number, action: () => Promise<T>, after?: (item: Bookmark, response: T) => void, announceSuccess = true, retryResolve?: () => void) {
    if (locks.current.has(id)) return;
    locks.current.add(id);
    setPendingIds([...locks.current]);
    setCardErrors(current => ({ ...current, [id]: '' }));
    try {
      const response = await action();
      const { item } = response;
      replaceItem(item);
      after?.(item, response);
      if (announceSuccess) notify('已保存。', 'success');
    } catch (reason) {
      const message = errorMessage(reason);
      setCardErrors(current => ({ ...current, [id]: message }));
      const failed = items.find(item => item.id === id);
      if (failed && retryResolve && reason instanceof ApiError) {
        actions.platformHelp?.({ source: failed.source, url: failed.url, code: reason.code, operation: '解析', retry: retryResolve });
      }
      notify(message, 'error');
    } finally {
      locks.current.delete(id);
      setPendingIds([...locks.current]);
    }
  }
  function resolve(item: Bookmark) {
    const inEditor = dialog?.kind === 'edit' && dialog.item.id === item.id;
    if (locks.current.has(item.id)) return;
    if (inEditor) setEditResolve('pending');
    void updateItem(item.id, () => api.resolveBookmark(item.id), updated => {
      if (inEditor) {
        setDraft(current => refreshDraftTitle(current, dialog.item.title, updated.title));
        setDialog({ kind: 'edit', item: updated });
        setEditResolve('done');
      }
    }, !inEditor, () => resolve(item)).finally(() => {
      if (inEditor) setEditResolve(current => current === 'pending' ? 'idle' : current);
    });
  }
  const gallery = sortBookmarks(items, sort);
  const count = items.filter(item => matchesFilters(item, filters)).length;
  return <section className="clean-page" aria-label="资料库">
    <header className="clean-page-head"><div className="clean-heading"><h1>资料库</h1></div></header>
    <div className="clean-tool-panel clean-library-filters">
    <div className="clean-library-workbench">
      <div className="clean-library-left">
        <motion.form layout layoutRoot className="clean-library-search-row" onSubmit={event => { event.preventDefault(); filter({ query: query.trim() }); }}>
          <SearchField shellClassName="min-w-0 flex-1" aria-label="搜索资料" placeholder="搜索标题、作者、笔记或标签" title="按标题、作者、笔记或标签搜索" value={query} onChange={event => setQuery(event.target.value)} onClear={() => { setQuery(''); filter({ query: '' }); }} />
          <BeamHover><Button className="clean-control rounded-lg px-4" type="submit" variant="secondary">搜索</Button></BeamHover>
          <BeamHover><Button className="clean-control rounded-lg px-3.5" type="button" variant="outline" onClick={changed}>刷新</Button></BeamHover>
        </motion.form>
        <div className="min-w-0 max-w-full overflow-x-auto"><SegmentedStrip ariaLabel="平台筛选" className="w-max max-w-none" items={[{ value: 'all', label: '全部平台' }, ...providers]} value={filters.source} onValueChange={source => filter({ source })} /></div>
      </div>
      <div className="clean-library-right">
        <div className="clean-library-right-top">
          <Button type="button" variant="outline" className="clean-control rounded-lg md:hidden" aria-expanded={filtersOpen} aria-controls="clean-library-filters" onClick={() => setFiltersOpen(open => !open)}>
            筛选 {filtersOpen ? '▴' : '▾'}
          </Button>
          <BeamHover><Button type="button" variant="outline" className="clean-control clean-manage-toggle rounded-lg px-3.5" aria-expanded={manageOpen} aria-controls="clean-library-management" onClick={() => setManageOpen(open => !open)}>
            <span>收藏夹与标签管理</span>
            <ChevronDown aria-hidden="true" size={14} className={manageOpen ? 'rotate-180' : undefined} />
          </Button></BeamHover>
          <HaloButton type="button" onClick={() => open({ kind: 'folder' })}><span className="flex items-center gap-1.5"><FolderPlus size={15} />新建收藏夹</span></HaloButton>
        </div>
        <div className={`${filtersOpen ? 'flex' : 'hidden'} clean-library-right-filters md:flex`} id="clean-library-filters">
          <div className="min-w-0"><Choice neutral identity compact label="分类筛选" value={filters.folder} options={[{ value: 'all', label: '全部收藏' }, { value: 'unclassified', label: '未分类' }, ...folders.map(folder => ({ value: String(folder.id), label: folder.name, folder }))]} onChange={folder => filter({ folder })} /></div>
          <div className="min-w-0"><Choice neutral compact label="标签筛选" value={filters.tag ? `tag:${filters.tag}` : 'all'} options={[{ value: 'all', label: '全部标签' }, ...tags.map(tag => ({ value: `tag:${tag}`, label: tag }))]} onChange={tag => filter({ tag: tag === 'all' ? '' : tag.slice(4) })} /></div>
          <div className="min-w-0"><Choice neutral compact label="排序" value={sort} options={[{ value: 'newest', label: '最近添加' }, { value: 'oldest', label: '最早添加' }]} onChange={value => setSort(value as LibrarySort)} /></div>
          <BeamHover><Button className="clean-control rounded-lg px-3" type="button" variant="outline" onClick={() => { setQuery(''); filter({ source: 'all', folder: 'all', tag: '', query: '' }); }}>清除筛选</Button></BeamHover>
          {filters.tag && <BeamHover><Button className="clean-control rounded-lg px-3" type="button" variant="outline" onClick={() => filter({ tag: '' })}>清除标签 ×</Button></BeamHover>}
        </div>
      </div>
    </div>
    {manageOpen && <div id="clean-library-management" className="clean-management-panel">
      {folders.length > 0 && <div className="grid gap-2">
        <span className="text-xs font-medium text-muted-foreground">收藏夹（点击即可筛选）</span>
        <div className="clean-folder-grid">
          {folders.map(folder => <div key={folder.id} className="clean-folder-row">
            <Button className="h-8 min-w-0 justify-start px-2" type="button" variant="ghost" onClick={() => filter({ folder: String(folder.id) })}>
              <FolderIdentity folder={folder} /><span className="ml-auto pl-2 text-xs text-muted-foreground tabular-nums">{items.filter(item => item.folder_id === folder.id).length}</span>
            </Button>
            <Button type="button" size="icon-sm" variant="ghost" className="h-8 w-8 rounded-md" aria-label={`编辑收藏夹：${folder.name}`} title="编辑收藏夹" onClick={() => open({ kind: 'folder', folder })}><Pencil size={14} /></Button>
            <Button type="button" size="icon-sm" variant="ghost" className="h-8 w-8 rounded-md text-destructive" aria-label={`删除收藏夹：${folder.name}`} title="删除收藏夹" onClick={() => open({ kind: 'delete-folder', folder })}><Trash2 size={14} /></Button>
          </div>)}
        </div>
      </div>}
      {tags.length > 0 && <div className="grid gap-2">
        <span className="text-xs font-medium text-muted-foreground">全部标签</span>
        <div className="flex flex-wrap gap-1.5">{tags.map(tag => <TagChip tag={tag} key={tag} selected={filters.tag === tag} onClick={() => filter({ tag: filters.tag === tag ? '' : tag })} />)}</div>
      </div>}
      {folders.length === 0 && tags.length === 0 && <p className="m-0 text-xs text-muted-foreground">暂无收藏夹或标签，可点击上方「新建收藏夹」。</p>}
    </div>}
    {!filtersOpen && <div className="flex flex-wrap gap-2 text-sm text-muted-foreground empty:hidden md:hidden">
      {filters.source !== 'all' && <span>{providers.find(item => item.value === filters.source)?.label}</span>}
      {filters.folder !== 'all' && <FolderIdentity folder={folders.find(item => String(item.id) === filters.folder)} fallback="未分类" />}
      {filters.tag && <TagChip tag={filters.tag} selected onClick={() => filter({ tag: '' })} />}
      {sort === 'oldest' && <span>最早添加</span>}
    </div>}
    </div>
    <section ref={results} tabIndex={-1} aria-label="资料结果" className="grid min-w-0 gap-2.5" aria-busy={loading}>
      <h2 className="sr-only">收藏视频列表</h2>
      <p className="clean-count" role="status">{loading ? '正在读取… · ' : ''}{count} 条匹配 / {items.length} 条收藏</p>
      {error && <p role="alert">{error} <Button className="clean-control rounded-lg" type="button" variant="secondary" onClick={changed}>重试</Button></p>}
      {!loading && count === 0 && <Card><CardContent>没有匹配资料。可清除筛选或前往发现收藏视频。</CardContent></Card>}
      <div ref={grid} className="grid min-w-0 items-stretch gap-4 clean-media-grid clean-library-grid">
        {/* Every loaded card stays mounted. Filtering only hides its outer DOM wrapper. */}
        {gallery.map(item => <div key={item.id} hidden={!matchesFilters(item, filters)} className={highlightedId === item.id ? 'clean-card-highlighted min-w-0' : 'min-w-0'} data-clean-card={item.id}>
          <CleanCard library item={item} folders={folders} actions={actions} busy={pendingIds.includes(item.id)} task={taskForUrl(tasks, item.url)} cardError={cardErrors[item.id]}
            onOpenReport={onOpenReport}
            onEdit={() => open({ kind: 'edit', item })} onResolve={() => resolve(item)}
            onDelete={() => void updateItem(item.id, () => api.removal(item.id), (fresh, { usage }) => open({ kind: 'delete', item: fresh, usage, removeFile: false }), false)}
            onFolder={folder_id => {
              retainRowHeight(filters);
              void updateItem(item.id, () => api.updateBookmark(item.id, { folder_id }), () => { movedCard.current = item.id; });
            }} onTag={tag => filter({ tag })} />
        </div>)}
      </div>
    </section>
    <AnimatePresence initial={false}>{dialog && <CleanDialog title={dialog.kind === 'edit' ? '编辑资料' : dialog.kind === 'folder' ? (dialog.folder ? '编辑收藏夹' : '新建收藏夹') : '确认移除'} compact={dialog.kind === 'folder' || dialog.kind === 'delete' || dialog.kind === 'delete-folder'} busy={busy} onClose={() => setDialog(null)}>
      {(dialogError || (dialog.kind === 'edit' && cardErrors[dialog.item.id])) && <p role="alert">{dialogError || (dialog.kind === 'edit' && cardErrors[dialog.item.id])}</p>}
      {dialog.kind === 'edit' && <form className="grid gap-4" onSubmit={event => { event.preventDefault(); void updateItem(dialog.item.id, () => api.updateBookmark(dialog.item.id, { ...draft, title: draft.title.trim(), tags: normalizedTags(draft.tags) }), () => setDialog(null)); }}>
        <label className="clean-field">标题<input className="clean-editor-input" value={draft.title} required maxLength={500} disabled={busy} onChange={event => setDraft(current => ({ ...current, title: event.target.value }))} /></label>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-2">
            <Button type="button" variant="outline" className="clean-control rounded-lg" disabled={busy} aria-describedby="clean-resolve-hint" onClick={() => resolve(dialog.item)}>补全信息</Button>
            <span role="status" className="text-xs text-muted-foreground">{editResolve === 'pending' ? '正在补全…' : editResolve === 'done' ? '元数据已补全' : ''}</span>
          </div>
          <p id="clean-resolve-hint" className="m-0 text-xs leading-relaxed text-muted-foreground">仅更新视频元数据。</p>
        </div>
        <FolderChoice neutral inDialog folders={folders} value={draft.folder_id} disabled={busy} onChange={folder_id => setDraft(current => ({ ...current, folder_id }))} />
        <TagsEditor value={draft.tags} suggestions={tags} disabled={busy} onChange={tags => setDraft(current => ({ ...current, tags }))} />
        <label className="clean-field">研究笔记<textarea className="clean-editor-input resize-y" rows={4} maxLength={20000} value={draft.notes} disabled={busy} onChange={event => setDraft(current => ({ ...current, notes: event.target.value }))} /></label>
        <DialogFormActions label="保存修改" busy={busy} loading={busy && editResolve !== 'pending'} valid={Boolean(draft.title.trim())} onCancel={() => setDialog(null)} />
      </form>}
      {dialog.kind === 'folder' && <form className="grid gap-4" onSubmit={event => { event.preventDefault(); const payload = { ...folderDraft, name: folderDraft.name.trim() }; void mutate(() => dialog.folder ? api.updateFolder(dialog.folder.id, payload) : api.createFolder(payload), true); }}>
        <label className="clean-field">名称<input className="clean-editor-input" value={folderDraft.name} required maxLength={80} disabled={busy} onChange={event => setFolderDraft(current => ({ ...current, name: event.target.value }))} /></label>
        <FolderAppearance draft={folderDraft} disabled={busy} onChange={patch => setFolderDraft(current => ({ ...current, ...patch }))} />
        <DialogFormActions label="保存收藏夹" busy={busy} valid={Boolean(folderDraft.name.trim())} onCancel={() => setDialog(null)} />
      </form>}
      {dialog.kind === 'delete' && <>
        <div className="grid gap-2 text-sm text-muted-foreground">
          <p className="m-0 break-all">确定移除「<strong className="font-bold text-primary">{dialog.item.title}</strong>」的收藏吗？</p>
          {removalMessage(dialog.usage)}
        </div>
        {dialog.usage.video && <div className="grid gap-2 text-sm">
          <label className="flex cursor-pointer items-center gap-2">
            <Checkbox.Root className="inline-flex size-4 shrink-0 items-center justify-center rounded border border-current p-0 text-destructive"
              checked={dialog.removeFile} disabled={busy} onCheckedChange={checked => setDialog({ ...dialog, removeFile: checked === true })}>
              <Checkbox.Indicator className="flex items-center justify-center"><Check size={14} /></Checkbox.Indicator>
            </Checkbox.Root>
            <strong className="text-destructive">同时删除本地视频文件</strong>
            <strong className="font-bold text-primary">{storageSize(dialog.usage.video.bytes)}</strong>
          </label>
          <p className="clean-selectable m-0 break-all text-xs text-muted-foreground">{dialog.usage.video.path}</p>
          {dialog.removeFile && <p className="m-0 text-xs text-destructive">优先移至系统回收站，部分磁盘可能会永久删除文件。</p>}
        </div>}
        <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
          <Button className="clean-control rounded-lg" type="button" variant="outline" disabled={busy} onClick={() => setDialog(null)}>取消</Button>
          <Button className="clean-danger-btn rounded-lg px-4" type="button" variant="destructive" disabled={busy} onClick={() => void mutate(() => api.deleteBookmark(dialog.item.id, dialog.removeFile ? dialog.usage.video?.token : undefined), true)}>确认移除收藏</Button>
        </footer>
      </>}
      {dialog.kind === 'delete-folder' && <>
        <p className="m-0 text-sm text-muted-foreground">确定删除「{dialog.folder.name}」吗？其中资料会完整保留并移至未分类。</p>
        <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
          <Button className="clean-control rounded-lg" type="button" variant="outline" disabled={busy} onClick={() => setDialog(null)}>取消</Button>
          <Button className="clean-danger-btn rounded-lg px-4" type="button" variant="destructive" disabled={busy} onClick={() => void mutate(async () => { await api.deleteFolder(dialog.folder.id); if (filters.folder === String(dialog.folder.id)) filter({ folder: 'all' }); }, true)}>确认删除收藏夹</Button>
        </footer>
      </>}
    </CleanDialog>}</AnimatePresence>
  </section>;
}
