// The app lock unmounts every Modal's children: whether the mailbox is open, which mail, and which list, live here
// (memory only, per person) until they close it. A chat card's «Ver correo» sets it before opening the connections
// screen.
import type { MailboxFilter } from './api';

export type MailboxSession = { open: boolean; mailId: string | null; filter: MailboxFilter; fromChat: boolean };

const sessions = new Map<string, MailboxSession>();

export function mailboxSession(userId: string): MailboxSession {
  let session = sessions.get(userId);
  if (!session) {
    session = { open: false, mailId: null, filter: 'all', fromChat: false };
    sessions.set(userId, session);
  }
  return session;
}

export function closeMailboxSession(userId: string) {
  sessions.delete(userId);
}
