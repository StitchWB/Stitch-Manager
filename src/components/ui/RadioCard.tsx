import type { ButtonHTMLAttributes, ReactNode } from 'react';

import { cn } from '../../lib/utils';

export interface RadioCardProps
  extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'onSelect' | 'title'> {
  selected: boolean;
  onSelect: () => void;
  title: ReactNode;
  description?: ReactNode;
}

export function RadioCard({
  selected,
  onSelect,
  title,
  description,
  disabled = false,
  className,
  ...buttonProps
}: RadioCardProps) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      disabled={disabled}
      onClick={onSelect}
      className={cn(
        'flex flex-col gap-1 rounded-md border p-2 text-left transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-50',
        selected
          ? 'border-indigo-400/60 bg-indigo-500/10'
          : 'border-white/10 hover:border-white/25',
        className,
      )}
      {...buttonProps}
    >
      <span className="flex items-start gap-2">
        <span
          aria-hidden
          className={cn(
            'mt-0.5 h-3 w-3 shrink-0 rounded-full border transition-colors duration-150',
            selected ? 'border-indigo-300 bg-indigo-400' : 'border-white/30 bg-transparent',
          )}
        />
        <span className="min-w-0 flex-1 text-xs font-medium text-white">{title}</span>
      </span>
      {description ? <span className="text-2xs text-slate-400">{description}</span> : null}
    </button>
  );
}
