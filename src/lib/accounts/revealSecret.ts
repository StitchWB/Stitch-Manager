/**
 * Lazy secret-reveal helpers for account copy/reveal UX.
 *
 * Ordinary account listings are secretless: rows carry non-secret presence
 * flags (`hasToken` / `hasRegistrationPassword`) instead of credential
 * material.  These helpers centralize the two things copy UX needs:
 *
 *   1. presence checks that work for BOTH secretless rows (flags) and
 *      legacy/demo rows that still embed secrets inline;
 *   2. at-click-time lazy reveal through the explicit privileged backend
 *      command (`reveal_account_secrets`) — never prefetched into lists.
 */

import type { Account } from '@/types/generated';
import {
  revealAccountSecrets,
  type RevealableSecretField,
} from '@/lib/backend/modules/accounts';

/** True when the account has a token — without requiring the token itself. */
export function accountHasToken(account: Account): boolean {
  return account.hasToken ?? Boolean(account.token);
}

/** True when the account has a registration password — secretless-safe. */
export function accountHasRegistrationPassword(account: Account): boolean {
  return account.hasRegistrationPassword ?? Boolean(account.registrationPassword);
}

/** True when the account has a refresh token — secretless-safe. */
export function accountHasRefreshToken(account: Account): boolean {
  return account.hasRefreshToken ?? Boolean(account.refreshToken);
}

/**
 * Lazily reveal one secret field for an account at click time.
 *
 * Falls back to the inline value when the row already carries it (legacy
 * demo backend, tests, explicit export flows) so callers don't pay an extra
 * round-trip — otherwise invokes the privileged reveal command.  Returns
 * null when the secret is absent or the reveal is denied/fails; callers
 * treat null as "nothing to copy" (the copy flow shows its own error toast
 * for empty values).
 */
export async function fetchAccountSecret(
  account: Account,
  field: RevealableSecretField,
): Promise<string | null> {
  const inline = (account as unknown as Record<string, unknown>)[field];
  if (typeof inline === 'string' && inline) {
    return inline;
  }
  try {
    const revealed = await revealAccountSecrets({
      accountId: account.id,
      fields: [field],
    });
    const value = revealed[field];
    return typeof value === 'string' && value ? value : null;
  } catch (error) {
    console.error(`[revealAccountSecret] failed for account ${account.id}:`, error);
    return null;
  }
}
