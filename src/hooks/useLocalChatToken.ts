import { useEffect, useState } from 'react';
import { getLocalChatToken } from '@/lib/backend/modules/aiProxy';
import { useEffectiveAdmin } from '@/hooks/useEffectiveAdmin';

export function useLocalChatToken(): string {
  const [token, setToken] = useState('');
  // get_local_chat_token is admin_only backend-side — skip the fetch (and the
  // guaranteed 403) for non-admin sessions.
  const isAdmin = useEffectiveAdmin();
  useEffect(() => {
    if (!isAdmin) return;
    let disposed = false;
    getLocalChatToken()
      .then(value => {
        if (!disposed) setToken(value);
      })
      .catch(() => {
        if (!disposed) setToken('');
      });
    return () => {
      disposed = true;
    };
  }, [isAdmin]);
  return token;
}
