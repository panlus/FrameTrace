import { VisualPreferences } from './components/HaloControls';
import { Action } from './components/HaloControls';
import { DownloadTaskRow } from './components/DownloadTaskRow';
import { isActiveTask, readDismissedTasks, dismissTask, isTaskHidden } from './taskPresentation';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api, errorMessage, isAbort } from './api';
import type { DownloadOptions, Bookmark, Folder, Health, Notify, SettingsResponse, VideoItem } from './types';
import { useDownloadTasks, useRoute } from './hooks';
import { AppShell } from './components/AppShell';
import { Toast, type ToastItem } from './components/Toast';
import { Icon } from './components/Icon';
import { Discover } from './views/Discover';
import { Library } from './views/Library';
import { Reports } from './views/Reports';
import { Settings } from './views/Settings';
import { reportForVideo } from './demoReports';

export function App() {
  const {view,report,navigate}=useRoute();
  const [health,setHealth]=useState<Health|null>(null);
  const [settings,setSettings]=useState<SettingsResponse|null>(null);
  const [bookmarks,setBookmarks]=useState<Bookmark[]>([]);
  const [folders,setFolders]=useState<Folder[]>([]);
  const [total,setTotal]=useState<number|null>(null);
  const [revision,setRevision]=useState(0);
  const [connectionError,setConnectionError]=useState('');
  const [toasts,setToasts]=useState<ToastItem[]>([]);
  const [showTasks,setShowTasks]=useState(false);
  const [dismissed,setDismissed]=useState(readDismissedTasks);
  const mounted=useRef(false);const sequence=useRef(0);
  const pendingDownloads=useRef(new Set<string>());
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  const notify:Notify=useCallback((message,kind='info')=>{if(mounted.current)setToasts(values=>[...values.slice(-3),{id:++sequence.current,message,kind}]);},[]);
  const changed=useCallback(()=>{if(mounted.current)setRevision(value=>value+1);},[]);
  const downloads=useDownloadTasks(changed);
  useEffect(()=>{
    const controller=new AbortController();
    Promise.all([api.health(controller.signal),api.library({},controller.signal),api.folders(controller.signal)])
      .then(([status,library,collections])=>{if(!controller.signal.aborted){setHealth(status);setBookmarks(library.items);setFolders(collections.items);setTotal(library.total);setConnectionError('');}})
      .catch(error=>{if(!controller.signal.aborted&&!isAbort(error)){setHealth(null);setConnectionError(errorMessage(error));}});
    return()=>controller.abort();
  },[revision]);
  useEffect(()=>{
    const controller=new AbortController();
    api.settings(controller.signal).then(value=>{if(!controller.signal.aborted)setSettings(value);}).catch(error=>{if(!controller.signal.aborted&&!isAbort(error))notify(errorMessage(error),'error');});
    return()=>controller.abort();
  },[notify]);
  useEffect(()=>{
    const root=document.documentElement;
    root.dataset.glow=settings?.settings.glow_enabled?'on':'off';
    root.dataset.reducedMotion=settings?.settings.reduced_motion?'on':'off';
    return()=>{delete root.dataset.glow;delete root.dataset.reducedMotion;};
  },[settings?.settings.glow_enabled,settings?.settings.reduced_motion]);
  const onDownload=async(item:VideoItem, options?:DownloadOptions)=>{
    if(pendingDownloads.current.has(item.url))return;
    pendingDownloads.current.add(item.url);
    try {
      const response=await api.download(item.url, options);
      if(mounted.current){downloads.refresh();setShowTasks(true);notify(response.task.message || '下载任务已提交；完成状态以后端确认为准。','info');}
    }catch(error){notify(errorMessage(error),'error');}
    finally{pendingDownloads.current.delete(item.url);}
  };
  const onOpenDownload = async (id: string, action: 'file' | 'folder') => {
    try { await api.openDownload(id, action); }
    catch (error) { notify(errorMessage(error), 'error'); }
  };
  const onAnalyze=(item:VideoItem)=>{
    const saved=bookmarks.find(bookmark=>bookmark.url===item.url);
    const demo=saved?reportForVideo(saved):undefined;
    if(demo){navigate('reports',demo.id);return;}
    // Existing endpoint returns 501. Never manufacture a successful report.
    void api.analyze(item.url).catch(error=>notify(errorMessage(error),'error'));
  };
  const visibleTasks=downloads.tasks.filter(task=>!isTaskHidden(task,dismissed));
  const running=downloads.tasks.filter(isActiveTask).length;
  return <VisualPreferences glow={settings?.settings.glow_enabled ?? false} reduced={settings?.settings.reduced_motion ?? true}>
    <AppShell view={view} onNavigate={next=>navigate(next)} total={total} health={health}>
      {connectionError&&<div className="ft-notice error" role="alert"><span>本地服务连接失败：{connectionError}</span><Action onClick={changed}>重新连接</Action></div>}
      {view==='discover'&&<Discover bookmarks={bookmarks} folders={folders} tasks={downloads.tasks} settings={settings} onChanged={changed} notify={notify} onDownload={onDownload} onOpenDownload={onOpenDownload} onAnalyze={onAnalyze}/>}
      {view==='library'&&<Library revision={revision} settings={settings} onChanged={changed} notify={notify} onAnalyze={onAnalyze} tasks={downloads.tasks} onDownload={onDownload} onOpenDownload={onOpenDownload}/>}
      {view==='reports'&&<Reports bookmarks={bookmarks} selected={report} onSelect={id=>navigate('reports',id)}/>}
      {view==='settings'&&<Settings settings={settings} onSaved={setSettings} notify={notify}/>}
    </AppShell>
    <div className="ft-download-panel">
      <Action className="ft-download-toggle" aria-expanded={showTasks} onClick={()=>setShowTasks(value=>!value)}><Icon name="download"/>下载任务 {running>0?`· ${running} 进行中`:`· ${visibleTasks.length}`}<Icon name="chevron"/></Action>
      {showTasks&&<section aria-label="下载任务列表"><div className="section-heading"><h2>下载任务</h2><Action className="icon-button" aria-label="关闭下载任务" onClick={()=>setShowTasks(false)}><Icon name="close"/></Action></div>
        {downloads.error&&<p role="alert">{downloads.error}<Action onClick={downloads.refresh}>重试</Action></p>}
        {!visibleTasks.length&&!downloads.error&&<p className="muted">还没有下载任务。</p>}
        <ul>{visibleTasks.map(task=><DownloadTaskRow key={task.id} task={task} bookmarks={bookmarks} onOpenDownload={onOpenDownload} onDismiss={()=>setDismissed(ids=>dismissTask(task,ids))}/>)}</ul>
      </section>}
    </div>
    <Toast items={toasts} onClose={id=>setToasts(values=>values.filter(item=>item.id!==id))}/>
  </VisualPreferences>;
}
