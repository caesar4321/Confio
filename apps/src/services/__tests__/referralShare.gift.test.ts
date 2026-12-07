// The gift block is said only when the server says invitations are left; unknown = no gift.
const mockFetch = jest.fn();
jest.mock('../smartAccount', () => ({ fetchSmartAccountInvitations: () => mockFetch() }));
jest.mock('../analyticsService', () => ({ AnalyticsService: { logFunnelEvent: jest.fn() } }));

import { Linking } from 'react-native';
import { canGiftSmartAccount, shareReferralOnWhatsApp } from '../referralShare';

const inv = (over = {}) => ({ isFree: true, canInvite: true, left: 3, ...over });

beforeEach(() => {
  mockFetch.mockReset();
  jest.spyOn(Linking, 'canOpenURL').mockResolvedValue(true);
  jest.spyOn(Linking, 'openURL').mockResolvedValue(undefined as never);
});

it('gifts only when free, may invite and has some left', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: inv() });
  expect(await canGiftSmartAccount()).toBe(true);
  for (const data of [inv({ left: 0 }), inv({ isFree: false }), inv({ canInvite: false }), null]) {
    mockFetch.mockResolvedValue({ ok: true, data });
    expect(await canGiftSmartAccount()).toBe(false);
  }
  mockFetch.mockResolvedValue({ ok: false });
  expect(await canGiftSmartAccount()).toBe(false);
  mockFetch.mockRejectedValue(new Error('offline'));
  expect(await canGiftSmartAccount()).toBe(false);
  mockFetch.mockReturnValue(new Promise(() => {}));
  expect(await canGiftSmartAccount(10)).toBe(false);
});

it('a button that does not know asks; one that knows does not', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: inv() });
  await shareReferralOnWhatsApp('ana', 'chat');
  expect(decodeURIComponent((Linking.openURL as jest.Mock).mock.calls[0][0])).toContain('te regalo la Cuenta inteligente');
  mockFetch.mockClear();
  await shareReferralOnWhatsApp('ana', 'invite', false);
  expect(mockFetch).not.toHaveBeenCalled();
  expect(decodeURIComponent((Linking.openURL as jest.Mock).mock.calls[1][0])).not.toContain('Cuenta inteligente');
});
