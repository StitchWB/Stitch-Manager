/**
 * Settings Module
 * 
 * Handles all settings-related operations including:
 * - Get/update application settings
 * - Addy.io integration (connection test, account, domains, recipients)
 * - IMAP connection testing
 * - Email counter management
 */

import { emit } from '@/lib/events';
import type {
  SettingsData,
  AddyIoTokenDetails,
  AddyIoAccountDetails,
  AddyIoRecipient,
  AddyIoDomainOptions,
} from '../../../types/generated';
import { safeInvoke } from '../core';

// ============================================
// Settings Management
// ============================================

/**
 * Get current application settings
 */
export async function getSettings(): Promise<SettingsData> {
  return safeInvoke<SettingsData>('get_settings');
}

export interface RevealedSetting {
  key: string;
  value: unknown;
}

/**
 * Reveal one stored setting through the explicit secret-access backend command.
 * Secrets are never cached in the renderer response cache.
 */
export async function revealSetting(key: string): Promise<RevealedSetting> {
  return safeInvoke<RevealedSetting>('reveal_setting', { key }, { noCache: true });
}

/**
 * Update application settings
 */
type ExtendedSettingsData = SettingsData & {
  captchaSoundFile?: string;
  telemetry_consent?: string;
  community_enabled?: string;
  'groups.max_per_user'?: number;
  'groups.open.max_members'?: number;
  'groups.max_gated_plugins'?: number;
};

export async function updateSettings(
  updates: Partial<ExtendedSettingsData>
): Promise<SettingsData> {
  // Backend update_settings is a batch upsert, not a replace-all snapshot.
  // Send exactly the caller's patch: merging the current settings here makes
  // unrelated saves carry security-control keys into guard classification and
  // can resurrect stale values racing a concurrent change.  Security-control
  // keys intentionally are not filtered out when a caller explicitly includes
  // them; silently dropping those keys would hide an operator-intended security
  // change.  The dedicated security UI uses its own proof/approval flow and
  // does not rely on incidental snapshot merging.
  const result = await safeInvoke<SettingsData>('update_settings', { settings: updates });
  // Emit event so other components can sync
  await emit('SETTINGS_UPDATED', result);
  return result;
}

// ============================================
// Addy.io Integration
// ============================================

/**
 * Test addy.io API connection
 */
export async function testAddyioConnection(apiToken: string): Promise<AddyIoTokenDetails> {
  return safeInvoke('test_addyio_connection', { apiToken });
}

/**
 * Get addy.io account details
 */
export async function getAddyioAccount(apiToken: string): Promise<AddyIoAccountDetails> {
  return safeInvoke('get_addyio_account', { apiToken });
}

/**
 * Get addy.io domain options
 */
export async function getAddyioDomains(apiToken: string): Promise<AddyIoDomainOptions> {
  return safeInvoke('get_addyio_domains', { apiToken });
}

/**
 * Get addy.io recipients
 */
export async function getAddyioRecipients(apiToken: string): Promise<AddyIoRecipient[]> {
  return safeInvoke('get_addyio_recipients', { apiToken });
}

// ============================================
// Email Counter Management
// ============================================

/**
 * Get next counter value for email generation
 * Counter increments per provider and strategy combination
 */
export async function getNextCounter(params: {
  provider: string;
  strategy: string;
}): Promise<number> {
  return safeInvoke<number>('get_next_counter', {
    provider: params.provider,
    strategy: params.strategy,
  });
}

/**
 * Get email counter value for a provider and strategy
 */
export async function getEmailCounter(params: {
  provider: string;
  strategy: string;
}): Promise<number> {
  return safeInvoke<number>('get_email_counter', {
    provider: params.provider,
    strategy: params.strategy,
  });
}

/**
 * Set email counter value for a provider and strategy
 */
export async function setEmailCounter(params: {
  provider: string;
  strategy: string;
  counter: number;
}): Promise<void> {
  return safeInvoke<void>('set_email_counter', {
    provider: params.provider,
    strategy: params.strategy,
    counter: params.counter,
  });
}

/**
 * Numeric group caps stored as server settings rows. ``null`` means the
 * key is unset and the backend falls back to its built-in default.
 */
export interface GroupsLimits {
  maxPerUser: number | null;
  openMaxMembers: number | null;
  maxGatedPlugins: number | null;
}

const GROUPS_LIMITS_KEYS = {
  maxPerUser: 'groups.max_per_user',
  openMaxMembers: 'groups.open.max_members',
  maxGatedPlugins: 'groups.max_gated_plugins',
} as const;

export async function getGroupsLimits(): Promise<GroupsLimits> {
  const all = (await getSettings()) as unknown as Record<string, unknown>;
  const pick = (key: string): number | null => {
    const v = all[key];
    return typeof v === 'number' && Number.isFinite(v) ? v : null;
  };
  return {
    maxPerUser: pick(GROUPS_LIMITS_KEYS.maxPerUser),
    openMaxMembers: pick(GROUPS_LIMITS_KEYS.openMaxMembers),
    maxGatedPlugins: pick(GROUPS_LIMITS_KEYS.maxGatedPlugins),
  };
}

/**
 * Persist group limits. ``null`` fields are skipped — there is no
 * settings-delete command, so an unset key keeps the backend default.
 */
export async function setGroupsLimits(limits: GroupsLimits): Promise<void> {
  const updates: Partial<ExtendedSettingsData> = {};
  for (const field of Object.keys(GROUPS_LIMITS_KEYS) as (keyof GroupsLimits)[]) {
    const value = limits[field];
    if (value != null) {
      updates[GROUPS_LIMITS_KEYS[field]] = value;
    }
  }
  await updateSettings(updates);
}
