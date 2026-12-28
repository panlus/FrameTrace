import { t } from './i18n';
import { useId, useState, type RefObject } from 'react';
import { Slider } from 'radix-ui';
import { Button } from '../components/ui/button';
import { BeamHover } from './CleanControls';

export type DragTuning = {
  holdMs: number;
  scale: number;
  liftMs: number;
  shiftMs: number;
  bounce: number;
  mask: number;
  fadeInMs: number;
  fadeOutMs: number;
};

export const defaultTuning: DragTuning = {
  holdMs: 50,
  scale: 1.05,
  liftMs: 30,
  shiftMs: 150,
  bounce: 0.3,
  mask: 0.7,
  fadeInMs: 150,
  fadeOutMs: 300,
};

const milliseconds = (n: number) => `${n} ms`;
const percent = (n: number) => `${Math.round(n * 100)}%`;
const controls = [
  { key: 'holdMs', get label() { return t('长按触发', 'Hold time'); }, min: 50, max: 900, step: 25, format: milliseconds },
  { key: 'scale', get label() { return t('拿起放大', 'Scale'); }, min: 1, max: 1.08, step: 0.005, format: (n: number) => t(`${n.toFixed(3)} 倍`, `${n.toFixed(3)}×`) },
  { key: 'liftMs', get label() { return t('放大时长', 'Lift time'); }, min: 0, max: 500, step: 10, format: milliseconds },
  { key: 'shiftMs', get label() { return t('让位时长', 'Shift time'); }, min: 80, max: 420, step: 10, format: milliseconds },
  { key: 'bounce', get label() { return t('松手回弹', 'Bounce'); }, min: 0, max: 0.5, step: 0.01, format: percent },
  { key: 'mask', get label() { return t('其他卡片遮罩', 'Dimming'); }, min: 0, max: 0.7, step: 0.01, format: percent },
  { key: 'fadeInMs', get label() { return t('遮罩淡入', 'Fade in'); }, min: 0, max: 900, step: 10, format: milliseconds },
  { key: 'fadeOutMs', get label() { return t('遮罩淡出', 'Fade out'); }, min: 0, max: 900, step: 10, format: milliseconds },
] as const;

export function LibraryDragPanel({ tuning, reduced, onToggle }: {
  tuning: RefObject<DragTuning>; reduced: boolean; onToggle?: () => void;
}) {
  // Keep slider updates local, even when the library contains hundreds of cards.
  const [value, setValue] = useState(defaultTuning);
  function onChange(next: DragTuning) {
    tuning.current = next;
    setValue(next);
  }
  const [expanded, setExpanded] = useState(true);
  const controlsId = useId();

  return <section aria-label={t("拖拽调节", 'Drag settings')} className="@container min-w-0 rounded-xl border border-solid border-border bg-card px-4 py-2.5 text-card-foreground">
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
      <h2 className="m-0 text-sm font-semibold">{t("拖拽调节", 'Drag settings')}</h2>
      <div className="order-last flex basis-full flex-wrap gap-x-2 text-xs leading-5 text-muted-foreground @2xl:order-none @2xl:flex-1">
        <span>{t("长按封面或卡片空白处拖拽，按", 'Hold the cover or an empty area to drag. Press')} <strong className="font-bold text-primary">Esc</strong> {t("取消。", 'to cancel.')}</span>
        <span>{t("仅本页预览，刷新网页复原。", 'Preview only. Reload to reset.')}</span>
        {reduced && <strong className="font-bold text-primary">{t("已减少动态", 'Reduced motion')}</strong>}
        {onToggle && <BeamHover><Button type="button" variant="outline" size="xs" className="text-primary" aria-pressed={!reduced} onClick={onToggle}>
          {reduced ? t('仅试用拖拽动效', 'Preview drag motion') : t('恢复减少动态', 'Restore reduced motion')}
        </Button></BeamHover>}
      </div>
      <div className="ml-auto flex items-center gap-2">
        <BeamHover>
          <Button type="button" variant="secondary" size="sm" className="rounded-lg px-2 text-xs"
            onClick={() => onChange({ ...defaultTuning })}>{t("恢复默认参数", 'Reset')}</Button>
        </BeamHover>
        <BeamHover>
          <Button type="button" variant="ghost" size="sm" className="rounded-lg px-2 text-xs"
            aria-expanded={expanded} aria-controls={controlsId} onClick={() => setExpanded(open => !open)}>
            {expanded ? t('收起', 'Collapse') : t('展开', 'Expand')}
          </Button>
        </BeamHover>
      </div>
    </div>
    <div id={controlsId} hidden={!expanded}>
      <div className="mt-2 grid gap-x-5 gap-y-1 text-xs @xl:grid-cols-2 @3xl:grid-cols-4">
        {controls.map(({ key, label, min, max, step, format }) => {
          const display = format(value[key]);
          return <div key={key} className="grid min-w-0 grid-cols-[6em_minmax(0,1fr)_5em] items-center gap-x-2 @xl:grid-cols-[1fr_auto]">
            <span>{label}</span>
            <Slider.Root className="relative flex h-8 touch-none select-none items-center @xl:order-last @xl:col-span-2"
              min={min} max={max} step={step} value={[value[key]]}
              onValueChange={([next]) => onChange({ ...value, [key]: next })}>
              <Slider.Track className="relative h-1 grow rounded-full bg-input">
                <Slider.Range className="absolute h-full rounded-full bg-primary" />
              </Slider.Track>
              <Slider.Thumb aria-label={label} aria-valuetext={display}
                className="block size-4 rounded-full bg-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring" />
            </Slider.Root>
            <span className="text-right font-bold whitespace-nowrap text-primary tabular-nums">{display}</span>
          </div>;
        })}
      </div>
    </div>
  </section>;
}
