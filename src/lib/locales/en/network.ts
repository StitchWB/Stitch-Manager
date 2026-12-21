import type { NetworkTranslations } from '../../i18n/types/network';

export const network: NetworkTranslations = {
  network: {
    proxyUrlLabel: "Proxy",
    connectionDirect: "Direct",
    connectionProxy: "Proxy",
    ipPolicyPerRun: "New IP per registration",
    ipPolicyPerAccount: "One IP per account",
    ipPolicyOnFailure: "Rotate only after failure",
    ipPolicyEveryN: "Rotate every N runs",
    ipReuseEveryN: "Rotate every N registrations",
    listSummary: "List: {enabled} of {total} enabled",
    ipPolicyLabel: "IP policy",
    rotationUsesLibraryHint: "Rotation mode uses the proxy list from the library; the single proxy URL is not editable here.",
    proxyFromLibrary: "Proxy (from library: {summary})",
  }
};
