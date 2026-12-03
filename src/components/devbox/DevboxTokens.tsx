import { Copy, KeyRound } from 'lucide-react';
import { Alert } from '@/components/ui/Alert';
import { Button } from '@/components/ui/Button';
import { ConfirmActionButton } from '@/components/ui/ConfirmActionButton';
import { IconButton } from '@/components/ui/IconButton';
import { useCopyToClipboard } from '@/hooks/useCopyToClipboard';
import { appToast } from '@/lib/observability/toast';
import { t } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { DevboxSection } from './DevboxSection';
import type { UseDevboxConnectResult } from './useDevboxConnect';

function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

export interface DevboxTokensProps {
  connect: UseDevboxConnectResult;
  busy: boolean;
}

export function DevboxTokens({ connect, busy }: DevboxTokensProps) {
  const { copy } = useCopyToClipboard();

  const revealHandoff = async () => {
    try {
      await connect.ensureHandoffRevealed();
    } catch (err) {
      appToast.error(errorMessage(err));
    }
  };

  const copyToken = async (tokenId: string) => {
    try {
      const tokens = await connect.ensureTokensRevealed();
      const value = tokens[tokenId] ?? '';
      if (value === '') throw new Error(t('devboxPage.connectHandoffEmpty'));
      await copy(value, { sensitive: true, successMessage: t('devboxPage.connectTokenCopied') });
    } catch (err) {
      appToast.error(errorMessage(err));
    }
  };

  const toggleHandoff = () => {
    if (connect.handoffRevealed) {
      connect.hideHandoff();
      return;
    }
    void revealHandoff();
  };

  return (
    <DevboxSection
      title={t('devboxPage.connectTokensTitle')}
      testId="devbox-connect-tokens"
      actions={
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <Button
            size="xs"
            variant="ghost"
            data-testid="devbox-connect-tokens-reveal"
            onClick={toggleHandoff}
          >
            {connect.handoffRevealed
              ? t('devboxPage.connectTokenHide')
              : t('devboxPage.connectTokenReveal')}
          </Button>
          <ConfirmActionButton
            size="xs"
            variant="secondary"
            disabled={busy}
            tooltip={t('devboxPage.connectRotateAll')}
            data-testid="devbox-connect-rotate-tokens"
            onConfirm={connect.rotateTokens}
          >
            {t('devboxPage.connectRotateAll')}
          </ConfirmActionButton>
        </div>
      }
    >
      <div className="flex flex-col gap-3">
        {connect.tokensStale && <Alert variant="warning" message={t('devboxPage.connectTokensStale')} />}
        {connect.tokenRows.map(row => (
          <div
            key={row.id}
            className="flex items-center justify-between gap-3 rounded-lg border border-white/10 bg-white/[0.02] p-3"
            data-testid={`devbox-connect-token-${row.id}`}
          >
            <div className="min-w-0">
              <p className="flex items-center gap-1.5 text-xs font-medium text-white">
                <KeyRound size={14} className="text-slate-500" aria-hidden />
                {t(row.labelKey)}
              </p>
              <p className="text-2xs text-slate-400">{t(row.descKey)}</p>
              <p
                className={cn(
                  'mt-1 truncate font-mono text-2xs',
                  row.masked ? 'text-slate-500' : 'text-emerald-300',
                )}
                data-testid={`devbox-connect-token-value-${row.id}`}
              >
                {row.available ? row.value : '—'}
              </p>
            </div>
            <IconButton
              size="sm"
              variant="ghost"
              tooltip={t('devboxPage.connectTokenCopy')}
              aria-label={t('devboxPage.connectTokenCopy')}
              disabled={!row.available}
              data-testid={`devbox-connect-token-copy-${row.id}`}
              onClick={() => void copyToken(row.id)}
            >
              <Copy size={14} />
            </IconButton>
          </div>
        ))}
      </div>
    </DevboxSection>
  );
}
