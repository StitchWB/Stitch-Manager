import { useEffect, useRef } from 'react';
import { listen } from '@/lib/events';

type UseAccountsPageLifecycleArgs = {
  fetchAccounts: () => void | Promise<void>;
};

export function useAccountsPageLifecycle({ fetchAccounts }: UseAccountsPageLifecycleArgs) {
  // Hold the latest fetchAccounts in a ref so event listeners always call the
  // current version without being listed as effect deps (which would cause the
  // effect to re-run — and re-register all listeners — on every store update).
  const fetchAccountsRef = useRef(fetchAccounts);
  useEffect(() => {
    fetchAccountsRef.current = fetchAccounts;
  });

  useEffect(() => {
    // Initial load on mount
    Promise.resolve(fetchAccountsRef.current()).catch(() => { });

    // Listen for accounts persisted by the registration pipeline; without
    // this listener a freshly registered account would not appear until a manual refresh.
    const unlistenRegAdded = listen('ACCOUNT_ADDED', () => {
      Promise.resolve(fetchAccountsRef.current()).catch(() => { });
    });

    // Refresh on tab focus/visibility change
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        Promise.resolve(fetchAccountsRef.current()).catch(() => { });
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);

    return () => {
      document.removeEventListener('visibilitychange', onVisibilityChange);
      unlistenRegAdded.then(unlisten => unlisten());
    };
    // Empty deps: register listeners once on mount, clean up on unmount.
    // fetchAccounts / store actions are accessed via refs above.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
}
