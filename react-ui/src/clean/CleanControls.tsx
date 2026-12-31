import { t } from './i18n';
import { Select as BaseSelect } from '@base-ui/react/select';
import { BorderBeam } from 'border-beam';
import { FolderIdentity } from './FolderIdentity';
import { createContext, useContext, useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type ComponentProps, type InputHTMLAttributes, type ReactNode } from 'react';
import { HaloSelect, HaloSelectTrigger, HaloSelectValue, HaloSelectContent, HaloSelectTrailingIndicator, HaloSelectItem } from '../components/ui/halo-select';
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from '../components/ui/base-select';
import { BorderBeamCard } from '../components/ui/border-beam-card';
import { Button } from '../components/ui/button';
import { motion, MotionConfigContext, useIsPresent } from 'motion/react';
import { Check, Loader2, Search, X } from 'lucide-react';
import type { Folder } from '../types';

export type BeamPalette = 'colorful' | 'ice';
const BEAM_PALETTE_KEY = 'ft_beam_palette';

export function loadBeamPalette(): BeamPalette {
  try {
    const stored = window.localStorage.getItem(BEAM_PALETTE_KEY);
    if (stored === 'ice' || stored === 'colorful') return stored;
  } catch { /* ignore storage restrictions */ }
  return 'colorful';
}

export function saveBeamPalette(next: BeamPalette) {
  try { window.localStorage.setItem(BEAM_PALETTE_KEY, next); } catch { /* ignore */ }
}

export const BeamPaletteContext = createContext<{ palette: BeamPalette; setPalette: (next: BeamPalette) => void }>({
  palette: 'colorful',
  setPalette: () => {},
});

export function useBeamPalette() {
  return useContext(BeamPaletteContext);
}

const VIVID_BEAM_CSS = `[data-beam="{id}"]::after{padding:1.5px}[data-beam="{id}"] [data-beam-bloom]{padding:3px;clip-path:none}`;
const MONO_BEAM_CSS = `[data-beam="{id}"]::before{opacity:0}[data-beam="{id}"]::after{padding:1.25px;background:conic-gradient(from var(--beam-angle-{id}),transparent 0%,transparent 52%,rgba(255,255,255,0.06) 58%,rgba(255,255,255,0.32) 64%,rgba(255,255,255,0.92) 69.2%,rgb(255,255,255) 70.6%,rgba(255,255,255,0.38) 72.2%,transparent 75.5%,transparent 100%)}[data-beam="{id}"] [data-beam-bloom]{padding:2.5px;clip-path:none;background:conic-gradient(from var(--beam-angle-{id}),transparent 0%,transparent 57%,rgba(255,255,255,0.1) 64%,rgba(255,255,255,0.72) 69.5%,rgba(255,255,255,0.9) 70.6%,rgba(255,255,255,0.22) 72.5%,transparent 75.5%,transparent 100%)}`;

/**
 * Hover/focus-activated BorderBeam overlay built on installed `border-beam`.
 * Mount on first use and reuse the beam until the control leaves the tree.
 * Removing its keyframes after every fade can invalidate the whole page.
 */
export function BeamHover({
  children,
  className,
  radius = 8,
  alwaysActive = false,
  disabled = false,
  inline = true,
  restingStrength = 0.84,
  engagedStrength = 1,
  mono = false,
  beamSize = 'sm',
  duration,
}: {
  children: ReactNode;
  className?: string;
  radius?: number;
  alwaysActive?: boolean;
  disabled?: boolean;
  inline?: boolean;
  restingStrength?: number;
  engagedStrength?: number;
  mono?: boolean;
  beamSize?: 'sm' | 'md';
  duration?: number;
}) {
  const { palette } = useBeamPalette();
  const { reducedMotion } = useContext(MotionConfigContext);
  const [state, setState] = useState<'unused' | 'engaged' | 'resting'>('unused');
  const engaged = state === 'engaged';
  const active = !disabled && (alwaysActive || engaged);
  // Brightness and glowSize are baked into the stylesheet. For hover-only
  // controls, let active and strength handle the fade without rewriting it.
  const vivid = engaged || !alwaysActive;
  const engage = () => { if (!disabled) setState('engaged'); };
  const release = () => { if (engaged) setState('resting'); };
  const baseClass = [
    'clean-beam-hover',
    inline ? 'clean-beam-hover-inline' : '',
    mono ? 'clean-beam-hover-mono' : '',
    className ?? '',
  ].filter(Boolean).join(' ');
  return <div
    className={baseClass}
    onMouseEnter={engage}
    onMouseLeave={release}
    onFocusCapture={engage}
    onBlurCapture={event => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) release();
    }}
  >
    {children}
    {(alwaysActive || state !== 'unused') && <div className="clean-beam-overlay" aria-hidden="true"
      onAnimationEnd={event => event.stopPropagation()}>
      <BorderBeam
        size={beamSize}
        borderRadius={radius}
        colorVariant={mono ? 'mono' : palette}
        staticColors={reducedMotion === 'always'}
        hueRange={mono ? 0 : undefined}
        theme="dark"
        active={active}
        strength={engaged ? engagedStrength : restingStrength}
        brightness={mono ? (vivid ? 2.15 : 1.95) : (vivid ? 1.5 : 1.38)}
        saturation={mono ? 0 : 2.8}
        glowSize={mono ? (vivid ? 1.45 : 1.25) : (vivid ? 1.55 : 1.3)}
        duration={duration ?? (mono ? 4.8 : 2.4)}
        css={mono ? MONO_BEAM_CSS : VIVID_BEAM_CSS}
        className="clean-beam-overlay-inner"
      >
        <div className="clean-beam-spacer" />
      </BorderBeam>
    </div>}
  </div>;
}

export interface HaloButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  isLoading?: boolean;
  loadingText?: string;
  translucent?: boolean;
}

/** Primary CTA button unified with the application's BorderBeam visual language. */
export function HaloButton({ children, className, disabled, isLoading = false, loadingText, translucent: _translucent, type = 'button', ...props }: HaloButtonProps) {
  const isDisabled = Boolean(disabled || isLoading);
  return <BeamHover alwaysActive={!isDisabled} disabled={isDisabled} radius={8} restingStrength={0.86}>
    <Button
      type={type}
      variant="outline"
      disabled={isDisabled}
      aria-busy={isLoading || undefined}
      className={className ? `clean-beam-cta ${className}` : 'clean-beam-cta'}
      {...props}
    >
      {isLoading && <Loader2 aria-hidden="true" size={15} className="clean-spinner shrink-0" />}
      {isLoading && loadingText ? loadingText : children}
    </Button>
  </BeamHover>;
}

export interface SearchFieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'type'> {
  shellClassName?: string;
  onClear?: () => void;
  monoBeam?: boolean;
  alwaysActiveBeam?: boolean;
  restingStrength?: number;
  engagedStrength?: number;
  beamDuration?: number;
}

export function SearchField({
  shellClassName,
  className,
  value,
  onChange,
  onClear,
  monoBeam = false,
  alwaysActiveBeam = false,
  restingStrength,
  engagedStrength,
  beamDuration,
  ...props
}: SearchFieldProps) {
  const input = useRef<HTMLInputElement>(null);
  const textValue = typeof value === 'string' ? value : '';
  return <BeamHover
    inline={false}
    radius={8}
    className={shellClassName}
    mono={monoBeam}
    alwaysActive={alwaysActiveBeam}
    restingStrength={restingStrength}
    engagedStrength={engagedStrength}
    duration={beamDuration}
  >
    <div className="clean-search-shell">
      <Search aria-hidden="true" size={16} className="shrink-0 text-muted-foreground" />
      <input ref={input} type="search" className={className ? `clean-search-input ${className}` : 'clean-search-input'} value={value} onChange={onChange} {...props} />
      {textValue.length > 0 && <button type="button" className="clean-search-clear" aria-label={t("清空搜索", 'Clear search')} title={t("清空搜索", 'Clear search')} onClick={() => {
        if (onClear) {
          onClear();
        } else if (onChange) {
          const synthetic = { target: { value: '' }, currentTarget: { value: '' } } as React.ChangeEvent<HTMLInputElement>;
          onChange(synthetic);
        }
        input.current?.focus({ preventScroll: true });
      }}><X aria-hidden="true" size={14} /></button>}
    </div>
  </BeamHover>;
}

export function SegmentedStrip({
  items,
  value,
  onValueChange,
  ariaLabel,
  allowReselect = false,
  fullWidth = false,
  disabled = false,
  className,
}: {
  items: { value: string; label: string; disabled?: boolean }[];
  value: string;
  onValueChange: (next: string) => void;
  ariaLabel?: string;
  allowReselect?: boolean;
  fullWidth?: boolean;
  disabled?: boolean;
  className?: string;
}) {
  return <div role="group" aria-label={ariaLabel} data-full={fullWidth ? 'true' : undefined} className={className ? `clean-seg-group ${className}` : 'clean-seg-group'}>
    {items.map(item => {
      const itemDisabled = Boolean(disabled || item.disabled);
      return <BeamHover key={item.value} inline={!fullWidth} radius={6} disabled={itemDisabled}>
        <button
          type="button"
          className="clean-seg-item"
          aria-pressed={item.value === value}
          disabled={itemDisabled}
          onClick={() => { if (allowReselect || item.value !== value) onValueChange(item.value); }}
        >{item.label}</button>
      </BeamHover>;
    })}
  </div>;
}

// Grid pointer capture ends hover. Keep the same beam active throughout the drag.
type CardDragPhase = 'idle' | 'lifted';
export const CardDragContext = createContext<CardDragPhase>('idle');

export function MediaCard({ children, className, cardClassName, ...props }: ComponentProps<'div'> & { cardClassName?: string }) {
  const { palette } = useBeamPalette();
  const { reducedMotion } = useContext(MotionConfigContext);
  const phase = useContext(CardDragContext);
  const [active, setActive] = useState(false);
  return <div
    className="clean-beam-host"
    onMouseEnter={() => setActive(true)}
    onMouseLeave={() => setActive(false)}
    onFocusCapture={() => setActive(true)}
    onBlurCapture={event => {
      if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setActive(false);
    }}
    {...props}
  >
    {/* Inner radius of the existing 16px shell, avoiding per-render DOM probing. */}
    <BorderBeamCard
      borderRadius={15}
      active={active || phase !== 'idle'}
      beamSize="md"
      colorVariant={palette}
      staticColors={reducedMotion === 'always'}
      theme="dark"
      strength={1}
      brightness={1.45}
      saturation={2.8}
      glowSize={1.55}
      duration={2.5}
      css={VIVID_BEAM_CSS}
      className="h-full"
      cardClassName={cardClassName ? `clean-media-card py-0 gap-0 overflow-hidden h-full ${cardClassName}` : 'clean-media-card py-0 gap-0 overflow-hidden h-full'}
    >
      <div className={className}>{children}</div>
    </BorderBeamCard>
  </div>;
}

export function TagChip({ tag, selected, label, disabled, onClick }: {
  tag: string; selected?: boolean; label?: string; disabled?: boolean; onClick: () => void;
}) {
  return <Button type="button" variant="outline" size="xs" className="clean-tag-chip clean-hit-expand h-6 max-w-full rounded-md px-2 text-xs"
    aria-label={label ?? tag} aria-pressed={selected} disabled={disabled} onClick={onClick}>
    {selected && <Check aria-hidden="true" size={12} />}<span className="truncate">{tag}</span>
  </Button>;
}

export const providers = [
  { value: 'youtube', label: 'YouTube' }, { value: 'bilibili', label: 'Bilibili' },
  { value: 'vimeo', label: 'Vimeo' }, { value: 'instagram', label: 'Instagram' }, { value: 'tiktok', label: 'TikTok' }, { value: 'x', label: 'X / Twitter' }, { value: 'pinterest', label: 'Pinterest' }, { value: 'reddit', label: 'Reddit' }, { value: 'douyin', get label() { return t('抖音', 'Douyin'); } }, { value: 'xiaohongshu', get label() { return t('小红书', 'RedNote'); } }, { value: 'mana', label: 'MANA' },
];
const DialogContainer = createContext<React.RefObject<HTMLDialogElement | null> | undefined>(undefined);

function DialogSelectPortal({ children }: { children: ReactNode }) {
  const container = useContext(DialogContainer);
  return <BaseSelect.Portal container={container}>{children}</BaseSelect.Portal>;
}

export function Choice({ label, value, placeholder, options, onChange, disabled = false, compact = false, cardLayout = false, neutral = false, identity = false, inDialog = false }: {
  label: string; value: string | null; placeholder?: string; options: { value: string; label: string; folder?: Folder }[]; onChange: (value: string) => void; disabled?: boolean; compact?: boolean; cardLayout?: boolean; neutral?: boolean; identity?: boolean; inDialog?: boolean;
}) {
  const trigger = useRef<HTMLButtonElement>(null);
  const Root = neutral ? Select : HaloSelect;
  const Trigger = neutral ? SelectTrigger : HaloSelectTrigger;
  const Value = neutral ? SelectValue : HaloSelectValue;
  const Popup = neutral ? SelectContent : HaloSelectContent;
  const Item = neutral ? SelectItem : HaloSelectItem;
  const selected = options.find(option => option.value === value);
  const optionsList = options.map(option => <Item className={neutral && identity ? 'box-border not-data-[variant=destructive]:focus:**:text-[color:var(--identity-color,var(--foreground))]' : 'box-border'} key={option.value} value={option.value} label={option.label} title={option.label} aria-label={option.label}>
    {identity ? <FolderIdentity folder={option.folder} fallback={option.label} /> : option.label}
  </Item>);
  const triggerClass = neutral
    ? (cardLayout ? 'box-border h-9 w-full min-w-0 rounded-lg border-border' : inDialog ? 'clean-control box-border w-full min-w-0 rounded-lg' : 'clean-control box-border min-w-28 w-full rounded-lg')
    : inDialog ? 'box-border w-full min-w-0 max-w-none' : 'box-border w-full min-w-0';
  const popupClass = neutral
    ? 'w-max min-w-(--anchor-width) max-w-72 rounded-xl'
    : (cardLayout ? 'w-52 min-w-52 max-w-(--available-width) min-w-[min(13rem,var(--available-width))]' : undefined);
  const triggerNode = <Trigger className={triggerClass} ref={trigger} title={cardLayout ? selected?.label : undefined} aria-label={label}>{identity ? <span className="flex min-w-0 flex-1"><FolderIdentity folder={selected?.folder} fallback={selected?.label} /></span> : <Value placeholder={placeholder} />}
    {!neutral && <HaloSelectTrailingIndicator className="size-6" />}
  </Trigger>;
  return <div className="grid min-w-0 gap-1.5"><span className={compact ? 'sr-only' : 'text-sm whitespace-nowrap'}>{label}</span>
    <Root modal={false} className={!neutral && (cardLayout || inDialog) ? 'w-full [&>div]:w-full [&>div]:box-border' : undefined} {...(neutral ? {} : { translucent: false })} items={options} value={value} disabled={disabled} onValueChange={next => { if (typeof next === 'string' && next !== value) onChange(next); }}>
      {neutral ? <BeamHover inline={false} radius={8} disabled={disabled}>{triggerNode}</BeamHover> : triggerNode}
      {inDialog ? <DialogSelectPortal><BaseSelect.Positioner positionMethod="fixed" align="start" alignItemWithTrigger={false} sideOffset={4} className="z-50">
        <BaseSelect.Popup finalFocus={() => { trigger.current?.focus({ preventScroll: true }); return false; }} className="clean-dialog-options"><BaseSelect.List>{optionsList}</BaseSelect.List></BaseSelect.Popup>
      </BaseSelect.Positioner></DialogSelectPortal> : <Popup align={neutral ? 'start' : undefined} className={popupClass} alignItemWithTrigger={false} finalFocus={() => { trigger.current?.focus({ preventScroll: true }); return false; }}>
        {optionsList}
      </Popup>}
    </Root>
  </div>;
}
export function FolderChoice({ folders, value, onChange, disabled, compact = false, cardLayout = false, neutral = false, inDialog = false }: { folders: Folder[]; value: number | null; onChange: (id: number | null) => void; disabled?: boolean; compact?: boolean; cardLayout?: boolean; neutral?: boolean; inDialog?: boolean }) {
  return <Choice identity neutral={neutral} inDialog={inDialog} compact={compact} cardLayout={cardLayout} label={t("收藏夹", 'Folder')} value={value === null ? 'none' : String(value)} disabled={disabled}
    options={[{ value: 'none', get label() { return t('未分类', 'Unfiled'); } }, ...folders.map(folder => ({ value: String(folder.id), label: folder.name, folder }))]}
    onChange={id => onChange(id === 'none' ? null : Number(id))} />;
}
export function TagsEditor({ value, onChange, suggestions, disabled }: { value: string[]; onChange: (tags: string[]) => void; suggestions: string[]; disabled?: boolean }) {
  const id = useId();
  const selected = normalizedTags(value);
  const options = normalizedTags([...suggestions.slice(0, 12), ...selected]);
  return <div className="clean-field"><label htmlFor={id}>{t("标签（逗号分隔）", 'Tags (comma-separated)')}</label>
    <input className="clean-editor-input" id={id} disabled={disabled} value={value.join(',')} onChange={event => onChange(event.target.value.split(/[,，]/))} />
    <div className="flex flex-wrap gap-1.5" role="group" aria-label={t("已选与推荐标签", 'Selected and suggested tags')}>{options.map(tag =>
      <TagChip key={tag} tag={tag} selected={selected.includes(tag)} disabled={disabled}
        onClick={() => onChange(selected.includes(tag) ? selected.filter(item => item !== tag) : [...selected, tag])} />)}</div>
  </div>;
}
export const normalizedTags = (tags: string[]) => [...new Set(tags.map(tag => tag.trim()).filter(Boolean))];

export const DialogNoticeHost = createContext<(host: HTMLDivElement | null) => void>(() => {});

export function DialogFormActions({ label, busy, loading = busy, valid, onCancel }: {
  label: string; busy: boolean; loading?: boolean; valid: boolean; onCancel: () => void;
}) {
  return <footer className="clean-dialog-actions flex flex-wrap items-center justify-end gap-3 border-t border-border pt-4">
    <BeamHover disabled={busy}><Button className="clean-control rounded-lg" type="button" variant="outline" disabled={busy} onClick={onCancel}>{t("取消", 'Cancel')}</Button></BeamHover>
    <HaloButton type="submit" isLoading={loading} loadingText={t("处理中…", 'Working…')} disabled={busy || !valid}>{label}</HaloButton>
  </footer>;
}

// The native dialog owns the surface, focus containment and Escape.
export function CleanDialog({ title, children, onClose, busy = false, compact = false, footer, returnTo }: { title: string; children: ReactNode; onClose: () => void; busy?: boolean; compact?: boolean; footer?: ReactNode; returnTo?: HTMLElement | null }) {
  const present = useIsPresent();
  const noticeHost = useContext(DialogNoticeHost);
  const ref = useRef<HTMLDialogElement>(null); const id = useId();
  const backdropPointerDown = useRef(false);
  useEffect(() => {
    const previous = returnTo ?? (document.activeElement as HTMLElement | null);
    const dialog = ref.current!; dialog.showModal();
    dialog.querySelector<HTMLInputElement>('form input')?.focus({ preventScroll: true });
    return () => { dialog.close(); previous?.focus({ preventScroll: true }); };
  }, [returnTo]);
  return <motion.dialog layoutRoot ref={ref} inert={!present} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: .14, ease: 'easeOut' }} aria-labelledby={id} className="clean-dialog" data-compact={compact || undefined}
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}
    onPointerDown={event => { backdropPointerDown.current = event.target === ref.current; }}
    onClick={event => {
      if (backdropPointerDown.current && event.target === ref.current && !busy) onClose();
      backdropPointerDown.current = false;
    }}>
    <div ref={noticeHost} />
    <DialogContainer.Provider value={ref}><div className="clean-dialog-shell">
      <header className="clean-dialog-header flex shrink-0 items-center justify-between gap-4"><h2 id={id}>{title}</h2>
        <Button type="button" size="icon" variant="ghost" className="border-0" aria-label={t("关闭", 'Close')} title={t("关闭", 'Close')} disabled={busy} onClick={onClose}><X /></Button>
      </header>
      <motion.div layoutScroll className="clean-dialog-body grid min-w-0 gap-4">
        {children}
      </motion.div>
      {footer}
    </div></DialogContainer.Provider>
  </motion.dialog>;
}
