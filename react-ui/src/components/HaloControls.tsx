import { MotionConfig, useReducedMotion } from 'motion/react';
import { createContext, useContext, type ReactNode } from 'react';
import { HaloButton, type HaloButtonProps } from './ui/halo-button';
import { HaloSelect, HaloSelectTrigger, HaloSelectValue, HaloSelectContent, HaloSelectItem } from './ui/halo-select';
import { HaloCard } from './ui/halo-card';
import { BorderBeamCard } from './ui/border-beam-card';

// Business adapters only. All chrome and animation remain in installed Cult components.
export const HaloEffects = createContext(false);
export function VisualPreferences({ glow, reduced, children }: { glow: boolean; reduced: boolean; children: ReactNode }) {
  const systemReduced = useReducedMotion();
  const effects = Boolean(glow && !reduced && !systemReduced);
  return <HaloEffects.Provider value={effects}><MotionConfig reducedMotion={effects ? 'user' : 'always'} skipAnimations={!effects}>{children}</MotionConfig></HaloEffects.Provider>;
}

export function Action({ className = '', translucent = false, ...props }: HaloButtonProps) {
  return <HaloButton {...props} translucent={translucent} staggerLabel={false} className={`ft-action ${className}`} />;
}

export function Choice({ value, onValueChange, options, label, disabled = false, id }: {
  value: string; onValueChange: (value: string) => void;
  options: { value: string; label: string; icon?: ReactNode }[];
  label: string; disabled?: boolean; id?: string;
}) {
  return <HaloSelect className="ft-choice" value={value} disabled={disabled} items={options} onValueChange={next => {
    if (typeof next === 'string' && options.some(option => option.value === next)) onValueChange(next);
  }}>
    <HaloSelectTrigger id={id} aria-label={label}><HaloSelectValue /></HaloSelectTrigger>
    <HaloSelectContent className="ft-choice-popup" alignItemWithTrigger={false} align="start" sideOffset={8}>
      {options.map(option => <HaloSelectItem key={option.value} value={option.value} label={option.label} title={option.label}><span className="ft-choice-label">{option.icon}<span>{option.label}</span></span></HaloSelectItem>)}
    </HaloSelectContent>
  </HaloSelect>;
}

export function TaskSurface({ active, children }: { active: boolean; children: ReactNode }) {
  const effects = useContext(HaloEffects);
  return active ? <MotionConfig reducedMotion={effects ? 'user' : 'always'} skipAnimations={!effects}><BorderBeamCard active={effects} className="ft-task-beam" cardClassName="gap-3 p-3" theme="dark" beamSize="sm">{children}</BorderBeamCard></MotionConfig>
    : <HaloCard padding="sm" translucent={false} interactive={false}>{children}</HaloCard>;
}
