import type { ReactNode } from 'react';
import { Command } from 'cmdk';
import { Search } from 'lucide-react';

interface SearchPaletteDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Accessible dialog label. */
  label: string;
  searchPlaceholder: string;
  /** Optional keyboard-hint line rendered in the footer. */
  footerHint?: string;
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
 */
export function SearchPaletteDialog({
  open,
  onOpenChange,
  label,
  searchPlaceholder,
  footerHint,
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

      {/* Dialog */}
      <div className="fixed top-[15%] left-1/2 -translate-x-1/2 w-full max-w-xl px-4">
        <div
          className="rounded-xl overflow-hidden shadow-2xl bg-vsc-panel-solid"
          style={{ border: '1px solid rgba(255,255,255,0.1)' }}
        >
          {/* Search input */}
          <div className="flex items-center px-4 border-b border-white/5">
            <Search className="w-4 h-4 text-slate-500 mr-3" />
            <Command.Input
              autoFocus
              placeholder={searchPlaceholder}
              className="w-full h-12 bg-transparent text-sm text-slate-200 placeholder-slate-500 focus:outline-none"
            />
            <kbd className="px-2 py-1 text-[10px] text-slate-500 bg-white/5 rounded">ESC</kbd>
          </div>

          {children}

          {footerHint && (
            <div className="px-4 py-2 border-t border-white/5 text-[11px] text-slate-600">
              {footerHint}
            </div>
          )}
        </div>
      </div>
    </Command.Dialog>
  );
}
