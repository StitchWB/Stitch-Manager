import { describe, it, expect } from '@jest/globals';
import { getIMAPCredentials } from '../steps';
import { buildIdentityConfig } from '../../../../AutoReg';
import { DEFAULT_CONFIG, type RegistrationConfig } from '../../../../../stores/registration/types';

function cloneConfig(): RegistrationConfig {
  return JSON.parse(JSON.stringify(DEFAULT_CONFIG)) as RegistrationConfig;
}

describe('getIMAPCredentials — saved-password sentinel fallback', () => {
  it('gmail strategy with empty (masked) app password falls back to the ******** sentinel', () => {
    // Regression: the backend gate `if server and user and password` treats ''
    // as falsy and builds NO imap config, so a saved gmail app password never
    // reached registration jobs while the Test button succeeded.
    const config = cloneConfig();
    config.imap.strategy = 'gmail';
    config.imap.gmailBase = 'user';
    config.imap.gmailAppPassword = ''; // masked by the settings API → cleared in store

    const { imapPassword } = getIMAPCredentials(config);
    expect(imapPassword).toBe('********');
  });

  it('gmail strategy passes a freshly typed app password through unchanged', () => {
    const config = cloneConfig();
    config.imap.strategy = 'gmail';
    config.imap.gmailBase = 'user';
    config.imap.gmailAppPassword = 'abcd efgh real app password';

    const { imapPassword } = getIMAPCredentials(config);
    expect(imapPassword).toBe('abcd efgh real app password');
  });

  it('custom strategy with empty password falls back to the sentinel', () => {
    const config = cloneConfig();
    config.imap.strategy = 'custom';
    config.imap.password = '';

    const { imapPassword } = getIMAPCredentials(config);
    expect(imapPassword).toBe('********');
  });

  it('gmail user gets the @gmail.com suffix', () => {
    const config = cloneConfig();
    config.imap.strategy = 'gmail';
    config.imap.gmailBase = 'user';

    const { imapUser, imapServer } = getIMAPCredentials(config);
    expect(imapUser).toBe('user@gmail.com');
    expect(imapServer).toBe('imap.gmail.com');
  });
});

describe('buildIdentityConfig — pool-mode props mapping', () => {
  it('maps outlookPoolEnabled and domainPoolEnabled so mode buttons reflect selection', () => {
    // Regression: the adapter mapped icloudEnabled but omitted the other two
    // flags, so IdentitySystemCard could never compute activeMode
    // 'outlook_pool'/'domain_pool' and the buttons stayed dead.
    const config = cloneConfig();
    config.imap.outlookPoolEnabled = true;
    config.imap.domainPoolEnabled = false;
    config.imap.icloudEnabled = false;

    const identity = buildIdentityConfig(config);
    expect(identity.outlookPoolEnabled).toBe(true);
    expect(identity.domainPoolEnabled).toBe(false);
    expect(identity.icloudEnabled).toBe(false);
  });

  it('maps domainPoolEnabled when selected', () => {
    const config = cloneConfig();
    config.imap.domainPoolEnabled = true;

    const identity = buildIdentityConfig(config);
    expect(identity.domainPoolEnabled).toBe(true);
  });

  it('passes icloudEnabled through as before', () => {
    const config = cloneConfig();
    config.imap.icloudEnabled = true;

    const identity = buildIdentityConfig(config);
    expect(identity.icloudEnabled).toBe(true);
  });
});
