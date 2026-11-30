import type { ProfilesTranslations } from '../../i18n/types/profiles';

export const profiles: ProfilesTranslations = {
  profiles: {
    profile_settings_modal: {
      duplicate: "Duplicate",
      export: "Export",
      import: "Import",
      locale: "Locale",
      no_changes: "No changes",
      proxy: "Proxy",
      reset_all: "Reset all",
      reset_tab: "Reset tab",
      tab_data: "Data",
      tab_geo: "Geo",
      tab_main: "Main",
      tab_proxy: "Proxy",
      timezone: "Timezone",
      unsaved_changes: "Unsaved changes",
      window: "Window",
      window_mode_auto: "Auto fallback",
      window_mode_fit_screen: "Fit screen (recommended)",
      window_mode_fixed: "Fixed size"
    },
    create_modal: {
      title: "New profile",
      create: "Create",
      create_and_record: "Create & record scenario",
      alias_prefix: "browser"
    },
    toasts: {
      cookieFilePickFailed: "Failed to pick cookie file",
      profileDuplicated: "Profile duplicated: {alias}",
      duplicateFailed: "Failed to duplicate profile",
      fieldEmpty: "{label} is empty",
      fieldCopied: "{label} copied",
      copyFieldFailed: "Failed to copy {label}",
      openFieldFailed: "Failed to open {label}"
    }
  }
};
