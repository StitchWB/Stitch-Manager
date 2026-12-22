// Must run before any module that fires toasts: installs the anti-spam patch.
import './lib/observability/toast-dedup';
import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import './index.css';
import { installObservabilityHooks } from './lib/observability/install';
import { AppErrorBoundary } from './components/system/AppErrorBoundary';
import { ensureLocale, setLocale } from './lib/i18n';
import { useAppStore } from './stores/app';

installObservabilityHooks();

// A redeploy replaces hashed chunks; a stale tab reloads once to pick up new names.
const preloadReloadKey = 'stitch:preload-error-at';
window.addEventListener('vite:preloadError', event => {
  const last = Number(sessionStorage.getItem(preloadReloadKey) ?? 0);
  if (Date.now() - last < 10_000) return;
  sessionStorage.setItem(preloadReloadKey, String(Date.now()));
  event.preventDefault();
  window.location.reload();
});

// Locale dictionaries are code-split — load the boot locale before the
// first render so t() never resolves to raw keys. One small local chunk,
// typically a few ms; the inactive locale is never fetched.
void (async () => {
  const bootLocale = useAppStore.getState().language;
  // If the active locale chunk fails, fall back to English rather than
  // rendering raw translation keys.
  let locale = bootLocale;
  if (!(await ensureLocale(locale))) {
    locale = 'en';
    await ensureLocale(locale);
  }
  setLocale(locale);
  ReactDOM.createRoot(document.getElementById('root') as HTMLElement).render(
    <React.StrictMode>
      <AppErrorBoundary>
        <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
          <App />
        </BrowserRouter>
      </AppErrorBoundary>
    </React.StrictMode>
  );
})();
