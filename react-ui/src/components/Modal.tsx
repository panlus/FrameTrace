import type { ReactNode } from 'react';
import { Dialog } from 'radix-ui';
import { HaloCard } from './ui/halo-card';
import { Action } from './HaloControls';

export function Modal({ title, onClose, children, busy = false }: {
  title: string; onClose: () => void; children: ReactNode; busy?: boolean;
}) {
  return <Dialog.Root open onOpenChange={open => { if (!open && !busy) onClose(); }}>
    <Dialog.Portal><Dialog.Overlay className="ft-modal-overlay" />
      <Dialog.Content className="ft-modal" aria-describedby={undefined}
        onEscapeKeyDown={event => { if (busy) event.preventDefault(); }}
        onPointerDownOutside={event => { if (busy) event.preventDefault(); }}>
        <HaloCard padding="none" interactive={false}>
          <div className="ft-modal-inner"><header><Dialog.Title>{title}</Dialog.Title>
            <Action type="button" className="icon-button" aria-label="关闭对话框" onClick={onClose} disabled={busy}>×</Action>
          </header>{children}</div>
        </HaloCard>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}
