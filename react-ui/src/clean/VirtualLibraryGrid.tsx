import { AutoScroller, Cursor, Feedback, PointerActivationConstraints, PreventSelection } from '@dnd-kit/dom';
import { DragDropProvider, PointerSensor, useDraggable, type DragDropManager } from '@dnd-kit/react';
import { useWindowVirtualizer } from '@tanstack/react-virtual';
import { motion, MotionConfig, MotionConfigContext, moveItem, spring } from 'motion/react';
import { animate } from 'motion/mini';
import { memo, useCallback, useContext, useLayoutEffect, useMemo, useRef, useState, type ContextType, type ReactNode, type RefObject } from 'react';
import { CardDragContext } from './CleanControls';
import type { DragTuning } from './LibraryDragPanel';

type Cell = { id: number; highlighted: boolean; content: ReactNode };
type Props = {
  grid: RefObject<HTMLDivElement | null>;
  cells: Cell[];
  disabled: boolean;
  tuning: RefObject<DragTuning>;
  reduced: boolean;
  onDrop: (ids: number[]) => void;
  jumpTo: RefObject<((id: number) => boolean) | null>;
};
type Point = { x: number; y: number };
type Grab = {
  id: number; from: number; to: number; offset: Point; pointer: Point; manager: DragDropManager;
};
type Geometry = { left: number; top: number; width: number; height: number; gap: number; cols: number };
const initial: Geometry = { left: 0, top: 0, width: 0, height: 0, gap: 16, cols: 1 };
const interactive = 'a,button,input,textarea,select,summary,[role="button"],[role="combobox"],[role="alert"],[contenteditable],.clean-selectable,.clean-source-title,code,pre';

// Keep the actual card (including the running beam) in the browser's top layer.
// Only its empty slot needs to stay mounted when the origin scrolls offscreen.
const plugins = [
  Feedback.configure({ feedback: 'move', dropAnimation: null }),
  AutoScroller.configure({ threshold: { x: 0, y: 0.12 }, acceleration: 42 }),
  Cursor, PreventSelection,
];

function destination(gesture: Grab, box: Geometry, count: number) {
  const x = gesture.pointer.x + gesture.offset.x - box.left;
  const y = gesture.pointer.y + gesture.offset.y + window.scrollY - box.top;
  const column = Math.max(0, Math.min(box.cols - 1, Math.floor((x + box.gap / 2) * box.cols / (box.width + box.gap))));
  const row = Math.max(0, Math.floor((y + box.gap / 2) / (box.height + box.gap)));
  return Math.min(count - 1, row * box.cols + column);
}

// A visual index changes only between the origin and the insertion point.
// Keep DOM order stable until release, even on a long upward drag.
function previewIndex(i: number, from: number, to: number) {
  if (i > from && i <= to) return i - 1;
  if (i < from && i >= to) return i + 1;
  return i;
}

const VirtualCard = memo(function VirtualCard({ cell, index, position, geometry, lifted, dim, disabled, reduced, settings, track, release, inherited }: {
  inherited: ContextType<typeof MotionConfigContext>;
  cell: Cell; index: number; position: number; geometry: Geometry;
  lifted: boolean; dim: boolean; disabled: boolean; reduced: boolean; settings: DragTuning;
  track: (node: HTMLDivElement | null) => void | (() => void);
  release: RefObject<({ id: number } & Point) | null>;
}) {
  const { ref } = useDraggable({ id: cell.id, disabled });
  const { width, height, cols, gap } = geometry;
  const step = (width + gap) / cols;
  const left = (position % cols) * step;
  const top = Math.floor(position / cols) * (height + gap);
  const shift = useRef<HTMLDivElement>(null);
  const prev = useRef({ left, top, geometry, index });
  const running = useRef<ReturnType<typeof animate> | null>(null);
  useLayoutEffect(() => () => { running.current?.cancel(); }, []);
  useLayoutEffect(() => {
    const node = shift.current!;
    const last = prev.current;
    prev.current = { left, top, geometry, index };
    const drop = release.current?.id === cell.id ? release.current : null;
    const reset = reduced || lifted || document.hidden || last.geometry !== geometry;
    // Confirming a preview changes indices, but neighbours already have
    // the right target. Let their in-flight movements finish.
    if (!reset && !drop && last.left === left && last.top === top) return;
    let x = (drop?.x ?? last.left) - left;
    let y = (drop?.y ?? last.top) - top;
    if (running.current) {
      if (!reset && !drop) {
        // The slot has moved, but the old transform still represents the
        // remaining distance to the previous target. Sample before cancel.
        const transform = getComputedStyle(node).transform;
        if (transform !== 'none') {
          const matrix = new DOMMatrixReadOnly(transform);
          x += matrix.m41;
          y += matrix.m42;
        }
      }
      running.current.cancel();
      running.current = null;
      node.style.zIndex = '';
    }
    if (reset || (!release.current && last.index !== index)) return;
    if ((!x && !y) || (drop && Math.abs(y) > window.innerHeight)) return;
    // The browser top layer ends on pointer-up. Keep the returning card
    // above siblings for the remainder of its own spring, including Esc.
    if (drop) node.style.zIndex = '1';
    // motion/mini takes the spring generator itself, separate from the scale spring.
    const run = animate(node, { transform: ['translate3d(' + x + 'px,' + y + 'px,0)', 'translate3d(0,0,0)'] },
      drop ? { type: spring, stiffness: 576, damping: 48 * (1 - settings.bounce) }
        : { duration: settings.shiftMs / 1000, ease: 'easeOut' });
    running.current = run;
    run.then(() => {
      if (running.current !== run) return;
      running.current = null;
      node.style.zIndex = '';
    });
  }, [geometry, index, left, top, lifted, reduced, release, settings]);

  return <div ref={track} data-clean-card={cell.id} data-index={index}
    className="absolute grid min-w-0 rounded-xl" style={{ top, left, width: step - gap, minHeight: height }}>
    <div ref={shift} className="grid min-w-0">
      <div ref={ref} className="grid min-w-0" data-lifted={lifted || undefined}>
        <motion.div initial={false} animate={{ scale: lifted && !reduced ? settings.scale : 1 }}
          transition={reduced ? { duration: 0 } : lifted ? { duration: settings.liftMs / 1000, ease: [0.22, 0.08, 0.24, 1] }
            : { type: 'spring', duration: 0.32, bounce: settings.bounce }}
          className={`relative isolate min-w-0 rounded-xl ${cell.highlighted ? 'clean-card-highlighted' : ''} ${disabled ? '' : '[&_.clean-card-cover-frame]:cursor-grab'}`}>
          <CardDragContext.Provider value={lifted ? 'lifted' : 'idle'}>
            <MotionConfigContext.Provider value={inherited}>{cell.content}</MotionConfigContext.Provider>
          </CardDragContext.Provider>
          <motion.div aria-hidden="true" data-drag-mask="" className="pointer-events-none absolute inset-0 z-10 rounded-xl bg-card"
            initial={false} animate={{ opacity: dim ? settings.mask : 0 }}
            transition={{ duration: reduced || lifted ? 0 : (dim ? settings.fadeInMs : settings.fadeOutMs) / 1000, ease: dim ? 'easeInOut' : 'easeOut' }} />
        </motion.div>
      </div>
    </div>
  </div>;
});

export function VirtualLibraryGrid({ grid, cells, tuning, disabled, reduced, onDrop, jumpTo }: Props) {
  const inherited = useContext(MotionConfigContext);
  const ids = useMemo(() => cells.map(cell => cell.id), [cells]);
  const order = useMemo(() => ids.join(','), [ids]);
  const pendingJump = useRef<number | null>(null);
  const [box, setBox] = useState(initial);
  const [preview, setPreview] = useState<{ from: number; to: number } | null>(null);
  const gesture = useRef<Grab | null>(null);
  const release = useRef<({ id: number } & Point) | null>(null);
  const blocked = disabled || ids.length < 2;
  const sensors = useMemo(() => [PointerSensor.configure({
    preventActivation: event => event.target instanceof Element && Boolean(event.target.closest(interactive)),
    activationConstraints: (event, source) => [new PointerActivationConstraints.Delay({
      value: tuning.current.holdMs, tolerance: event.pointerType === 'mouse' ? (source.element?.clientWidth ?? 128) / 2 : 7,
    })],
  })], [tuning]);

  const measureGrid = useCallback(() => {
    const root = grid.current;
    if (!root?.offsetWidth) return;
    const rect = root.getBoundingClientRect();
    const computed = getComputedStyle(root);
    const cols = Number(computed.getPropertyValue('--media-columns')) || 1;
    const gap = parseFloat(computed.columnGap);
    const top = Math.round(rect.top + window.scrollY);
    const { left, width } = rect;
    setBox(old => old.width === width && old.left === left && old.top === top && old.cols === cols && old.gap === gap
      ? old : { left, top, width, gap, cols, height: old.width === width && cols === old.cols ? old.height : 0 });
  }, [grid]);
  useLayoutEffect(() => {
    const root = grid.current!;
    const resize = new ResizeObserver(measureGrid);
    resize.observe(root);
    // The toolbar can collapse or wrap independently of the window.
    resize.observe(root.closest('.clean-page') ?? root);
    measureGrid();
    return () => resize.disconnect();
  }, [grid, measureGrid]);

  // Use a shared row pitch, as in the original equal-height CSS grid.
  // Observe only the mounted window. Long notes and status rows can grow it.
  const track = useMemo(() => {
    const rows = new ResizeObserver(entries => {
      let height = 0;
      for (const entry of entries) {
        if (entry.target.isConnected && !entry.target.querySelector('[data-lifted]'))
          height = Math.max(height, entry.borderBoxSize[0].blockSize);
      }
      if (height) setBox(old => height > old.height ? { ...old, height } : old);
    });
    return (node: HTMLDivElement | null) => {
      if (!node) return;
      rows.observe(node);
      return () => rows.unobserve(node);
    };
  }, []);
  const { cols, height, gap } = box;
  const rowHeight = height || 420;
  const count = Math.ceil(ids.length / cols);
  const rows = useWindowVirtualizer({
    count, estimateSize: () => rowHeight, gap, overscan: 2,
    scrollMargin: box.top, scrollPaddingStart: 96,
  });
  // A newly mounted card with more tags can raise the pitch of all rows.
  // Keep the visible row anchored, or the last row if already at the bottom.
  const previousHeight = useRef(0);
  useLayoutEffect(() => {
    const old = previousHeight.current;
    previousHeight.current = height;
    rows.measure();
    if (!old || height <= old || window.scrollY <= box.top) return;
    const growth = height - old;
    const bottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - growth * count - 2;
    const row = bottom ? count : Math.floor((window.scrollY - box.top) / (old + gap));
    if (row > 0) window.scrollBy({ top: row * growth, behavior: 'instant' });
  }, [rows, height, count, box.top, gap]);
  useLayoutEffect(() => {
    jumpTo.current = id => {
      const i = ids.indexOf(id);
      if (i < 0) return false;
      if (!grid.current?.offsetWidth || !height) {
        pendingJump.current = id;
        return true;
      }
      pendingJump.current = null;
      rows.scrollToIndex(Math.floor(i / cols), { align: 'start', behavior: 'instant' });
      return true;
    };
    if (pendingJump.current !== null && !jumpTo.current(pendingJump.current)) pendingJump.current = null;
    return () => { jumpTo.current = null; };
  }, [grid, jumpTo, rows, ids, cols, height]);

  const update = useCallback((point?: Point) => {
    const g = gesture.current;
    if (!g) return;
    if (point) g.pointer = point;
    const to = destination(g, box, ids.length);
    if (g.to !== to) {
      g.to = to;
      setPreview({ from: g.from, to });
    }
  }, [box, ids.length]);
  const dragging = preview !== null;
  useLayoutEffect(() => {
    if (!dragging) {
      release.current = null;
      return;
    }
    const cancel = () => gesture.current?.manager.actions.stop({ canceled: true });
    const scroll = () => update();
    if (blocked) cancel();
    window.addEventListener('scroll', scroll, { passive: true });
    window.addEventListener('blur', cancel);
    document.addEventListener('visibilitychange', cancel);
    return () => {
      window.removeEventListener('scroll', scroll);
      window.removeEventListener('blur', cancel);
      document.removeEventListener('visibilitychange', cancel);
    };
  }, [blocked, dragging, update]);
  useLayoutEffect(() => () => {
    gesture.current?.manager.actions.stop({ canceled: true });
  }, [order]);

  const from = preview?.from ?? -1;
  const to = preview?.to ?? -1;
  const mounted: number[] = [];
  for (const row of rows.getVirtualItems()) {
    for (let i = row.index * cols; i < Math.min(ids.length, (row.index + 1) * cols); i++) mounted.push(i);
  }
  if (from >= 0 && from < ids.length && !mounted.includes(from)) {
    if (from < mounted[0]) mounted.unshift(from);
    else mounted.push(from);
  }
  return <DragDropProvider sensors={sensors} plugins={plugins}
    onBeforeDragStart={event => {
      if (blocked || !height || document.hidden || !grid.current?.offsetWidth) event.preventDefault();
    }}
    onDragStart={({ operation }, manager) => {
      const id = Number(operation.source?.id);
      const index = ids.indexOf(id);
      const rect = operation.source?.element?.getBoundingClientRect();
      if (index < 0 || !rect) return manager.actions.stop({ canceled: true });
      const pointer = operation.position.initial;
      const offset = { x: rect.left + rect.width / 2 - pointer.x, y: rect.top + rect.height / 2 - pointer.y };
      gesture.current = { id, from: index, to: index, offset, pointer, manager };
      setPreview({ from: index, to: index });
    }}
    onDragMove={event => update(event.to ?? event.operation.position.current)}
    onDragEnd={({ canceled, nativeEvent }) => {
      const g = gesture.current;
      if (!g) return;
      gesture.current = null;
      if (nativeEvent instanceof PointerEvent && !canceled) g.pointer = { x: nativeEvent.clientX, y: nativeEvent.clientY };
      const end = canceled || blocked ? g.from : destination(g, box, ids.length);
      release.current = {
        id: g.id, x: g.pointer.x + g.offset.x - box.left - ((box.width + gap) / cols - gap) / 2,
        y: g.pointer.y + g.offset.y + window.scrollY - box.top - height / 2,
      };
      if (end !== g.from && ids[g.from] === g.id) onDrop(moveItem(ids, g.from, end));
      setPreview(null);
    }}>
    <div ref={grid} data-library-mode="virtual" className="relative min-w-0 gap-4 clean-media-grid clean-library-grid"
      style={{ height: Math.max(0, count * (rowHeight + gap) - gap), overflowAnchor: 'none' }}>
      {/* Motion captures skipAnimations on mount. The draggable wrappers
          use the live reduced flag, while card content keeps app settings. */}
      <MotionConfig reducedMotion="user" skipAnimations={false}>
        {box.width > 0 && mounted.map(index => {
          const cell = cells[index];
          return <VirtualCard key={cell.id} cell={cell} index={index} geometry={box} track={track} inherited={inherited}
            position={previewIndex(index, from, to)} dim={from >= 0 && from !== index} lifted={from === index}
            settings={tuning.current} disabled={blocked} reduced={reduced} release={release} />;
        })}
      </MotionConfig>
    </div>
  </DragDropProvider>;
}

