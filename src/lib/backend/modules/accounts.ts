/**
 * Account Management Module
 *
 * Handles all account-related operations including:
 * - CRUD operations (list, get, add, delete)
 * - Bulk operations (delete, refresh, export)
 * - Token management (update, refresh)
 * - Quota management
 * - Account validation and status checks
 * - Active account management
 * - Browser session management
 */

import type { Account, BulkOperationResult } from '../../../types/generated';
import type { ProviderName, AccountStatusInfo } from '../../../types/ui';
import { safeInvoke } from '../core';

// Account rows and credential operations can carry tokens, passwords, cookies,
// or client secrets. They must never be retained in safeInvoke's renderer
// response cache (even though that cache is intentionally short-lived).
const NO_CACHE = { noCache: true } as const;

// ============================================
// Types
// ============================================

export interface ListAccountsParams {
  provider?: ProviderName;
}

export interface GetAccountsParams {
  providerType?: string;
  providerSubtype?: string;
  showArchived?: boolean;
}

export interface AddAccountParams {
  provider: ProviderName;
  email: string;
  password: string;
  token?: string;
  refreshToken?: string;
  quotaLimit?: number;
  metadata?: Record<string, unknown>;
  /** Web-session cookie jar (web-gemini and future web adapters). */
  cookies?: string;
}

export interface DeleteAccountParams {
  accountId: string | number;
}

export interface RefreshAccountParams {
  accountId: string | number;
}

export interface GetQuotaParams {
  accountId: string | number;
}

export interface SetActiveAccountParams {
  provider: string;
  accountId: number | null;
}

export interface TokenWriteResult {
  success: boolean;
  message: string;
  tokenPath: string | null;
  clientPath: string | null;
}

// ============================================
// Account CRUD Operations
// ============================================

/**
 * List all accounts, optionally filtered by provider.
 *
 * Secretless by design: rows carry non-secret presence flags
 * (`hasToken` / `hasRegistrationPassword`) but no credential material.
 * Copy/reveal UX must lazy-invoke {@link revealAccountSecrets} at click time.
 */
export async function listAccounts(params?: ListAccountsParams): Promise<Account[]> {
  return safeInvoke<Account[]>(
    'list_accounts',
    { provider: params?.provider },
    NO_CACHE,
  );
}

/**
 * Get accounts with optional filtering by provider_type and provider_subtype
 * Supports unified accounts UI with provider filtering.
 * Secretless — see {@link listAccounts}.
 */
export async function getAccounts(params?: GetAccountsParams): Promise<Account[]> {
  return safeInvoke<Account[]>('get_accounts', {
    providerType: params?.providerType,
    providerSubtype: params?.providerSubtype,
    showArchived: params?.showArchived,
  }, NO_CACHE);
}

// ============================================
// Explicit secret reveal (lazy, audited)
// ============================================

export type RevealableSecretField =
  | 'token'
  | 'registrationPassword'
  | 'refreshToken'
  | 'apiKey'
  | 'cookies'
  | 'sessionData';

export interface RevealedAccountSecrets {
  accountId: string;
  revealedAt?: string;
  token?: string | null;
  registrationPassword?: string | null;
  refreshToken?: string | null;
  apiKey?: string | null;
  cookies?: string | null;
  sessionData?: string | null;
}

/**
 * Explicit privileged reveal of one account's credential material.
 *
 * Backend-guarded (secret_access risk category, owner-or-admin in multi-user
 * mode) and audited server-side.  Call ONLY at the moment the user explicitly
 * asks for a secret (copy click / reveal toggle) — never prefetch into lists.
 */
export async function revealAccountSecrets(params: {
  accountId: number | string;
  fields?: RevealableSecretField[];
}): Promise<RevealedAccountSecrets> {
  return safeInvoke<RevealedAccountSecrets>(
    'reveal_account_secrets',
    {
      accountId: params.accountId,
      fields: params.fields,
    },
    NO_CACHE,
  );
}

/**
 * Add a new account
 */
export async function addAccount(params: AddAccountParams): Promise<Account> {
  // Convert metadata object to JSON string for Rust
  const metadata = params.metadata ? JSON.stringify(params.metadata) : undefined;

  return safeInvoke<Account>('add_account', {
    account: {
      provider: params.provider,
      email: params.email,
      password: params.password,
      token: params.token,
      refreshToken: params.refreshToken,
      quotaLimit: params.quotaLimit,
      metadata,
      cookies: params.cookies,
    },
  }, NO_CACHE);
}

/**
 * Delete an account by ID
 */
export async function deleteAccount(params: DeleteAccountParams): Promise<void> {
  return safeInvoke<void>('delete_account', { id: Number(params.accountId) }, NO_CACHE);
}

/**
 * Archive or unarchive an account by ID
 */
export async function archiveAccount(params: { accountId: number; archived: boolean }): Promise<Account> {
  return safeInvoke<Account>(
    'archive_account',
    { id: Number(params.accountId), archived: params.archived },
    NO_CACHE,
  );
}

// ============================================
// Bulk Operations
// ============================================

/**
 * Bulk delete accounts
 */
export async function bulkDeleteAccounts(params: {
  accountIds: number[];
}): Promise<BulkOperationResult> {
  return safeInvoke<BulkOperationResult>('bulk_delete_accounts', {
    accountIds: params.accountIds,
  }, NO_CACHE);
}

/**
 * Bulk export accounts to JSON or CSV
 */
export async function bulkExportAccounts(params: {
  accountIds: number[];
  format: 'json' | 'csv';
}): Promise<string> {
  return safeInvoke<string>('bulk_export_accounts', {
    accountIds: params.accountIds,
    format: params.format,
  }, NO_CACHE);
}

/**
 * Import accounts from JSON payload
 */
export async function importAccountsPayload(accountsJson: string): Promise<BulkOperationResult> {
  return safeInvoke<BulkOperationResult>('import_accounts_payload', {
    accountsJson,
  }, NO_CACHE);
}

// ============================================
// Token Management
// ============================================

/**
 * Manually refresh an account's OAuth token using its refresh_token
 */
export async function refreshAccountToken(params: {
  accountId: number;
}): Promise<import('../../../types/generated').TokenRefreshResult> {
  return safeInvoke<import('../../../types/generated').TokenRefreshResult>(
    'refresh_account_token',
    {
      accountId: params.accountId,
    },
    NO_CACHE,
  );
}

// ============================================
// Quota Management
// ============================================

/**
 * Refresh account quota information
 */
export async function refreshAccountQuota(params: RefreshAccountParams): Promise<Account> {
  return safeInvoke<Account>(
    'refresh_account',
    { accountId: Number(params.accountId) },
    NO_CACHE,
  );
}

// ============================================
// Batch Refresh
// ============================================

export interface RefreshAccountResultItem {
  accountId: string;
  ok: boolean;
  account?: Account;
  error?: string;
}

export interface RefreshAccountsResult {
  total: number;
  updated: number;
  failed: number;
  results: RefreshAccountResultItem[];
}

/**
 * Batch-refresh quota/status for multiple accounts with bounded concurrency.
 *
 * The backend processes up to 4 accounts concurrently (Semaphore(4)) and
 * emits `accounts.refresh_progress` events after each account completes.
 * Each result item carries the updated account object when `ok` is true,
 * so the store can replace rows without refetching.
 */
export async function refreshAccounts(params: {
  accountIds: number[];
}): Promise<RefreshAccountsResult> {
  return safeInvoke<RefreshAccountsResult>('refresh_accounts', {
    accountIds: params.accountIds,
  }, NO_CACHE);
}

// ============================================
// Account Validation & Status
// ============================================

/**
 * Validate account credentials
 */
export async function validateAccount(params: { accountId: string | number }): Promise<boolean> {
  return safeInvoke<boolean>(
    'validate_account',
    { account_id: Number(params.accountId) },
    NO_CACHE,
  );
}

/**
 * Check account status for any provider (auto-detects provider)
 */
export async function checkAccountStatus(params: {
  accountId: string | number;
}): Promise<AccountStatusInfo> {
  return safeInvoke<AccountStatusInfo>('check_account_status', {
    accountId: Number(params.accountId),
  }, NO_CACHE);
}

/**
 * Check Fireworks API key status (validity, balance, suspension)
 */
export async function checkFireworksApiKey(params: { apiKey: string }): Promise<import('../../../types/generated').FireworksKeyStatus> {
  return safeInvoke<import('../../../types/generated').FireworksKeyStatus>(
    'check_fireworks_api_key_rust',
    { apiKey: params.apiKey },
    NO_CACHE,
  );
}

// ============================================
// Notes & Tags
// ============================================

/**
 * Update account notes and tags
 */
export async function updateAccountNotesTags(params: {
  accountId: number;
  notes?: string;
  tags?: string;
}): Promise<Account> {
  return safeInvoke<Account>('update_account_notes_tags', {
    account_id: params.accountId,
    notes: params.notes,
    tags: params.tags,
  }, NO_CACHE);
}

// ============================================
// Active Account Management
// ============================================

/**
 * Set the active account for a provider
 * This will update the IDE config with the selected account's token
 * and write the token to Kiro's SSO cache (~/.aws/sso/cache/kiro-auth-token.json)
 */
export async function setActiveAccount(params: SetActiveAccountParams): Promise<TokenWriteResult> {
  return safeInvoke<TokenWriteResult>('set_active_account', {
    provider: params.provider,
    accountId: params.accountId,
  }, NO_CACHE);
}

/**
 * Get all active accounts (provider -> accountId mapping)
 */
export async function getActiveAccounts(): Promise<Record<string, number | null>> {
  return safeInvoke<Record<string, number | null>>('get_active_accounts');
}

// ============================================
// Metadata Update
// ============================================

export interface UpdateAccountMetadataParams {
  accountId: number;
  metadata: string | null;
}

export async function updateAccountMetadata(params: UpdateAccountMetadataParams): Promise<Account> {
  return safeInvoke<Account>('update_account_metadata', {
    accountId: params.accountId,
    metadata: params.metadata,
  }, NO_CACHE);
}

// ============================================
// Browser Session Management
// ============================================

export type BrowserEngineId = 'cloakbrowser' | 'shardbrowser';

/**
 * Set the per-account browser engine (takes effect on the next browser open).
 */
export async function setAccountBrowserEngine(params: {
  accountId: number | string;
  engine: BrowserEngineId;
  shardProfileId?: string | null;
}): Promise<{ success: boolean; accountId: string; browserEngine: string }> {
  return safeInvoke<{ success: boolean; accountId: string; browserEngine: string }>(
    'set_account_browser_engine',
    {
      accountId: params.accountId,
      engine: params.engine,
      shardProfileId: params.shardProfileId ?? undefined,
    },
    NO_CACHE,
  );
}

// ============================================
// Proxy Binding
// ============================================

/**
 * Set or clear the proxy binding for an account.
 * @param accountId - Account ID
 * @param proxyId - ProxyLibraryEntry UUID or null to unbind
 */
export async function setAccountProxy(params: { accountId: number; proxyId: string | null }): Promise<Account> {
  return safeInvoke<Account>('set_account_proxy', {
    account_id: params.accountId,
    proxy_id: params.proxyId,
  }, NO_CACHE);
}

/**
 * Open a browser with the specific account's persistent profile
 */
export async function openAccountBrowser(params: { accountId: number }): Promise<void> {
  return safeInvoke<void>('open_account_browser', { id: params.accountId }, NO_CACHE);
}

/**
 * Open a profile session for an account (manual login workflow)
 */
export async function openAccountProfileSession(params: { accountId: number }): Promise<void> {
  return safeInvoke<void>(
    'open_account_profile_session',
    { account_id: params.accountId },
    NO_CACHE,
  );
}

/**
 * Confirm manual login completion for a profile session
 */
export async function confirmAccountProfileSession(params: { accountId: number }): Promise<void> {
  return safeInvoke<void>(
    'confirm_account_profile_session',
    { account_id: params.accountId },
    NO_CACHE,
  );
}

/**
 * Clear profile session for an account (cookies/session/profile path + profile:* tags)
 */
export async function clearAccountProfileSession(params: { accountId: number }): Promise<void> {
  return safeInvoke<void>(
    'clear_account_profile_session',
    { account_id: params.accountId },
    NO_CACHE,
  );
}

/**
 * Web-session harvester, step 1: open the provider login page in the
 * account's persistent browser with a known CDP port.
 */
export async function openWebLoginBrowser(params: {
  accountId: number;
}): Promise<{ success: boolean; port?: number; pid?: number; error?: string }> {
  return safeInvoke<{ success: boolean; port?: number; pid?: number; error?: string }>(
    'open_web_login_browser',
    { accountId: params.accountId },
    NO_CACHE,
  );
}

/**
 * Web-session harvester, step 2: read provider cookies back via CDP and
 * store the jar string on the account (consumed by the web2api adapters).
 */
export async function captureWebSessionCookies(params: {
  accountId: number;
}): Promise<{ success: boolean; cookies?: number; error?: string }> {
  return safeInvoke<{ success: boolean; cookies?: number; error?: string }>(
    'capture_web_session_cookies',
    { accountId: params.accountId },
    NO_CACHE,
  );
}

/**
 * (duplicate declarations removed)
 */

/**
 * Claim ownership of a shared account for the current user.
 * @throws {Error} with status 400 when the account is not shared / not claimable.
 */
export async function claimAccount(accountId: number): Promise<{ success: boolean }> {
  return safeInvoke<{ success: boolean }>('claim_account', { accountId }, NO_CACHE);
}

/**
 * Share an account into a group. Idempotent server-side; permissions are
 * enforced by the backend (account owner OR admin). Mirrors the
 * ``groups_share_credential`` wrapper in the groups module (camelCase params,
 * ``noCache`` because sharing state is volatile).
 */
export async function shareAccountToGroup(
  groupId: string,
  accountId: number
): Promise<{ success: boolean }> {
  return safeInvoke<{ success: boolean }>(
    'groups_share_account',
    { accountId, groupId },
    { noCache: true }
  );
}

/**
 * Remove an account from a group. Permissions enforced server-side
 * (account owner OR group owner OR admin).
 */
export async function unshareAccountFromGroup(
  groupId: string,
  accountId: number
): Promise<{ success: boolean }> {
  return safeInvoke<{ success: boolean }>(
    'groups_unshare_account',
    { accountId, groupId },
    { noCache: true }
  );
}
