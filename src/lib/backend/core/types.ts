/**
 * Core types for Backend integration
 */

import { AUTOREG_PROVIDERS } from '@/constants/providerIds';
export type { ProviderId } from '@/constants/providerIds';

/**
 * Custom error class for Backend command failures
 */
export class BackendError extends Error {
  constructor(
    message: string,
    public readonly code?: string,
    public readonly details?: unknown
  ) {
    super(message);
    this.name = 'BackendError';
  }
}

/**
 * Error raised when the security guard defers an action for operator approval.
 * Unlike ordinary backend failures this is a continuation state: the caller may
 * retry the exact command after the approval is granted.
 */
export class SecurityGuardDeferredError extends BackendError {
  constructor(
    message: string,
    public readonly approvalId: string,
    public readonly retryAfterApproval: boolean,
    details?: unknown,
  ) {
    super(message, 'SECURITY_GUARD_DEFERRED', details);
    this.name = 'SecurityGuardDeferredError';
  }
}

/**
 * All provider IDs that have an autoreg flow.
 * Source of truth: src/constants/providerIds.ts → AUTOREG_PROVIDERS
 */
export const SUPPORTED_PROVIDERS = AUTOREG_PROVIDERS;
export type SupportedProvider = (typeof SUPPORTED_PROVIDERS)[number];

/**
 * Generic result type for operations that can fail
 */
export type Result<T, E = BackendError> =
  | { success: true; data: T }
  | { success: false; error: E };
