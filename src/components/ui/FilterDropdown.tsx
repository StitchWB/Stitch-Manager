import {
  useState,
  useEffect,
  useRef,
  useCallback,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { ChevronDown } from 'lucide-react';
import { cn } from '../../lib/utils';
import {
  POPOVER_SURFACE_CLASS,
  usePopoverDismiss,
  usePopoverPosition,
} from './popover';

export interface FilterOption<T = string> {
  value: T;
  label: string;
  icon?: ReactNode;
  dot?: string | null; // CSS class for colored dot (e.g., 'bg-emerald-500')
  count?: number;
}

export interface FilterDropdownProps<T = string> {
  value: T;
  onChange: (value: T) => void;
  options: FilterOption<T>[];
  icon?: ReactNode;
  label?: string;
  placeholder?: string;
  className?: string;
  triggerClassName?: string;
  menuClassName?: string;
  /** Show as active/filtered when value is not the first option */
  showActiveState?: boolean;
}

export function FilterDropdown<T = string>({
  value,
  onChange,
  options,
  icon,
  label,
  placeholder,
  className = '',
  triggerClassName,
  menuClassName,
  showActiveState = false,
}: FilterDropdownProps<T>) {
  const [isOpen, setIsOpen] = useState(false);
  const [focusedIndex, setFocusedIndex] = useState(0);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const selectedOption = options.find(opt => opt.value === value);
  const isActive = showActiveState && value !== options[0]?.value;

  const closeMenu = useCallback(() => {
    setIsOpen(false);
  }, []);

  const popover = usePopoverPosition({
    open: isOpen,
    anchorRef: dropdownRef,
    width: 'anchor-min',
    maxHeight: 288,
    margin: 8,
  });
  usePopoverDismiss(isOpen, [dropdownRef, menuRef], closeMenu);

  // Keyboard navigation
  useEffect(() => {
    if (!isOpen) return;

    const handleKeyDown = (e: KeyboardEvent) => {
      switch (e.key) {
        case 'ArrowDown':
          e.preventDefault();
          setFocusedIndex(prev => (prev + 1) % options.length);
          break;
        case 'ArrowUp':
          e.preventDefault();
          setFocusedIndex(prev => (prev - 1 + options.length) % options.length);
          break;
        case 'Enter':
          e.preventDefault();
          onChange(options[focusedIndex].value);
          closeMenu();
          break;
        case 'Escape':
          e.preventDefault();
          closeMenu();
          break;
      }
    };

    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, focusedIndex, options, onChange, closeMenu]);

  // Reset focused index when opening to current selection
  useEffect(() => {
    if (!isOpen) return;
    const currentIndex = options.findIndex(opt => opt.value === value);
    queueMicrotask(() => setFocusedIndex(currentIndex >= 0 ? currentIndex : 0));
  }, [isOpen, value, options]);

  return (
    <div ref={dropdownRef} className={cn('relative', className)}>
      {/* Trigger Button */}
      <button
        type="button"
        onClick={() => {
          if (isOpen) closeMenu();
          else setIsOpen(true);
        }}
        aria-haspopup="listbox"
        aria-expanded={isOpen}
        className={cn(
          'inline-flex h-8 items-center gap-1.5 rounded-lg border px-3 text-xs font-medium transition-all duration-200',
          isActive
            ? 'border-indigo-500/35 bg-indigo-500/12 text-indigo-200'
            : 'border-white/10 bg-white/[0.02] text-slate-300 hover:bg-white/5 hover:text-white',
          triggerClassName
        )}
      >
        {icon && <span className="w-3.5 h-3.5 flex items-center justify-center shrink-0">{icon}</span>}
        {label && <span>{label}:</span>}
        <span>{selectedOption?.label || placeholder || 'Select...'}</span>
        {selectedOption?.count !== undefined && (
          <span className="text-xs text-slate-400 tabular-nums">({selectedOption.count})</span>
        )}
        <ChevronDown className={cn('w-3 h-3 transition-transform', isOpen && 'rotate-180')} />
      </button>

      {/* Dropdown Menu */}
      {isOpen && popover
        ? createPortal(
            <div
              ref={menuRef}
              style={popover.style}
              className={cn(
                POPOVER_SURFACE_CLASS,
                'overflow-y-auto animate-fade-in',
                popover.placement === 'top' ? 'origin-bottom' : 'origin-top',
                menuClassName
              )}
              role="listbox"
            >
              {options.map((option, index) => (
                <button
                  type="button"
                  key={String(option.value)}
                  onClick={() => {
                    onChange(option.value);
                    closeMenu();
                  }}
                  onMouseEnter={() => setFocusedIndex(index)}
                  className={cn(
                    'flex w-full items-center gap-2 px-3 py-2 text-xs transition-colors',
                    value === option.value && 'bg-white/10 text-white',
                    focusedIndex === index && 'bg-white/5',
                    value !== option.value &&
                      focusedIndex !== index &&
                      'text-slate-300/70 hover:bg-white/5 hover:text-white'
                  )}
                  role="option"
                  aria-selected={value === option.value}
                >
                  {/* Icon or Dot indicator */}
                  {option.icon ? (
                    <span className="shrink-0">{option.icon}</span>
                  ) : option.dot !== undefined ? (
                    option.dot ? (
                      <span className={cn('h-2 w-2 rounded-full', option.dot)} />
                    ) : (
                      <span className="h-2 w-2 rounded-full border border-slate-600" />
                    )
                  ) : (
                    // Radio button style indicator
                    <span
                      className={cn(
                        'flex h-3 w-3 items-center justify-center rounded-full border',
                        value === option.value ? 'border-indigo-400' : 'border-slate-600'
                      )}
                    >
                      {value === option.value && (
                        <span className="h-1.5 w-1.5 rounded-full bg-indigo-400" />
                      )}
                    </span>
                  )}
                  <span className="flex-1 truncate text-left">{option.label}</span>
                  {option.count !== undefined && (
                    <span className="text-xs text-slate-500 tabular-nums">{option.count}</span>
                  )}
                </button>
              ))}
            </div>,
            document.body
          )
        : null}
    </div>
  );
}
