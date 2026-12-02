import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { KeyRound } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/Input';
import { Modal } from '@/components/ui/Modal';
import { t } from '@/lib/i18n';

export interface OperatorPasswordPromptOptions {
  /** Optional action-specific context shown inside the modal. */
  description?: ReactNode;
}

interface PendingPrompt extends OperatorPasswordPromptOptions {
  resolve: (password: string | null) => void;
}

export interface OperatorPasswordPromptController {
  /**
   * Ask for the operator password. Resolves to the entered password, or null
   * when the operator cancels/dismisses the modal. If a second request is made
   * while one is open, the first request is cancelled rather than stacking.
   */
  requestPassword: (options?: OperatorPasswordPromptOptions) => Promise<string | null>;
  /** Render once near the root of the calling page/section. */
  promptModal: ReactNode;
}

/**
 * Reusable masked operator-password prompt. Replaces window.prompt, keeps the
 * password out of the visible page/DOM text, and clears the in-component copy
 * on both submit and cancel. The caller's async continuation keeps the action
 * context (user/role/toggle target) in its closure while the modal is open.
 */
export function useOperatorPasswordPrompt(): OperatorPasswordPromptController {
  const [pending, setPending] = useState<PendingPrompt | null>(null);
  const [password, setPassword] = useState('');
  const pendingRef = useRef<PendingPrompt | null>(null);

  const settle = useCallback((value: string | null) => {
    const current = pendingRef.current;
    pendingRef.current = null;
    setPending(null);
    setPassword('');
    current?.resolve(value);
  }, []);

  const requestPassword = useCallback((options: OperatorPasswordPromptOptions = {}) => {
    // Do not silently stack prompts: the older action is cancelled because its
    // context can no longer be represented by the visible modal.
    if (pendingRef.current) {
      const previous = pendingRef.current;
      pendingRef.current = null;
      previous.resolve(null);
    }

    return new Promise<string | null>(resolve => {
      const next: PendingPrompt = { ...options, resolve };
      pendingRef.current = next;
      setPassword('');
      setPending(next);
    });
  }, []);

  useEffect(() => {
    return () => {
      const current = pendingRef.current;
      pendingRef.current = null;
      current?.resolve(null);
    };
  }, []);

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!password) return;
    settle(password);
  };

  const promptModal = (
    <Modal
      isOpen={pending !== null}
      onClose={() => settle(null)}
      title={t('settings.securityGuard.operatorPasswordPrompt')}
      icon={<KeyRound size={18} />}
      size="sm"
      footer={
        <div className="flex items-center justify-end gap-2">
          <Button type="button" variant="ghost" onClick={() => settle(null)}>
            {t('common.cancel')}
          </Button>
          <Button type="submit" form="operator-password-form" variant="primary" disabled={!password}>
            {t('common.confirm')}
          </Button>
        </div>
      }
    >
      <form id="operator-password-form" onSubmit={onSubmit} className="flex flex-col gap-4">
        {pending?.description ? (
          <div className="text-sm text-slate-400 leading-relaxed">{pending.description}</div>
        ) : null}
        <Input
          label={t('settings.securityGuard.currentOperatorPasswordPrompt')}
          type="password"
          value={password}
          onChange={event => setPassword(event.target.value)}
          autoComplete="current-password"
          autoFocus
          required
        />
      </form>
    </Modal>
  );

  return { requestPassword, promptModal };
}
