import { create } from 'zustand';
import { devtools, persist } from 'zustand/middleware';
import type {
  DetectedIDE,
  PatchStatus,
  PatchStatusType,
  UIBackupInfo,
  PatchResult,
} from '../types/ui';
import {
  detectIDEs,
  getPatchStatus,
  patchIDE,
  unpatchIDE,
  listBackups,
  restoreBackup,
  deleteBackup,
  startKiroProxy,
  stopKiroProxy,
  BackendError,
} from '../lib/backend';
import { useAuthStore, effectiveRole } from './auth';

/**
 * start/stop_kiro_proxy and delete_backup are admin_only backend-side.
 * Fails open on desktop (auth disabled).
 */
function isAdminSession(): boolean {
  const { enabled, user } = useAuthStore.getState();
  return !enabled || effectiveRole(user) === 'admin';
}

// ============================================
// Types
// ============================================

interface PatcherState {
  // State
  detectedIDEs: DetectedIDE[];
  patchStatus: Record<string, PatchStatus>;
  backups: Record<string, UIBackupInfo[]>;
  scanning: boolean;
  backupsLoading: boolean;
  error: string | null;

  // Operation status
  operationInProgress: Record<string, 'patching' | 'unpatching' | 'restoring' | null>;

  // Kiro proxy state
  kiroProxyRunning: boolean;
  kiroProxyLoading: boolean;

  // Actions
  detectIDEs: (force?: boolean) => Promise<DetectedIDE[]>;
  getAllPatchStatuses: () => Promise<void>;
  applyPatch: (ideId: string, createBackup?: boolean) => Promise<PatchResult>;
  removePatch: (ideId: string, restoreBackup?: boolean) => Promise<PatchResult>;

  // Kiro proxy actions
  startKiroProxy: () => Promise<void>;
  stopKiroProxy: () => Promise<void>;

  // Backup management
  listBackups: (ideId?: string) => Promise<UIBackupInfo[]>;
  restoreBackup: (backupId: string) => Promise<PatchResult>;
  deleteBackup: (backupId: string) => Promise<void>;

  // Error handling
  clearError: () => void;
}

// ============================================
// Store
// ============================================

export const usePatcherStore = create<PatcherState>()(
  devtools(
    persist(
      (set, get) => ({
        // Initial state
        detectedIDEs: [],
        patchStatus: {},
        backups: {},
        scanning: false,
        backupsLoading: false,
        error: null,
        operationInProgress: {},
        kiroProxyRunning: false,
        kiroProxyLoading: false,

        // ============================================
        // IDE Detection
        // ============================================

        detectIDEs: async (force: boolean = false) => {
          set({ scanning: true, error: null });
          try {
            const ides = await detectIDEs(force);
            set({ detectedIDEs: ides, scanning: false });

            // Fetch patch status for all detected IDEs (async, don't wait)
            get().getAllPatchStatuses().catch(err => {
              console.error('Failed to fetch patch statuses:', err);
            });

            return ides;
          } catch (error) {
            const message = error instanceof BackendError ? error.message : String(error);
            set({ error: message, scanning: false });
            throw error;
          }
        },

        // ============================================
        // Patch Status
        // ============================================

        getPatchStatus: async (ideId: string) => {
          try {
            const status = await getPatchStatus({ ideId });
            set(state => ({
              patchStatus: { ...state.patchStatus, [ideId]: status },
            }));
            return status;
          } catch (error) {
            const message = error instanceof BackendError ? error.message : String(error);
            // Set error status for this IDE
            const errorStatus: PatchStatus = {
              ideId,
              status: 'error',
              error: message,
            };
            set(state => ({
              patchStatus: { ...state.patchStatus, [ideId]: errorStatus },
            }));
            throw error;
          }
        },

        getAllPatchStatuses: async () => {
          const { detectedIDEs } = get();
          const results = await Promise.allSettled(
            detectedIDEs.map((ide: DetectedIDE) => getPatchStatus({ ideId: ide.id }))
          );

          const newStatuses: Record<string, PatchStatus> = {};
          results.forEach((result, index) => {
            const ideId = detectedIDEs[index].id;
            if (result.status === 'fulfilled') {
              newStatuses[ideId] = result.value;
            } else {
              newStatuses[ideId] = {
                ideId,
                status: 'error',
                error: result.reason?.message || 'Failed to get status',
              };
            }
          });

          set(state => ({
            patchStatus: { ...state.patchStatus, ...newStatuses },
          }));
        },

        startKiroProxy: async () => {
          if (!isAdminSession()) return; // admin_only
          set({ kiroProxyLoading: true });
          try {
            await startKiroProxy();
            set({ kiroProxyRunning: true, kiroProxyLoading: false });
          } catch (error) {
            set({ kiroProxyLoading: false });
            throw error;
          }
        },

        stopKiroProxy: async () => {
          if (!isAdminSession()) return; // admin_only
          set({ kiroProxyLoading: true });
          try {
            await stopKiroProxy();
            set({ kiroProxyRunning: false, kiroProxyLoading: false });
          } catch (error) {
            set({ kiroProxyLoading: false });
            throw error;
          }
        },

        applyPatch: async (ideId: string, createBackup = true) => {
          set(state => ({
            operationInProgress: { ...state.operationInProgress, [ideId]: 'patching' },
            error: null,
          }));

          try {
            // Always use injection strategy (v3 patch)
            const result = await patchIDE({ ideId, createBackup, strategy: 'injection' });

            if (result.success) {
              // Update IDE status
              set(state => ({
                detectedIDEs: state.detectedIDEs.map((ide: DetectedIDE) =>
                  ide.id === ideId ? { ...ide, isPatched: true } : ide
                ),
                patchStatus: {
                  ...state.patchStatus,
                  [ideId]: {
                    ideId,
                    status: 'patched' as PatchStatusType,
                    patchedAt: new Date().toISOString(),
                  },
                },
              }));

              // Refresh backups if a backup was created
              if (result.backupPath) {
                await get().listBackups(ideId);
              }
            } else {
              // Set error state if patch was not successful
              set({ error: result.message || 'Patch failed for an unknown reason.' });
            }

            set(state => ({
              operationInProgress: { ...state.operationInProgress, [ideId]: null },
            }));

            return result;
          } catch (error) {
            const message = error instanceof BackendError ? error.message : String(error);
            set(state => ({
              error: message,
              operationInProgress: { ...state.operationInProgress, [ideId]: null },
            }));
            throw error;
          }
        },

        removePatch: async (ideId: string, restoreBackupFlag = true) => {
          set(state => ({
            operationInProgress: { ...state.operationInProgress, [ideId]: 'unpatching' },
            error: null,
          }));

          try {
            const result = await unpatchIDE({ ideId, restoreBackup: restoreBackupFlag });

            if (result.success) {
              // Update IDE status
              set(state => ({
                detectedIDEs: state.detectedIDEs.map((ide: DetectedIDE) =>
                  ide.id === ideId ? { ...ide, isPatched: false, patchVersion: undefined } : ide
                ),
                patchStatus: {
                  ...state.patchStatus,
                  [ideId]: {
                    ideId,
                    status: 'unpatched' as PatchStatusType,
                  },
                },
              }));
              
              // Refresh IDE detection to update cache
              await get().detectIDEs();
            }

            set(state => ({
              operationInProgress: { ...state.operationInProgress, [ideId]: null },
            }));

            return result;
          } catch (error) {
            const message = error instanceof BackendError ? error.message : String(error);
            set(state => ({
              error: message,
              operationInProgress: { ...state.operationInProgress, [ideId]: null },
            }));
            throw error;
          }
        },

        // ============================================
        // Backup Management
        // ============================================

        listBackups: async (ideId?: string) => {
          set({ backupsLoading: true });
          try {
            const backupList = await listBackups({ ideId });

            // Group backups by IDE
            const groupedBackups: Record<string, UIBackupInfo[]> = {};
            for (const backup of backupList) {
              if (!groupedBackups[backup.ideId]) {
                groupedBackups[backup.ideId] = [];
              }
              groupedBackups[backup.ideId].push(backup);
            }

            set(state => ({
              backups: ideId ? { ...state.backups, [ideId]: backupList } : groupedBackups,
              backupsLoading: false,
            }));

            return backupList;
          } catch (error) {
            const message = error instanceof BackendError ? error.message : String(error);
            set({ error: message, backupsLoading: false });
            throw error;
          }
        },

        restoreBackup: async (backupId: string) => {
          // Find the IDE and backup info for this backup
          const { backups } = get();
          let ideId: string | null = null;
          let backup: UIBackupInfo | null = null;

          for (const [id, backupList] of Object.entries(backups)) {
            const foundBackup = backupList.find((b: UIBackupInfo) => b.id === backupId);
            if (foundBackup) {
              ideId = id;
              backup = foundBackup;
              break;
            }
          }

          if (!backup) {
            throw new Error(`Backup not found: ${backupId}`);
          }

          if (ideId) {
            set(state => ({
              operationInProgress: { ...state.operationInProgress, [ideId!]: 'restoring' },
              error: null,
            }));
          }

          try {
            const result = await restoreBackup({ backupId });

            if (result.success && ideId) {
              // Update IDE status
              set(state => ({
                detectedIDEs: state.detectedIDEs.map((ide: DetectedIDE) =>
                  ide.id === ideId ? { ...ide, isPatched: false, patchVersion: undefined } : ide
                ),
                patchStatus: {
                  ...state.patchStatus,
                  [ideId]: {
                    ideId,
                    status: 'unpatched' as PatchStatusType,
                  },
                },
              }));
            }

            if (ideId) {
              set(state => ({
                operationInProgress: { ...state.operationInProgress, [ideId!]: null },
              }));
            }

            return result;
          } catch (error) {
            const message = error instanceof BackendError ? error.message : String(error);
            set(state => ({
              error: message,
              operationInProgress: ideId
                ? { ...state.operationInProgress, [ideId]: null }
                : state.operationInProgress,
            }));
            throw error;
          }
        },

        deleteBackup: async (backupId: string) => {
          if (!isAdminSession()) return; // admin_only
          try {
            await deleteBackup({ backupId });

            // Remove backup from state (backupId is the path)
            set(state => {
              const newBackups = { ...state.backups };
              for (const ideId of Object.keys(newBackups)) {
                newBackups[ideId] = newBackups[ideId].filter(
                  (b: UIBackupInfo) => b.path !== backupId
                );
              }
              return { backups: newBackups };
            });
          } catch (error) {
            const message = error instanceof BackendError ? error.message : String(error);
            set({ error: message });
            throw error;
          }
        },

        // ============================================
        // Error Handling
        // ============================================

        clearError: () => {
          set({ error: null });
        },
      }),
      {
        name: 'patcher-store',
        partialize: state => ({
          // Only persist detected IDEs (not status which should be refreshed)
          detectedIDEs: state.detectedIDEs,
        }),
      }
    ),
    { name: 'patcher-store' }
  )
);
