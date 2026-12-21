import type { ReactNode } from 'react';
import { Command } from 'cmdk';
import { Search } from 'lucide-react';

import { cn } from '../../lib/utils';

interface SearchPaletteDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Accessible dialog label. */
  label: string;
  searchPlaceholder: string;
  /** Optional keyboard-hint line rendered in the footer. */
  footerHint?: string;
  /** Optional richer footer content. Takes precedence over footerHint. */
  footer?: ReactNode;
  /** Width utility for the dialog shell. Defaults to the compact palette width. */
  widthClassName?: string;
  /** Mirrors Command.Input's onValueChange so callers can render query-aware empty states. */
  onSearchValueChange?: (search: string) => void;
  /**
   * Palette content — typically a `<Command.List>` with `<Command.Group>` /
   * `<Command.Item>` rows. Rendered inside the cmdk root, so filtering and
   * keyboard navigation work out of the box.
   */
  children: ReactNode;
}

/**
 * Command-palette style modal: centered overlay with an autofocused search
 * input and a keyboard-navigable result list (cmdk). Used for dense pickers
 * with many options — provider selection, model pickers, quick actions.
 *
 * Density matches the cockpit UI: compact input/rows, subtle white/10 active
 * states instead of loud accent fills. The dialog height is viewport-capped
 * so the palette never overflows small windows.
 */
export function SearchPaletteDialog({
  open,
  onOpenChange,
  label,
  searchPlaceholder,
  footerHint,
  footer,
  widthClassName = 'max-w-xl',
  onSearchValueChange,
  children,
}: SearchPaletteDialogProps) {
  return (
    <Command.Dialog
      open={open}
      onOpenChange={onOpenChange}
      label={label}
      className="fixed inset-0 z-modal"
    >
      {/* Backdrop */}
      <div className="fixed inset-0 bg-black/50 backdrop-blur-sm" onClick={() => onOpenChange(false)} />

      {/* Dialog — height capped to viewport, list scrolls internally */}
      <div className={cn('fixed top-[8%] left-1/2 -translate-x-1/2 w-full px-4 max-h-[84vh] flex flex-col', widthClassName)}>
        <div
          className="rounded-xl overflow-hidden shadow-2xl bg-vsc-panel-solid border border-white/[0.07] flex flex-col min-h-0"
        >
          {/* Search input */}
          <div className="flex items-center gap-2.5 px-3 border-b border-white/5 shrink-0">
            <Search className="w-3.5 h-3.5 text-slate-500" />
            <Command.Input
              autoFocus
              placeholder={searchPlaceholder}
              onValueChange={onSearchValueChange}
              className="w-full h-9 bg-transparent text-xs text-slate-200 placeholder-slate-500 focus:outline-none"
            />
            <kbd className="px-1.5 py-0.5 text-[9px] text-slate-500 bg-white/5 rounded">ESC</kbd>
          </div>

          {children}

          {footer ?? (footerHint ? (
            <div className="px-3 py-1.5 border-t border-white/5 text-[10px] text-slate-600 shrink-0">
              {footerHint}
            </div>
          ) : null)}
        </div>
      </div>
    </Command.Dialog>
  );
}
