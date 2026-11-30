import { useRef, useState } from 'react';
import { MoreHorizontal } from 'lucide-react';

import { cn } from '@/lib/utils';
import { IconButton } from './IconButton';
import { PopoverPanel } from './popover';

export interface OverflowMenuItem {
  /** Stable id for keys. */
  id: string;
  /** Item label. */
  label: string;
  /** Optional left icon. */
  icon?: React.ReactNode;
  /** Click handler. */
  onSelect: () => void;
  /** Visual tone for the item. */
  tone?: 'default' | 'danger';
  /** Disabled state. */
  disabled?: boolean;
  /** Reason shown as a tooltip when the item is disabled. */
  disabledReason?: string;
  /** Optional data-testid for the item button. */
  testId?: string;
}

export interface OverflowMenuProps {
  items: OverflowMenuItem[];
  /** Tooltip / aria-label for the trigger. */
  triggerLabel?: string;
  /** Custom trigger icon. Defaults to MoreHorizontal. */
  triggerIcon?: React.ReactNode;
  /** Trigger size, passed to IconButton. */
  size?: 'sm' | 'md';
  /** Visual variant of the trigger. */
  triggerVariant?: 'default' | 'ghost';
  /** Extra classes for the trigger IconButton (e.g. an accent color when
   *  the action is active — merged after the variant classes via cn). */
  triggerClassName?: string;
  /** Optional data-testid for the trigger button. */
  triggerTestId?: string;
  className?: string;
}

/**
 * Minimal kebab/overflow menu. Use to hide secondary or rare actions
 * (developer/debug utilities, destructive variants, etc.) behind a
 * single ⋯ button next to the primary action cluster.
 */
export function OverflowMenu({
  items,
  triggerLabel,
  triggerIcon,
  size = 'md',
  triggerVariant = 'ghost',
  triggerClassName,
  triggerTestId,
  className,
}: OverflowMenuProps) {
  const [isOpen, setIsOpen] = useState(false);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  const menu = (
    <PopoverPanel
      open={isOpen}
      anchorRef={triggerRef}
      onClose={() => setIsOpen(false)}
      width={200}
      align="end"
      panelProps={{ role: 'menu' }}
    >
      {items.map(item => (
        <button
          key={item.id}
          type="button"
          role="menuitem"
          aria-disabled={item.disabled || undefined}
          title={item.disabled ? item.disabledReason : undefined}
          data-testid={item.testId}
          onClick={() => {
            if (item.disabled) return;
            setIsOpen(false);
            item.onSelect();
          }}
          className={cn(
            'w-full flex items-center gap-2 px-3 py-2 text-xs text-left transition-colors',
            item.tone === 'danger'
              ? 'text-red-300 hover:bg-red-500/10 hover:text-red-200'
              : 'text-slate-300 hover:bg-white/5 hover:text-white',
            item.disabled && 'opacity-40 cursor-not-allowed hover:bg-transparent'
          )}
        >
          {item.icon ? <span className="shrink-0">{item.icon}</span> : null}
          <span className="flex-1">{item.label}</span>
        </button>
      ))}
    </PopoverPanel>
  );

  return (
    <div className={cn('inline-flex', className)}>
      <IconButton
        ref={triggerRef}
        size={size}
        variant={triggerVariant}
        onClick={() => setIsOpen(prev => !prev)}
        aria-label={triggerLabel ?? 'More'}
        aria-haspopup="menu"
        aria-expanded={isOpen}
        className={triggerClassName}
        data-testid={triggerTestId}
      >
        {triggerIcon ?? <MoreHorizontal size={16} />}
      </IconButton>
      {menu}
    </div>
  );
}
