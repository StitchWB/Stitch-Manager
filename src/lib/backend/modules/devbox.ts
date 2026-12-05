import { safeInvoke } from '../core';
import { formatDateTime, formatTime } from '@/lib/utils';

const NS = 'plugin.stitch-devbox';

export type DevboxTone = 'ok' | 'warn' | 'down';

export interface DevboxVitalCard {
  id: string;
  title: string;
  value: string;
  tone: DevboxTone;
  hint?: string;
  sub?: string | null;
  updatedAt?: string | number | null;
}

export interface DevboxProfileRow {
  name: string;
  mode: string;
  project_dir: string;
  active: boolean;
  git_placeholder: boolean;
}

export interface DevboxProfileContent {
  json: string;
  valid: boolean;
  errors: string[];
  git_placeholder: boolean;
}

export interface DevboxProfilePutResult {
  valid: boolean;
  errors: string[];
}

export interface DevboxMcpCandidate {
  name: string;
  type: string;
  enabled: boolean;
  source: string;
  valid: boolean;
  error: string | null;
  denied?: boolean;
  command?: string[];
  url?: string;
}

export interface DevboxMcpCandidates {
  profile: string;
  candidates: DevboxMcpCandidate[];
  error: string | null;
}

export interface DevboxAccepted {
  accepted: boolean;
  actionId?: string;
  reason?: string;
}

export interface DevboxActionCurrent {
  id: string;
  cmd: string;
  startedAt: string | number;
  payload?: Record<string, unknown> | null;
}

export interface DevboxRecentAction {
  id: string;
  cmd: string;
  status: string;
  startedAt: string | number;
  finishedAt?: string | number | null;
  exit?: number | null;
  payload?: Record<string, unknown> | null;
}

export interface DevboxActionStatus {
  busy: boolean;
  current?: DevboxActionCurrent | null;
  recent: DevboxRecentAction[];
}

export interface DevboxJobRow {
  id: string;
  tool: string;
  status: string;
  startedAt: string | number;
  sessionId?: string | null;
}

export interface DevboxPermissionRow {
  id: string;
  tool: string;
  summary: string;
  startedAt: string | number;
  source?: string;
}

export type DevboxPermissionDecision = 'once' | 'reject';

export interface DevboxLogSource {
  name: string;
  files?: string[];
  lines: string[];
}

export interface DevboxLogs {
  sources: DevboxLogSource[];
}

export interface DevboxEventRow {
  ts?: string | number | null;
  kind?: string;
  tool?: string;
  status?: string;
  [key: string]: unknown;
}

const NO_CACHE = { noCache: true } as const;

export interface DevboxPollResult {
  overview: unknown;
  action_status: DevboxActionStatus | null;
  jobs: unknown;
  permissions: unknown;
  events: unknown;
  env_version?: number;
}

export interface DevboxEnvEntry {
  key: string;
  value: string;
  secret: boolean;
  readonly: boolean;
  section: string;
}

export interface DevboxEnvGetResult {
  entries: DevboxEnvEntry[];
}

export interface DevboxEnvSetResult {
  valid: boolean;
  errors: string[];
  restart: string[];
}

export function devboxEnvGet(): Promise<DevboxEnvGetResult> {
  return safeInvoke<DevboxEnvGetResult>(`${NS}.env_get`, {}, NO_CACHE);
}

export function devboxEnvSet(patch: Record<string, string>): Promise<DevboxEnvSetResult> {
  return safeInvoke<DevboxEnvSetResult>(`${NS}.env_set`, { patch });
}

export function devboxPoll(): Promise<DevboxPollResult> {
  return safeInvoke<DevboxPollResult>(`${NS}.poll`, {}, NO_CACHE);
}

export function devboxProfilesList(): Promise<DevboxProfileRow[]> {
  return safeInvoke<DevboxProfileRow[]>(`${NS}.profiles_list`, {}, NO_CACHE);
}

export function devboxProfileGet(name: string): Promise<DevboxProfileContent> {
  return safeInvoke<DevboxProfileContent>(`${NS}.profile_get`, { name }, NO_CACHE);
}

export function devboxProfilePut(
  name: string,
  json: string,
): Promise<DevboxProfilePutResult> {
  return safeInvoke<DevboxProfilePutResult>(`${NS}.profile_put`, { name, json });
}

export function devboxProfileDelete(name: string): Promise<{ deleted: boolean }> {
  return safeInvoke<{ deleted: boolean }>(`${NS}.profile_delete`, { name });
}

export function devboxMcpCandidates(name = ''): Promise<DevboxMcpCandidates> {
  return safeInvoke<DevboxMcpCandidates>(`${NS}.mcp_candidates`, { name }, NO_CACHE);
}

export interface DevboxFolderCheck {
  exists: boolean;
  is_git: boolean;
}

export interface DevboxProfileDefaults {
  git_name: string;
  git_email: string;
  git_source: string;
}

export interface DevboxDetectedStack {
  id: string;
  markers: string[];
  subdir?: string;
}

export interface DevboxDetectWarning {
  code: string;
  stacks?: string[];
}

export interface DevboxPortConflict {
  port: number;
}

export interface DevboxProfileDetect {
  path: string;
  exists: boolean;
  is_git: boolean;
  name: string;
  stacks: DevboxDetectedStack[];
  suggested: Record<string, unknown> | null;
  provenance: Record<string, string>;
  warnings: DevboxDetectWarning[];
  port_conflicts: DevboxPortConflict[];
  requires_choice: boolean;
}

export function devboxFolderCheck(path: string): Promise<DevboxFolderCheck> {
  return safeInvoke<DevboxFolderCheck>(`${NS}.folder_check`, { path }, NO_CACHE);
}

export function devboxProfileDefaults(projectDir = ''): Promise<DevboxProfileDefaults> {
  return safeInvoke<DevboxProfileDefaults>(
    `${NS}.profile_defaults`,
    projectDir === '' ? {} : { project_dir: projectDir },
    NO_CACHE,
  );
}

export function devboxNormalizeDetect(raw: unknown): DevboxProfileDetect {
  const row = raw !== null && typeof raw === 'object' ? (raw as Record<string, unknown>) : {};
  const stacks: DevboxDetectedStack[] = [];
  if (Array.isArray(row.stacks)) {
    for (const item of row.stacks) {
      if (item === null || typeof item !== 'object') continue;
      const stack = item as Record<string, unknown>;
      if (typeof stack.id !== 'string' || stack.id === '') continue;
      stacks.push({
        id: stack.id,
        markers: Array.isArray(stack.markers)
          ? stack.markers.filter((marker): marker is string => typeof marker === 'string')
          : [],
        subdir: typeof stack.subdir === 'string' ? stack.subdir : undefined,
      });
    }
  }
  const warnings: DevboxDetectWarning[] = [];
  if (Array.isArray(row.warnings)) {
    for (const item of row.warnings) {
      if (item === null || typeof item !== 'object') continue;
      const warning = item as Record<string, unknown>;
      if (typeof warning.code !== 'string') continue;
      warnings.push({
        code: warning.code,
        stacks: Array.isArray(warning.stacks)
          ? warning.stacks.filter((stack): stack is string => typeof stack === 'string')
          : undefined,
      });
    }
  }
  const portConflicts: DevboxPortConflict[] = [];
  if (Array.isArray(row.port_conflicts)) {
    for (const item of row.port_conflicts) {
      if (item === null || typeof item !== 'object') continue;
      const conflict = item as Record<string, unknown>;
      if (typeof conflict.port === 'number' && Number.isFinite(conflict.port)) {
        portConflicts.push({ port: conflict.port });
      }
    }
  }
  const provenance: Record<string, string> = {};
  if (row.provenance !== null && typeof row.provenance === 'object') {
    for (const [key, value] of Object.entries(row.provenance as Record<string, unknown>)) {
      if (typeof value === 'string') provenance[key] = value;
    }
  }
  const suggested = row.suggested;
  return {
    path: typeof row.path === 'string' ? row.path : '',
    exists: row.exists === true,
    is_git: row.is_git === true,
    name: typeof row.name === 'string' ? row.name : '',
    stacks,
    suggested:
      suggested !== null && typeof suggested === 'object' && !Array.isArray(suggested)
        ? (suggested as Record<string, unknown>)
        : null,
    provenance,
    warnings,
    port_conflicts: portConflicts,
    requires_choice: row.requires_choice === true,
  };
}

export async function devboxProfileDetect(path: string): Promise<DevboxProfileDetect> {
  const raw = await safeInvoke<unknown>(`${NS}.profile_detect`, { path }, NO_CACHE);
  return devboxNormalizeDetect(raw);
}

export function devboxStackStart(name: string, preview: boolean): Promise<DevboxAccepted> {
  return safeInvoke<DevboxAccepted>(`${NS}.stack_start`, { name, preview });
}

export function devboxStackDown(): Promise<DevboxAccepted> {
  return safeInvoke<DevboxAccepted>(`${NS}.stack_down`, {});
}

export function devboxStackFullDown(): Promise<DevboxAccepted> {
  return safeInvoke<DevboxAccepted>(`${NS}.stack_full_down`, {});
}

export function devboxProfileUse(name: string): Promise<DevboxAccepted> {
  return safeInvoke<DevboxAccepted>(`${NS}.profile_use`, { name });
}

export function devboxIngressControl(action: 'up' | 'down'): Promise<DevboxAccepted> {
  return safeInvoke<DevboxAccepted>(`${NS}.ingress_control`, { action });
}

export function devboxIssueTokens(): Promise<DevboxAccepted> {
  return safeInvoke<DevboxAccepted>(`${NS}.issue_tokens`, {});
}

export function devboxRunDoctor(): Promise<DevboxAccepted> {
  return safeInvoke<DevboxAccepted>(`${NS}.run_doctor`, {});
}

export function devboxWatchdogControl(action: 'start' | 'stop'): Promise<DevboxAccepted> {
  return safeInvoke<DevboxAccepted>(`${NS}.watchdog_control`, { action });
}

export interface DevboxCockpitResult {
  url?: string;
}

export function devboxCockpitOpen(): Promise<DevboxCockpitResult> {
  return safeInvoke<DevboxCockpitResult>(`${NS}.cockpit_open`, {});
}

export interface DevboxAgentPromptReady {
  profile: boolean;
  bridge: boolean;
  ingress: boolean;
  runner: 'off' | 'up' | 'down';
}

export interface DevboxConnectionEndpoint {
  id: string;
  url: string;
  token: string;
  note: string;
}

export interface DevboxConnectionAuth {
  mode: string;
  header: string;
  scheme: string;
  oauth: boolean;
}

export interface DevboxConnection {
  endpoints: DevboxConnectionEndpoint[];
  auth: DevboxConnectionAuth;
  ingress_url: string;
}

export function devboxNormalizeConnection(raw: unknown): DevboxConnection | null {
  if (raw === null || typeof raw !== 'object') return null;
  const block = raw as Record<string, unknown>;
  const auth = block.auth;
  const endpoints = block.endpoints;
  if (auth === null || typeof auth !== 'object' || !Array.isArray(endpoints)) return null;
  const authBlock = auth as Record<string, unknown>;
  const list: DevboxConnectionEndpoint[] = [];
  for (const item of endpoints) {
    if (item === null || typeof item !== 'object') continue;
    const row = item as Record<string, unknown>;
    if (typeof row.url !== 'string' || row.url === '') continue;
    list.push({
      id: typeof row.id === 'string' ? row.id : '',
      url: row.url,
      token: typeof row.token === 'string' ? row.token : '',
      note: typeof row.note === 'string' ? row.note : '',
    });
  }
  return {
    endpoints: list,
    auth: {
      mode: typeof authBlock.mode === 'string' ? authBlock.mode : '',
      header: typeof authBlock.header === 'string' ? authBlock.header : '',
      scheme: typeof authBlock.scheme === 'string' ? authBlock.scheme : '',
      oauth: authBlock.oauth === true,
    },
    ingress_url: typeof block.ingress_url === 'string' ? block.ingress_url : '',
  };
}

export interface DevboxAgentPrompt {
  prompt: string;
  masked: boolean;
  ready?: DevboxAgentPromptReady;
  connection?: DevboxConnection | null;
}

export interface DevboxConnectionCheckResult {
  ok: boolean;
  url?: string;
  tools?: number;
  server?: string;
  latency_ms?: number;
  error?: string;
  mode?: string;
  manifest_url?: string;
  manifest_status?: number;
  public_url?: string;
  public_status?: number;
}

export function devboxConnectionCheck(): Promise<DevboxConnectionCheckResult> {
  return safeInvoke<DevboxConnectionCheckResult>(`${NS}.connection_check`, {}, NO_CACHE);
}

export function devboxAgentPrompt(params: {
  task: string;
  acceptance: string;
  reveal: boolean;
  client: string;
}): Promise<DevboxAgentPrompt> {
  // reveal это отдельная privileged-команда на стороне плагина, а не параметр:
  // agent_prompt/handoff_block сознательно игнорируют любые флаги раскрытия
  const args: Record<string, unknown> = { client: params.client };
  if (params.task !== '') args.task = params.task;
  if (params.acceptance !== '') args.acceptance = params.acceptance;
  const command = params.reveal ? `${NS}.agent_prompt_reveal` : `${NS}.agent_prompt`;
  return safeInvoke<DevboxAgentPrompt>(command, args, NO_CACHE);
}

export interface DevboxHandoffBlock {
  block: string;
  masked: boolean;
}

export function devboxHandoffBlock(reveal = false): Promise<DevboxHandoffBlock> {
  const command = reveal ? `${NS}.handoff_reveal` : `${NS}.handoff_block`;
  return safeInvoke<DevboxHandoffBlock>(command, {}, NO_CACHE);
}

export interface DevboxObserved<T> {
  rows: T[];
  bridge: 'up' | 'down';
}

export function devboxObservedRows<T>(raw: unknown): DevboxObserved<T> {
  if (Array.isArray(raw)) return { rows: raw as T[], bridge: 'up' };
  const obj = (raw ?? {}) as Record<string, unknown>;
  const rows = Array.isArray(obj.rows) ? (obj.rows as T[]) : [];
  const bridge = obj.bridge === 'down' || obj.source === 'events' ? 'down' : 'up';
  return { rows, bridge };
}

export function devboxJobCancel(jobId: string): Promise<DevboxAccepted> {
  return safeInvoke<DevboxAccepted>(`${NS}.job_cancel`, { jobId });
}

export function devboxPermissionReply(
  permissionId: string,
  decision: DevboxPermissionDecision,
): Promise<DevboxAccepted> {
  return safeInvoke<DevboxAccepted>(`${NS}.permission_reply`, { permissionId, decision });
}

export function devboxLogs(params: {
  source?: string;
  filter?: string;
  limit?: number;
}): Promise<DevboxLogs> {
  return safeInvoke<DevboxLogs>(`${NS}.logs`, params, NO_CACHE);
}

export function devboxTime(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  let ms: number | null = null;
  if (typeof value === 'number' && Number.isFinite(value)) {
    ms = value * 1000;
  } else if (typeof value === 'string') {
    const asNumber = Number(value);
    if (value.trim() !== '' && Number.isFinite(asNumber)) {
      ms = asNumber * 1000;
    } else {
      const parsed = Date.parse(value);
      if (Number.isNaN(parsed)) return formatTime(value);
      ms = parsed;
    }
  }
  if (ms === null) return '—';
  const today = new Date().toDateString();
  return new Date(ms).toDateString() === today ? formatTime(ms) : formatDateTime(ms);
}

export function devboxActionFinished(action: DevboxRecentAction): boolean {
  return (
    action.finishedAt !== null &&
    action.finishedAt !== undefined &&
    action.finishedAt !== ''
  ) ||
    action.status === 'finished' ||
    action.status === 'succeeded' ||
    action.status === 'done';
}

export function devboxActionSucceeded(action: DevboxRecentAction): boolean {
  return devboxActionFinished(action) && (action.exit === null || action.exit === undefined || action.exit === 0);
}

export function devboxLatestFinishedPayload(
  recent: DevboxRecentAction[] | undefined,
  cmd: string,
): Record<string, unknown> | null {
  if (!Array.isArray(recent)) return null;
  for (const action of recent) {
    if (action.cmd !== cmd) continue;
    if (!devboxActionSucceeded(action)) continue;
    if (action.payload && typeof action.payload === 'object') return action.payload;
  }
  return null;
}

export function devboxNormalizeEventRows(payload: unknown): DevboxEventRow[] {
  if (Array.isArray(payload)) {
    return payload.filter((row): row is DevboxEventRow => row !== null && typeof row === 'object');
  }
  if (payload !== null && typeof payload === 'object') {
    const record = payload as Record<string, unknown>;
    const candidate = record.events ?? record.rows ?? record.items;
    if (Array.isArray(candidate)) {
      return candidate.filter((row): row is DevboxEventRow => row !== null && typeof row === 'object');
    }
  }
  return [];
}

export function devboxNormalizeCards(payload: unknown): DevboxVitalCard[] {
  let raw: unknown[] = [];
  if (Array.isArray(payload)) {
    raw = payload;
  } else if (payload !== null && typeof payload === 'object') {
    const cards = (payload as Record<string, unknown>).cards;
    if (Array.isArray(cards)) raw = cards;
  }
  const result: DevboxVitalCard[] = [];
  for (const item of raw) {
    if (item === null || typeof item !== 'object') continue;
    const row = item as Record<string, unknown>;
    const title = typeof row.title === 'string' ? row.title : String(row.id ?? '');
    const value =
      typeof row.value === 'string' ? row.value : row.value != null ? String(row.value) : '';
    const tone: DevboxTone = row.tone === 'warn' || row.tone === 'down' ? row.tone : 'ok';
    const updatedAt = row.updatedAt;
    result.push({
      id: typeof row.id === 'string' && row.id !== '' ? row.id : title,
      title,
      value,
      tone,
      hint: typeof row.hint === 'string' ? row.hint : undefined,
      updatedAt:
        typeof updatedAt === 'string' || typeof updatedAt === 'number' ? updatedAt : null,
    });
  }
  return result;
}

export interface DevboxExposedMcp {
  name: string;
  mode: 'readonly' | 'full';
  tools: string[];
}

export interface DevboxOverviewGateway {
  enabled: boolean;
  up: boolean;
  port: number | null;
  calls: number;
  errors: number;
  exposed_mcps: DevboxExposedMcp[];
}

export function devboxNormalizeGateway(payload: unknown): DevboxOverviewGateway | null {
  if (payload === null || typeof payload !== 'object') return null;
  const block = (payload as Record<string, unknown>).gateway;
  if (block === null || typeof block !== 'object') return null;
  const row = block as Record<string, unknown>;
  if (typeof row.enabled !== 'boolean' || typeof row.up !== 'boolean') return null;
  if (!Array.isArray(row.exposed_mcps)) return null;
  const exposed: DevboxExposedMcp[] = [];
  for (const item of row.exposed_mcps) {
    if (item === null || typeof item !== 'object') continue;
    const mcp = item as Record<string, unknown>;
    if (typeof mcp.name !== 'string' || mcp.name === '') continue;
    exposed.push({
      name: mcp.name,
      mode: mcp.mode === 'full' ? 'full' : 'readonly',
      tools: Array.isArray(mcp.tools)
        ? mcp.tools.filter((tool): tool is string => typeof tool === 'string')
        : [],
    });
  }
  return {
    enabled: row.enabled,
    up: row.up,
    port: typeof row.port === 'number' && Number.isFinite(row.port) ? row.port : null,
    calls: typeof row.calls === 'number' && Number.isFinite(row.calls) ? row.calls : 0,
    errors: typeof row.errors === 'number' && Number.isFinite(row.errors) ? row.errors : 0,
    exposed_mcps: exposed,
  };
}

export function devboxVitalValue(
  cards: DevboxVitalCard[] | null | undefined,
  match: string,
): string | null {
  if (!Array.isArray(cards)) return null;
  const needle = match.toLowerCase();
  const card = cards.find(
    c => c.id?.toLowerCase().includes(needle) || c.title?.toLowerCase().includes(needle),
  );
  return card ? String(card.value ?? '').toLowerCase() : null;
}
