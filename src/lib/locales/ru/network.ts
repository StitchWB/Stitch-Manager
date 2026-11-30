import type { NetworkTranslations } from '../../i18n/types/network';

export const network: NetworkTranslations = {
  network: {
    proxyUrlLabel: "Прокси",
    connectionDirect: "Прямое",
    connectionProxy: "Прокси",
    ipPolicyPerRun: "Новый IP на каждую регистрацию",
    ipPolicyPerAccount: "Один IP на аккаунт",
    ipPolicyOnFailure: "Менять только после неудачи",
    ipPolicyEveryN: "Менять каждые N раз",
    ipReuseEveryN: "Менять каждые N регистраций",
    listSummary: "Список: {enabled} из {total} включено",
    proxyFromLibrary: "Прокси (из библиотеки: {summary})",
  }
};
