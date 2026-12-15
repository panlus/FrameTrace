import { taskForUrl } from '../taskPresentation';
import { Choice } from '../components/HaloControls';
import { Action } from '../components/HaloControls';
import { HaloCard } from '../components/ui/halo-card';
import { HaloInput } from '../components/ui/halo-input';
import { HaloTextarea } from '../components/ui/halo-input';
import { HaloSegmented } from '../components/ui/halo-segmented';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { api, errorMessage, isAbort } from '../api';
import { reportForVideo } from '../demoReports';
import { sortBookmarks, type LibrarySort } from '../librarySort';
import type { OpenDownload, DownloadOptions, Bookmark, DownloadTask, Folder, FolderColor, FolderIcon, Notify, SettingsResponse, Source, TagCatalog, VideoItem } from '../types';
import { Icon } from '../components/Icon';
import { Modal } from '../components/Modal';
import { FolderPicker } from '../components/FolderPicker';
import { TagInput } from '../components/TagInput';
import { VideoCard } from '../components/VideoCard';
import { SearchBox } from '../components/SearchBox';
import { folderColors as colors, folderIcons as icons, folderColor, folderIcon } from '../folderPalette';
import { refreshDraftTitle } from '../metadata';
import '../library.css';

type DialogState = { kind: 'edit' | 'remove'; item: Bookmark } | { kind: 'folder'; folder?: Folder } | { kind: 'remove-folder'; folder: Folder };
const providers: [Source | 'all', string][] = [['all', '全部平台'], ['youtube', 'YouTube'], ['bilibili', 'Bilibili'], ['vimeo', 'Vimeo'], ['instagram', 'Instagram'], ['tiktok', 'TikTok'], ['x', 'X / Twitter'], ['pinterest', 'Pinterest'], ['reddit', 'Reddit'], ['douyin', '抖音'], ['xiaohongshu', '小红书']];

export function Library({ revision, onChanged, notify, onAnalyze, tasks, onDownload, onOpenDownload, settings }: {
  revision: number; onChanged: () => void; notify: Notify; onAnalyze: (item: VideoItem) => void;
  onOpenDownload?: OpenDownload; tasks: DownloadTask[]; onDownload: (item: VideoItem, options?: DownloadOptions) => Promise<void>; settings: SettingsResponse | null;
}) {
  const [items, setItems] = useState<Bookmark[]>([]);
  const [folders, setFolders] = useState<Folder[]>([]);
  const [catalog, setCatalog] = useState<TagCatalog>({ tags: [] });
  const [total, setTotal] = useState(0);
  const [unclassified, setUnclassified] = useState(0);
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [source, setSource] = useState<Source | 'all'>('all');
  const [folder, setFolder] = useState('all');
  const [tag, setTag] = useState('');
  const [reload, setReload] = useState(0);
  const [sort, setSort] = useState<LibrarySort>('newest');
  const [loading, setLoading] = useState(true);
  const [hasLoaded, setHasLoaded] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [resolvingId, setResolvingId] = useState<number | null>(null);
  const [dialog, setDialog] = useState<DialogState | null>(null);
  const [dialogError, setDialogError] = useState('');
  const [edit, setEdit] = useState({ title: '', notes: '', tags: [] as string[], folder_id: null as number | null });
  const [folderEdit, setFolderEdit] = useState<{ name: string; color: FolderColor; icon: FolderIcon }>({ name: '', color: 'blue', icon: 'folder' });
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError('');
    Promise.all([api.library({ q: search, source, folder, tag }, controller.signal), api.folders(controller.signal), api.tags(controller.signal)])
      .then(([result, folderResult, tagResult]) => {
        if (controller.signal.aborted) return;
        setItems(result.items); setTotal(result.total); setFolders(folderResult.items);
        setUnclassified(folderResult.unclassified); setCatalog(tagResult);
        setHasLoaded(true);
      })
      .catch(reason => { if (!controller.signal.aborted && !isAbort(reason)) setError(errorMessage(reason)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [revision, reload, search, source, folder, tag]);

  // The shared revision already refreshes this view; avoid a second invalidation.
  const changed = () => { onChanged(); };
  const open = (value: DialogState) => {
    setDialogError(''); setDialog(value);
    if (value.kind === 'edit') setEdit({ title: value.item.title, notes: value.item.notes, tags: [...value.item.tags], folder_id: value.item.folder_id });
    if (value.kind === 'folder') setFolderEdit(value.folder ? { name: value.folder.name, color: folderColor(value.folder.color), icon: folderIcon(value.folder.icon) } : { name: '', color: 'blue', icon: 'folder' });
  };
  const mutate = async (action: () => Promise<unknown>, message: string, close = false) => {
    if (busy) return;
    setBusy(true); setDialogError('');
    try {
      await action();
      if (!mounted.current) return;
      if (close) setDialog(null);
      changed(); notify(message, 'success');
    } catch (reason) {
      if (!mounted.current) return;
      if (close) setDialogError(errorMessage(reason));
      notify(errorMessage(reason), 'error');
    } finally { if (mounted.current) setBusy(false); }
  };
  const reparse = async (item: Bookmark) => {
    if (busy) return;
    setBusy(true); setResolvingId(item.id); setDialogError('');
    try {
      const { item: refreshed } = await api.resolveBookmark(item.id);
      if (!mounted.current) return;
      setItems(values => values.map(value => value.id === refreshed.id ? refreshed : value));
      if (dialog?.kind === 'edit' && dialog.item.id === refreshed.id) {
        setEdit(draft => refreshDraftTitle(draft, dialog.item.title, refreshed.title));
        setDialog({ kind: 'edit', item: refreshed });
      }
      changed(); notify('元数据已补全；笔记、标签与收藏夹已保留。', 'success');
    } catch (reason) {
      if (!mounted.current) return;
      setDialogError(errorMessage(reason)); notify(errorMessage(reason), 'error');
    } finally { if (mounted.current) { setBusy(false); setResolvingId(null); } }
  };
  const submitEdit = (event: FormEvent) => {
    event.preventDefault();
    if (dialog?.kind === 'edit') void mutate(() => api.updateBookmark(dialog.item.id, { ...edit, title: edit.title.trim() }), '资料已更新。', true);
  };
  const submitFolder = (event: FormEvent) => {
    event.preventDefault();
    if (dialog?.kind !== 'folder') return;
    const payload = { ...folderEdit, name: folderEdit.name.trim() };
    void mutate(() => dialog.folder ? api.updateFolder(dialog.folder.id, payload) : api.createFolder(payload), dialog.folder ? '收藏夹已更新。' : '收藏夹已创建。', true);
  };
  const deleteFolder = () => {
    if (dialog?.kind !== 'remove-folder') return;
    const deleting = dialog.folder;
    void mutate(async () => { await api.deleteFolder(deleting.id); if (mounted.current && folder === String(deleting.id)) setFolder('all'); }, '收藏夹已删除，其中的资料已移至未分类。', true);
  };
  const clearFilters = () => { setQuery(''); setSearch(''); setSource('all'); setFolder('all'); setTag(''); };
  const activeFolder = folders.find(item => String(item.id) === folder);
  const gallery = sortBookmarks(items, sort);
  const taskFor = (url: string) => taskForUrl(tasks, url);

  return <section className="ft-library-view">
    <header className="page-intro"><p className="eyebrow">YOUR CREATIVE ARCHIVE</p><h1>我的资料库<span className="accent">.</span></h1><p>从一次收藏开始，建立自己的影像语言。搜索标题、笔记、作者与标签。</p></header>
    <SearchBox value={query} onChange={setQuery} onSubmit={() => setSearch(query.trim())} label="搜索资料" placeholder="搜索标题、笔记、标签…" allowEmpty busy={loading} glow={settings?.settings.glow_enabled ?? false} reducedMotion={settings?.settings.reduced_motion ?? true} />
    <div className="ft-source-scroll" role="group" aria-label="平台筛选"><HaloSegmented value={source} items={providers.map(([value,label]) => ({value,label}))} onValueChange={value => { const provider = providers.find(([id]) => id === value); if (provider) setSource(provider[0]); }} /></div>
    <div className="ft-library-layout">
      <div className="ft-library-results" aria-busy={loading}>
        <div className="ft-results-heading"><div><h2>{activeFolder?.name ?? (folder === 'unclassified' ? '未分类' : '全部资料')}</h2><span className="muted" role="status">{hasLoaded ? `${items.length} 条匹配 · ${total} 条真实收藏${loading ? ' · 更新中…' : ''}` : '读取中…'}</span></div><Action type="button" className="text-button" disabled={loading} onClick={() => setReload(value => value + 1)}><Icon name="refresh" />刷新</Action></div>
        <div className="ft-library-toolbar"><label className="ft-library-sort">排序<Choice label="排序" value={sort} onValueChange={value => setSort(value as LibrarySort)} options={[{value:'newest',label:'最近添加'},{value:'oldest',label:'最早添加'}]} /></label></div>
        {(search || tag || source !== 'all' || folder !== 'all') && <div className="ft-active-filters">{search && <span>搜索：{search}</span>}{tag && <Action type="button" onClick={() => setTag('')}>标签：{tag} ×</Action>}<Action type="button" className="text-button" onClick={clearFilters}>清除全部筛选</Action></div>}
        {error && <div className="ft-notice error" role="alert"><span>资料读取失败：{error}{hasLoaded ? '。保留上次读取的资料。' : ''}</span><Action type="button" onClick={() => setReload(value => value + 1)}>重新读取</Action></div>}
        {/* A background refresh keeps the shared grid and stable real-card keys mounted. */}
        {!hasLoaded ? loading && <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><div className="ft-state" role="status"><Icon name="layers" /><p>正在读取本地资料库…</p></div></HaloCard> : <>
          {items.length === 0 && <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><div className="ft-state"><Icon name="bookmark" /><h3>{total ? '没有匹配的资料' : '让灵感有迹可循'}</h3><p>{total ? '试试其他关键词、标签或收藏夹。' : '前往发现粘贴视频链接，开始你的第一次收藏。'}</p>{total > 0 && <Action type="button" onClick={clearFilters}>清除筛选</Action>}</div></HaloCard>}
          {gallery.length > 0 && <div className="ft-video-grid">{gallery.map(item => {
            return <VideoCard key={item.id} item={item} folders={folders} task={taskFor(item.url)} busy={busy} reportDemo={Boolean(reportForVideo(item))}
              onReparse={() => { void reparse(item); }} reparsing={resolvingId === item.id}
              onEdit={() => open({ kind: 'edit', item })} onDelete={() => open({ kind: 'remove', item })} onTag={setTag}
              onFolderChange={id => { void mutate(() => api.updateBookmark(item.id, { folder_id: id }), '收藏夹已更新。'); }}
              onOpenDownload={onOpenDownload} onDownload={options => { void onDownload(item, options); }} onAnalyze={() => onAnalyze(item)} />;
          })}</div>}
        </>}
      </div>
      <aside className="ft-library-rail" aria-label="资料库索引">
        <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><section className="ft-folder-panel" aria-label="收藏夹管理">
        <header><h2>收藏夹</h2><Action type="button" className="icon-button ft-primary-glow" title="新建收藏夹" aria-label="新建收藏夹" onClick={() => open({ kind: 'folder' })}><Icon name="plus" /></Action></header>
        <Action type="button" className={`ft-folder-filter ${folder === 'all' ? 'active' : ''}`} aria-pressed={folder === 'all'} onClick={() => setFolder('all')}><Icon name="layers" /><span>全部资料</span><small>{total}</small></Action>
        <Action type="button" className={`ft-folder-filter ${folder === 'unclassified' ? 'active' : ''}`} aria-pressed={folder === 'unclassified'} onClick={() => setFolder('unclassified')}><Icon name="folder" /><span>未分类</span><small>{unclassified}</small></Action>
        <div className="ft-folder-list">{folders.map(item => <div key={item.id} className={`ft-folder-entry folder-color-${folderColor(item.color)} ${folder === String(item.id) ? 'active' : ''}`}>
          <Action type="button" className="ft-folder-filter" title={item.name} aria-pressed={folder === String(item.id)} onClick={() => setFolder(String(item.id))}><Icon name={folderIcon(item.icon)} /><span>{item.name}</span><small>{item.count ?? 0}</small></Action>
          <div className="ft-folder-tools"><Action type="button" disabled={busy} aria-label={`编辑收藏夹 ${item.name}`} onClick={() => open({ kind: 'folder', folder: item })}><Icon name="edit" /></Action><Action type="button" disabled={busy} aria-label={`删除收藏夹 ${item.name}`} onClick={() => open({ kind: 'remove-folder', folder: item })}><Icon name="trash" /></Action></div>
        </div>)}</div>
        </section></HaloCard>
        <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><section className="ft-sidebar-tags" aria-label="标签索引"><h2>标签索引</h2><p>点击标签筛选当前收藏夹；切换“全部资料”可筛选整个资料库。</p>
          <div>{catalog.tags.filter(item => item.count > 0).map(item => <Action type="button" key={item.name} className={`ft-tag ${tag === item.name ? 'active' : ''}`} aria-pressed={tag === item.name} onClick={() => setTag(tag === item.name ? '' : item.name)}>{item.name} <small>{item.count}</small></Action>)}</div>
        </section></HaloCard>
      </aside>
    </div>
    {dialog && <Modal title={dialog.kind === 'edit' ? '编辑资料' : dialog.kind === 'remove' ? '移除收藏' : dialog.kind === 'remove-folder' ? '删除收藏夹' : dialog.kind === 'folder' && dialog.folder ? '编辑收藏夹' : '新建收藏夹'} onClose={() => setDialog(null)} busy={busy}>
      {dialogError && <p className="ft-error" role="alert">{dialogError}</p>}
      {dialog.kind === 'edit' && <form onSubmit={submitEdit} className="ft-editor-form">
        <div className="ft-editor-metadata"><Action type="button" className="ft-reparse-button" disabled={busy} aria-busy={resolvingId === dialog.item.id} onClick={() => { void reparse(dialog.item); }}><Icon name="refresh" />{resolvingId === dialog.item.id ? '正在解析…' : '补全信息'}<small>仅元数据</small></Action><p className="field-hint">从已收藏的原链接重新获取标题、作者、封面和日期；保留研究笔记与未保存的编辑。</p>{dialog.item.verified && dialog.item.published_at && <time dateTime={dialog.item.published_at}>{dialog.item.published_at}</time>}{dialog.item.verified && dialog.item.description_snippet && <p className="ft-editor-description">{dialog.item.description_snippet}</p>}</div>
        <label htmlFor="bookmark-title">标题</label><HaloInput id="bookmark-title" value={edit.title} maxLength={500} required disabled={busy} autoFocus onChange={event => setEdit(value => ({ ...value, title: event.target.value }))} />
        <FolderPicker folders={folders} value={edit.folder_id} onChange={id => setEdit(value => ({ ...value, folder_id: id }))} disabled={busy} />
        <TagInput value={edit.tags} onChange={tags => setEdit(value => ({ ...value, tags }))} suggestions={catalog.tags} disabled={busy} />
        <label htmlFor="bookmark-notes">研究笔记 <small>{edit.notes.length}/20000</small></label><HaloTextarea id="bookmark-notes" rows={8} value={edit.notes} maxLength={20000} disabled={busy} placeholder="记录构图、剪辑、色彩与声音的观察…" onChange={event => setEdit(value => ({ ...value, notes: event.target.value }))} />
        <footer><Action type="button" onClick={() => setDialog(null)} disabled={busy}>取消</Action><Action type="submit" className="primary" disabled={busy || !edit.title.trim()}>{resolvingId ? '解析中…' : busy ? '保存中…' : '保存修改'}</Action></footer>
      </form>}
      {dialog.kind === 'folder' && <form onSubmit={submitFolder} className="ft-editor-form">
        <label htmlFor="folder-name">收藏夹名称</label><HaloInput id="folder-name" autoFocus required maxLength={80} value={folderEdit.name} disabled={busy} onChange={event => setFolderEdit(value => ({ ...value, name: event.target.value }))} />
        <div className="ft-folder-form-options">
          <fieldset disabled={busy}><legend>颜色</legend><div className="ft-folder-swatches">{colors.map(([value, label]) => <label key={value} className={`ft-folder-swatch folder-color-${value}`} title={label}>
            <input type="radio" name="folder-color" value={value} checked={folderEdit.color === value} onChange={() => setFolderEdit(current => ({ ...current, color: value }))} aria-label={label} /><span aria-hidden="true">{folderEdit.color === value && <Icon name="check" />}</span>
          </label>)}</div></fieldset>
          <fieldset disabled={busy}><legend>图标</legend><div className="ft-folder-icons">{icons.map(([value, label]) => <label key={value} className="ft-folder-icon-choice" title={label}>
            <input type="radio" name="folder-icon" value={value} checked={folderEdit.icon === value} onChange={() => setFolderEdit(current => ({ ...current, icon: value }))} aria-label={label} /><span aria-hidden="true"><Icon name={value} /></span>
          </label>)}</div></fieldset>
        </div>
        <div className={`ft-folder-preview folder-color-${folderEdit.color}`}><Icon name={folderEdit.icon} />{folderEdit.name || '收藏夹预览'}</div>
        <footer><Action type="button" disabled={busy} onClick={() => setDialog(null)}>取消</Action><Action type="submit" className="primary" disabled={busy || !folderEdit.name.trim()}>{busy ? '保存中…' : '保存收藏夹'}</Action></footer>
      </form>}
      {dialog.kind === 'remove' && <><p>从资料库移除“{dialog.item.title}”？已下载的文件不会删除。</p><div className="ft-dialog-actions"><Action type="button" disabled={busy} onClick={() => setDialog(null)}>保留收藏</Action><Action type="button" className="danger-button" disabled={busy} onClick={() => { void mutate(() => api.deleteBookmark(dialog.item.id), '收藏已移除。', true); }}>{busy ? '移除中…' : '移除收藏'}</Action></div></>}
      {dialog.kind === 'remove-folder' && <><p>删除“{dialog.folder.name}”？其中的 {dialog.folder.count ?? 0} 条资料将保留并移至未分类。</p><div className="ft-dialog-actions"><Action type="button" disabled={busy} onClick={() => setDialog(null)}>保留收藏夹</Action><Action type="button" className="danger-button" disabled={busy} onClick={deleteFolder}>{busy ? '删除中…' : '删除收藏夹'}</Action></div></>}
    </Modal>}
  </section>;
}
