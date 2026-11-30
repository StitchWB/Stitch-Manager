import { useState, type RefObject } from 'react';
import { RefreshCw, Globe, Square, Play, User, Check, X, Copy, Info, Trash2, Zap, ZapOff, KeyRound, Link, RotateCcw, Share2 } from 'lucide-react';
import { ButtonBase } from '@/components/ui';
import { PopoverPanel } from '@/components/ui/popover';
import { cn } from '@/lib/utils';
import { t } from '@/lib/i18n';
import type { Account } from '@/types/generated';
import { EngineToggle } from '@/components/profiles/EngineToggle';
import { normalizeBrowserEngine, type BrowserEngineId } from '@/lib/browser/engines';
import { getRefMeta } from './AccountRefCell';

function isAutoRefreshEnabled(account: Account): boolean {
  if (!account.metadata) return false;
  try {
    const meta = JSON.parse(account.metadata);
    return meta.autoRefreshQuota === true;
  } catch {
    return false;
  }
}

function isKiroProvider(account: Account): boolean {
  return account.provider === 'kiro' || account.provider === 'kiro_v2';
}

interface AccountRowMenuProps {
  /** Trigger element the menu is anchored to (portal-fixed positioning). */
  anchorRef: RefObject<HTMLElement | null>;
  account: Account;
  isActive: boolean;
  isRefreshing: boolean;
  isMenuOpen: boolean;
  allowProfileAction: boolean;
  profileSessionPending: boolean;
  profileSessionReady: boolean;
  onCheckStatus: (id: number) => Promise<void>;
  onOpenBrowser?: (accountId: number) => Promise<void>;
  onOpenWebLogin?: (accountId: number) => Promise<void>;
  onCaptureWebCookies?: (accountId: number) => Promise<void>;
  onToggleActive: (account: Account) => Promise<void>;
  onToggleAutoRefreshQuota?: (account: Account) => Promise<void>;
  onOpenProfileSession?: (accountId: number) => Promise<void>;
  onConfirmProfileSession?: (accountId: number) => Promise<void>;
  onClearProfileSession?: (accountId: number) => Promise<void>;
  onAuthorizeKiroAccount?: (accountId: number) => Promise<void>;
  onShareToGroup?: () => void;
  canShareToGroup?: boolean;
  onCopyToken: (token: string) => Promise<void>;
  onCopyRefUrl?: (refUrl: string) => Promise<void>;
  onRefreshRefUrl?: (accountId: number) => Promise<void>;
  onShowDetails: (account: Account) => void;
  onDelete: (accountId: number) => void;
  onCloseMenu: () => void;
  shardAvailable: boolean;
  onSetBrowserEngine?: (accountId: number, engine: BrowserEngineId) => Promise<void>;
}

export function AccountRowMenu({
  anchorRef,
  account,
  isActive,
  isRefreshing,
  isMenuOpen,
  allowProfileAction,
  profileSessionPending,
  profileSessionReady,
  onCheckStatus,
  onOpenBrowser,
  onOpenWebLogin,
  onCaptureWebCookies,
  onToggleActive,
  onToggleAutoRefreshQuota,
  onOpenProfileSession,
  onConfirmProfileSession,
  onClearProfileSession,
  onAuthorizeKiroAccount,
  onShareToGroup,
  canShareToGroup,
  onCopyToken,
  onCopyRefUrl,
  onRefreshRefUrl,
  onShowDetails,
  onDelete,
  onCloseMenu,
  shardAvailable,
  onSetBrowserEngine,
}: AccountRowMenuProps) {
  const autoRefreshEnabled = isAutoRefreshEnabled(account);
  const refMeta = getRefMeta(account);
  // Two-step delete via menu (no confirm modal): first click arms for 3s.
  const [deleteArmed, setDeleteArmed] = useState(false);
  if (!isMenuOpen) return null;

  // Portaled panel — the menu must escape the table's overflow container or
  // it gets clipped by the scroll edges.
  return (
    <PopoverPanel
      open={isMenuOpen}
      anchorRef={anchorRef}
      onClose={onCloseMenu}
      width={224}
      align="end"
      className="p-1"
      panelProps={{ 'data-row-actions-menu': 'true' } as React.HTMLAttributes<HTMLDivElement>}
    >
      <ButtonBase
        type="button"
        className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
        onClick={() => {
          void onCheckStatus(account.id);
          onCloseMenu();
        }}
      >
        <RefreshCw size={12} className={cn(isRefreshing && 'animate-spin')} />
        {t('accountsTable.checkStatus')}
      </ButtonBase>

      {onOpenBrowser ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onOpenBrowser(account.id);
            onCloseMenu();
          }}
        >
          <Globe size={12} />
          {t('accountsTable.openBrowser')}
        </ButtonBase>
      ) : null}

      {onOpenWebLogin ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onOpenWebLogin(account.id);
            onCloseMenu();
          }}
        >
          <Link size={12} />
          {t('accounts.webLoginOpen')}
        </ButtonBase>
      ) : null}

      {onCaptureWebCookies ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onCaptureWebCookies(account.id);
            onCloseMenu();
          }}
        >
          <KeyRound size={12} />
          {t('accounts.webLoginCapture')}
        </ButtonBase>
      ) : null}

      <ButtonBase
        type="button"
        className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
        onClick={() => {
          void onToggleActive(account);
          onCloseMenu();
        }}
      >
        {isActive ? <Square size={12} /> : <Play size={12} />}
        {isActive ? t('accounts.deactivate') : t('accounts.activate')}
      </ButtonBase>

      {onOpenProfileSession && allowProfileAction ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onOpenProfileSession(account.id);
            onCloseMenu();
          }}
        >
          <User size={12} />
          {t('accounts.profileSessionOpen')}
        </ButtonBase>
      ) : null}

      {onConfirmProfileSession && profileSessionPending ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onConfirmProfileSession(account.id);
            onCloseMenu();
          }}
        >
          <Check size={12} />
          {t('accounts.profileSessionConfirm')}
        </ButtonBase>
      ) : null}

      {onClearProfileSession && profileSessionReady ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onClearProfileSession(account.id);
            onCloseMenu();
          }}
        >
          <X size={12} />
          {t('accounts.profileSessionClear')}
        </ButtonBase>
      ) : null}

      {account.token ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onCopyToken(account.token ?? '');
            onCloseMenu();
          }}
        >
          <Copy size={12} />
          {t('accounts.copyToken')}
        </ButtonBase>
      ) : null}

      {onShareToGroup && canShareToGroup ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            onShareToGroup();
            onCloseMenu();
          }}
        >
          <Share2 size={12} className="text-indigo-400" />
          {t('ownership.shareGroup')}
        </ButtonBase>
      ) : null}

      {onToggleAutoRefreshQuota ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onToggleAutoRefreshQuota(account);
            onCloseMenu();
          }}
        >
          {autoRefreshEnabled ? <ZapOff size={12} className="text-amber-400" /> : <Zap size={12} className="text-emerald-400" />}
          {autoRefreshEnabled ? t('accounts.inspector.autoRefreshQuotaOff') : t('accounts.inspector.autoRefreshQuotaOn')}
        </ButtonBase>
      ) : null}

      {onAuthorizeKiroAccount && isKiroProvider(account) ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onAuthorizeKiroAccount(account.id);
            onCloseMenu();
          }}
        >
          <KeyRound size={12} className="text-amber-300" />
          {t('accounts.authorizeInIdeMenu')}
        </ButtonBase>
      ) : null}

      {/* Ref-link actions — v0_app only */}
      {refMeta && onCopyRefUrl && refMeta.refUrl ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onCopyRefUrl(refMeta.refUrl!);
            onCloseMenu();
          }}
        >
          <Link size={12} className="text-emerald-400" />
          {t('accounts.account_ref_cell.copy_ref_url')}
        </ButtonBase>
      ) : null}

      {refMeta && onRefreshRefUrl ? (
        <ButtonBase
          type="button"
          className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
          onClick={() => {
            void onRefreshRefUrl(account.id);
            onCloseMenu();
          }}
        >
          <RotateCcw size={12} className="text-sky-400" />
          {refMeta.refUrl
            ? t('accounts.account_ref_cell.refresh_ref_url')
            : t('accounts.account_ref_cell.get_ref_url')}
        </ButtonBase>
      ) : null}

      <ButtonBase
        type="button"
        className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-slate-200 hover:bg-white/5"
        onClick={() => {
          onShowDetails(account);
          onCloseMenu();
        }}
      >
        <Info size={12} />
        {t('common.more')}
      </ButtonBase>

      {onSetBrowserEngine ? (
        <>
          <div className="my-1 h-px bg-white/10" />
          <div className="px-2.5 py-1.5">
            <div className="mb-1.5 text-[10px] uppercase tracking-wide text-slate-500">
              {t('accounts.profileEngineLabel')}
            </div>
            <EngineToggle
              value={normalizeBrowserEngine(account.browserEngine)}
              onChange={(engine) => {
                void onSetBrowserEngine(account.id, engine);
              }}
              shardAvailable={shardAvailable}
              size="sm"
              shortLabels
            />
          </div>
        </>
      ) : null}

      <div className="my-1 h-px bg-white/10" />

      <ButtonBase
        type="button"
        className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-xs text-rose-300 hover:bg-rose-500/10"
        onClick={() => {
          if (deleteArmed) {
            onDelete(account.id);
            onCloseMenu();
            return;
          }
          setDeleteArmed(true);
          setTimeout(() => setDeleteArmed(false), 3000);
        }}
      >
        <Trash2 size={12} />
        {deleteArmed ? t('scenarios.deleteArmedLabel') || 'Delete?' : t('accounts.deleteAccountTitle')}
      </ButtonBase>
    </PopoverPanel>
  );
}
