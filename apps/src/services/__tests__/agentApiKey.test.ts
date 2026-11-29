jest.mock('@apollo/client', () => ({ gql: (parts: TemplateStringsArray) => parts.join('') }));
import {
  AGENT_API_KEY_OPERATIONS, cleanRegistration, REGISTER_AGENT_API_KEY, REPLACE_AGENT_API_KEY, REVOKE_AGENT_API_KEY,
  showsAgentApiKeyRow, skipsAgentApiKeyStatus,
} from '../agentApiKey';

describe('Perfil → Clave de API row', () => {
  const status = { hasKey: false, canRegister: true };
  it('shows on Android when the server answers a status', () => {
    expect(showsAgentApiKeyRow('android', status)).toBe(true);
  });
  it('is hidden on iOS, and when the server answers null or the query failed', () => {
    expect(showsAgentApiKeyRow('ios', status)).toBe(false);
    expect(showsAgentApiKeyRow('android', null)).toBe(false);
    expect(showsAgentApiKeyRow('android', undefined)).toBe(false);
  });
});

describe('registration', () => {
  it('sends the four arguments the server takes', () => {
    for (const doc of [String(REGISTER_AGENT_API_KEY), String(REPLACE_AGENT_API_KEY)]) for (const arg of ['address: $address', 'signature: $signature', 'signedAt: $signedAt', 'faceSessionId: $faceSessionId']) {
      expect(doc).toContain(arg);
    }
  });
  it('trims pasted values and refuses a missing one', () => {
    expect(cleanRegistration({ address: ' 0xab ', signature: '\n0xcd\n', signedAt: ' 17 ' }))
      .toEqual({ address: '0xab', signature: '0xcd', signedAt: '17' });
    expect(cleanRegistration({ address: '0xab', signature: '', signedAt: '17' })).toBeNull();
  });
});

describe('Perfil gating', () => {
  it('asks only on Android, after auth, in the personal context', () => {
    expect(skipsAgentApiKeyStatus('android', true, true)).toBe(false);
    expect(skipsAgentApiKeyStatus('ios', true, true)).toBe(true);
    expect(skipsAgentApiKeyStatus('android', false, true)).toBe(true);
    expect(skipsAgentApiKeyStatus('android', true, false)).toBe(true);
  });
  it('a cached status never shows the row outside the personal context', () => {
    expect(showsAgentApiKeyRow('android', { hasKey: true, canRegister: true }, false)).toBe(false);
  });
});

describe('error-log redaction', () => {
  it('names every key operation exactly as its document does', () => {
    const names = [REGISTER_AGENT_API_KEY, REPLACE_AGENT_API_KEY, REVOKE_AGENT_API_KEY]
      .map((doc) => /mutation (\w+)/.exec(String(doc))?.[1]);
    expect(names).toEqual(AGENT_API_KEY_OPERATIONS);
  });
});
