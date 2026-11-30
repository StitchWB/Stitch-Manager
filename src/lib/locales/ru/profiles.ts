import type { ProfilesTranslations } from '../../i18n/types/profiles';

export const profiles: ProfilesTranslations = {
  profiles: {
    profile_settings_modal: {
      duplicate: "Дублировать",
      export: "Экспорт",
      import: "Импорт",
      locale: "Локаль",
      no_changes: "Нет изменений",
      proxy: "Прокси",
      reset_all: "Сбросить всё",
      reset_tab: "Сбросить вкладку",
      tab_data: "Данные",
      tab_geo: "Гео",
      tab_main: "Main",
      tab_proxy: "Прокси",
      timezone: "Часовой пояс",
      unsaved_changes: "Несохранённые изменения",
      window: "Окно",
      window_mode_auto: "Авто fallback",
      window_mode_fit_screen: "По размеру экрана (рекомендуется)",
      window_mode_fixed: "Фиксированный размер"
    },
    create_modal: {
      title: "Новый профиль",
      create: "Создать",
      create_and_record: "Создать и записать сценарий",
      alias_prefix: "браузер"
    },
    toasts: {
      cookieFilePickFailed: "Не удалось выбрать файл кук",
      profileDuplicated: "Профиль продублирован: {alias}",
      duplicateFailed: "Не удалось продублировать профиль",
      fieldEmpty: "{label} пусто",
      fieldCopied: "{label} скопировано",
      copyFieldFailed: "Не удалось скопировать {label}",
      openFieldFailed: "Не удалось открыть {label}"
    }
  }
};
