import { useEffect, useRef, useState } from 'react';
import { terminalTask } from './taskPresentation';
import { api, errorMessage, isAbort } from './api';
import type { DownloadTask, View } from './types';
export function useRoute() {
  function read() { const [page, report] = window.location.hash.replace(/^#\/?/, '').split('/'); const view: View = ['discover','library','reports','settings'].includes(page) ? page as View : 'discover'; return {view, report:view==='reports' ? report || null : null}; }
  const [route,setRoute] = useState(read);
  useEffect(()=>{const handler=()=>setRoute(read());window.addEventListener('hashchange',handler);return ()=>window.removeEventListener('hashchange',handler);},[]);
  function navigate(view:View,report?:string|null) {window.location.hash=`/${view}${report ? `/${encodeURIComponent(report)}` : ''}`;setRoute({view,report:report??null});}
  return {...route,navigate};
}
export function useDownloadTasks(onCompleted:()=>void) {
  const [tasks,setTasks]=useState<DownloadTask[]>([]);
  const [error,setError]=useState('');
  const callback=useRef(onCompleted);callback.current=onCompleted;
  const completedSnapshot=useRef<string|null>(null);
  const [tick,setTick]=useState(0);
  const generation = useRef(0);
  function refresh(updated?: DownloadTask) {
    generation.current++;
    if (updated) setTasks(current => current.map(task => task.id === updated.id && !(terminalTask(task) && !terminalTask(updated)) ? updated : task));
    setTick(value => value + 1);
  }
  useEffect(()=>{
    const controller=new AbortController();let timer:ReturnType<typeof setTimeout>|undefined;
    const version = generation.current;
    async function poll() {
      try {
        const result=await api.downloads(controller.signal);
        if(controller.signal.aborted || version !== generation.current)return;
        const completed=result.tasks.filter(task=>task.status==='completed').map(task=>task.id).sort().join(',');
        // Empty is a valid settled snapshot. Never compare it to a '-' sentinel:
        // that used to invalidate the library on every idle three-second poll.
        if(completedSnapshot.current!==null && completed!==completedSnapshot.current)callback.current();
        completedSnapshot.current=completed;
        setTasks(previous => {
          const byId = new Map(previous.map(task => [task.id, task]));
          const next = result.tasks.map(task => {
            const known = byId.get(task.id);
            return known && terminalTask(known) && !terminalTask(task) ? known : task;
          });
          return JSON.stringify(previous) === JSON.stringify(next) ? previous : next;
        });setError('');
      } catch(error) {if(!isAbort(error)&&!controller.signal.aborted)setError(errorMessage(error));}
      if(!controller.signal.aborted)timer=setTimeout(poll,3000);
    }
    void poll();return ()=>{controller.abort();if(timer)clearTimeout(timer);};
  },[tick]);
  return {tasks,error,refresh: () => refresh(), updateTask: refresh};
}
