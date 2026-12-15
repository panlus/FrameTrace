import { MotionConfig } from 'motion/react';
import { useId, useState, useSyncExternalStore, useRef, useLayoutEffect } from 'react';
import type { FormEvent, ChangeEvent } from 'react';
import { BorderBeam } from 'border-beam';
import { Icon } from './Icon';
import { HaloInput } from './ui/halo-input';

const motionQuery = '(prefers-reduced-motion: reduce)';
function subscribeMotion(change: () => void) {
  const query = window.matchMedia(motionQuery);
  query.addEventListener('change', change);
  return () => query.removeEventListener('change', change);
}
const systemReducedMotion = () => window.matchMedia(motionQuery).matches;

// Original MIT npm component. No substitute animation or local package shim.
// The installed HaloInput owns the input shell; BorderBeam decorates only the CTA.
export function SearchBox({ value, onChange, onSubmit, busy = false, placeholder = '搜索关键词，或粘贴视频链接', label = '搜索', glow = false, reducedMotion = false, allowEmpty = false }: {
  value: string; onChange: (value: string) => void; onSubmit: () => void;
  busy?: boolean; placeholder?: string; label?: string; glow?: boolean; reducedMotion?: boolean; allowEmpty?: boolean;
}) {
  const id = useId();
  const [focused, setFocused] = useState(false);
  const prefersReducedMotion = useSyncExternalStore(subscribeMotion, systemReducedMotion, () => true);
  const beamEnabled = glow && !reducedMotion && !prefersReducedMotion;
  const inputRef = useRef<HTMLInputElement>(null);
  const inputFocused = useRef(false);
  useLayoutEffect(() => {
    if (inputFocused.current) inputRef.current?.focus({ preventScroll: true });
  }, [beamEnabled]);
  const inputProps = {
    id, type: 'search' as const, maxLength: 4096, value, placeholder,
    'aria-label': label,
    onChange: (event: ChangeEvent<HTMLInputElement>) => onChange(event.target.value),
    onFocus: () => { inputFocused.current = true; },
    onBlur: () => { inputFocused.current = false; },
  };
  const disabled = busy || (!allowEmpty && !value.trim());
  function submit(event: FormEvent) { event.preventDefault(); onSubmit(); }
  const form = <form className="ft-search" onSubmit={submit} role="search" aria-busy={busy}
      onFocusCapture={() => setFocused(true)} onBlurCapture={event => { if (!event.currentTarget.contains(event.relatedTarget)) setFocused(false); }}>
      {!beamEnabled && <Icon name="search"/>}<label className="sr-only" htmlFor={id}>{label}</label>
      {beamEnabled ? <div className="ft-cult-halo-scope ft-cult-halo-field" data-effect-level="2" data-effect-active={focused}>
        <MotionConfig reducedMotion="user" skipAnimations={!focused}><HaloInput {...inputProps} ref={inputRef} leadingSlot={<Icon name="search"/>}/></MotionConfig>
      </div> : <input {...inputProps} ref={inputRef}/>}
      <BorderBeam size="sm" duration={8} glowSize={1.1} brightness={1.2} saturation={1.4} strength={0.85} colorVariant="ice" staticColors
        active={beamEnabled && focused && !disabled} className="ft-original-beam ft-cta-beam">
        <button className="primary ft-primary-glow" type="submit" disabled={disabled}>{busy ? '查询中…' : label}<Icon name="arrow"/></button>
      </BorderBeam>
    </form>;
  return <div className="ft-search-frame">{form}</div>;
}
