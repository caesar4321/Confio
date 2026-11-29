jest.mock('@apollo/client', () => ({ gql: (parts: TemplateStringsArray, ...values: unknown[]) =>
  parts.reduce((out, part, i) => out + part + (i < values.length ? String(values[i]) : ''), '') }));
import {
  assertClose, assertGrant, assertRevoke, assertSweep, checkTyped, cleanLeverage, cleanUsd, FUTUROS_AGENT_OPERATIONS,
  FUTUROS_AGENT_SETUP, parseRound, parseTypedJson, PREPARE_FUTUROS_AGENT_GRANT, signTyped,
  SUBMIT_FUTUROS_AGENT_GRANT, SUBMIT_FUTUROS_AGENT_OWNER_ACTION, typedDigest, usdToMicro,
} from '../futurosAgent';

// Vectors from the server's own typed data (futuros_agent/abi.py typed), signed by eth_account with this key.
const KEY = '11'.repeat(32);
const ACCOUNT = '0xabababababababababababababababababababab';
const BOT = '0x2222222222222222222222222222222222222222';
const RAW = {
  "grant": "{\"types\": {\"EIP712Domain\": [{\"name\": \"name\", \"type\": \"string\"}, {\"name\": \"version\", \"type\": \"string\"}, {\"name\": \"chainId\", \"type\": \"uint256\"}, {\"name\": \"verifyingContract\", \"type\": \"address\"}], \"Grant\": [{\"name\": \"key\", \"type\": \"address\"}, {\"name\": \"maxLeverage\", \"type\": \"uint32\"}, {\"name\": \"maxMargin\", \"type\": \"uint64\"}, {\"name\": \"assets\", \"type\": \"uint32[]\"}, {\"name\": \"nonce\", \"type\": \"uint256\"}, {\"name\": \"deadline\", \"type\": \"uint64\"}]}, \"primaryType\": \"Grant\", \"domain\": {\"name\": \"ConfioHyperAccount\", \"version\": \"1\", \"chainId\": 999, \"verifyingContract\": \"0xABaBaBaBABabABabAbAbABAbABabababaBaBABaB\"}, \"message\": {\"key\": \"0x2222222222222222222222222222222222222222\", \"maxLeverage\": 5, \"maxMargin\": 250000000, \"assets\": [0, 1, 5], \"nonce\": 170141183460469231731687303715884118073, \"deadline\": 1764400000}}",
  "revoke": "{\"types\": {\"EIP712Domain\": [{\"name\": \"name\", \"type\": \"string\"}, {\"name\": \"version\", \"type\": \"string\"}, {\"name\": \"chainId\", \"type\": \"uint256\"}, {\"name\": \"verifyingContract\", \"type\": \"address\"}], \"Revoke\": [{\"name\": \"key\", \"type\": \"address\"}, {\"name\": \"nonce\", \"type\": \"uint256\"}, {\"name\": \"deadline\", \"type\": \"uint64\"}]}, \"primaryType\": \"Revoke\", \"domain\": {\"name\": \"ConfioHyperAccount\", \"version\": \"1\", \"chainId\": 999, \"verifyingContract\": \"0xABaBaBaBABabABabAbAbABAbABabababaBaBABaB\"}, \"message\": {\"key\": \"0x2222222222222222222222222222222222222222\", \"nonce\": 7, \"deadline\": 1764400000}}",
  "close": "{\"types\": {\"EIP712Domain\": [{\"name\": \"name\", \"type\": \"string\"}, {\"name\": \"version\", \"type\": \"string\"}, {\"name\": \"chainId\", \"type\": \"uint256\"}, {\"name\": \"verifyingContract\", \"type\": \"address\"}], \"Close\": [{\"name\": \"asset\", \"type\": \"uint32\"}, {\"name\": \"limitPx\", \"type\": \"uint64\"}, {\"name\": \"sz\", \"type\": \"uint64\"}, {\"name\": \"tif\", \"type\": \"uint8\"}, {\"name\": \"cloid\", \"type\": \"uint128\"}, {\"name\": \"nonce\", \"type\": \"uint256\"}, {\"name\": \"deadline\", \"type\": \"uint64\"}]}, \"primaryType\": \"Close\", \"domain\": {\"name\": \"ConfioHyperAccount\", \"version\": \"1\", \"chainId\": 999, \"verifyingContract\": \"0xABaBaBaBABabABabAbAbABAbABabababaBaBABaB\"}, \"message\": {\"asset\": 3, \"limitPx\": 9876543210, \"sz\": 123400000, \"tif\": 3, \"cloid\": 0, \"nonce\": 1267650600228229401496703205376, \"deadline\": 1764400000}}",
  "sweep": "{\"types\": {\"EIP712Domain\": [{\"name\": \"name\", \"type\": \"string\"}, {\"name\": \"version\", \"type\": \"string\"}, {\"name\": \"chainId\", \"type\": \"uint256\"}, {\"name\": \"verifyingContract\", \"type\": \"address\"}], \"Sweep\": [{\"name\": \"nonce\", \"type\": \"uint256\"}, {\"name\": \"deadline\", \"type\": \"uint64\"}]}, \"primaryType\": \"Sweep\", \"domain\": {\"name\": \"ConfioHyperAccount\", \"version\": \"1\", \"chainId\": 999, \"verifyingContract\": \"0xABaBaBaBABabABabAbAbABAbABabababaBaBABaB\"}, \"message\": {\"nonce\": 99, \"deadline\": 1764400000}}"
};
const SIG = {
  "grant": "0x709bbfe6cac5e27c2947258949ff3179386bf30dd3fafd71ad5e4dbbd3ac1c1d3b461a6db8ed587f3450ed20fed3ca125ef31e704af7175f38185e0763dea7e41c",
  "revoke": "0x24e30e926d2fd43ee1128f4f350f3c3ed4cd9fc6dba3d8eb56c2145bf8b197c130634b2e6a95691899d26a680e0388ea3a20f365ee8b5379063bb8de671483931b",
  "close": "0xca7a7ce9d56d1bd4a942724e3d8581cd4dd2976bcc315ef8ccba6567c4ea0452213b0a7895c1b5db878979012e09c1379199209dea43b71d78e4a0c2ab15443a1b",
  "sweep": "0x563233f26d7d258c8dc749a27a7f679e804d7437541591c1f5c237431db659c76b971d05b163d5468dd08ea9803a6165e8c90728b7eacb9872890d35878ba8df1c"
};
// The vectors' deadline, 1764400000: "now" a day before it for the freshness checks.
const NOW_MS = (1764400000 - 86_400) * 1000;

describe('typed data', () => {
  it('keeps 128-bit nonces exact (a float would sign another number)', () => {
    const typed: any = parseTypedJson(RAW.grant);
    expect(typed.message.nonce).toBe('170141183460469231731687303715884118073');
    expect(typed.message.maxMargin).toBe(250000000);
    expect(typed.domain.verifyingContract).toBe('0xABaBaBaBABabABabAbAbABAbABabababaBaBABaB');
    // Encoded twice, as a JSONString can arrive.
    expect((parseTypedJson(JSON.stringify(RAW.grant)) as any).message.nonce).toBe('170141183460469231731687303715884118073');
    // Digits inside strings are never touched.
    expect(parseTypedJson('{"a":"12345678901234567890","b":[12345678901234567890,1]}'))
      .toEqual({ a: '12345678901234567890', b: ['12345678901234567890', 1] });
  });

  it.each(['grant', 'revoke', 'close', 'sweep'] as const)('signs %s exactly as eth_account does', (name) => {
    const kind = ({ grant: 'Grant', revoke: 'Revoke', close: 'Close', sweep: 'Sweep' } as const)[name];
    const typed = checkTyped(parseTypedJson(RAW[name]), kind, ACCOUNT);
    expect(signTyped(typed, KEY)).toBe(SIG[name]);
  });

  it('signs with the contract\'s own types, never the server\'s', () => {
    const grant: any = parseTypedJson(RAW.grant);
    const swapped = { ...grant, types: { ...grant.types, Grant: [...grant.types.Grant].reverse() } };
    expect(() => checkTyped(swapped, 'Grant', ACCOUNT)).toThrow('types');
    const extra = { ...grant, types: { ...grant.types, Other: [] } };
    expect(() => checkTyped(extra, 'Grant', ACCOUNT)).toThrow('types');
    expect(() => checkTyped(grant, 'Revoke', ACCOUNT)).toThrow('primaryType');
  });

  it('refuses another account, chain or domain', () => {
    const grant: any = parseTypedJson(RAW.grant);
    expect(() => checkTyped(grant, 'Grant', '0x' + 'cd'.repeat(20))).toThrow('domain');
    expect(() => checkTyped({ ...grant, domain: { ...grant.domain, chainId: 56 } }, 'Grant', ACCOUNT)).toThrow('domain');
    expect(() => checkTyped({ ...grant, domain: { ...grant.domain, name: 'Other' } }, 'Grant', ACCOUNT)).toThrow('domain');
  });

  it('refuses a message with a field more or less, or a value out of range', () => {
    const grant: any = checkTyped(parseTypedJson(RAW.grant), 'Grant', ACCOUNT);
    expect(() => typedDigest({ ...grant, message: { ...grant.message, extra: 1 } })).toThrow('fields');
    const { deadline, ...short } = grant.message;
    expect(deadline).toBeDefined();
    expect(() => typedDigest({ ...grant, message: short })).toThrow('fields');
    expect(() => typedDigest({ ...grant, message: { ...grant.message, maxLeverage: 2 ** 32 } })).toThrow('uint32');
    expect(() => typedDigest({ ...grant, message: { ...grant.message, maxLeverage: -1 } })).toThrow('uint32');
    expect(() => typedDigest({ ...grant, message: { ...grant.message, maxLeverage: true } })).toThrow('uint32');
  });
});

describe('what each document must say', () => {
  beforeEach(() => { jest.spyOn(Date, 'now').mockReturnValue(NOW_MS); });
  afterEach(() => { jest.restoreAllMocks(); });
  const grant = () => checkTyped(parseTypedJson(RAW.grant), 'Grant', ACCOUNT);
  const terms = { key: BOT, maxLeverage: 5, maxMarginUsd: '250.00', assets: [5, 1, 0, 1] };

  it('a Grant for exactly the key and limits chosen', () => {
    expect(() => assertGrant(grant(), terms)).not.toThrow();
    expect(() => assertGrant(grant(), { ...terms, key: '0x' + '33'.repeat(20) })).toThrow('key');
    expect(() => assertGrant(grant(), { ...terms, maxLeverage: 6 })).toThrow('maxLeverage');
    expect(() => assertGrant(grant(), { ...terms, maxMarginUsd: '250.01' })).toThrow('maxMargin');
    expect(() => assertGrant(grant(), { ...terms, assets: [0, 1] })).toThrow('assets');
  });

  it('never a document valid more than two days ahead; a fast phone clock never blocks it', () => {
    jest.spyOn(Date, 'now').mockReturnValue((1764400000 - 3 * 86_400) * 1000);
    expect(() => assertGrant(grant(), terms)).toThrow('deadline');
    jest.spyOn(Date, 'now').mockReturnValue((1764400000 + 3600) * 1000);
    expect(() => assertGrant(grant(), terms)).not.toThrow();
  });

  it('a Revoke for the key picked; a Close of the round\'s market; Sweeps', () => {
    const revoke = checkTyped(parseTypedJson(RAW.revoke), 'Revoke', ACCOUNT);
    expect(() => assertRevoke(revoke, BOT.toUpperCase().replace('0X', '0x'))).not.toThrow();
    expect(() => assertRevoke(revoke, '0x' + '44'.repeat(20))).toThrow('key');
    const close = checkTyped(parseTypedJson(RAW.close), 'Close', ACCOUNT);
    expect(() => assertClose(close, 3)).not.toThrow();
    expect(() => assertClose(close, 4)).toThrow('asset');
    expect(() => assertClose({ ...close, message: { ...close.message, tif: 2 } }, 3)).toThrow('tif');
    expect(() => assertSweep(checkTyped(parseTypedJson(RAW.sweep), 'Sweep', ACCOUNT))).not.toThrow();
  });
});

describe('form values', () => {
  it('money: up to 2 decimals, comma or dot, never zero', () => {
    expect(cleanUsd(' 25 ')).toBe('25.00');
    expect(cleanUsd('25,5')).toBe('25.50');
    expect(cleanUsd('007.25')).toBe('7.25');
    expect(cleanUsd('0')).toBeNull();
    expect(cleanUsd('1.234')).toBeNull();
    expect(cleanUsd('abc')).toBeNull();
    expect(usdToMicro('250.01')).toBe(250010000n);
  });
  it('leverage: an integer from 1 to 50', () => {
    expect(cleanLeverage('5')).toBe(5);
    expect(cleanLeverage('50')).toBe(50);
    expect(cleanLeverage('0')).toBeNull();
    expect(cleanLeverage('51')).toBeNull();
    expect(cleanLeverage('2.5')).toBeNull();
  });
});

describe('documents and plumbing', () => {
  it('asks only the operations it needs, each its own document', () => {
    expect(String(FUTUROS_AGENT_SETUP)).toContain('futurosAgentSetup');
    expect(String(PREPARE_FUTUROS_AGENT_GRANT)).toContain('maxMarginUsd: $maxMarginUsd');
    expect(String(SUBMIT_FUTUROS_AGENT_GRANT)).toContain('faceSessionId: $faceSessionId');
    expect(String(SUBMIT_FUTUROS_AGENT_OWNER_ACTION)).toContain('$messages: JSONString!');
    expect(FUTUROS_AGENT_OPERATIONS).toContain('SubmitFuturosAgentGrant');
  });
  it('reads the live round from its JSONString', () => {
    expect(parseRound(JSON.stringify({ state: 'open', asset: 3 }))).toEqual({ state: 'open', asset: 3 });
    expect(parseRound(JSON.stringify(JSON.stringify({ state: 'open' })))).toEqual({ state: 'open' });
    expect(parseRound('[]')).toBeNull();
    expect(parseRound('nope')).toBeNull();
    expect(parseRound(null)).toBeNull();
  });
});
