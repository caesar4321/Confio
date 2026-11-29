/**
 * Futuros para tu bot (Perfil → Clave de API → Futuros para tu bot, Android only, personal account).
 *
 * The member's bot (its registered agent API key) trades Hyperliquid perps through the member's own
 * ConfioHyperAccount on HyperEVM, with money a Cuenta inteligente Card rule lets ConfioFuturosSpender pull
 * (0.9% out, 0.9% back in, one trade per round trip). Server: futuros_agent/schema.py.
 *
 * What the member signs here, all with the personal wallet key (the account's owner):
 *   - Grant  (the bot key's limits: markets, max leverage, max money per trade), then a fresh Confío Face check;
 *   - Revoke (takes a key's access away, no Face);
 *   - Close / Sweep (the owner's own way out of a live round, without the bot).
 * The server builds each EIP-712 document; the app signs it only after checking, against its own copy of the
 * contract's types, that it is the instruction the member asked for, for their own account (checkTyped +
 * assert*).
 *
 * Every document is its own operation, never a field on a shared query: a server without Futuros for agents
 * fails only these calls.
 */
import { gql } from '@apollo/client';
import { keccak_256 } from '@noble/hashes/sha3';
import { concatBytes, hexToBytes, utf8ToBytes } from '@noble/hashes/utils';
import { signDigest } from './hyperliquidSigning';

export const FUTUROS_AGENT_SETUP = gql`
  query FuturosAgentSetup {
    futurosAgentSetup {
      available
      refusalCode
      refusalMessage
      apiKeyAddress
      ownerAddress
      hyperAccount
      spenderAddress
      cardRule { ruleId capUsd frequency }
      grant { key maxLeverage maxMarginUsd assets }
      grantedKeys
      openRound
      markets { asset coin maxLeverage }
    }
  }
`;

const RESULT_FIELDS = `
  success
  error
  message
  nextStep
  hyperAccount
  grantId
  revokeId
  typedData
`;

export const PREPARE_FUTUROS_AGENT_GRANT = gql`
  mutation PrepareFuturosAgentGrant($maxLeverage: Int!, $maxMarginUsd: String!, $assets: [Int!]!) {
    prepareFuturosAgentGrant(maxLeverage: $maxLeverage, maxMarginUsd: $maxMarginUsd, assets: $assets) { ${RESULT_FIELDS} }
  }
`;

export const SUBMIT_FUTUROS_AGENT_GRANT = gql`
  mutation SubmitFuturosAgentGrant($grantId: ID!, $signature: String!, $faceSessionId: String!) {
    submitFuturosAgentGrant(grantId: $grantId, signature: $signature, faceSessionId: $faceSessionId) { ${RESULT_FIELDS} }
  }
`;

export const PREPARE_FUTUROS_AGENT_REVOKE = gql`
  mutation PrepareFuturosAgentRevoke($key: String) {
    prepareFuturosAgentRevoke(key: $key) { ${RESULT_FIELDS} }
  }
`;

export const SUBMIT_FUTUROS_AGENT_REVOKE = gql`
  mutation SubmitFuturosAgentRevoke($revokeId: ID!, $signature: String!) {
    submitFuturosAgentRevoke(revokeId: $revokeId, signature: $signature) { ${RESULT_FIELDS} }
  }
`;

export const PREPARE_FUTUROS_AGENT_OWNER_ACTION = gql`
  mutation PrepareFuturosAgentOwnerAction($action: String!) {
    prepareFuturosAgentOwnerAction(action: $action) { ${RESULT_FIELDS} }
  }
`;

export const SUBMIT_FUTUROS_AGENT_OWNER_ACTION = gql`
  mutation SubmitFuturosAgentOwnerAction($action: String!, $messages: JSONString!, $signatures: [String!]!) {
    submitFuturosAgentOwnerAction(action: $action, messages: $messages, signatures: $signatures) { ${RESULT_FIELDS} }
  }
`;

/** Operation names, redacted in the Apollo error log (apollo/client.ts): the Face check a Grant spends. */
export const FUTUROS_AGENT_OPERATIONS = ['SubmitFuturosAgentGrant'];

export interface FuturosMarket {
  asset: number;
  coin: string;
  maxLeverage: number;
}

export interface FuturosAgentSetup {
  available: boolean;
  refusalCode?: string | null;
  refusalMessage?: string | null;
  apiKeyAddress?: string | null;
  ownerAddress?: string | null;
  hyperAccount?: string | null;
  spenderAddress?: string | null;
  cardRule?: { ruleId?: string | null; capUsd?: string | null; frequency?: string | null } | null;
  grant?: { key?: string | null; maxLeverage?: number | null; maxMarginUsd?: string | null; assets?: number[] | null } | null;
  grantedKeys?: string[] | null;
  openRound?: string | null;
  markets?: FuturosMarket[] | null;
}

export interface FuturosAgentResult {
  success: boolean;
  error?: string | null;
  message?: string | null;
  nextStep?: string | null;
  hyperAccount?: string | null;
  grantId?: string | null;
  revokeId?: string | null;
  typedData?: string | null;
}

/** The live round as the API shows it (futuros_agent/flow.py as_dict), parsed from the JSONString. */
export interface FuturosRound {
  id?: string;
  state?: string;
  error_code?: string | null;
  asset?: number;
  margin_usd?: string | null;
  credited_usd?: string | null;
  returned_usd?: string | null;
  created_at?: string | null;
}

/** JSONString fields may come once- or twice-encoded; null when it is not an object. */
export const parseRound = (raw?: string | null): FuturosRound | null => {
  if (!raw) return null;
  try {
    let value: unknown = JSON.parse(raw);
    if (typeof value === 'string') value = JSON.parse(value);
    return value && typeof value === 'object' && !Array.isArray(value) ? (value as FuturosRound) : null;
  } catch {
    return null;
  }
};

// ── the bot's limits (the form) ─────────────────────────────────────────

export const LEVERAGE_MIN = 1;
export const LEVERAGE_MAX = 50;
export const LEVERAGE_DEFAULT = 5;
/** The contract's limit on a key's markets (futuros_agent/flow.py prepare_grant). */
export const MAX_MARKETS = 64;

/** "25", "25.5", "25,50" → "25.50", or null (empty, zero, more than 2 decimals, not a number). */
export const cleanUsd = (text: string): string | null => {
  const value = text.trim().replace(',', '.');
  if (!/^\d{1,9}(\.\d{0,2})?$/.test(value)) return null;
  const [whole, cents = ''] = value.split('.');
  const out = `${String(Number(whole))}.${cents.padEnd(2, '0')}`;
  return Number(out) > 0 ? out : null;
};

/** The leverage typed, as an integer in 1–50, or null. */
export const cleanLeverage = (text: string): number | null => {
  const value = text.trim();
  if (!/^\d{1,2}$/.test(value)) return null;
  const n = Number(value);
  return n >= LEVERAGE_MIN && n <= LEVERAGE_MAX ? n : null;
};

/** USD "25.50" → micro-dollars, as the contract counts maxMargin (the server rounds down the same way). */
export const usdToMicro = (usd: string): bigint => {
  const [whole, frac = ''] = usd.split('.');
  return BigInt(whole) * 1_000_000n + BigInt((frac + '000000').slice(0, 6));
};

// ── typed data: lossless parse ──────────────────────────────────────────

/**
 * JSON.parse with every integer literal beyond 2^53 kept as its decimal string (nonces are 128-bit random:
 * a float would sign another number). The server reads integers given as strings (futuros_agent/abi.py _int).
 */
export const parseTypedJson = (raw: string): unknown => {
  let out = '';
  let inString = false;
  let i = 0;
  while (i < raw.length) {
    const ch = raw[i];
    if (inString) {
      if (ch === '\\') { out += ch + (raw[i + 1] ?? ''); i += 2; continue; }
      if (ch === '"') inString = false;
      out += ch;
      i += 1;
      continue;
    }
    if (ch === '"') { inString = true; out += ch; i += 1; continue; }
    if (ch === '-' || (ch >= '0' && ch <= '9')) {
      let j = i + 1;
      while (j < raw.length && /[0-9.eE+-]/.test(raw[j])) j += 1;
      const token = raw.slice(i, j);
      out += /^-?\d+$/.test(token) && !Number.isSafeInteger(Number(token)) ? `"${token}"` : token;
      i = j;
      continue;
    }
    out += ch;
    i += 1;
  }
  const value: unknown = JSON.parse(out);
  // A JSONString that arrives encoded twice.
  return typeof value === 'string' ? parseTypedJson(value) : value;
};

// ── typed data: the contract's own types (contracts/hyper_account, futuros_agent/abi.py) ──

type Field = { name: string; type: string };

export const DOMAIN_NAME = 'ConfioHyperAccount';
export const DOMAIN_VERSION = '1';
export const HYPER_EVM_CHAIN_ID = 999;

const DOMAIN_FIELDS: Field[] = [
  { name: 'name', type: 'string' },
  { name: 'version', type: 'string' },
  { name: 'chainId', type: 'uint256' },
  { name: 'verifyingContract', type: 'address' },
];

export const INSTRUCTION_TYPES: Record<'Grant' | 'Revoke' | 'Close' | 'Sweep', Field[]> = {
  Grant: [
    { name: 'key', type: 'address' },
    { name: 'maxLeverage', type: 'uint32' },
    { name: 'maxMargin', type: 'uint64' },
    { name: 'assets', type: 'uint32[]' },
    { name: 'nonce', type: 'uint256' },
    { name: 'deadline', type: 'uint64' },
  ],
  Revoke: [
    { name: 'key', type: 'address' },
    { name: 'nonce', type: 'uint256' },
    { name: 'deadline', type: 'uint64' },
  ],
  Close: [
    { name: 'asset', type: 'uint32' },
    { name: 'limitPx', type: 'uint64' },
    { name: 'sz', type: 'uint64' },
    { name: 'tif', type: 'uint8' },
    { name: 'cloid', type: 'uint128' },
    { name: 'nonce', type: 'uint256' },
    { name: 'deadline', type: 'uint64' },
  ],
  Sweep: [
    { name: 'nonce', type: 'uint256' },
    { name: 'deadline', type: 'uint64' },
  ],
};

export type InstructionKind = keyof typeof INSTRUCTION_TYPES;

export interface FuturosTypedData {
  types: Record<string, Field[]>;
  primaryType: InstructionKind;
  domain: { name: string; version: string; chainId: number | string; verifyingContract: string };
  message: Record<string, unknown>;
}

/** Refused before signing: what the server sent is not what the member asked for. Never shown raw. */
export class TypedDataMismatch extends Error {
  constructor(what: string) {
    super(`typed data mismatch: ${what}`);
    this.name = 'TypedDataMismatch';
  }
}

const UINT_MAX: Record<string, bigint> = {
  uint8: (1n << 8n) - 1n,
  uint32: (1n << 32n) - 1n,
  uint64: (1n << 64n) - 1n,
  uint128: (1n << 128n) - 1n,
  uint256: (1n << 256n) - 1n,
};

const toUint = (type: string, value: unknown): bigint => {
  if (typeof value !== 'number' && typeof value !== 'string') throw new TypedDataMismatch(type);
  const text = String(value);
  if (!/^\d+$/.test(text)) throw new TypedDataMismatch(type);
  const n = BigInt(text);
  if (n > UINT_MAX[type]) throw new TypedDataMismatch(type);
  return n;
};

const word = (n: bigint): Uint8Array => {
  const out = new Uint8Array(32);
  let v = n;
  for (let k = 31; k >= 0; k -= 1) { out[k] = Number(v & 0xffn); v >>= 8n; }
  return out;
};

const isAddress = (value: unknown): value is string => typeof value === 'string' && /^0x[0-9a-fA-F]{40}$/.test(value);

const encodeValue = (type: string, value: unknown): Uint8Array => {
  if (type === 'string') {
    if (typeof value !== 'string') throw new TypedDataMismatch('string');
    return keccak_256(utf8ToBytes(value));
  }
  if (type === 'address') {
    if (!isAddress(value)) throw new TypedDataMismatch('address');
    const out = new Uint8Array(32);
    out.set(hexToBytes(value.slice(2)), 12);
    return out;
  }
  if (type.endsWith('[]')) {
    if (!Array.isArray(value)) throw new TypedDataMismatch('array');
    const inner = type.slice(0, -2);
    return keccak_256(concatBytes(...value.map((item) => encodeValue(inner, item))));
  }
  if (type in UINT_MAX) return word(toUint(type, value));
  throw new TypedDataMismatch(`type ${type}`);
};

const typeString = (name: string, fields: Field[]) => `${name}(${fields.map((f) => `${f.type} ${f.name}`).join(',')})`;

const hashStruct = (name: string, fields: Field[], message: Record<string, unknown>): Uint8Array => {
  if (Object.keys(message).length !== fields.length || fields.some((f) => !(f.name in message))) {
    throw new TypedDataMismatch('fields');
  }
  return keccak_256(concatBytes(
    keccak_256(utf8ToBytes(typeString(name, fields))),
    ...fields.map((f) => encodeValue(f.type, message[f.name])),
  ));
};

const sameFields = (a: unknown, b: Field[]): boolean => Array.isArray(a) && a.length === b.length
  && a.every((f: any, k) => !!f && f.name === b[k].name && f.type === b[k].type && Object.keys(f).length === 2);

const sameAddress = (a?: string | null, b?: string | null) => !!a && !!b && a.toLowerCase() === b.toLowerCase();

/**
 * The document as the app will sign it: the contract's own types (never the server's), this domain, for this
 * account. Throws TypedDataMismatch otherwise.
 */
export const checkTyped = (raw: unknown, kind: InstructionKind, account: string): FuturosTypedData => {
  const typed = raw as FuturosTypedData;
  if (!typed || typeof typed !== 'object' || typed.primaryType !== kind) throw new TypedDataMismatch('primaryType');
  const types = typed.types || {};
  if (Object.keys(types).length !== 2 || !sameFields(types.EIP712Domain, DOMAIN_FIELDS)
      || !sameFields(types[kind], INSTRUCTION_TYPES[kind])) {
    throw new TypedDataMismatch('types');
  }
  const d = typed.domain || ({} as FuturosTypedData['domain']);
  if (Object.keys(d).length !== 4 || d.name !== DOMAIN_NAME || d.version !== DOMAIN_VERSION
      || String(d.chainId) !== String(HYPER_EVM_CHAIN_ID) || !isAddress(d.verifyingContract)
      || !sameAddress(d.verifyingContract, account)) {
    throw new TypedDataMismatch('domain');
  }
  if (!typed.message || typeof typed.message !== 'object' || Array.isArray(typed.message)) {
    throw new TypedDataMismatch('message');
  }
  return typed;
};

/** keccak(0x1901 ‖ domainSeparator ‖ hashStruct(message)) for a checked document. */
export const typedDigest = (typed: FuturosTypedData): Uint8Array => keccak_256(concatBytes(
  Uint8Array.from([0x19, 0x01]),
  hashStruct('EIP712Domain', DOMAIN_FIELDS, typed.domain as unknown as Record<string, unknown>),
  hashStruct(typed.primaryType, INSTRUCTION_TYPES[typed.primaryType], typed.message),
));

/** 0x r ‖ s ‖ v, v 27/28, low s: the only form the contract (OpenZeppelin ECDSA) and the server accept. */
export const signTyped = (typed: FuturosTypedData, privKeyHex: string): string => {
  const { r, s, v } = signDigest(typedDigest(typed), privKeyHex);
  return `0x${r.slice(2)}${s.slice(2)}${v.toString(16).padStart(2, '0')}`;
};

// ── what each document must say ─────────────────────────────────────────

const nowSeconds = () => Math.floor(Date.now() / 1000);

/**
 * At most two days ahead: never a standing document the member could not mean now. No lower bound here: a phone
 * clock running fast must not block the owner's way out; the server refuses a deadline too soon.
 */
const freshDeadline = (message: Record<string, unknown>) => {
  const deadline = Number(toUint('uint64', message.deadline));
  if (deadline > nowSeconds() + 2 * 86_400) throw new TypedDataMismatch('deadline');
};

export interface GrantTerms {
  key: string;
  maxLeverage: number;
  maxMarginUsd: string;
  assets: number[];
}

/** A Grant for exactly the bot key and limits the member chose (the server sorts and dedupes the markets). */
export const assertGrant = (typed: FuturosTypedData, terms: GrantTerms) => {
  const m = typed.message;
  const wanted = [...new Set(terms.assets)].sort((a, b) => a - b);
  const got = Array.isArray(m.assets) ? m.assets.map((a) => Number(toUint('uint32', a))) : null;
  if (!isAddress(m.key) || !sameAddress(m.key, terms.key)) throw new TypedDataMismatch('key');
  if (toUint('uint32', m.maxLeverage) !== BigInt(terms.maxLeverage)) throw new TypedDataMismatch('maxLeverage');
  if (toUint('uint64', m.maxMargin) !== usdToMicro(terms.maxMarginUsd)) throw new TypedDataMismatch('maxMargin');
  if (!got || got.length !== wanted.length || got.some((a, k) => a !== wanted[k])) throw new TypedDataMismatch('assets');
  freshDeadline(m);
};

export const assertRevoke = (typed: FuturosTypedData, key: string) => {
  if (!isAddress(typed.message.key) || !sameAddress(typed.message.key, key)) throw new TypedDataMismatch('key');
  freshDeadline(typed.message);
};

/**
 * The owner's Close: the live round's market (the contract makes it reduce-only), IOC (what "al precio de mercado"
 * promises: it never rests on the book), a size, a deadline.
 */
export const assertClose = (typed: FuturosTypedData, asset?: number | null) => {
  const m = typed.message;
  if (asset !== undefined && asset !== null && toUint('uint32', m.asset) !== BigInt(asset)) {
    throw new TypedDataMismatch('asset');
  }
  if (toUint('uint8', m.tif) !== 3n) throw new TypedDataMismatch('tif');
  if (toUint('uint64', m.sz) === 0n) throw new TypedDataMismatch('sz');
  freshDeadline(m);
};

export const assertSweep = (typed: FuturosTypedData) => freshDeadline(typed.message);

/** The owner's personal wallet key (index 0): the account's owner, whatever context is active. */
export const ownerWallet = async (): Promise<{ address: string; privKeyHex: string }> => {
  const { getActiveEvmWallet } = await import('./secureDeterministicWallet');
  return getActiveEvmWallet({ type: 'personal', index: 0 });
};
