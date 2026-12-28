import { msg } from './i18n';
import { useCallback, useEffect, useRef, useState } from 'react';

type UpdateState = {
  enabled: boolean;
  current: string;
  notify: boolean;
  status: 'idle' | 'available' | 'current' | 'unavailable' | 'error';
  version?: string;
  url?: string;
  notes?: string;
  platform?: string;
};
type Action = { action: 'auto' | 'check' } | { action: 'enable'; enabled: boolean }
  | { action: 'skip' | 'later'; version: string };
const messages = () => ({
  idle: '', available: '', current: msg('已是最新版。', 'You’re up to date.'),
  unavailable: msg('暂无可访问的正式发布。', 'No stable release is available.'), error: msg('无法连接 GitHub，请检查网络后重试。', 'Could not reach GitHub. Check your connection and retry.'),
  failed: msg('无法读写更新设置，请检查本地服务和数据目录。', 'Could not update preferences. Check the local service and data folder.'),
});

export function useUpdates() {
  const [state, setState] = useState<UpdateState>();
  const [open, show] = useState(false);
  const returnTo = useRef<HTMLElement | null>(null);
  const launching = useRef(false);
  const [handoff, setHandoff] = useState<'idle' | 'opening' | 'sent' | 'failed'>('idle');
  const desktop = document.querySelector<HTMLMetaElement>('meta[name="frametrace-desktop"]')?.content;
  const setOpen = useCallback((visible: boolean) => {
    show(visible);
    if (visible) setHandoff('idle');
  }, []);

  async function openUpdate() {
    if (!desktop || !state?.version || launching.current || handoff === 'sent') return;
    launching.current = true;
    setHandoff('opening');
    try {
      const response = await fetch('/api/system/open-update', {
        method: 'POST', redirect: 'error',
        headers: { 'Content-Type': 'application/json', 'X-FrameTrace-Desktop': desktop },
        body: JSON.stringify({ version: state.version }),
      });
      if (!response.ok) throw new Error();
      setHandoff('sent');
    } catch {
      // Never retry a possibly completed handoff via a second browser.
      setHandoff('failed');
    } finally {
      launching.current = false;
    }
  }
  const [busy, setBusy] = useState<Action['action'] | null>('auto');
  const [messageKey, setMessageKey] = useState<keyof ReturnType<typeof messages>>('idle');

  const run = useCallback(async (body: Action) => {
    if (body.action === 'check') returnTo.current = document.activeElement as HTMLElement | null;
    setBusy(body.action);
    setMessageKey('idle');
    try {
      const response = await fetch('/api/updates', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      if (!response.ok) throw new Error();
      const result: UpdateState = await response.json();
      setState(result);
      setOpen(body.action === 'check' && result.status === 'available');
      if (body.action === 'check') {
        setMessageKey(result.status);
        return messages()[result.status];
      }
    } catch {
      setMessageKey('failed');
      if (body.action === 'check') return messages().failed;
    } finally {
      setBusy(null);
    }
  }, [setOpen]);

  useEffect(() => {
    const startup = window.setTimeout(() => void run({ action: 'auto' }), 0);
    return () => window.clearTimeout(startup);
  }, [run]);

  return { state, open, setOpen, busy, desktop, handoff, openUpdate, returnTo, message: messages()[messageKey], run };
}
