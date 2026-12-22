// Her Confío IA mailbox (server: agent_mail/schema.py). Operation names hold "AssistantMail" so the request logs
// redact them. Its own queries, so they fail alone; the server with every field here deploys before this build ships.
import { gql } from '@apollo/client';

export type MailboxAttachment = { index: number; name: string; size: number; mimeType: string };

export type MailboxMail = {
  id: string;
  sender: string;
  subject: string;
  preview: string;
  receivedAt: string;
  read: boolean;
  size: number;
  attachments: MailboxAttachment[];
  /** The sender's domain when Amazon checked a DKIM signature that covers it. */
  verifiedDomain?: string | null;
  /** The site of the agent task this mail is about. */
  taskSite?: string | null;
  codeUsed?: boolean;
  /** Confío IA sent it from her address, in a tarea she approved; `recipient` is who it went to. */
  sent?: boolean | null;
  recipient?: string | null;
  /** Which address of hers it was sent to: this one, or one that forwards here. Null when unknown. */
  toAddress?: string | null;
  body?: string | null;
};

export type MailboxFilter = 'all' | 'unread' | 'tasks' | 'sent';

export type Mailbox = {
  available: boolean;
  /** A business account is active: the mailbox lives in her personal account. */
  business?: boolean | null;
  address: string | null;
  usedBytes: number;
  quotaBytes: number;
  total: number;
  unread: number;
  /** Every mail she has, whatever list was asked for. */
  allTotal?: number;
  mails: MailboxMail[];
  /** No mailbox yet: she picks her address once (ClaimAddress). */
  needsAddress?: boolean | null;
  domain?: string | null;
  suggestions?: string[] | null;
};

const MAIL_FIELDS = `
  id sender subject preview receivedAt read size verifiedDomain taskSite codeUsed sent recipient toAddress
  attachments { index name size mimeType }
`;

export const GET_MAILBOX = gql`
  query AssistantMailboxList($offset: Int, $limit: Int, $only: String, $after: ID, $afterAt: DateTime) {
    agentMailbox(offset: $offset, limit: $limit, only: $only, after: $after, afterAt: $afterAt) {
      available business address usedBytes quotaBytes total unread allTotal needsAddress domain suggestions
      mails { ${MAIL_FIELDS} }
    }
  }
`;

export const GET_MAILBOX_MAIL = gql`
  query AssistantMailboxMail($id: ID!) {
    agentMail(id: $id) { ${MAIL_FIELDS} body }
  }
`;

export const MAILBOX_FILE_LINK = gql`
  mutation AssistantMailboxFileLink($mailId: ID!, $index: Int!) {
    agentMailFileLink(mailId: $mailId, index: $index) { url }
  }
`;

export const DELETE_MAILBOX_MAIL = gql`
  mutation AssistantMailboxDelete($ids: [ID!], $all: Boolean) {
    deleteAgentMail(ids: $ids, all: $all) { deleted }
  }
`;

export const CHECK_MAILBOX_ADDRESS = gql`
  query AssistantMailboxAddressCheck($localPart: String!) {
    agentMailboxAddress(localPart: $localPart) { ok address reason }
  }
`;

export const CLAIM_MAILBOX = gql`
  mutation AssistantMailboxClaim($localPart: String!) {
    claimAgentMailbox(localPart: $localPart) { ok address reason }
  }
`;
