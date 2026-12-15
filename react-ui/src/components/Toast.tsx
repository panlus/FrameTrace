import { useEffect, useRef, useState } from 'react';
import { HaloPolishedToastSurface } from './ui/halo-notification';
export interface ToastItem {id:number;message:string;kind:'success'|'error'|'info'}

function TimedToast({item,onClose}:{item:ToastItem;onClose:(id:number)=>void}) {
  const remaining=useRef(item.kind==='error'?20000:15000);
  const close=useRef(onClose);
  const [hovered,setHovered]=useState(false);
  const [focused,setFocused]=useState(false);
  const paused=hovered||focused;

  useEffect(()=>{close.current=onClose;},[onClose]);
  useEffect(()=>{
    if(paused)return;
    const started=performance.now();
    const timer=window.setTimeout(()=>close.current(item.id),remaining.current);
    return()=>{
      window.clearTimeout(timer);
      // Cleanup also handles StrictMode replay without adding a second timer.
      remaining.current=Math.max(0,remaining.current-(performance.now()-started));
    };
  },[item.id,paused]);

  return <div className={`ft-toast-host ${item.kind}`}
    onMouseEnter={()=>setHovered(true)} onMouseLeave={()=>setHovered(false)}
    onFocus={()=>setFocused(true)}
    onBlur={event=>{if(!event.currentTarget.contains(event.relatedTarget))setFocused(false);}}>
    <HaloPolishedToastSurface title={item.message} politeness={item.kind==='error'?'alert':'status'} rimVariant={item.kind==='error'?'destructive':item.kind==='success'?'success':'default'} onDismiss={()=>onClose(item.id)} />
  </div>;
}

export function Toast({items,onClose}:{items:ToastItem[];onClose:(id:number)=>void}) {
  return <div className="ft-toasts">{items.map(item=><TimedToast key={item.id} item={item} onClose={onClose}/>)}</div>;
}
