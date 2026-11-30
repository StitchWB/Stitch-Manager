import type { PatcherTranslations } from '../../i18n/types/patcher';

export const patcher: PatcherTranslations = {
  patcher: {
    applyPatch: "Применить патч",
    startProxy: "Запустить прокси",
    proxyRunning: "Прокси активен",
    backups: "Бэкапы",
    deleteFailed: "Ошибка удаления",
    detectedIdes: "Обнаруженные IDE",
    ideLaunchOk: "Запущен {name}",
    ideLaunchFailed: "Не удалось запустить {name}",
    i_d_e_info_panel: {
      path: "Путь",
      proxy: "Прокси",
      status: "Статус",
      version: "Версия"
    },
    proxyActive: "Активен",
    proxyInactive: "Неактивен",
    information: "Информация",
    loadingBackups: "Загрузка бэкапов...",
    noBackups: "Нет бэкапов",
    noIdesDetected: "IDE не обнаружены.",
    noIdesDetectedDescription: "На этом компьютере не найдено поддерживаемых IDE.",
    patched: "Патчен",
    canPatch: "Готов",
    running: "Запущен",
    patchFailed: "Ошибка патча",
    patchOptions: "Опции патча",
    patch_options_panel: {
      all: "All",
      none: "None"
    },
    patching: "Патчинг",
    removePatch: "Удалить патч",
    restore: "Восстановить",
    restoreFailed: "Ошибка восстановления",
    restoring: "Восстановление",
    scanDescription: "Сканирование системы для обнаружения установленных IDE",
    scanForIdes: "Сканировать IDE",
    scanning: "Сканирование...",
    settings: "Настройки патча",
    subtitle: "Быстрое примен��ние патчей для всех IDE",
    title: "Быстрый патчинг",
    unpatchFailed: "Ошибка удаления патча",
    unpatching: "Удаление патча",
    proxyInjection: "Инъекция прокси",
    proxyInjectionDesc: "Перенаправлять весь HTTP/HTTPS трафик через Stitch прокси (127.0.0.1:5580)",
    unlockPro: "Разблокировка Pro",
    unlockProDesc: "Активировать Pro-функции без лицензии",
    removeWatermark: "Удаление водяных знаков",
    removeWatermarkDesc: "Убрать водяные знаки пробной/бета-версии"
  }
};
