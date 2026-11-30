export interface PermissionsTranslations {
  permissions: {
    /** Tooltip/disabled reason shown on controls that require the admin role. */
    requiresAdmin: string;
    /** Disabled reason shown when a section.* / action.* key is missing. */
    requiresPermission: string;
    /** Title for a full-page "no access" state (route guards, gated boards). */
    noAccessTitle: string;
    /** Description under the no-access title. */
    noAccessDescription: string;
  };
}
