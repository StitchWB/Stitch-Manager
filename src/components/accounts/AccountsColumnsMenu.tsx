import {
  useCallback,
  useRef,
  useState,
} from 'react';

import { createPortal } from 'react-dom';
import { Columns3, RotateCcw } from 'lucide-react';
import { t } from '@/lib/i18n';
import { ButtonBase, Checkbox } from '@/components/ui';
import {
  POPOVER_SURFACE_CLASS,
  usePopoverDismiss,
  usePopoverPosition,
} from '@/components/ui/popover';


export interface AccountsVisibleColumns {
  lastLogin: boolean;
  apiKey: boolean;
  quota: boolean;
}

interface AccountsColumnsMenuProps {
  visibleColumns: AccountsVisibleColumns;
  onToggleColumn: (column: keyof AccountsVisibleColumns, value: boolean) => void;
  onReset: () => void;
}

export function AccountsColumnsMenu({
  visibleColumns,
  onToggleColumn,
  onReset,
}: AccountsColumnsMenuProps) {
  const [isOpen, setIsOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  const closeMenu = useCallback(() => {
    setIsOpen(false);
  }, []);

  const popover = usePopoverPosition({
    open: isOpen,
    anchorRef: rootRef,
    width: 224,
    align: 'end',
    maxHeight: 260,
    margin: 8,
  });
  usePopoverDismiss(isOpen, [rootRef, menuRef], closeMenu);

  return (
    <div ref={rootRef} className="relative">
      <ButtonBase
        aria-label={t('accounts.columnsMenuTitle')}
        title={t('accounts.columnsMenuTitle')}
        className="h-8 w-8 rounded-lg flex items-center justify-center text-slate-400 hover:text-white hover:bg-white/[0.04] transition-colors"
        onClick={() => {
          if (isOpen) closeMenu();
          else setIsOpen(true);
        }}
      >
        <Columns3 size={15} />
      </ButtonBase>

      {isOpen && popover
        ? createPortal(
            <div
              ref={menuRef}
              style={popover.style}
              className={`${POPOVER_SURFACE_CLASS} overflow-y-auto p-2 animate-fade-in`}
            >
              <div className="px-2 py-1 text-[11px] uppercase tracking-wider text-slate-400">
                {t('accounts.columnsMenuTitle')}
              </div>

              <div className="rounded-lg px-1 py-0.5 hover:bg-white/5">
                <Checkbox
                  checked={visibleColumns.lastLogin}
                  onChange={event => onToggleColumn('lastLogin', event.target.checked)}
                  label={t('accounts.columnLastLogin')}
                  className="!py-1"
                />
              </div>

              <div className="rounded-lg px-1 py-0.5 hover:bg-white/5">
                <Checkbox
                  checked={visibleColumns.apiKey}
                  onChange={event => onToggleColumn('apiKey', event.target.checked)}
                  label={t('accounts.columnApiKey')}
                  className="!py-1"
                />
              </div>

              <div className="rounded-lg px-1 py-0.5 hover:bg-white/5">
                <Checkbox
                  checked={visibleColumns.quota}
                  onChange={event => onToggleColumn('quota', event.target.checked)}
                  label={t('accounts.columnQuota')}
                  className="!py-1"
                />
              </div>

              <ButtonBase
                type="button"
                className="mt-2 flex w-full items-center justify-center gap-1 rounded-lg border border-white/10 px-2 py-1.5 text-xs text-slate-300 hover:bg-white/5 hover:text-white"
                onClick={() => {
                  onReset();
                  closeMenu();
                }}
              >
                <RotateCcw size={12} />
                {t('accounts.columnsReset')}
              </ButtonBase>
            </div>,
            document.body
          )
        : null}
    </div>
  );
}
