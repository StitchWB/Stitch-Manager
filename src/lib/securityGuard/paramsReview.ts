export interface ParsedSecurityGuardParamsReview {
  /** Parsed JSON value when the backend string is valid JSON, otherwise the original value. */
  value: unknown;
  /** Canonical raw JSON/text used for the collapsed secondary view. */
  raw: string | null;
  /** True when the backend sent a JSON string that could not be parsed. */
  parseFailed: boolean;
}

/**
 * Backend approval records currently send paramsReview as a JSON *string*.
 * Parse it exactly once here so the inbox can render structured values first
 * without accidentally showing a double-stringified JSON literal.
 */
export function parseSecurityGuardParamsReview(input: unknown): ParsedSecurityGuardParamsReview {
  if (input == null || input === '') {
    return { value: null, raw: null, parseFailed: false };
  }

  if (typeof input === 'string') {
    try {
      return { value: JSON.parse(input), raw: input, parseFailed: false };
    } catch {
      return { value: input, raw: input, parseFailed: true };
    }
  }

  try {
    return { value: input, raw: JSON.stringify(input, null, 2), parseFailed: false };
  } catch {
    return { value: String(input), raw: String(input), parseFailed: false };
  }
}

export function isPlainParamsReviewObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

/** Compact display for scalar values; objects remain pretty JSON in nested rows. */
export function formatParamsReviewValue(value: unknown): string {
  if (value == null) return '—';
  if (typeof value === 'string') return value || '—';
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}
