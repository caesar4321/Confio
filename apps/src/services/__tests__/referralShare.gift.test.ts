// The gift block is said only when the server says invitations are left; unknown = no gift.
const mockLanguage = jest.fn();
jest.mock('../../i18n/language', () => ({ getLanguage: () => mockLanguage() }));
const mockFetch = jest.fn();
jest.mock('../smartAccount', () => ({ fetchSmartAccountInvitations: () => mockFetch() }));
jest.mock('../analyticsService', () => ({ AnalyticsService: { logFunnelEvent: jest.fn() } }));

import { Linking } from 'react-native';
import { canGiftSmartAccount, shareReferralOnWhatsApp } from '../referralShare';

const inv = (over = {}) => ({ isFree: true, canInvite: true, left: 3, ...over });

beforeEach(() => {
  jest.clearAllMocks();
  mockLanguage.mockReturnValue('es');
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

it('checks availability unless the caller suppresses gifts', async () => {
  mockFetch.mockResolvedValue({ ok: true, data: inv() });
  await shareReferralOnWhatsApp('ana', 'chat');
  expect(decodeURIComponent((Linking.openURL as jest.Mock).mock.calls[0][0])).toContain('*Cuenta inteligente*');
  mockFetch.mockClear();
  await shareReferralOnWhatsApp('ana', 'invite', false);
  expect(mockFetch).not.toHaveBeenCalled();
  expect(decodeURIComponent((Linking.openURL as jest.Mock).mock.calls[1][0])).not.toContain('Cuenta inteligente');
});

it('rechecks a positive hint at share time and uses the current app language', async () => {
  mockLanguage.mockReturnValue('pt');
  mockFetch.mockResolvedValueOnce({ ok: true, data: inv() })
    .mockResolvedValueOnce({ ok: true, data: inv({ left: 0 }) })
    .mockRejectedValueOnce(new Error('offline'));
  for (const available of [true, false, false]) {
    await shareReferralOnWhatsApp('ana', 'smart_account_home', true);
    const calls = (Linking.openURL as jest.Mock).mock.calls;
    const message = decodeURIComponent(calls[calls.length - 1][0]);
    expect(message).toContain('Prepara um Pix');
    expect(message.includes('Conta inteligente')).toBe(available);
    expect(message.includes('🎁')).toBe(available);
  }
});
