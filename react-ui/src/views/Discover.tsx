import { taskForUrl } from '../taskPresentation';
import { HaloCard } from '../components/ui/halo-card';
import { Action } from '../components/HaloControls';
import { HaloSegmented } from '../components/ui/halo-segmented';
import { useEffect, useRef, useState } from 'react';
import { api, errorMessage, isAbort, safeExternalUrl } from '../api';
import type { OpenDownload, DownloadOptions, Bookmark, DiscoverResponse, DownloadTask, Folder, Notify, SettingsResponse, Source, VideoItem } from '../types';
import { SearchBox } from '../components/SearchBox';
import { VideoCard } from '../components/VideoCard';
import { Icon } from '../components/Icon';
import { mergeDiscoveredBookmark } from '../metadata';
import { reportForVideo } from '../demoReports';

export const SOURCES: {id:Source;name:string}[] = [{id:'youtube',name:'YouTube'},{id:'bilibili',name:'Bilibili'},{id:'vimeo',name:'Vimeo'},{id:'instagram',name:'Instagram'},{id:'tiktok',name:'TikTok'},{id:'x',name:'X / Twitter'},{id:'pinterest',name:'Pinterest'},{id:'reddit',name:'Reddit'},{id:'douyin',name:'抖音'},{id:'xiaohongshu',name:'小红书'}];
export function Discover({bookmarks,folders=[],tasks,settings,onChanged,notify,onDownload,onOpenDownload,onAnalyze}:{bookmarks:Bookmark[];folders?:Folder[];onOpenDownload?:OpenDownload;tasks:DownloadTask[];settings:SettingsResponse|null;onChanged:()=>void;notify:Notify;onDownload:(item:VideoItem, options?:DownloadOptions)=>Promise<void>;onAnalyze:(item:VideoItem)=>void}) {
  const [q,setQ]=useState('');const [source,setSource]=useState<Source>('youtube');
  const [result,setResult]=useState<DiscoverResponse|null>(null);const [busy,setBusy]=useState(false);const [error,setError]=useState('');
  const [saving,setSaving]=useState<string[]>([]);
  const controller=useRef<AbortController|null>(null);const active=useRef(true);
  useEffect(()=>{active.current=true;return()=>{active.current=false;controller.current?.abort();};},[]);
  async function search(nextSource=source) {
    if(!q.trim())return;controller.current?.abort();const request=new AbortController();controller.current=request;
    setBusy(true);setError('');setResult(null);
    try {const value=await api.discover(q.trim(),nextSource,request.signal);if(!request.signal.aborted)setResult(value);}
    catch(error){if(!isAbort(error)&&!request.signal.aborted)setError(errorMessage(error));}
    finally{if(!request.signal.aborted)setBusy(false);}
  }
  async function save(item:VideoItem) {
    if(saving.includes(item.url))return;setSaving(values=>[...values,item.url]);
    try {const value=await api.saveBookmark(item);if(active.current){setResult(old=>old?{...old,items:old.items.map(current=>current.url===item.url?mergeDiscoveredBookmark(current,value.item):current)}:old);notify(value.created?'已收藏到资料库。':value.enriched?'已更新收藏的元数据；笔记、标签与收藏夹已保留。':item.verified?'此次未补全信息，解析结果可能已过期；请重新查询后更新，或在资料库点击「补全信息」。':'链接已在资料库中。',value.created||value.enriched?'success':'info');}onChanged();}
    catch(error){if(active.current)notify(errorMessage(error),'error');}
    finally{if(active.current)setSaving(values=>values.filter(url=>url!==item.url));}
  }
  async function reparse(id:number,url:string) {
    if(saving.includes(url))return;setSaving(values=>[...values,url]);
    try {const value=await api.resolveBookmark(id);if(active.current){setResult(old=>old?{...old,items:old.items.map(current=>current.url===url?mergeDiscoveredBookmark(current,value.item):current)}:old);notify('元数据已补全；笔记、标签与收藏夹已保留。','success');}onChanged();}
    catch(error){if(active.current)notify(errorMessage(error),'error');}
    finally{if(active.current)setSaving(values=>values.filter(value=>value!==url));}
  }
  const external=safeExternalUrl(result?.external_url);
  return <section className="ft-discover">
    <div className="ft-page-intro"><p className="eyebrow">A PLACE FOR EVERY INSPIRATION</p><h1>发现，收藏，分析。</h1><p>寻找视频、留住片段，把每一次发现变成你的创作资料。</p></div>
    <SearchBox value={q} onChange={setQ} onSubmit={()=>void search()} busy={busy} label="发现视频" glow={settings?.settings.glow_enabled ?? false} reducedMotion={settings?.settings.reduced_motion ?? true}/>
    <div className="ft-search-controls"><div className="ft-source-scroll" role="group" aria-label="搜索平台"><HaloSegmented value={source} items={SOURCES.map(provider => ({value:provider.id,label:<><span className={`source-dot ${provider.id}`}/>{provider.name}</>}))} onValueChange={value => { const provider = SOURCES.find(provider => provider.id === value); if (!provider) return; setSource(provider.id); controller.current?.abort(); setBusy(false); setResult(null); setError(''); }} /></div><span className="muted">关键词搜索 / 粘贴视频链接</span></div>
    <div className="section-heading"><h2>发现结果</h2><span>{result ? `${result.items.length} 个结果` : '从一个好奇心开始'}</span></div>
    {busy && <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><div className="ft-state" role="status"><span className="loading-dot"/><h3>正在请求视频信息…</h3><p>元数据由本地服务返回。你可以修改关键词后再次搜索。</p><Action type="button" onClick={()=>{controller.current?.abort();setBusy(false);}}>取消查询</Action></div></HaloCard>}
    {error && <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><div className="ft-state error" role="alert"><h3>暂时无法获取结果</h3><p>{error}</p><Action onClick={()=>void search()}>重试</Action></div></HaloCard>}
    {result && <><div className={`ft-notice ${result.status==='error'?'error':''}`} role="status"><span>{result.message}</span>{external && <a href={external} target="_blank" rel="noopener noreferrer">在原平台查看 <Icon name="external"/></a>}</div>
      {result.items.length>0 ? <div className="ft-video-grid ft-discover-grid">{result.items.map(item=>{
        const saved=bookmarks.find(bookmark=>bookmark.url===item.url);const video=saved ? mergeDiscoveredBookmark(item,saved) : item;
        const savedId=saved?.id ?? item.bookmark_id ?? item.id;
        return <VideoCard key={item.url} item={video} folders={folders} task={taskForUrl(tasks, item.url)} onSave={()=>void save(item)} onReparse={savedId?()=>void(item.verified?save(item):reparse(savedId,item.url)):undefined} reparseLabel={item.verified?'更新已存元数据':'补全信息'} reparsing={saving.includes(item.url)} onOpenDownload={onOpenDownload} onDownload={options=>void onDownload(item, options)} onAnalyze={()=>onAnalyze(video)} busy={saving.includes(item.url)} reportDemo={Boolean(saved&&reportForVideo(video))}/>;
      })}</div> : <HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><div className="ft-state"><Icon name="external"/><h3>到原平台发现更多</h3><p>在原平台选择视频，再把链接粘贴回来收藏。不会生成虚构搜索结果。</p>{external && <a className="primary" href={external} target="_blank" rel="noopener noreferrer">前往搜索 <Icon name="arrow"/></a>}</div></HaloCard>}</>}
    {!busy&&!result&&!error&&<HaloCard padding="none" translucent={false} interactive={false} className="ft-panel"><div className="ft-discover-empty"><div className="ft-frame-art" aria-hidden="true"><div/><div/><span><Icon name="play"/></span></div><div><span className="eyebrow">COLLECT WHAT MOVES YOU</span><h2>下一个好点子，<br/>也许藏在某一帧里。</h2><p>输入关键词，或粘贴视频链接。<br/>收藏、标记，然后让灵感成为你的积累。</p></div><span className="ft-empty-caption">你的资料库，只收录你真正保存的内容</span></div></HaloCard>}
    <div className="ft-workflow">{[{icon:'discover',title:'01 发现',text:'跨平台搜索与链接解析'},{icon:'bookmark',title:'02 收藏',text:'用收藏夹、标签和笔记整理'},{icon:'analyze',title:'03 研究',text:'阅读两份 UI 演示报告；真实分析尚未接入'}].map(step=><article key={step.title}><Icon name={step.icon}/><div><h3>{step.title}</h3><p>{step.text}</p></div></article>)}</div>
  </section>;
}
