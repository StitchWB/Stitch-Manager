/**
 * Heuristics for deciding whether a diagnostic payload may contain credential
 * material. Used only to choose clipboard safeguards — not for redaction.
 */

const SENSITIVE_KEY_PARTS = new Set([
  'token',
  'secret',
  'password',
  'authorization',
  'cookie',
  'credential',
  'credentials',
]);

const SENSITIVE_EXACT_KEYS = new Set([
  'apikey',
  'api_key',
  'access_token',
  'refresh_token',
  'id_token',
  'session_token',
  'client_secret',
  'private_key',
  'auth_token',
]);

const JWT_RE = /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b/;
const BEARER_RE = /\bbearer\s+[A-Za-z0-9._~+/=-]{12,}\b/i;
const TOKEN_ASSIGNMENT_RE = /["']?(?:access[_-]?token|refresh[_-]?token|id[_-]?token|api[_-]?key|client[_-]?secret|authorization|password|token|secret)["']?\s*[:=]\s*["'][^"']{8,}["']/i;

function normalizeKey(key: string): string {
  return key
    .trim()
    .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
    .toLowerCase()
    .replace(/[.\-\s]/g, '_');
}

export function isSensitiveKey(key: string): boolean {
  const normalized = normalizeKey(key);
  if (SENSITIVE_EXACT_KEYS.has(normalized)) return true;
  return normalized
    .split('_')
    .some(part => SENSITIVE_KEY_PARTS.has(part));
}

export function hasTokenLikeString(value: string): boolean {
  return JWT_RE.test(value) || BEARER_RE.test(value) || TOKEN_ASSIGNMENT_RE.test(value);
}

/**
 * Recursively inspect a JSON-like value for sensitive keys or token-shaped
 * strings. Deliberately conservative: false positives only add a confirmation
 * and clipboard auto-clear; false negatives leave the previous unsafe path.
 */
export function containsTokenLikeSecret(value: unknown, depth = 0, seen = new Set<object>()): boolean {
  if (value == null || depth > 8) return false;

  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (hasTokenLikeString(trimmed)) return true;
    if ((trimmed.startsWith('{') && trimmed.endsWith('}')) || (trimmed.startsWith('[') && trimmed.endsWith(']'))) {
      try {
        return containsTokenLikeSecret(JSON.parse(trimmed), depth + 1, seen);
      } catch {
        return false;
      }
    }
    return false;
  }

  if (typeof value !== 'object') return false;
  if (seen.has(value)) return false;
  seen.add(value);

  if (Array.isArray(value)) {
    return value.some(item => containsTokenLikeSecret(item, depth + 1, seen));
  }

  return Object.entries(value as Record<string, unknown>).some(([key, item]) => {
    if (isSensitiveKey(key)) {
      // Presence of the key is enough when it has a non-empty scalar value:
      // even partially masked values should get the safer clipboard treatment.
      if (item != null && item !== '') return true;
    }
    return containsTokenLikeSecret(item, depth + 1, seen);
  });
}
