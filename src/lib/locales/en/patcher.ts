import type { PatcherTranslations } from '../../i18n/types/patcher';

export const patcher: PatcherTranslations = {
  patcher: {
    applyPatch: "Apply",
    startProxy: "Start Proxy",
    proxyRunning: "Proxy Running",
    backups: "Backups",
    deleteFailed: "Failed",
    detectedIdes: "Detected IDEs",
    ideLaunchOk: "Launched {name}",
    ideLaunchFailed: "Failed to launch {name}",
    i_d_e_info_panel: {
      path: "Path",
      proxy: "Proxy",
      status: "Status",
      version: "Version"
    },
    proxyActive: "Active",
    proxyInactive: "Inactive",
    information: "Information",
    loadingBackups: "Loading...",
    noBackups: "No backups",
    noIdesDetected: "None detected",
    noIdesDetectedDescription: "No supported IDEs were found on this machine.",
    patched: "Patched",
    canPatch: "Ready",
    running: "Running",
    patchFailed: "Failed",
    patchOptions: "Options",
    patch_options_panel: {
      all: "All",
      none: "None"
    },
    patching: "Patching",
    removePatch: "Remove",
    restore: "Restore",
    restoreFailed: "Failed",
    restoring: "Restoring",
    scanDescription: "Scan IDEs",
    scanForIdes: "Scan",
    scanning: "Scanning...",
    settings: "Settings",
    subtitle: "Patch IDEs",
    title: "Patcher",
    unpatchFailed: "Failed",
    unpatching: "Unpatching",
    proxyInjection: "Proxy injection",
    proxyInjectionDesc: "Redirect all HTTP/HTTPS traffic through Stitch proxy (127.0.0.1:5580)",
    unlockPro: "Unlock Pro",
    unlockProDesc: "Enable Pro features without license",
    removeWatermark: "Remove watermark",
    removeWatermarkDesc: "Remove trial/beta watermarks"
  }
};
