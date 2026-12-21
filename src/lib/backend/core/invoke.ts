/**
 * Core API invoke wrapper with error handling (Python/FastAPI version)
 */

import { BackendError } from './types';
import { getApiBaseUrl } from './url';
import { demoInvoke, isDemoBackend } from './demoBackend';
import { t } from '../../i18n';
import {
  notifySecurityGuardDeferred,
  securityGuardDeferredFromDetail,
} from '@/lib/securityGuard/deferred';

export const API_BASE_URL = getApiBaseUrl();

// ── Request deduplication ───────────────────────────────────────────────────
// Prevents duplicate concurrent requests (e.g., from React StrictMode double-render)
const _inFlightRequests = new Map<string, Promise<unknown>>();

// ── Response cache ──────────────────────────────────────────────────────────
// Short-lived cache (50ms TTL) to dedupe sequential requests (e.g., StrictMode mount → cleanup → mount)
const _responseCache = new Map<string, { data: unknown; expires: number }>();
const CACHE_TTL_MS = 50;

/**
 * Drop expired entries opportunistically. The cache exists only to collapse
 * StrictMode duplicate mounts; without pruning, dead keys (which include the
 * serialized request arguments) would otherwise live until the next write to
 * the same exact key.
 */
function evictExpiredResponseCache(now = Date.now()): void {
  for (const [key, entry] of _responseCache) {
    if (entry.expires <= now) _responseCache.delete(key);
  }
}

/** Test-only: drops in-flight dedup and response cache between test cases. */
export function _resetForTests(): void {
  _inFlightRequests.clear();
  _responseCache.clear();
}

/** Test-only: observes retention so expiry eviction cannot regress silently. */
export function _responseCacheSizeForTests(): number {
  return _responseCache.size;
}

function getRequestKey(command: string, args?: Record<string, unknown>): string {
  return `${command}:${JSON.stringify(args || {})}`;
}

// ── Backend connectivity tracking ─────────────────────────────────────────
let _backendOffline = false;
let _offlineToastId: string | number | null = null;

type OfflineListener = (offline: boolean) => void;
const _offlineListeners = new Set<OfflineListener>();

/** Subscribe to backend connectivity transitions; returns unsubscribe. */
export function subscribeBackendOffline(listener: OfflineListener): () => void {
  _offlineListeners.add(listener);
  listener(_backendOffline);
  return () => {
    _offlineListeners.delete(listener);
  };
}

function _notifyOffline(offline: boolean): void {
  for (const listener of _offlineListeners) listener(offline);
}

// ── Auth session-expiry hook ────────────────────────────────────────────────
// When auth is enabled and a regular /api/* call (via safeInvoke) comes back
// 401, the session cookie has expired or been revoked. The auth store
// registers a handler here during init() so the app can drop the user back
// to the login page without a hard refresh. Auth endpoints (/api/auth/*)
// do NOT go through safeInvoke — they use fetch directly in
// src/lib/backend/modules/auth.ts — so their expected 401s (bad credentials,
// no session) never reach this handler.
let _onAuthExpired: (() => void) | null = null;

/**
 * Register (or clear) the global auth-expired callback. Called when a
 * non-auth /api/* request returns 401 while the user is logged in.
 */
export function setAuthExpiredHandler(handler: (() => void) | null): void {
  _onAuthExpired = handler;
}

/**
 * Invoke the registered session-expired callback. Auth endpoints use direct
 * fetch and therefore cannot rely on safeInvoke's 401 path; only wrappers for
 * endpoints that require an existing session should call this on a 401.
 */
export function notifyAuthExpired(): void {
  _onAuthExpired?.();
}

function isConnectionError(error: unknown): boolean {
  if (!(error instanceof Error)) return false;
  const msg = error.message.toLowerCase();
  return (
    msg.includes('failed to fetch') ||
    msg.includes('networkerror') ||
    msg.includes('err_connection_refused') ||
    msg.includes('err_connection_reset') ||
    msg.includes('err_name_not_resolved') ||
    msg.includes('err_internet_disconnected') ||
    msg.includes('load failed') ||
    (msg.includes('fetch') && msg.includes('abort'))
  );
}

function markBackendOffline() {
  if (_backendOffline) return; // already shown
  _backendOffline = true;
  _notifyOffline(true);
  // Dynamic import to avoid circular deps — toast is optional
  import('sonner').then(({ toast }) => {
    _offlineToastId = toast.error(t('system.backend.offlineTitle'), {
      id: 'backend-offline',
      duration: Infinity,
      description: t('system.backend.offlineDescription'),
    });
  }).catch(() => { /* toast not available */ });
}

function markBackendOnline() {
  if (!_backendOffline) return;
  _backendOffline = false;
  _notifyOffline(false);
  import('sonner').then(({ toast }) => {
    if (_offlineToastId !== null) {
      toast.dismiss(_offlineToastId);
      _offlineToastId = null;
    }
    toast.success(t('system.backend.backOnline'));
  }).catch(() => { /* toast not available */ });
}

function extractInvokeErrorMessage(error: unknown): string {
  if (error instanceof Error) {
    return error.message;
  }

  if (typeof error === 'string') {
    return error;
  }

  if (!error || typeof error !== 'object') {
    return '';
  }

  const record = error as Record<string, unknown>;

  // Common API error shape: { message: "..." }
  if (typeof record.message === 'string' && record.message.trim()) {
    return record.message;
  }

  // FastAPI error shape: { detail: "..." } or { detail: [{ msg: "..." }] }
  const detail = record.detail;
  if (typeof detail === 'string' && detail.trim()) {
    return detail;
  }
  // Plugin bridge nested shape: { detail: { detail: "Plugin 'x' error: ...", kind, traceback } }.
  // Recurse so the deepest meaningful detail wins; the traceback never surfaces.
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    // Strip the traceback before recursing — it must never reach a toast,
    // even through the JSON-serialization fallback below.
    const { traceback: _traceback, ...rest } = detail as Record<string, unknown>;
    const nested = extractInvokeErrorMessage(rest);
    if (nested) {
      return nested;
    }
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0];
    if (first && typeof first === 'object') {
      const msg = (first as Record<string, unknown>).msg;
      if (typeof msg === 'string' && msg.trim()) {
        return msg;
      }
    }
  }

  // Nested wrapper shape: { error: { message: "..." } }
  const nestedError = record.error;
  if (nestedError && typeof nestedError === 'object') {
    const nestedMessage = (nestedError as Record<string, unknown>).message;
    if (typeof nestedMessage === 'string' && nestedMessage.trim()) {
      return nestedMessage;
    }
  }

  // Fallback: preserve structured payload for easier debugging.
  // `traceback` values are dropped at any depth — they are debug noise that
  // must never reach a user-facing toast even through this last-resort path.
  try {
    const serialized = JSON.stringify(error, (key, value) =>
      key === 'traceback' ? undefined : value,
    );
    return serialized && serialized !== '{}' ? serialized : '';
  } catch {
    return '';
  }
}

/**
 * Normalize a failed-response payload into an Error at the throw site.
 *
 * Throwing the raw payload (`throw data`) means a non-Error rejection —
 * downstream template literals/logs (`String(e)`, `${e}`) render plain
 * objects as "[object Object]", losing the failure entirely. The extracted
 * message matches what the catch below would produce; the `detail` key is
 * preserved on the Error so security-guard deferred detection keeps working.
 * Empty/non-JSON bodies fall back to the HTTP status instead of a generic
 * "Unknown error".
 */
function toInvokeFailureError(data: unknown, status: number): Error {
  if (data instanceof Error) return data;
  const extracted = extractInvokeErrorMessage(data);
  const message = extracted || `Request failed (HTTP ${status})`;
  const error = new Error(message);
  if (data && typeof data === 'object' && 'detail' in data) {
    (error as Error & { detail?: unknown }).detail = (data as { detail?: unknown }).detail;
  }
  return error;
}

/**
 * Wrapper for API invoke with standardized error handling
 *
 * @param command - The API command to invoke (mapped to /api/command)
 * @param args - Optional arguments to pass to the command
 * @returns Promise resolving to the command result
 * @throws {BackendError} When the command fails
 *
 * @example
 * ```typescript
 * const accounts = await safeInvoke<Account[]>('list_accounts', { provider: 'kiro' });
 * ```
 */
export async function safeInvoke<T>(
  command: string,
  args?: Record<string, unknown>,
  opts?: { noCache?: boolean; _suppressAuthExpired?: boolean },
): Promise<T> {
  const key = getRequestKey(command, args);

  if (isDemoBackend()) {
    return demoInvoke(command) as Promise<T>;
  }

  // noCache: secrets must not linger in the renderer response cache.
  // Even cacheable commands prune dead entries before lookup so expired keys
  // (and their serialized argument values) are not retained indefinitely.
  evictExpiredResponseCache();
  if (!opts?.noCache) {
    // Check cache first (for sequential StrictMode calls)
    const cached = _responseCache.get(key);
    if (cached && cached.expires > Date.now()) {
      return cached.data as T;
    }
    if (cached) _responseCache.delete(key);
  }
  
  // Check if identical request is already in flight
  const existing = _inFlightRequests.get(key);
  if (existing) {
    return existing as Promise<T>;
  }
  
  // Create new request promise
  const promise = (async (): Promise<T> => {
    try {
      const response = await fetch(`${API_BASE_URL}/api/${command}`, {
        method: 'POST',
        credentials: 'include',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(args || {}),
      });

      // Guard the JSON parse — a 401 from a non-FastAPI source (dev proxy,
      // gateway, cold-start error page) may carry a non-JSON body that would
      // throw on .json() and mask the real status.
      const data = await response.json().catch(() => ({} as Record<string, unknown>));

      // Session expired on a regular API call → drop the user back to login.
      // Fire ONLY on a genuine session-expiry 401 from the FastAPI auth
      // middleware (JSON body {"detail": "Not authenticated"}). Other 401s
      // (permission errors, transient proxy 401s) must NOT force a logout —
      // this was the root cause of spurious session drops.
      const contentType = response.headers?.get('content-type') ?? '';
      const detail = (data as { detail?: unknown })?.detail;
      const isSessionExpired401 =
        response.status === 401 &&
        contentType.includes('application/json') &&
        detail === 'Not authenticated';
      if (isSessionExpired401 && !opts?._suppressAuthExpired) {
        notifyAuthExpired();
      }

      if (!response.ok) {
        throw toInvokeFailureError(data, response.status);
      }

      // If we were offline and now succeeded, mark online
      markBackendOnline();
      
      // Cache successful result for short TTL (dedupes sequential calls)
      if (!opts?.noCache) {
        _responseCache.set(key, { data, expires: Date.now() + CACHE_TTL_MS });
      }

      return data as T;
    } catch (error) {
      // Detect connection errors (backend offline)
      if (isConnectionError(error)) {
        markBackendOffline();
        throw new BackendError(
          'Backend is offline — connection refused',
          'BACKEND_OFFLINE',
          { command, args, error }
        );
      }
      const rawDetail =
        error && typeof error === 'object'
          ? (error as Record<string, unknown>).detail
          : undefined;
      // Keep the typed continuation free of request arguments: high-risk
      // mutations often carry one-time secrets, and the approval UX must not
      // retain them as a replay payload. The backend's redacted detail is
      // sufficient for diagnostics.
      const deferred = securityGuardDeferredFromDetail(rawDetail, undefined, { command, detail: rawDetail });
      if (deferred) {
        notifySecurityGuardDeferred(deferred);
        throw deferred;
      }
      const message = extractInvokeErrorMessage(error) || 'Unknown error occurred';
      throw new BackendError(message, 'INVOKE_ERROR', { command, args, error });
    } finally {
      // Remove from in-flight map when done (success or error)
      _inFlightRequests.delete(key);
    }
  })();
  
  // Store promise in map
  _inFlightRequests.set(key, promise);
  
  return promise;
}

/**
 * Invoke an API command with automatic retry on failure
 *
 * @param command - The API command to invoke
 * @param args - Optional arguments to pass to the command
 * @param maxRetries - Maximum number of retry attempts (default: 3)
 * @param retryDelay - Delay between retries in milliseconds (default: 1000)
 * @returns Promise resolving to the command result
 * @throws {BackendError} When all retry attempts fail
 */
export async function safeInvokeWithRetry<T>(
  command: string,
  args?: Record<string, unknown>,
  maxRetries: number = 3,
  retryDelay: number = 1000
): Promise<T> {
  let lastError: BackendError | undefined;

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    try {
      // Suppress the session-expiry side-effect on non-final attempts so a
      // transient 401 mid-retry doesn't log the user out; only the final
      // attempt may fire the handler (and only for a genuine expiry, per
      // safeInvoke's discrimination above).
      return await safeInvoke<T>(command, args, {
        _suppressAuthExpired: attempt < maxRetries,
      });
    } catch (error) {
      lastError =
        error instanceof BackendError
          ? error
          : new BackendError(
              error instanceof Error ? error.message : 'Unknown error',
              'RETRY_FAILED',
              { command, args, attempt }
            );

      // Don't delay after the last attempt
      if (attempt < maxRetries) {
        await new Promise(resolve => setTimeout(resolve, retryDelay));
      }
    }
  }

  throw lastError;
}

/**
 * Batch invoke multiple API commands in parallel
 *
 * @param commands - Array of command configurations
 * @returns Promise resolving to array of results
 * @throws {BackendError} When any command fails
 */
export async function batchInvoke<T>(
  commands: Array<{ command: string; args?: Record<string, unknown> }>
): Promise<T[]> {
  const promises = commands.map(({ command, args }) => safeInvoke<T>(command, args));
  return Promise.all(promises);
}
