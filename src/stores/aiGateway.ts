import { create } from 'zustand';
import type {
  ProviderEndpoint,
  Credential,
  UpstreamModel,
  PublicModel,
  RouteTarget,
  AiGatewayRoutingStatus,
  SaveConnectionParams,
  SaveConnectionResult,
} from '@/lib/backend/modules/aiGateway';
import * as api from '@/lib/backend/modules/aiGateway';
import { listen, type UnlistenFn } from '@/lib/events';

interface AiGatewayState {
  // Data
  endpoints: ProviderEndpoint[];
  credentials: Credential[];
  upstreamModels: UpstreamModel[];
  publicModels: PublicModel[];
  routingStatus: AiGatewayRoutingStatus | null;

  // Loading states
  loading: {
    endpoints: boolean;
    credentials: boolean;
    publicModels: boolean;
    routingStatus: boolean;
  };

  // Errors
  errors: {
    publicModels: string | null;
    routingStatus: string | null;
  };

  // Actions
  fetchEndpoints: () => Promise<void>;
  fetchCredentials: (endpointId?: string) => Promise<void>;
  fetchUpstreamModels: (endpointId?: string) => Promise<void>;
  fetchPublicModels: () => Promise<void>;
  fetchRoutingStatus: () => Promise<void>;

  createEndpoint: (params: Parameters<typeof api.createProviderEndpoint>[0]) => Promise<ProviderEndpoint>;
  saveConnection: (params: SaveConnectionParams) => Promise<SaveConnectionResult>;
  updateEndpoint: (params: Parameters<typeof api.updateProviderEndpoint>[0]) => Promise<ProviderEndpoint | null>;
  deleteEndpoint: (id: string) => Promise<void>;

  createCredential: (params: Parameters<typeof api.createCredential>[0]) => Promise<Credential>;
  updateCredential: (params: Parameters<typeof api.updateCredential>[0]) => Promise<Credential | null>;
  deleteCredential: (id: string) => Promise<void>;
  rotateSecret: (params: Parameters<typeof api.rotateCredentialSecret>[0]) => Promise<Credential | null>;

  createUpstreamModel: (params: Parameters<typeof api.createUpstreamModel>[0]) => Promise<UpstreamModel>;
  updateUpstreamModel: (params: Parameters<typeof api.updateUpstreamModel>[0]) => Promise<UpstreamModel | null>;

  createPublicModel: (params: Parameters<typeof api.createPublicModel>[0]) => Promise<PublicModel>;
  updatePublicModel: (params: Parameters<typeof api.updatePublicModel>[0]) => Promise<PublicModel | null>;
  deletePublicModel: (id: string) => Promise<void>;
  mergePublicModels: (params: Parameters<typeof api.mergePublicModels>[0]) => Promise<PublicModel | null>;
  unmergeRouteTarget: (params: Parameters<typeof api.unmergeRouteTarget>[0]) => Promise<PublicModel | null>;

  createRouteTarget: (params: Parameters<typeof api.createRouteTarget>[0]) => Promise<RouteTarget>;
  updateRouteTarget: (params: Parameters<typeof api.updateRouteTarget>[0]) => Promise<RouteTarget | null>;
  deleteRouteTarget: (id: number) => Promise<void>;

  upsertRoleChainEntry: (params: Parameters<typeof api.upsertRoleChainEntry>[0]) => Promise<void>;
  disableRoleChainEntry: (id: string) => Promise<void>;
  resetRoleChainEntry: (id: string) => Promise<void>;

  migrateLegacyData: () => Promise<{ endpoints_created: number; credentials_created: number }>;
}

export const useAiGatewayStore = create<AiGatewayState>((set, get) => ({
  endpoints: [],
  credentials: [],
  upstreamModels: [],
  publicModels: [],
  routingStatus: null,

  loading: {
    endpoints: false,
    credentials: false,
    publicModels: false,
    routingStatus: false,
  },

  errors: {
    publicModels: null,
    routingStatus: null,
  },

  fetchEndpoints: async () => {
    set(s => ({ loading: { ...s.loading, endpoints: true } }));
    const endpoints = await api.listProviderEndpoints().catch(() => null);
    if (endpoints) set({ endpoints });
    set(s => ({ loading: { ...s.loading, endpoints: false } }));
  },

  fetchCredentials: async (endpointId?: string) => {
    set(s => ({ loading: { ...s.loading, credentials: true } }));
    const credentials = await api.listCredentials(endpointId).catch(() => null);
    if (credentials) set({ credentials });
    set(s => ({ loading: { ...s.loading, credentials: false } }));
  },

  fetchUpstreamModels: async (endpointId?: string) => {
    const fetched = await api.listUpstreamModels(endpointId).catch(() => null);
    if (!fetched) return;
    set(s => ({
      upstreamModels: endpointId
        ? [...s.upstreamModels.filter(m => m.providerEndpointId !== endpointId), ...fetched]
        : fetched,
    }));
  },

  fetchPublicModels: async () => {
    set(s => ({ loading: { ...s.loading, publicModels: true }, errors: { ...s.errors, publicModels: null } }));
    try {
      const publicModels = await api.listPublicModels();
      set({ publicModels });
    } catch (e) {
      set(s => ({ errors: { ...s.errors, publicModels: e instanceof Error ? e.message : String(e) } }));
    } finally {
      set(s => ({ loading: { ...s.loading, publicModels: false } }));
    }
  },

  fetchRoutingStatus: async () => {
    set(s => ({ loading: { ...s.loading, routingStatus: true }, errors: { ...s.errors, routingStatus: null } }));
    try {
      const routingStatus = await api.getAiGatewayRoutingStatus();
      set({ routingStatus });
    } catch (e) {
      set(s => ({ errors: { ...s.errors, routingStatus: e instanceof Error ? e.message : String(e) } }));
    } finally {
      set(s => ({ loading: { ...s.loading, routingStatus: false } }));
    }
  },

  createEndpoint: async (params) => {
    const endpoint = await api.createProviderEndpoint(params);
    set(s => ({ endpoints: [...s.endpoints, endpoint] }));
    return endpoint;
  },

  saveConnection: async (params) => {
    const result = await api.saveConnection(params);
    set(s => ({
      endpoints: s.endpoints.some(e => e.id === result.endpoint.id)
        ? s.endpoints.map(e => (e.id === result.endpoint.id ? result.endpoint : e))
        : [...s.endpoints, result.endpoint],
      credentials: [
        ...s.credentials.filter(c => !result.credentials.some(next => next.id === c.id)),
        ...result.credentials,
      ],
    }));
    return result;
  },

  updateEndpoint: async (params) => {
    const endpoint = await api.updateProviderEndpoint(params);
    if (endpoint) {
      set(s => ({ endpoints: s.endpoints.map(e => e.id === endpoint.id ? endpoint : e) }));
    }
    return endpoint;
  },

  deleteEndpoint: async (id) => {
    await api.deleteProviderEndpoint(id);
    set(s => ({ endpoints: s.endpoints.filter(e => e.id !== id) }));
  },

  createCredential: async (params) => {
    const credential = await api.createCredential(params);
    set(s => ({ credentials: [...s.credentials, credential] }));
    return credential;
  },

  updateCredential: async (params) => {
    const credential = await api.updateCredential(params);
    if (credential) {
      set(s => ({ credentials: s.credentials.map(c => c.id === credential.id ? credential : c) }));
    }
    return credential;
  },

  deleteCredential: async (id) => {
    await api.deleteCredential(id);
    set(s => ({ credentials: s.credentials.filter(c => c.id !== id) }));
  },

  rotateSecret: async (params) => {
    const credential = await api.rotateCredentialSecret(params);
    if (credential) {
      set(s => ({ credentials: s.credentials.map(c => c.id === credential.id ? credential : c) }));
    }
    return credential;
  },

  createUpstreamModel: async (params) => {
    const model = await api.createUpstreamModel(params);
    set(s => ({ upstreamModels: [...s.upstreamModels, model] }));
    return model;
  },

  updateUpstreamModel: async (params) => {
    const model = await api.updateUpstreamModel(params);
    if (model) {
      set(s => ({ upstreamModels: s.upstreamModels.map(m => m.id === model.id ? model : m) }));
    }
    return model;
  },

  createPublicModel: async (params) => {
    const model = await api.createPublicModel(params);
    set(s => ({ publicModels: [...s.publicModels, model] }));
    return model;
  },

  updatePublicModel: async (params) => {
    const model = await api.updatePublicModel(params);
    if (model) {
      set(s => ({ publicModels: s.publicModels.map(m => m.id === model.id ? model : m) }));
    }
    return model;
  },

  deletePublicModel: async (id) => {
    await api.deletePublicModel(id);
    set(s => ({ publicModels: s.publicModels.filter(m => m.id !== id) }));
  },

  mergePublicModels: async (params) => {
    const target = await api.mergePublicModels(params);
    set(s => ({ publicModels: s.publicModels.filter(m => m.id !== params.sourceId) }));
    return target;
  },

  unmergeRouteTarget: async (params) => {
    const created = await api.unmergeRouteTarget(params);
    if (created) {
      set(s => ({
        publicModels: s.publicModels.some(m => m.id === created.id)
          ? s.publicModels
          : [...s.publicModels, created],
      }));
    }
    return created;
  },

  createRouteTarget: async (params) => {
    return await api.createRouteTarget(params);
  },

  updateRouteTarget: async (params) => {
    return await api.updateRouteTarget(params);
  },

  deleteRouteTarget: async (id) => {
    await api.deleteRouteTarget(id);
  },

  upsertRoleChainEntry: async (params) => {
    await api.upsertRoleChainEntry(params);
    await get().fetchRoutingStatus();
  },

  disableRoleChainEntry: async (id) => {
    await api.disableRoleChainEntry(id);
    await get().fetchRoutingStatus();
  },

  resetRoleChainEntry: async (id) => {
    await api.resetRoleChainEntryToDefault(id);
    await get().fetchRoutingStatus();
  },

  migrateLegacyData: async () => {
    return await api.migrateLegacyData();
  },
}));

// Backend emits these after discovery / credential transitions; both invalidate the cached catalog.
let catalogSubscribers = 0;
let catalogUnlisten: Promise<UnlistenFn> | null = null;

async function refreshCatalog(): Promise<void> {
  const s = useAiGatewayStore.getState();
  await Promise.all([
    s.fetchEndpoints(),
    s.fetchCredentials(),
    s.fetchUpstreamModels(),
    s.fetchPublicModels(),
    s.fetchRoutingStatus(),
  ]);
}

/** Start catalog invalidation listeners. Call on mount of AI Hub surfaces. */
export function startCatalogEvents(): void {
  catalogSubscribers++;
  if (catalogSubscribers === 1) {
    catalogUnlisten = Promise.all([
      listen('endpoint.models_changed', () => { void refreshCatalog(); }),
      listen('credential.state_changed', () => { void refreshCatalog(); }),
    ]).then((fns) => () => fns.forEach((fn) => fn()));
  }
}

/** Stop catalog invalidation listeners. Call on unmount. */
export function stopCatalogEvents(): void {
  catalogSubscribers = Math.max(0, catalogSubscribers - 1);
  if (catalogSubscribers === 0 && catalogUnlisten) {
    catalogUnlisten.then((fn) => fn());
    catalogUnlisten = null;
  }
}
