/**
 * The agent API key (Perfil → Clave de API, Android only).
 *
 * The member's bot makes its own key pair and keeps the private half. Here the
 * member registers the bot's public address (0x…), with the bot's EIP-712
 * proof that it holds the key: RegisterAgentKey{owner: the member's personal
 * Confío wallet, signedAt}, signed less than 10 minutes ago. Registering and
 * replacing each spend a fresh Confío Face check (faceSessionId); revoking
 * asks only to confirm. Confío never makes, shows or stores anything that can
 * sign.
 *
 * With its key the bot reads the account and places spot orders from the
 * Cuenta inteligente within its weekly limit (each order pays the 0.9% fee);
 * revoking cancels its pending orders. Full API docs: GET docsUrl.
 *
 * Every document here is its own operation, never a field on a shared query:
 * a server without the agent API must fail only these calls.
 */
import { gql } from '@apollo/client';

export const AGENT_API_KEY_STATUS = gql`
  query AgentApiKeyStatus {
    agentApiKey {
      hasKey
      address
      keyHint
      createdAt
      lastUsedAt
      canRegister
      refusalCode
      refusalMessage
      docsUrl
    }
  }
`;

const RESULT_FIELDS = `
  success
  error
  message
  nextStep
  address
  keyHint
  createdAt
`;

export const REGISTER_AGENT_API_KEY = gql`
  mutation RegisterAgentApiKey($address: String!, $signature: String!, $signedAt: String!, $faceSessionId: String!) {
    registerAgentApiKey(address: $address, signature: $signature, signedAt: $signedAt, faceSessionId: $faceSessionId) {
      ${RESULT_FIELDS}
    }
  }
`;

export const REPLACE_AGENT_API_KEY = gql`
  mutation ReplaceAgentApiKey($address: String!, $signature: String!, $signedAt: String!, $faceSessionId: String!) {
    replaceAgentApiKey(address: $address, signature: $signature, signedAt: $signedAt, faceSessionId: $faceSessionId) {
      ${RESULT_FIELDS}
    }
  }
`;

export const REVOKE_AGENT_API_KEY = gql`
  mutation RevokeAgentApiKey {
    revokeAgentApiKey { ${RESULT_FIELDS} }
  }
`;

export type AgentApiKeyRefusal =
  | 'android_only'
  | 'update_required'
  | 'kyc_required'
  | 'subscription_required'
  | 'account_restricted'
  | 'face_unavailable'
  | 'unavailable';

export interface AgentApiKeyStatus {
  hasKey: boolean;
  address?: string | null;
  keyHint?: string | null;
  createdAt?: string | null;
  lastUsedAt?: string | null;
  canRegister: boolean;
  refusalCode?: AgentApiKeyRefusal | string | null;
  refusalMessage?: string | null;
  docsUrl?: string | null;
}

/** Operation names, redacted in the Apollo error log (apollo/client.ts): Face check, bot proof. */
export const AGENT_API_KEY_OPERATIONS = ['RegisterAgentApiKey', 'ReplaceAgentApiKey', 'RevokeAgentApiKey'];

/** Perfil asks for the status only on Android, after auth, in the personal context. */
export const skipsAgentApiKeyStatus = (os: string, authReady: boolean, personal: boolean): boolean =>
  os !== 'android' || !authReady || !personal;

/**
 * Perfil shows the row on Android, in the personal context, when the server answers a status (null: business,
 * employee, no key possible). A status cached from before an account switch never shows it.
 */
export const showsAgentApiKeyRow = (
  os: string,
  status: AgentApiKeyStatus | null | undefined,
  personal: boolean = true,
): boolean => os === 'android' && personal && !!status;

export interface AgentApiKeyResult {
  success: boolean;
  error?: string | null;
  message?: string | null;
  nextStep?: string | null;
  address?: string | null;
  keyHint?: string | null;
  createdAt?: string | null;
}

/** What the member pastes from their bot. */
export interface AgentKeyRegistration {
  address: string;
  signature: string;
  signedAt: string;
}

/**
 * The three pasted values, trimmed, or null when one is missing. The server
 * checks them (address, checksum, signature, the 10-minute window); this only
 * keeps an empty form from spending a Face check.
 */
export const cleanRegistration = (form: AgentKeyRegistration): AgentKeyRegistration | null => {
  const clean = {
    address: form.address.trim(),
    signature: form.signature.trim(),
    signedAt: form.signedAt.trim(),
  };
  return clean.address && clean.signature && clean.signedAt ? clean : null;
};
