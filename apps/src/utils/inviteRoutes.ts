// Where links and notifications about inviting land (2026-12-07).
//
// Inviting pays nothing now (bonus ended 2026-11-09, commissions stopped
// 2026-12-06), and the one place about inviting is Invitar ('Invite'). The
// old "Programa de referidos" (Achievements) and its event screens are gone,
// so every old way in — confio://achievements, confio://referrals/…, the
// referral notification types — opens Invitar. Two screens stay: the
// commission history for whoever received commissions, and the $CONFIO
// bonus claim for whoever holds earned bonuses.
//
// Shared by NotificationScreen (in-app list), messagingService (pushes) and
// deepLinkHandler, so the three never disagree.

export type InviteScreenName = 'Invite' | 'FeeReferralCommissions' | 'ReferralRewardClaim';

/** "confio://Referrals/Action?event=x" → "referrals/action". */
const pathOf = (url: string): string => {
  let path = String(url ?? '').trim();
  const scheme = path.match(/^confio:\/\/(.*)$/i);
  if (scheme) path = scheme[1];
  else if (/^https?:\/\//i.test(path)) return '';
  path = path.split(/[?#]/)[0].replace(/^\/+/, '').replace(/\/+$/, '');
  return path.toLowerCase();
};

/** The screen a confio:// (or "/…") link about inviting opens, or null when the link is about something else. */
export function inviteRouteForUrl(url: string | null | undefined): InviteScreenName | null {
  if (!url) return null;
  const path = pathOf(url);
  if (!path) return null;
  if (path === 'invite') return 'Invite';
  if (path === 'commissions') return 'FeeReferralCommissions';
  if (path === 'referrals/reward-claim') return 'ReferralRewardClaim';
  if (path === 'achievements' || path.startsWith('achievements/')) return 'Invite';
  if (path === 'referrals' || path.startsWith('referrals/')) return 'Invite';
  return null;
}

const INVITE_NOTIFICATION_TYPES = new Set([
  'REFERRAL_FRIEND_JOINED',
  'REFERRAL_FIRST_TRANSACTION',
  'REFERRAL_ACTION_REMINDER',
  'REFERRAL_EVENT_TOP_UP',
  'REFERRAL_EVENT_CONVERSION',
  'REFERRAL_EVENT_SEND',
  'REFERRAL_EVENT_PAYMENT',
  'REFERRAL_EVENT_P2P_TRADE',
]);

/**
 * The screen a notification type about inviting opens, whatever its link
 * says (old commission notices carry confio://achievements), or null.
 */
export function inviteRouteForNotificationType(type: string | null | undefined): InviteScreenName | null {
  const t = String(type ?? '').toUpperCase();
  if (!t) return null;
  if (t === 'REFERRAL_COMMISSION_EARNED') return 'FeeReferralCommissions';
  if (INVITE_NOTIFICATION_TYPES.has(t)) return 'Invite';
  return null;
}

/** Retired screen names (old pushes, assistant cards, app/deeplink payloads) → Invitar. */
const RETIRED_SCREENS = new Set(['Achievements', 'ReferralEventDetail', 'ReferralFriendJoined', 'ReferralActionPrompt', 'MiProgresoViral']);

export function inviteRouteForScreen(screen: string | null | undefined): InviteScreenName | null {
  return screen && RETIRED_SCREENS.has(screen) ? 'Invite' : null;
}
