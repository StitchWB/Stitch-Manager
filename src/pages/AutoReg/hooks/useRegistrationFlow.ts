import { useCallback, useRef } from 'react';
import { toast } from 'sonner';
import { useRegistrationStore } from '../../../stores/registration';
import { stopRegistration } from '../../../lib/backend';
import { testInboxConnection } from '../../../lib/backend/modules/registration';
import { emailInboxCreateMailTmAccount } from '../../../lib/backend/modules/emailInbox';
import { runRegistration, cancelActiveRegistrationJob } from '../services';
import type { RegistrationConfig } from '../../../stores/registration/types';
import type { PipelineStepOverride } from '../../../components/registration/PipelineStepConfigPanel';

interface UseRegistrationFlowProps {
  config: RegistrationConfig;
  emailDomain: string;
  useRegistrationV2: boolean;
  canStart: boolean;
  startBlockHint?: string | null;
  launchContext?: {
    source?: 'profile';
    profileAlias?: string;
    targetProvider?: string;
    awsBootstrapAccountId?: number;
    launchMode?: string;
    targetGroupId?: string;
  };
  pipelineStepOverrides?: PipelineStepOverride[];
}

export const useRegistrationFlow = ({
  config,
  emailDomain,
  useRegistrationV2,
  canStart,
  startBlockHint,
  launchContext,
  pipelineStepOverrides,
}: UseRegistrationFlowProps) => {
  const { addLog, addHistoryEntry, setActiveThreads, setIsStopping } = useRegistrationStore();
  const cancelledRef = useRef(false);

  // Writes directly to store — survives page navigation
  const handleSetActiveThreads = useCallback(
    (threads: number) => {
      setActiveThreads(threads);
    },
    [setActiveThreads]
  );

  const handleStart = useCallback(async () => {
    if (!canStart) {
      toast.error('Configuration Required', {
        description: startBlockHint ?? 'Please configure IMAP settings',
      });
      return;
    }

    // Additional validation for alias services
    if (config.imap.addyioEnabled && !config.imap.addyioApiToken) {
      toast.error('Addy.io Token Required', {
        description: 'Please enter your Addy.io API token in the Identity tab',
      });
      return;
    }

    if (config.imap.thirtyThreeMailEnabled && !config.imap.thirtyThreeMailUsername) {
      toast.error('33mail Username Required', {
        description: 'Please enter your 33mail username in the Identity tab',
      });
      return;
    }

    // Reset cancellation flag and stale structured progress from previous runs
    cancelledRef.current = false;
    useRegistrationStore.getState().setStructuredProgress(null);

    const totalCount = config.count || 1;
    handleSetActiveThreads(1);
    addLog({
      level: 'info',
      message: `Starting ${config.provider} registration (${totalCount} account${totalCount > 1 ? 's' : ''})...`,
    });

    try {
      // Run registration using service module
      const summary = await runRegistration({
        config,
        emailDomain,
        useRegistrationV2,
        launchContext,
        pipelineStepOverrides,
        onLog: (level, message) => addLog({ level, message }),
        onHistoryEntry: addHistoryEntry,
        onCancelled: () => cancelledRef.current,
      });

      // Summary notification
      const summaryText = `✓ ${summary.successCount} created, ⊘ ${summary.skipCount} skipped, ✗ ${summary.failCount} failed`;
      addLog({ level: 'info', message: `Registration complete: ${summaryText}` });
      const summaryToast =
        summary.successCount > 0 ? toast.success : summary.failCount > 0 ? toast.error : toast.info;
      summaryToast('Registration Complete', { description: summaryText });
    } catch (error) {
      addLog({ level: 'error', message: `Fatal error: ${String(error)}` });
      toast.error('Error', { description: String(error) });
    } finally {
      handleSetActiveThreads(0);
    }
  }, [
    config,
    emailDomain,
    useRegistrationV2,
    canStart,
    startBlockHint,
    addLog,
    addHistoryEntry,
    handleSetActiveThreads,
    launchContext,
    pipelineStepOverrides,
  ]);

  const handleTestImap = useCallback(async (): Promise<boolean> => {
    addLog({ level: 'info', message: 'Testing IMAP connection...' });
    try {
      // Determine credentials based on strategy
      const server = config.imap.strategy === 'gmail' ? 'imap.gmail.com' : config.imap.server;
      let user = config.imap.strategy === 'gmail' ? config.imap.gmailBase : config.imap.email;
      // For Gmail, ensure user has @gmail.com suffix
      if (config.imap.strategy === 'gmail' && user && !user.includes('@')) {
        user = `${user}@gmail.com`;
      }
      const password =
        config.imap.strategy === 'gmail'
          ? config.imap.gmailAppPassword || '********'
          : config.imap.password || '********';

      addLog({ level: 'debug', message: `Testing: server=${server}, user=${user}` });

      const useMailTm = Boolean(config.imap.mailtmEnabled);
      let result: string;
      if (useMailTm) {
        // Mail.tm preflight: the IMAP user/password above are NOT mail.tm
        // credentials — the backend mail_tm connect logins with the given
        // address/password pair, so reusing IMAP values tested an unrelated
        // (usually nonexistent) account. Mail.tm accounts are disposable and
        // auto-generated, so the correct preflight is a real end-to-end
        // roundtrip: create a fresh random account, then connect with it.
        addLog({ level: 'debug', message: 'Mail.tm: creating a disposable test account...' });
        const mailtmAccount = await emailInboxCreateMailTmAccount();
        result = await testInboxConnection({
          provider: 'mail_tm',
          mailtmAddress: mailtmAccount.address,
          mailtmPassword: mailtmAccount.password,
          mailtmBaseUrl: mailtmAccount.baseUrl,
        });
      } else {
        result = await testInboxConnection({
          provider: 'imap',
          imapServer: server,
          imapPort: config.imap.port,
          imapUser: user,
          imapPassword: password,
          useTls: config.imap.useTLS,
          mailbox: 'INBOX',
        });
      }
      addLog({ level: 'success', message: `Inbox: ${result}` });
      toast.success('Inbox OK', { description: 'Connection successful' });
      return true;
    } catch (e) {
      addLog({ level: 'error', message: `IMAP error: ${e instanceof Error ? e.message : String(e)}` });
      return false;
    }
  }, [config.imap, addLog]);

  const handleStop = useCallback(async () => {
    const currentIsStopping = useRegistrationStore.getState().isStopping;
    if (currentIsStopping) return;

    setIsStopping(true);
    addLog({ level: 'warn', message: 'Stop requested - killing active processes...' });

    // Set cancellation flag to stop the JS loop
    cancelledRef.current = true;

    try {
      await cancelActiveRegistrationJob();
      await stopRegistration();
      addLog({ level: 'info', message: 'All registration processes terminated' });
      toast.info('Stopped', { description: 'Registration process stopped' });
    } catch (e) {
      addLog({ level: 'error', message: `Failed to stop processes: ${e}` });
    } finally {
      handleSetActiveThreads(0);
      setIsStopping(false);
    }
  }, [addLog, handleSetActiveThreads, setIsStopping]);

  // Read from store so values survive page navigation
  const activeThreadsFromStore = useRegistrationStore(state => state.activeThreads);
  const isStoppingFromStore = useRegistrationStore(state => state.isStopping);

  return {
    activeThreads: activeThreadsFromStore,
    isStopping: isStoppingFromStore,
    cancelledRef,
    handleStart,
    handleTestImap,
    handleStop,
  };
};
