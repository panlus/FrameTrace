import { useCallback, useEffect, useState } from 'react';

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
const messages = {
  idle: '', available: '', current: '已是最新版。',
  unavailable: '暂无可访问的正式发布。', error: '无法连接 GitHub，请检查网络后重试。',
};

export function useUpdates() {
  const [state, setState] = useState<UpdateState>();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<Action['action'] | null>('auto');
  const [message, setMessage] = useState('');

  const run = useCallback(async (body: Action) => {
    setBusy(body.action);
    setMessage('');
    try {
      const response = await fetch('/api/updates', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      if (!response.ok) throw new Error();
      const result: UpdateState = await response.json();
      setState(result);
      setOpen(body.action === 'check' && result.status === 'available');
      if (body.action === 'check') {
        setMessage(messages[result.status]);
        return messages[result.status];
      }
    } catch {
      const error = '无法读写更新设置，请检查本地服务和数据目录。';
      setMessage(error);
      if (body.action === 'check') return error;
    } finally {
      setBusy(null);
    }
  }, []);

  useEffect(() => {
    const startup = window.setTimeout(() => void run({ action: 'auto' }), 0);
    return () => window.clearTimeout(startup);
  }, [run]);

  return { state, open, setOpen, busy, message, run };
}
