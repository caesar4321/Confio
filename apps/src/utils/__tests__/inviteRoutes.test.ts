import { inviteRouteForNotificationType, inviteRouteForScreen, inviteRouteForUrl } from '../inviteRoutes';

describe('inviteRouteForUrl', () => {
  it.each([
    ['confio://invite', 'Invite'],
    ['confio://invite/', 'Invite'],
    ['/invite', 'Invite'],
    ['confio://commissions', 'FeeReferralCommissions'],
    ['confio://achievements', 'Invite'],
    ['confio://achievements/first_send', 'Invite'],
    ['confio://referrals', 'Invite'],
    ['confio://referrals/friend-joined', 'Invite'],
    ['confio://Referrals/Action?event=top_up', 'Invite'],
    ['confio://referrals/event-detail?event=send', 'Invite'],
    ['confio://referrals/reward-claim', 'ReferralRewardClaim'],
  ])('%s → %s', (url, screen) => {
    expect(inviteRouteForUrl(url)).toBe(screen);
  });

  it.each([
    'confio://invite/ana', // a referral link, handled elsewhere
    'https://confio.lat/invite',
    'confio://community/team-invite/abc',
    'confio://send/12',
    '',
    null,
  ])('%s is not about inviting', (url) => {
    expect(inviteRouteForUrl(url as any)).toBeNull();
  });
});

describe('inviteRouteForNotificationType', () => {
  it('commission notices open their history; referral notices open Invitar', () => {
    expect(inviteRouteForNotificationType('REFERRAL_COMMISSION_EARNED')).toBe('FeeReferralCommissions');
    for (const t of ['REFERRAL_FRIEND_JOINED', 'REFERRAL_FIRST_TRANSACTION', 'REFERRAL_ACTION_REMINDER',
      'REFERRAL_EVENT_TOP_UP', 'REFERRAL_EVENT_CONVERSION', 'REFERRAL_EVENT_SEND', 'REFERRAL_EVENT_PAYMENT',
      'REFERRAL_EVENT_P2P_TRADE']) {
      expect(inviteRouteForNotificationType(t)).toBe('Invite');
    }
    // Bonus holders keep their claim screen through its link, not the type.
    expect(inviteRouteForNotificationType('REFERRAL_REWARD_READY')).toBeNull();
    expect(inviteRouteForNotificationType('SEND_RECEIVED')).toBeNull();
    expect(inviteRouteForNotificationType(undefined)).toBeNull();
  });
});

describe('inviteRouteForScreen', () => {
  it('retired screen names open Invitar', () => {
    for (const s of ['Achievements', 'ReferralEventDetail', 'ReferralFriendJoined', 'ReferralActionPrompt', 'MiProgresoViral']) {
      expect(inviteRouteForScreen(s)).toBe('Invite');
    }
    expect(inviteRouteForScreen('ReferralRewardClaim')).toBeNull();
    expect(inviteRouteForScreen('Home')).toBeNull();
  });
});
