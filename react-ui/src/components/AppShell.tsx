import { BrandMark } from './BrandMark';
import { HaloCard } from './ui/halo-card';
import { HaloBadge } from './ui/halo-badge';
import type { ReactNode } from 'react';
import type { Health, View } from '../types';
import { Icon } from './Icon';
const nav: {id: View; label: string; icon: string}[] = [
  {id:'discover',label:'发现',icon:'discover'}, {id:'library',label:'我的资料库',icon:'library'},
  {id:'reports',label:'分析报告',icon:'reports'}, {id:'settings',label:'设置',icon:'settings'},
];
export function Nav({view, onNavigate, total}: {view: View; onNavigate:(view:View)=>void; total:number|null}) {
  return <nav aria-label="主导航">{nav.map(item => <HaloCard key={item.id} padding="none" translucent={false} interactive={false} className="ft-nav-surface"><a href={`#/${item.id}`} aria-label={item.label} onClick={event => {event.preventDefault();onNavigate(item.id);}} className={`ft-nav-link ${view === item.id ? 'active' : ''}`} aria-current={view === item.id ? 'page' : undefined}><Icon name={item.icon}/><span>{item.label}</span>{item.id === 'library' && <HaloBadge>{total ?? '—'}</HaloBadge>}{item.id === 'reports' && <HaloBadge title="界面演示报告">2</HaloBadge>}</a></HaloCard>)}</nav>;
}
export function AppShell({view,onNavigate,total,health,children}: {view:View;onNavigate:(view:View)=>void;total:number|null;health:Health|null;children:ReactNode}) {
  return <div className="ft-app"><a className="skip-link" href="#main">跳到内容</a>
    <aside className="ft-sidebar">
      <a href="#/discover" className="ft-brand" aria-label="FrameTrace 帧迹，返回发现" onClick={event => {event.preventDefault();onNavigate('discover');}}><span className="ft-brand-mark"><BrandMark /></span><span>FrameTrace<small><strong>帧迹</strong><i>by Panlus Jing</i></small></span></a>
      <p className="ft-nav-caption">工作空间</p><Nav view={view} onNavigate={onNavigate} total={total}/>
      <div className="ft-server-status"><span className={health?.ok ? 'status-online' : ''}/>{health?.ok ? '本地服务已连接' : '正在连接本地服务'}<small>Python API {health ? `v${health.version}` : ''} · React UI v0.10.18</small></div>
    </aside>
    <div className="ft-workspace"><header className="ft-topbar"><span>工作空间 <span className="muted">/</span> <strong>{nav.find(item=>item.id===view)?.label}</strong></span><span className="ft-edition">FRAME BY FRAME <HaloBadge>●</HaloBadge> PRIVATE LIBRARY</span></header>
      <main id="main" tabIndex={-1}>{children}</main><footer className="ft-footer"><span>FrameTrace 帧迹 · by Panlus Jing</span><span>发现 · 收藏 · 研究</span></footer>
    </div>
  </div>;
}
