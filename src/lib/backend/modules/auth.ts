/**
 * Auth Module
 *
 * Cookie-based auth against the FastAPI backend. Uses `fetch` directly
 * (not `safeInvoke`) because:
 *  - auth endpoints live under /api/auth/* (not /api/{command})
 *  - credential-exchange 401s are expected (bad credentials/token) and must
 *    NOT trigger the global session-expiry handler wired into `safeInvoke`.
 *    Endpoints that require an existing session explicitly report their 401
 *    through `notifyAuthExpired` (see src/lib/backend/core/invoke.ts).
 *
 * Cookies are HttpOnly and same-origin: the browser sends them automatically
 * on every request, so no token is stored in JS / localStorage.
 */

import { getApiBaseUrl } from '../core/url';
import { notifyAuthExpired } from '../core/invoke';
import { detailToMessage } from '../../errorText';
import { securityGuardDeferredEndpointError } from '@/lib/securityGuard/deferred';

// ── Types ───────────────────────────────────────────────────────────────────

export interface AuthUser {
  id: string | number;
  username: string;
  role: 'admin' | 'user' | 'vip' | 'premium' | 'elite';
  tg_tier?: string | null;
  /**
   * When an admin is previewing another role via POST /api/auth/preview_role,
   * the backend returns the previewed role here (and enforces it for the
   * session). Null when no preview is active. The real `role` stays 'admin'.
   */
  preview_role?: 'admin' | 'user' | 'vip' | 'premium' | 'elite' | null;
}

export interface AuthSession {
  id: number;
  user_id: number;
  created_at: string;
  expires_at: string;
  absolute_expires_at: string;
  last_seen_at: string | null;
  user_agent: string | null;
  ip_address: string | null;
  current: boolean;
}

export interface RefreshSessionResult {
  success: boolean;
  session_id: number;
  expires_at: string;
  absolute_expires_at: string;
  rotated: boolean;
  /** Present only for bearer-token clients after an actual rotation. */
  session_token?: string | null;
}

export interface TelegramLoginResult {
  success: boolean;
  user?: AuthUser;
  entitlements?: unknown[];
  error?: string;
}

export interface AuthStatus {
  enabled: boolean;
  has_users: boolean;
  /**
   * True when the backend requires authentication
   * (server env flag OR (has_users AND enforce_login)).
   * When false, all /api/* work without a session and the frontend offers a
   * "continue without login" guest path.
   */
  required: boolean;
  /**
   * Admin-controllable login-enforcement toggle.  When false, a device
   * with users does NOT require login (admin opted out).  Defaults to
   * true when the backend omits the field (older backends).
   */
  enforce_login: boolean;
  /**
   * Which Telegram login surface the backend has wired up.
   * - 'legacy': one-time-code flow via POST /api/auth/login_telegram (bot /login).
   * - 'oidc':   Telegram OIDC popup flow via POST /api/auth/telegram-oidc.
   * Defaults to 'legacy' when the backend omits the field (older backends);
   * the frontend renders the OIDC button only when this is 'oidc'.
   */
  tg_auth_mode: 'legacy' | 'oidc';
  /**
   * False when the status endpoint could not be fetched (network failure,
   * connection refused, etc.). Missing or true means the backend answered.
   */
  reachable?: boolean;
}

// ── Internal helpers ─────────────────────────────────────────────────────────

async function parseJson(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

/**
 * Direct-fetch auth endpoints bypass safeInvoke, so a revoked session would
 * otherwise surface as a silent null/ordinary error while the UI continued to
 * render authenticated state. Trigger the registered logout path for endpoints
 * that require an existing session. Login/setup/token-exchange endpoints must
 * not call this: their 401s mean bad credentials, not an expired session.
 */
function notifyIfSessionUnauthorized(response: Response): void {
  if (response.status === 401) notifyAuthExpired();
}

type AuthEndpointError = Error & { status: number };

function responseDetail(data: unknown): unknown {
  return data && typeof data === 'object' && !Array.isArray(data)
    ? (data as { detail?: unknown }).detail
    : undefined;
}

/**
 * Preserve structured auth/admin endpoint failures. In particular, a direct
 * REST 423 is a security-guard continuation, not an opaque endpoint failure:
 * it retains approvalId/retryAfterApproval and emits the canonical manual-
 * retry toast exactly once per approval.
 */
function authEndpointError(response: Response, data: unknown, fallback: string): AuthEndpointError {
  const deferred = securityGuardDeferredEndpointError(response, data, fallback);
  if (deferred) return deferred as AuthEndpointError;
  const err = new Error(detailToMessage(responseDetail(data), fallback)) as AuthEndpointError;
  err.status = response.status;
  return err;
}

// ── Public API ───────────────────────────────────────────────────────────────

/**
 * GET /api/auth/status — whether auth is enabled, any users exist, and whether
 * a session is required. Never throws: returns { enabled: false } on network
 * failure so the app falls open to the desktop (unauthenticated) path instead
 * of hanging.
 */
export async function getAuthStatus(): Promise<AuthStatus> {
  try {
    const response = await fetch(`${getApiBaseUrl()}/api/auth/status`, {
      method: 'GET',
      credentials: 'include',
      headers: { Accept: 'application/json' },
    });
    if (!response.ok) return { enabled: false, has_users: false, required: false, enforce_login: true, tg_auth_mode: 'legacy', reachable: false };
    const data = (await parseJson(response)) as Partial<AuthStatus> | null;
    const enabled = Boolean(data?.enabled);
    const hasUsers = Boolean(data?.has_users);
    // Per backend contract: required = server env flag OR (has_users AND
    // enforce_login).  Default to enabled || hasUsers when the field is
    // missing (older backends) so existing VDS deployments with users
    // stay mandatory.
    const required =
      typeof data?.required === 'boolean' ? data.required : enabled || hasUsers;
    const enforceLogin =
      typeof data?.enforce_login === 'boolean' ? data.enforce_login : true;
    // Default to 'legacy' when the backend omits the field (older backends)
    // so the existing one-time-code surface stays the working path.
    const tgAuthMode =
      data?.tg_auth_mode === 'oidc' ? 'oidc' : 'legacy';
    return { enabled, has_users: hasUsers, required, enforce_login: enforceLogin, tg_auth_mode: tgAuthMode, reachable: true };
  } catch {
    return { enabled: false, has_users: false, required: false, enforce_login: true, tg_auth_mode: 'legacy', reachable: false };
  }
}

/**
 * POST /api/auth/login — exchange credentials for a session cookie.
 * @throws {Error} with `status` property = 401 on bad credentials.
 */
export async function loginUser(username: string, password: string): Promise<AuthUser> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/login`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ username, password }),
  });

  const data = (await parseJson(response)) as { user?: AuthUser; detail?: string } | null;

  if (!response.ok) {
    const err = new Error(detailToMessage(data?.detail, 'Login failed')) as Error & { status: number };
    err.status = response.status;
    throw err;
  }

  if (!data?.user) {
    const err = new Error('Login failed') as Error & { status: number };
    err.status = response.status;
    throw err;
  }

  return data.user;
}

/**
 * POST /api/auth/logout — invalidate the session cookie.
 * Never throws: best-effort.
 */
export async function logoutUser(): Promise<void> {
  try {
    await fetch(`${getApiBaseUrl()}/api/auth/logout`, {
      method: 'POST',
      credentials: 'include',
      headers: { Accept: 'application/json' },
    });
  } catch {
    // best-effort — the cookie is cleared server-side; if the call fails
    // the user still drops back to the login page client-side.
  }
}

/**
 * GET /api/auth/me — the current session user, or null if not authenticated.
 * Never throws: returns null on network failure or 401.
 */
export async function getCurrentUser(): Promise<AuthUser | null> {
  try {
    const response = await fetch(`${getApiBaseUrl()}/api/auth/me`, {
      method: 'GET',
      credentials: 'include',
      headers: { Accept: 'application/json' },
    });
    if (!response.ok) {
      notifyIfSessionUnauthorized(response);
      return null;
    }
    const data = (await parseJson(response)) as Partial<AuthUser> | null;
    if (!data?.username || !data?.role) return null;
    return {
      id: data.id ?? data.username,
      username: data.username,
      role: data.role,
      tg_tier: data.tg_tier ?? null,
      preview_role: data.preview_role ?? null,
    };
  } catch {
    return null;
  }
}

/**
 * POST /api/auth/refresh — refresh the sliding session expiry and rotate the
 * bearer token when the backend rotation interval has elapsed. Browser clients
 * consume the rotated credential through the HttpOnly Set-Cookie response; the
 * backend intentionally does not expose it as JSON to cookie-authenticated
 * callers.
 */
export async function refreshAuthSession(): Promise<RefreshSessionResult> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/refresh`, {
    method: 'POST',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  });
  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as Partial<RefreshSessionResult> | null;
  if (!response.ok) {
    throw authEndpointError(response, data, 'Failed to refresh session');
  }
  return {
    success: Boolean(data?.success),
    session_id: Number(data?.session_id ?? 0),
    expires_at: String(data?.expires_at ?? ''),
    absolute_expires_at: String(data?.absolute_expires_at ?? ''),
    rotated: Boolean(data?.rotated),
    session_token: data?.session_token ?? null,
  };
}

/**
 * GET /api/auth/sessions — live sessions owned by the current user.
 */
export async function listSessions(): Promise<AuthSession[]> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/sessions`, {
    method: 'GET',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  });
  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as AuthSession[] | { detail?: unknown } | null;
  if (!response.ok) {
    throw authEndpointError(response, data, 'Failed to list sessions');
  }
  return Array.isArray(data) ? data : [];
}

/**
 * GET /api/auth/users/{id}/sessions — admin inventory for one user's sessions.
 */
export async function listUserSessions(userId: string | number): Promise<AuthSession[]> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/users/${userId}/sessions`, {
    method: 'GET',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  });
  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as AuthSession[] | { detail?: unknown } | null;
  if (!response.ok) {
    throw authEndpointError(response, data, 'Failed to list user sessions');
  }
  return Array.isArray(data) ? data : [];
}

/**
 * DELETE /api/auth/sessions/{id} — revoke one owned session (or any session
 * for an effective admin). Returns whether the revoked session was current.
 */
export async function revokeSession(id: number): Promise<{ current: boolean }> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/sessions/${id}`, {
    method: 'DELETE',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  });
  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as { current?: boolean; detail?: unknown } | null;
  if (!response.ok) {
    throw authEndpointError(response, data, 'Failed to revoke session');
  }
  return { current: Boolean(data?.current) };
}

/**
 * POST /api/auth/sessions/revoke_others — revoke every session owned by the
 * current user except the session making the request.
 */
export async function revokeOtherSessions(): Promise<number> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/sessions/revoke_others`, {
    method: 'POST',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  });
  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as { revoked?: number; detail?: unknown } | null;
  if (!response.ok) {
    throw authEndpointError(response, data, 'Failed to revoke other sessions');
  }
  return Number(data?.revoked ?? 0);
}

/**
 * POST /api/auth/preview_role — switch the admin's effective role for the
 * current session (admin-only "role preview"). Pass null to exit preview.
 * The backend enforces the previewed role for permissions/tiers/admin
 * endpoints; a full app reload after switching makes every store/list
 * re-fetch as that role.
 * @throws {Error} with `status` property = 401 (no session), 403 (non-admin), 400 (auth disabled/invalid).
 */
export async function setPreviewRole(role: string | null): Promise<void> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/preview_role`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ role }),
  });

  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as { success?: boolean; detail?: unknown } | null;

  if (!response.ok) {
    throw authEndpointError(response, data, 'Failed to set preview role');
  }
}

/**
 * POST /api/auth/setup — create the first admin user.
 * Only succeeds when has_users=false; otherwise the backend returns 403.
 * @throws {Error} with `status` property = 403 if users already exist, 400 on validation.
 */
export async function setupUser(username: string, password: string, operatorPassword?: string): Promise<AuthUser> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/setup`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ username, password, operatorPassword: operatorPassword || undefined }),
  });

  const data = (await parseJson(response)) as { user?: AuthUser; detail?: unknown } | null;

  if (!response.ok) {
    throw authEndpointError(response, data, 'Setup failed');
  }

  if (!data?.user) {
    const err = new Error('Setup failed') as Error & { status: number };
    err.status = response.status;
    throw err;
  }

  return data.user;
}

/**
 * GET /api/auth/users — list all users (admin only).
 * @throws {Error} with `status` property = 401/403 on auth/permission failure.
 */
export async function listUsers(): Promise<AuthUser[]> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/users`, {
    method: 'GET',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  });

  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as AuthUser[] | { detail?: string } | null;

  if (!response.ok) {
    const detail = Array.isArray(data) ? 'Failed to list users' : (data as { detail?: string })?.detail;
    const err = new Error(detailToMessage(detail, 'Failed to list users')) as Error & { status: number };
    err.status = response.status;
    throw err;
  }

  if (!Array.isArray(data)) return [];
  return data.map(u => ({
    id: u.id,
    username: u.username,
    role: u.role,
    tg_tier: u.tg_tier ?? null,
  }));
}

/**
 * POST /api/auth/users — create a new user (admin only).
 * @throws {Error} with `status` property = 409 on duplicate username, 400 on validation, 401/403 on auth.
 */
export async function createUser(
  username: string,
  password: string,
  role: AuthUser['role'],
  operatorPassword?: string,
): Promise<AuthUser> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/users`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ username, password, role, operatorPassword }),
  });

  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as { user?: AuthUser; detail?: unknown } | null;

  if (!response.ok) {
    throw authEndpointError(response, data, 'Failed to create user');
  }

  if (!data?.user) {
    const err = new Error('Failed to create user') as Error & { status: number };
    err.status = response.status;
    throw err;
  }

  return data.user;
}

/**
 * PUT /api/auth/users/{id}/role — update a user's role (admin only).
 * @throws {Error} with `status` property = 400 on validation (e.g. last-admin guard), 401/403 on auth.
 */
export async function updateUserRole(
  id: string | number,
  role: string,
  operatorPassword?: string,
): Promise<AuthUser> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/users/${id}/role`, {
    method: 'PUT',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ role, operatorPassword }),
  });

  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as { user?: AuthUser; detail?: unknown } | null;

  if (!response.ok) {
    throw authEndpointError(response, data, 'Failed to update role');
  }

  if (!data?.user) {
    const err = new Error('Failed to update role') as Error & { status: number };
    err.status = response.status;
    throw err;
  }

  return data.user;
}

export interface DeleteImpactGroup {
  id: string | number;
  name: string;
  member_count: number;
}

export interface DeleteImpact {
  owned_groups: DeleteImpactGroup[];
  owned_accounts: number;
  owned_credentials: number;
  owned_endpoints: number;
}

/**
 * GET /api/auth/users/{id}/delete_impact — ownership preview backing the
 * impact-aware delete dialog (admin only).
 * @throws {Error} with `status` property = 401/403 on auth, 404 not found.
 */
export async function getDeleteImpact(userId: string | number): Promise<DeleteImpact> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/users/${userId}/delete_impact`, {
    method: 'GET',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  });

  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as
    | (Partial<DeleteImpact> & { detail?: string })
    | null;

  if (!response.ok) {
    const err = new Error(detailToMessage(data?.detail, 'Failed to load delete impact')) as Error & { status: number };
    err.status = response.status;
    throw err;
  }

  return {
    owned_groups: Array.isArray(data?.owned_groups) ? data.owned_groups : [],
    owned_accounts: Number(data?.owned_accounts ?? 0),
    owned_credentials: Number(data?.owned_credentials ?? 0),
    owned_endpoints: Number(data?.owned_endpoints ?? 0),
  };
}

/**
 * DELETE /api/auth/users/{id} — delete a user (admin only). When `transferTo`
 * is given, ownership of the user's groups/accounts/credentials/endpoints is
 * transferred to that user first (`?transfer_to=`).
 * @throws {Error} with `status` property = 400 on self-delete or last-admin delete,
 * 404 not found, 409 when the delete is unsafe and no `transferTo` was passed
 * (message = backend `detail.message`).
 */
export async function deleteUser(
  id: string | number,
  transferTo?: string | number,
  operatorPassword?: string,
): Promise<void> {
  const query =
    transferTo !== undefined && transferTo !== null && `${transferTo}` !== ''
      ? `?transfer_to=${encodeURIComponent(String(transferTo))}`
      : '';
  const response = await fetch(`${getApiBaseUrl()}/api/auth/users/${id}${query}`, {
    method: 'DELETE',
    credentials: 'include',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify({ operatorPassword }),
  });

  notifyIfSessionUnauthorized(response);
  if (!response.ok) {
    const data = (await parseJson(response)) as { detail?: unknown } | null;
    throw authEndpointError(response, data, 'Failed to delete user');
  }
}

/**
 * POST /api/auth/policy — persist the enforce_login login-enforcement toggle.
 * Admin-only; returns the persisted value.
 * @throws {Error} with `status` property = 401 (unauthenticated) or 403 (non-admin).
 */
export async function setLoginPolicy(enforceLogin: boolean, operatorPassword?: string): Promise<boolean> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/policy`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ enforce_login: enforceLogin, operatorPassword }),
  });

  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as { enforce_login?: boolean; detail?: unknown } | null;

  if (!response.ok) {
    throw authEndpointError(response, data, 'Failed to update login policy');
  }

  return Boolean(data?.enforce_login);
}

// ── Permissions ──────────────────────────────────────────────────────────────

/**
 * All known permission keys (mirrors the backend's PERMISSION_KEYS list).
 * Used by the auth store to seed the full set when auth is disabled so
 * hasPermission() returns true for every key in desktop mode.
 */
export const PERMISSION_KEYS: readonly string[] = [
  'section.autoreg',
  'section.ai_hub',
  'section.automation',
  'section.mail',
  'section.tools',
  'section.totp',
  'section.scenarios',
  'section.settings',
  'section.logs',
  'action.export_accounts',
  'action.bulk_delete',
  'action.claim',
] as const;

/**
 * GET /api/auth/my_permissions — the permission keys granted to the current
 * session. Never throws: returns an empty list on failure so the UI falls
 * back to "nothing granted" rather than hanging.
 */
export async function getMyPermissions(): Promise<string[]> {
  try {
    const response = await fetch(`${getApiBaseUrl()}/api/auth/my_permissions`, {
      method: 'GET',
      credentials: 'include',
      headers: { Accept: 'application/json' },
    });
    if (!response.ok) {
      notifyIfSessionUnauthorized(response);
      return [];
    }
    const data = (await parseJson(response)) as { permissions?: string[] } | null;
    return Array.isArray(data?.permissions) ? data.permissions : [];
  } catch {
    return [];
  }
}

/**
 * GET /api/auth/admin/permissions — the full permission matrix (admin only).
 * Returns the role list, key list, and the {role:{key:boolean}} matrix.
 * @throws {Error} with `status` property = 401/403 on auth/permission failure.
 */
export async function getPermissionsMatrix(): Promise<{
  roles: string[];
  keys: string[];
  matrix: Record<string, Record<string, boolean>>;
}> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/admin/permissions`, {
    method: 'GET',
    credentials: 'include',
    headers: { Accept: 'application/json' },
  });

  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as
    | { roles?: string[]; keys?: string[]; matrix?: Record<string, Record<string, boolean>>; detail?: string }
    | null;

  if (!response.ok) {
    const err = new Error(detailToMessage(data?.detail, 'Failed to load permissions matrix')) as Error & { status: number };
    err.status = response.status;
    throw err;
  }

  return {
    roles: Array.isArray(data?.roles) ? data.roles : [],
    keys: Array.isArray(data?.keys) ? data.keys : [],
    matrix: data?.matrix ?? {},
  };
}

/**
 * PUT /api/auth/admin/permissions — grant or revoke a permission for a role.
 * The admin column is immutable server-side; attempts to mutate it return 400.
 * @throws {Error} with `status` property = 400 on validation (admin column), 401/403 on auth.
 */
export async function setPermission(role: string, key: string, allowed: boolean, operatorPassword?: string): Promise<void> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/admin/permissions`, {
    method: 'PUT',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ role, key, allowed, operatorPassword }),
  });

  notifyIfSessionUnauthorized(response);
  const data = (await parseJson(response)) as { detail?: unknown } | null;

  if (!response.ok) {
    throw authEndpointError(response, data, 'Failed to update permission');
  }
}

/**
 * POST /api/auth/login_telegram — exchange a one-time Telegram code for a
 * session cookie. Direct fetch like the other auth wrappers: a 401 on a bad
 * code is expected and must NOT trip the safeInvoke session-expiry hook.
 * On success the backend sets the HttpOnly session cookie and the caller
 * (auth store) re-runs init() so the gate closes.
 */
export async function loginTelegram(code: string): Promise<TelegramLoginResult> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/login_telegram`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ code }),
  });

  const data = (await parseJson(response)) as
    | (TelegramLoginResult & { detail?: string })
    | null;

  if (!response.ok) {
    throw new Error(detailToMessage(data?.detail, detailToMessage(data?.error, 'Telegram login failed')));
  }
  return (data ?? { success: false }) as TelegramLoginResult;
}

/**
 * POST /api/auth/telegram-oidc — exchange a Telegram OIDC id_token (issued by
 * oauth.telegram.org via the official telegram-login.js popup) for a session
 * cookie.  Direct fetch like the other auth wrappers: a 401 on a bad token is
 * expected and must NOT trip the safeInvoke session-expiry hook.  On success
 * the backend sets the HttpOnly session cookie and the caller (auth store)
 * re-runs init() so the gate closes.
 *
 * Backend contract (frozen):
 *   200 → { success: true, user: {...}, entitlements: [] } + sets stitch_session
 *   401 → { detail: ... }   (bad / malformed id_token)
 *   403 → { detail: ... }   (backend in legacy mode, OIDC disabled)
 *   503 → { detail: ... }   (JWKS temporarily unavailable)
 */
export async function loginTelegramOidc(idToken: string): Promise<TelegramLoginResult> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/telegram-oidc`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ id_token: idToken }),
  });

  const data = (await parseJson(response)) as
    | (TelegramLoginResult & { detail?: string })
    | null;

  if (!response.ok) {
    throw new Error(
      detailToMessage(data?.detail, detailToMessage(data?.error, 'Telegram OIDC login failed')),
    );
  }
  return (data ?? { success: false }) as TelegramLoginResult;
}

// ── Telegram deep-link login ─────────────────────────────────────────────────

export type TelegramDeeplinkStatus = 'pending' | 'ready' | 'consumed' | 'expired';

/**
 * POST /api/auth/deeplink/start — mint a one-time deep-link token. The caller
 * opens `https://t.me/<bot>?start=login_<token>` and polls the status
 * endpoint until the bot confirms the token.
 * @throws {Error} on network failure or a non-200 response (400 in oidc mode).
 */
export async function startTelegramDeeplink(): Promise<{ token: string; expires_in: number }> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/deeplink/start`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
  });

  const data = (await parseJson(response)) as
    | { token?: string; expires_in?: number; detail?: string }
    | null;

  if (!response.ok || !data?.token) {
    throw new Error(detailToMessage(data?.detail, 'Failed to start Telegram deep-link login'));
  }
  return { token: data.token, expires_in: data.expires_in ?? 300 };
}

/**
 * GET /api/auth/deeplink/status?token= — poll the deep-link token state.
 * A 404 means the backend dropped the token (TTL sweep) → 'expired'.
 * @throws {Error} on network failure or an unexpected non-200/404 response.
 */
export async function getTelegramDeeplinkStatus(token: string): Promise<TelegramDeeplinkStatus> {
  const response = await fetch(
    `${getApiBaseUrl()}/api/auth/deeplink/status?token=${encodeURIComponent(token)}`,
    {
      method: 'GET',
      credentials: 'include',
      headers: { Accept: 'application/json' },
    },
  );

  if (response.status === 404) return 'expired';

  const data = (await parseJson(response)) as { status?: string; detail?: string } | null;

  if (!response.ok) {
    throw new Error(detailToMessage(data?.detail, 'Failed to poll Telegram deep-link status'));
  }
  const status = data?.status;
  return status === 'ready' || status === 'consumed' || status === 'expired' ? status : 'pending';
}

/**
 * POST /api/auth/deeplink/login — exchange a bot-confirmed deep-link token
 * for a session cookie. Same response shape as /api/auth/login_telegram.
 * Direct fetch like the other auth wrappers: a 4xx on a stale token is
 * expected and must NOT trip the safeInvoke session-expiry hook.
 */
export async function loginTelegramDeeplink(token: string): Promise<TelegramLoginResult> {
  const response = await fetch(`${getApiBaseUrl()}/api/auth/deeplink/login`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ token }),
  });

  const data = (await parseJson(response)) as
    | (TelegramLoginResult & { detail?: string })
    | null;

  if (!response.ok) {
    throw new Error(
      detailToMessage(data?.detail, detailToMessage(data?.error, 'Telegram deep-link login failed')),
    );
  }
  return (data ?? { success: false }) as TelegramLoginResult;
}
