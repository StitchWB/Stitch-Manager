import { safeInvoke } from '../core/invoke';

// ═══════════════════════════════════════════════════════════════════════════
// Types
//
// Response interfaces use camelCase to match the wire format produced by the
// backend's ``model_dump(by_alias=True)`` serialisation. Request param types
// use camelCase aliases too — the backend's ``populate_by_name=True`` accepts
// both, so camelCase (the alias) is the canonical form.
//
// Plain-dict return types (``migrateLegacyData``, ``discoverModelsForEndpoint``,
// ``CredentialProbeResult``) keep snake_case because those commands return
// raw dicts that pass through the dispatcher without alias conversion.
// ═══════════════════════════════════════════════════════════════════════════

export interface ProviderEndpoint {
  id: string;
  name: string;
  adapterType: string;
  baseUrl: string;
  enabled: boolean;
  defaultHeaders?: Record<string, string> | null;
  discoveryPolicy?: Record<string, unknown> | null;
  healthPolicy?: Record<string, unknown> | null;
  circuitState: string;
  circuitOpenedAt?: string | null;
  circuitRetryAt?: string | null;
  createdAt: string;
  updatedAt?: string | null;
}

export interface Credential {
  id: string;
  providerEndpointId: string;
  label?: string | null;
  authType: string;
  fingerprint: string;
  enabled: boolean;
  runtimeStatus: string;
  statusReason?: string | null;
  nextRetryAt?: string | null;
  quotaResetAt?: string | null;
  remainingUsd?: number | null;
  remainingCheckedAt?: string | null;
  lastSuccessAt?: string | null;
  lastFailureAt?: string | null;
  consecutiveFailures: number;
  createdAt: string;
  updatedAt?: string | null;
  // ── Wave-2 scope fields (FE renders scope chips from these) ──────────────
  /** Owner user id. null = instance-shared (legacy) row. */
  ownerId?: number | null;
  accountGroup?: string | null;
  /** Group ids the credential is shared to (camelCase wire alias). */
  sharedGroupIds?: string[];
  /** Group names matching `sharedGroupIds`, for chip labels. */
  sharedGroupNames?: string[];
}

export interface UpstreamModel {
  id: string;
  providerEndpointId: string;
  upstreamModelId: string;
  displayName?: string | null;
  enabled: boolean;
  discoverySource: string;
  canonicalModelKey?: string | null;
  lastDiscoveredAt?: string | null;
  lastSeenAt?: string | null;
  selectionSource?: string | null;
  capabilities?: Record<string, unknown> | null;
  createdAt: string;
  updatedAt?: string | null;
}

export interface CredentialModelAccess {
  id: number;
  credentialId: string;
  upstreamModelId: string;
  status: string;
  lastVerifiedAt?: string | null;
  lastError?: string | null;
  // Probe-backoff state (powers the joined model → creds → health drill-down).
  nextProbeAt?: string | null;
  probeFailures?: number;
  createdAt: string;
  updatedAt?: string | null;
}

export interface PublicModelRouteTarget {
  id: number;
  upstreamModelId: string;
  providerEndpointId: string;
  enabled: boolean;
  priority: number;
  weight: number;
  costModifier: number;
}

export interface PublicModel {
  id: string;
  displayName?: string | null;
  enabled: boolean;
  contract?: Record<string, unknown> | null;
  ownerId?: number | null;
  createdAt: string;
  updatedAt?: string | null;
  routeTargets?: PublicModelRouteTarget[];
}

export interface RouteTarget {
  id: number;
  publicModelId: string;
  upstreamModelId: string;
  enabled: boolean;
  priority: number;
  weight: number;
  costModifier: number;
  managedBy?: string | null;
  lifecycleStatus?: string | null;
  lifecycleReason?: string | null;
  lifecycleUpdatedAt?: string | null;
  createdAt: string;
  updatedAt?: string | null;
}

export interface RoleChainEntry {
  id: string;
  publicModelId: string;
  endpointSelector: string;
  upstreamModelKey: string;
  family?: string | null;
  ordinal: number;
  enabled: boolean;
  source: string;
  createdAt: string;
  updatedAt?: string | null;
}

export type RoleChainStepState =
  | 'active'
  | 'probing'
  | 'demoted'
  | 'disabled'
  | 'missing'
  | 'manual';

export type RoleRoutingState =
  | 'active'
  | 'degraded'
  | 'probing'
  | 'demoted'
  | 'disabled'
  | 'missing';

// Trust display states derived backend-side from exact-probe capability
// evidence.  Observability-only: never a routing input.
export type RoleChainTrustState =
  | 'verified_coherent'
  | 'untested'
  | 'degraded'
  | 'usage_fabrication_suspect';

export interface SupplierIntegrity {
  probedModels: number;
  fabricationSuspectModels: number;
  fabricationShare: number;
}

export interface GatewayRuntimeStatus {
  running: boolean;
  baseUrl: string;
  port: number;
}

export interface RoleChainAccessSummary {
  available: number;
  denied: number;
  temporarilyUnavailable: number;
  unknown: number;
  nextProbeAt?: string | null;
  lastVerifiedAt?: string | null;
}

export interface RoleChainStepStatus {
  entryId?: string | null;
  ordinal: number;
  desiredEnabled: boolean;
  source: string;
  endpointSelector: string;
  upstreamModelKey: string;
  family?: string | null;
  endpointId?: string | null;
  endpointName?: string | null;
  endpointBaseUrl?: string | null;
  endpointEnabled?: boolean | null;
  endpointCircuitState?: string | null;
  upstreamRowId?: string | null;
  upstreamEnabled?: boolean | null;
  routeTargetId?: number | null;
  routeEnabled?: boolean | null;
  priority?: number | null;
  managedBy?: string | null;
  lifecycleStatus?: string | null;
  lifecycleReason?: string | null;
  lifecycleUpdatedAt?: string | null;
  state: RoleChainStepState;
  isCurrent: boolean;
  access: RoleChainAccessSummary;
  // ── Trust evidence (observability-only) ────────────────────────────────
  trustState?: RoleChainTrustState;
  coherencePassed?: boolean | null;
  level2Passed?: boolean | null;
  usageSane?: boolean | null;
  usageReason?: string | null;
  evidenceTier?: string | null;
  probeLatencyMs?: number | null;
  probedAt?: string | null;
  usageSuspicionCount?: number;
  usageSuspicionReasons?: string[];
  supplierIntegrity?: SupplierIntegrity | null;
}

export interface RoleRoutingStatus {
  id: string;
  displayName?: string | null;
  enabled: boolean;
  contract?: Record<string, unknown> | null;
  state: RoleRoutingState;
  rotationDetected?: boolean;
  rotation?: {
    signal?: string;
    detectedAt?: string;
    message?: string;
    active?: boolean;
    [key: string]: unknown;
  } | null;
  totalSteps: number;
  activeSteps: number;
  probingSteps: number;
  demotedSteps: number;
  steps: RoleChainStepStatus[];
}

export interface AiGatewayRoutingStatus {
  gateway: GatewayRuntimeStatus;
  roles: RoleRoutingStatus[];
  generatedAt: string;
}

// ═══════════════════════════════════════════════════════════════════════════
// ProviderEndpoint API
// ═══════════════════════════════════════════════════════════════════════════

export async function createProviderEndpoint(params: {
  name: string;
  adapterType: string;
  baseUrl: string;
  enabled?: boolean;
  defaultHeaders?: Record<string, string> | null;
  discoveryPolicy?: Record<string, unknown> | null;
  healthPolicy?: Record<string, unknown> | null;
}): Promise<ProviderEndpoint> {
  return safeInvoke('create_provider_endpoint', params);
}

export async function listProviderEndpoints(): Promise<ProviderEndpoint[]> {
  return safeInvoke('list_provider_endpoints', {});
}

export async function getProviderEndpoint(id: string): Promise<ProviderEndpoint | null> {
  return safeInvoke('get_provider_endpoint', { id });
}

export async function updateProviderEndpoint(params: {
  id: string;
  name?: string;
  adapterType?: string;
  baseUrl?: string;
  enabled?: boolean;
  defaultHeaders?: Record<string, string> | null;
  discoveryPolicy?: Record<string, unknown> | null;
  healthPolicy?: Record<string, unknown> | null;
}): Promise<ProviderEndpoint | null> {
  return safeInvoke('update_provider_endpoint', params);
}

export async function deleteProviderEndpoint(id: string): Promise<{ success: boolean }> {
  return safeInvoke('delete_provider_endpoint', { id });
}

// Atomic endpoint+credentials save; with endpointId set only keys are added.
export type SaveConnectionAuth = {
  type: 'api_key' | 'none';
  secrets?: string[];
};

export type SaveConnectionParams = {
  endpointId?: string | null;
  name?: string;
  adapterType?: string;
  baseUrl?: string;
  enabled?: boolean;
  defaultHeaders?: Record<string, string>;
  auth: SaveConnectionAuth;
};

export interface SaveConnectionResult {
  endpoint: ProviderEndpoint;
  endpointCreated: boolean;
  credentials: Credential[];
  credentialsCreated: number;
  credentialsExisting: number;
}

export async function saveConnection(params: SaveConnectionParams): Promise<SaveConnectionResult> {
  return safeInvoke('save_connection', params, { noCache: true });
}

// ═══════════════════════════════════════════════════════════════════════════
// Credential API
// ═══════════════════════════════════════════════════════════════════════════

export async function createCredential(params: {
  providerEndpointId: string;
  label?: string | null;
  authType: string;
  secret: string;
  accountGroup?: string | null;
}): Promise<Credential> {
  return safeInvoke('create_credential', params);
}

export async function listCredentials(
  providerEndpointId?: string
): Promise<Credential[]> {
  return safeInvoke('list_credentials', { providerEndpointId });
}

export async function getCredential(id: string): Promise<Credential | null> {
  return safeInvoke('get_credential', { id });
}

export async function updateCredential(params: {
  id: string;
  label?: string | null;
  enabled?: boolean;
  accountGroup?: string | null;
}): Promise<Credential | null> {
  return safeInvoke('update_credential', params);
}

export async function deleteCredential(id: string): Promise<{ success: boolean }> {
  return safeInvoke('delete_credential', { id });
}

export async function rotateCredentialSecret(params: {
  id: string;
  newSecret: string;
}): Promise<Credential | null> {
  return safeInvoke('rotate_credential_secret', params);
}

// ═══════════════════════════════════════════════════════════════════════════
// UpstreamModel API
// ═══════════════════════════════════════════════════════════════════════════

export async function createUpstreamModel(params: {
  providerEndpointId: string;
  upstreamModelId: string;
  displayName?: string | null;
  enabled?: boolean;
  discoverySource?: string;
  capabilities?: Record<string, unknown> | null;
}): Promise<UpstreamModel> {
  return safeInvoke('create_upstream_model', params);
}

export interface UpstreamModelsQuery {
  q?: string;
  aliveWithinMinutes?: number;
  enabled?: boolean;
  orderBy?: 'last_seen' | 'id' | 'display_name';
  limit?: number;
  offset?: number;
}

export interface UpstreamModelPage {
  models: UpstreamModel[];
  total: number;
}

export async function listUpstreamModelsPage(
  providerEndpointId?: string,
  query: UpstreamModelsQuery = {},
): Promise<UpstreamModelPage> {
  return safeInvoke('list_upstream_models', { providerEndpointId, ...query });
}

export async function listUpstreamModels(
  providerEndpointId?: string,
  query: UpstreamModelsQuery = {},
): Promise<UpstreamModel[]> {
  const page = await listUpstreamModelsPage(providerEndpointId, query);
  return page.models;
}

export async function getUpstreamModel(id: string): Promise<UpstreamModel | null> {
  return safeInvoke('get_upstream_model', { id });
}

export async function updateUpstreamModel(params: {
  id: string;
  displayName?: string | null;
  enabled?: boolean;
  capabilities?: Record<string, unknown> | null;
  selectionSource?: 'auto' | 'manual_allow' | 'manual_deny';
}): Promise<UpstreamModel | null> {
  return safeInvoke('update_upstream_model', params);
}

export async function deleteUpstreamModel(id: string): Promise<{ success: boolean }> {
  return safeInvoke('delete_upstream_model', { id });
}

// ═══════════════════════════════════════════════════════════════════════════
// CredentialModelAccess API
// ═══════════════════════════════════════════════════════════════════════════

export async function upsertCredentialModelAccess(params: {
  credentialId: string;
  upstreamModelId: string;
  status?: string;
  lastError?: string | null;
}): Promise<CredentialModelAccess> {
  return safeInvoke('upsert_credential_model_access', params);
}

export async function listCredentialModelAccess(params?: {
  credentialId?: string;
  upstreamModelId?: string;
  // Scope to access rows whose upstream model belongs to this endpoint.
  endpointId?: string;
}): Promise<CredentialModelAccess[]> {
  return safeInvoke('list_credential_model_access', params || {});
}

export async function deleteCredentialModelAccess(id: number): Promise<{ success: boolean }> {
  return safeInvoke('delete_credential_model_access', { id });
}

// ═══════════════════════════════════════════════════════════════════════════
// PublicModel API
// ═══════════════════════════════════════════════════════════════════════════

export async function createPublicModel(params: {
  id: string;
  displayName?: string | null;
  enabled?: boolean;
  contract?: Record<string, unknown> | null;
}): Promise<PublicModel> {
  return safeInvoke('create_public_model', params);
}

export async function listPublicModels(): Promise<PublicModel[]> {
  return safeInvoke('list_public_models', {});
}

export async function getPublicModel(id: string): Promise<PublicModel | null> {
  return safeInvoke('get_public_model', { id });
}

export async function updatePublicModel(params: {
  id: string;
  displayName?: string | null;
  enabled?: boolean;
  contract?: Record<string, unknown> | null;
}): Promise<PublicModel | null> {
  return safeInvoke('update_public_model', params);
}

export async function deletePublicModel(id: string): Promise<{ success: boolean }> {
  return safeInvoke('delete_public_model', { id });
}

export async function mergePublicModels(params: {
  sourceId: string;
  targetId: string;
}): Promise<PublicModel | null> {
  return safeInvoke('merge_public_models', params, { noCache: true });
}

export async function unmergeRouteTarget(params: {
  targetId: number;
  newPublicModelId: string;
}): Promise<PublicModel | null> {
  return safeInvoke('unmerge_route_target', params, { noCache: true });
}

// ═══════════════════════════════════════════════════════════════════════════
// RouteTarget API
// ═══════════════════════════════════════════════════════════════════════════

export async function createRouteTarget(params: {
  publicModelId: string;
  upstreamModelId: string;
  enabled?: boolean;
  priority?: number;
  weight?: number;
  costModifier?: number;
}): Promise<RouteTarget> {
  return safeInvoke('create_route_target', params);
}

export async function listRouteTargetsForPublicModel(
  publicModelId: string
): Promise<RouteTarget[]> {
  return safeInvoke('list_route_targets_for_public_model', { publicModelId });
}

export async function getRouteTarget(id: number): Promise<RouteTarget | null> {
  return safeInvoke('get_route_target', { id });
}

export async function updateRouteTarget(params: {
  id: number;
  enabled?: boolean;
  priority?: number;
  weight?: number;
  costModifier?: number;
}): Promise<RouteTarget | null> {
  return safeInvoke('update_route_target', params);
}

export async function deleteRouteTarget(id: number): Promise<{ success: boolean }> {
  return safeInvoke('delete_route_target', { id });
}

// ═══════════════════════════════════════════════════════════════════════════
// Role-chain desired state API (rb/* virtual roles)
// ═══════════════════════════════════════════════════════════════════════════

export async function listRoleChainEntries(params?: {
  publicModelId?: string;
  endpointSelector?: string;
}): Promise<RoleChainEntry[]> {
  return safeInvoke('list_role_chain_entries', params ?? {});
}

export async function getAiGatewayRoutingStatus(): Promise<AiGatewayRoutingStatus> {
  return safeInvoke('get_ai_gateway_routing_status', {}, { noCache: true });
}

export async function upsertRoleChainEntry(params: {
  publicModelId: string;
  upstreamModelKey: string;
  endpointSelector?: string;
  family?: string | null;
  ordinal?: number;
  enabled?: boolean;
}): Promise<RoleChainEntry> {
  return safeInvoke('upsert_role_chain_entry', params, { noCache: true });
}

export async function disableRoleChainEntry(id: string): Promise<RoleChainEntry | null> {
  return safeInvoke('disable_role_chain_entry', { id }, { noCache: true });
}

export async function resetRoleChainEntryToDefault(id: string): Promise<RoleChainEntry | null> {
  return safeInvoke('reset_role_chain_entry_to_default', { id }, { noCache: true });
}

// ═══════════════════════════════════════════════════════════════════════════
// Migration API
// Returns a plain dict (no Pydantic alias conversion) — snake_case keys are
// the wire format.
// ═══════════════════════════════════════════════════════════════════════════

export interface LegacyMigrationSummary {
  ai_proxy_accounts: number;
  api_keys: number;
  custom_providers: number;
  total: number;
}

export async function legacyMigrationSummary(): Promise<LegacyMigrationSummary> {
  return safeInvoke('legacy_migration_summary', {}, { noCache: true });
}

export async function migrateLegacyData(): Promise<{
  endpoints_created: number;
  credentials_created: number;
}> {
  return safeInvoke('migrate_ai_gateway_legacy_data', {});
}

// ── OpenCode import (opencode.json + auth.json → gateway catalog) ────────
// Plain-dict report → snake_case (same convention as migrateLegacyData).

export interface OpencodeImportReport {
  imported: {
    name: string;
    endpoint_id: string;
    endpoint_created: boolean;
    credential_id: string;
    models: string[];
  }[];
  skipped: { name: string; reason: string }[];
  models: string[];
  public_models: string[];
  shared_to_group: string | null;
}

export async function importOpencodeProviders(params?: {
  groupId?: string;
  providers?: string[];
}): Promise<OpencodeImportReport> {
  return safeInvoke('import_opencode_providers', params ?? {}, { noCache: true });
}

// ═══════════════════════════════════════════════════════════════════════════
// On-demand Discovery & Probe API
// Both return plain dicts (no Pydantic alias conversion) — snake_case keys
// are the wire format.
// ═══════════════════════════════════════════════════════════════════════════

export async function discoverModelsForEndpoint(
  id: string
): Promise<{
  models_count: number;
  credentials_checked?: number;
  credentials_failed?: number;
}> {
  return safeInvoke('discover_models_for_endpoint', { id });
}

export interface CredentialProbeResult {
  success: boolean;
  latency_ms?: number;
  http_status?: number | null;
  error?: string | null;
}

export async function testCredentialConnection(
  id: string
): Promise<CredentialProbeResult> {
  return safeInvoke('test_credential_connection', { id });
}

// ═══════════════════════════════════════════════════════════════════════════
// User proxy keys (per-user auth tokens for /v1/*)
//
// Wire shapes (camelCase aliases, verified against
// ``ProxyKeyResponse`` / ``ProxyKeyListResponse`` / ``ProxyKeyCreatedResponse``
// in ``domains/ai_gateway/schemas.py``):
//   proxy_keys_list   → { baseUrl, keys: ProxyKey[], pool: ProxyKeyPool }
//   proxy_keys_create → { key: string (RAW, shown once), id: string }
//   proxy_keys_revoke → { success: true }
// ═══════════════════════════════════════════════════════════════════════════

export interface ProxyKey {
  id: string;
  label: string | null;
  maskedKey: string;
  enabled: boolean;
  createdAt: string;
  lastUsedAt: string | null;
  isDefault: boolean;
}

export interface ProxyKeyPoolGroup {
  id: string;
  name: string;
  keys: number;
}

export interface ProxyKeyPool {
  personal: number;
  legacy: number;
  groups: ProxyKeyPoolGroup[];
}

export interface ProxyKeyListResponse {
  baseUrl: string;
  keys: ProxyKey[];
  pool: ProxyKeyPool;
}

export interface ProxyKeyCreatedResponse {
  /** Raw key — shown ONCE at creation, never persisted or returned again. */
  key: string;
  id: string;
}

export async function proxyKeysList(): Promise<ProxyKeyListResponse> {
  return safeInvoke('proxy_keys_list', {}, { noCache: true });
}

export async function proxyKeysCreate(params: {
  label?: string | null;
}): Promise<ProxyKeyCreatedResponse> {
  return safeInvoke('proxy_keys_create', params, { noCache: true });
}

export async function proxyKeysRevoke(id: string): Promise<{ success: boolean }> {
  return safeInvoke('proxy_keys_revoke', { id }, { noCache: true });
}

export interface ModelProbeRow {
  model: string;
  ok: boolean;
  reason: string;
  latencyMs?: number | null;
  multimodalOk?: boolean | null;
  text?: string | null;
}

export interface ProbeEndpointModelsRequest {
  [key: string]: unknown;
  credentialId?: string | null;
  endpointId?: string | null;
  baseUrl?: string | null;
  apiKey?: string | null;
  adapterType?: string | null;
  models?: string[] | null;
  filterPrefix?: string | null;
  limit?: number;
  concurrency?: number;
  maxTokens?: number;
  prompt?: string | null;
  includeMultimodal?: boolean;
  visionModels?: string[] | null;
  budgetSeconds?: number;
}

export interface ProbeEndpointModelsResult {
  ok: boolean;
  endpointId?: string | null;
  credentialId?: string | null;
  catalogCount?: number;
  probedCount?: number;
  truncated?: boolean;
  models?: ModelProbeRow[];
  error?: string | null;
}

export async function probeEndpointModels(
  params: ProbeEndpointModelsRequest,
): Promise<ProbeEndpointModelsResult> {
  return safeInvoke('probe_endpoint_models', params, { noCache: true });
}

export interface RefreshEndpointModelsResult extends ProbeEndpointModelsResult {
  persisted?: boolean;
  statusChanges?: Array<{ model: string; from: string; to: string }>;
}

export async function refreshEndpointModels(
  params: ProbeEndpointModelsRequest,
): Promise<RefreshEndpointModelsResult> {
  return safeInvoke('refresh_endpoint_models', params, { noCache: true });
}

export interface ProbeEndpointResult {
  reachable: boolean;
  statusCode?: number | null;
  authOk?: boolean | null;
  latencyMs?: number | null;
  models?: string[];
  error?: string | null;
  chatOk?: boolean;
  chatLatencyMs?: number | null;
}

export async function probeEndpoint(params: {
  baseUrl: string;
  apiKey?: string | null;
  timeoutSeconds?: number;
}): Promise<ProbeEndpointResult> {
  return safeInvoke('probe_endpoint', params, { noCache: true });
}

export interface RefreshEndpointQuotaResult {
  checked: number;
  suspended: number;
}

export async function refreshEndpointQuota(params: {
  endpointId?: string;
  credentialId?: string;
}): Promise<RefreshEndpointQuotaResult> {
  return safeInvoke('refresh_endpoint_quota', params, { noCache: true });
}

export interface ModelHealthRow {
  endpointId: string;
  model: string;
  canonical: string;
  status: string;
  alive: boolean;
  usable: boolean;
  reason: string;
  vision?: boolean | null;
  tools?: boolean | null;
  latencyMs?: number | null;
  lastVerifiedAt?: string | null;
}

export interface ModelHealthPage {
  total: number;
  count: number;
  models: ModelHealthRow[];
}

export async function listModelHealth(params: {
  endpointId?: string;
  prefix?: string;
  alive?: boolean;
  usable?: boolean;
  vision?: boolean;
  tools?: boolean;
  changedSince?: string;
  sort?: 'model' | 'latency';
  topK?: number;
  limit?: number;
  offset?: number;
} = {}): Promise<ModelHealthPage> {
  return safeInvoke('list_model_health', params);
}

export interface ModelThroughputRow {
  model: string;
  requests: number;
  promptTokens: number;
  completionTokens: number;
  avgTps: number;
  p50Tps: number;
  maxTps: number;
  lastUsedAt: string;
}

export interface ModelThroughputPage {
  totalModels: number;
  count: number;
  models: ModelThroughputRow[];
}

export async function listModelThroughput(params: {
  windowMinutes?: number;
  limit?: number;
} = {}): Promise<ModelThroughputPage> {
  return safeInvoke('list_model_throughput', params);
}


