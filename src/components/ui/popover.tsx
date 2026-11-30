import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
  type CSSProperties,
  type HTMLAttributes,
  type ReactNode,
  type RefObject,
} from 'react';
import { createPortal } from 'react-dom';
import { cn } from '../../lib/utils';

/**
 * Shared anchored-popover primitive. One implementation of the fixed-portal
 * menu pattern: viewport clamping on both axes (left accounts for the menu
 * width), up/down flip, maxHeight with scrolling, and scroll/resize tracking.
 *
 * Positions are viewport coordinates — the panel renders via createPortal, so
 * it can never be clipped by ancestor overflow or trapped by ancestor
 * transform/backdrop-filter.
 */

export type PopoverPlacement = 'top' | 'bottom';
export type PopoverWidth = number | 'anchor' | 'anchor-min';

export interface UsePopoverPositionOptions {
  /** Whether the popover is open. */
  open: boolean;
  /** Element to anchor to. Pass `anchorRef` for a stable ref or `anchorEl`
   *  when the element is captured in state (e.g. per-row triggers). */
  anchorRef?: RefObject<HTMLElement | null>;
  anchorEl?: HTMLElement | null;
  /** Horizontal anchoring: align the menu's left ('start') or right ('end')
   *  edge with the anchor. */
  align?: 'start' | 'end';
  /** Preferred side; 'auto' flips upward when there is more room above. */
  side?: PopoverPlacement | 'auto';
  /** Width of the menu: pixels, the anchor's width, or min-width = anchor. */
  width?: PopoverWidth;
  /** Extra minimum width in px (combined with 'anchor-min'). */
  minWidth?: number;
  /** Height cap; the menu scrolls beyond it. Also the flip threshold. */
  maxHeight?: number;
  /** Gap between anchor and menu. */
  offset?: number;
  /** Viewport margin the menu must keep. */
  margin?: number;
}

export interface PopoverPosition {
  style: CSSProperties;
  placement: PopoverPlacement;
}

export function usePopoverPosition({
  open,
  anchorRef,
  anchorEl,
  align = 'start',
  side = 'auto',
  width = 'anchor-min',
  minWidth,
  maxHeight = 320,
  offset = 4,
  margin = 8,
}: UsePopoverPositionOptions): PopoverPosition | null {
  const [position, setPosition] = useState<PopoverPosition | null>(null);

  useLayoutEffect(() => {
    if (!open) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- reset before paint when closed
      setPosition(null);
      return;
    }

    const update = () => {
      const anchor = anchorEl ?? anchorRef?.current;
      if (!anchor || !anchor.isConnected) {
        setPosition(null);
        return;
      }
      const rect = anchor.getBoundingClientRect();
      const vw = window.innerWidth;
      const vh = window.innerHeight;

      const style: CSSProperties = { position: 'fixed' };

      let assumedWidth = minWidth ?? 0;
      if (width === 'anchor') {
        style.width = rect.width;
        assumedWidth = Math.max(assumedWidth, rect.width);
      } else if (typeof width === 'number') {
        style.width = width;
        assumedWidth = width;
      } else {
        // 'anchor-min' (default): at least the anchor width, may grow with
        // content up to the viewport margin.
        style.minWidth = Math.max(rect.width, minWidth ?? 0);
        assumedWidth = Math.max(rect.width, minWidth ?? 0);
      }
      style.maxWidth = vw - margin * 2;
      assumedWidth = Math.min(assumedWidth, style.maxWidth as number);

      const rawLeft = align === 'end' ? rect.right - assumedWidth : rect.left;
      style.left = Math.min(
        Math.max(rawLeft, margin),
        Math.max(margin, vw - margin - assumedWidth),
      );

      const spaceBelow = Math.max(0, vh - rect.bottom - offset - margin);
      const spaceAbove = Math.max(0, rect.top - offset - margin);
      const placement: PopoverPlacement =
        side === 'top' ||
        (side === 'auto' && spaceBelow < maxHeight && spaceAbove > spaceBelow)
          ? 'top'
          : 'bottom';

      if (placement === 'bottom') {
        style.top = rect.bottom + offset;
        style.maxHeight = Math.min(maxHeight, spaceBelow);
      } else {
        // Bottom anchoring lets the panel grow upward from the anchor
        // regardless of its rendered height — no height estimation needed.
        style.bottom = vh - rect.top + offset;
        style.maxHeight = Math.min(maxHeight, spaceAbove);
      }

      setPosition({ style, placement });
    };

    // eslint-disable-next-line react-hooks/set-state-in-effect -- measuring anchors must run before paint, not in render
    update();
    window.addEventListener('resize', update);
    window.addEventListener('scroll', update, true);
    return () => {
      window.removeEventListener('resize', update);
      window.removeEventListener('scroll', update, true);
    };
  }, [open, anchorEl, anchorRef, align, side, width, minWidth, maxHeight, offset, margin]);

  return position;
}

/**
 * Outside-click (mousedown) + Escape dismissal shared by all popovers.
 * `insideRefs` are treated as part of the popover (trigger + panel).
 */
export function usePopoverDismiss(
  open: boolean,
  insideRefs: Array<RefObject<HTMLElement | null>>,
  onClose: () => void,
): void {
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      const inside = insideRefs.some(ref => ref.current?.contains(target));
      if (!inside) onClose();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open, insideRefs, onClose]);
}

/** Unified menu surface — one background/border/shadow for every popover. */
export const POPOVER_SURFACE_CLASS =
  'z-popover rounded-lg border border-white/10 bg-vsc-panel/95 shadow-2xl shadow-black/50 backdrop-blur-xl';

export interface PopoverPanelProps extends UsePopoverPositionOptions {
  onClose: () => void;
  children: ReactNode;
  className?: string;
  style?: CSSProperties;
  /** Extra attributes spread onto the panel element (role, aria-*, data-*). */
  panelProps?: HTMLAttributes<HTMLDivElement>;
}

/**
 * Fixed-position, portaled panel anchored to a trigger element. Handles
 * positioning, dismissal, surface styling and scrolling — consumers only
 * provide the content.
 */
export function PopoverPanel({
  open,
  onClose,
  children,
  className,
  style,
  panelProps,
  ...options
}: PopoverPanelProps) {
  const [panelEl, setPanelEl] = useState<HTMLDivElement | null>(null);
  const position = usePopoverPosition({ ...options, open });
  // Getter keeps the anchor lookup lazy — anchorRef.current may attach after
  // the first render, a snapshot would freeze it as null.
  const insideRefs = useMemo(
    () => [
      {
        get current() {
          return options.anchorEl ?? options.anchorRef?.current ?? null;
        },
      } as RefObject<HTMLElement | null>,
      { current: panelEl } as RefObject<HTMLElement | null>,
    ],
    [options.anchorEl, options.anchorRef, panelEl],
  );
  usePopoverDismiss(open, insideRefs, onClose);

  if (!open || !position) return null;

  return createPortal(
    <div
      ref={setPanelEl}
      style={{ ...position.style, ...style }}
      className={cn(
        POPOVER_SURFACE_CLASS,
        'animate-fade-in overflow-y-auto',
        position.placement === 'top' ? 'origin-bottom' : 'origin-top',
        className,
      )}
      {...panelProps}
    >
      {children}
    </div>,
    document.body,
  );
}
