// "Invitar": the invite link and code, on its own screen. Inviting pays nothing.
// «¿Quién te invitó?» opens the modal right here (the old program screen is gone).
import React from 'react';
import { Linking, Text as RNText } from 'react-native';
import renderer, { act } from 'react-test-renderer';

const mockNavigate = jest.fn();
const mockLogFunnel = jest.fn();
let mockAccount: any = { id: 'personal_0', type: 'personal' };
let mockProfile: any = { id: 7, username: 'ana', referralCount: 0 };
let mockReferrals: any[] = [];

jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../assets/svg/WhatsApp.svg', () => 'WhatsAppLogo');
jest.mock('../common/AppText', () => ({ Text: require('react-native').Text }));
jest.mock('../ReferralInputModal', () => ({ ReferralInputModal: 'ReferralInputModal' }));
jest.mock('../../apollo/queries', () => ({ GET_MY_REFERRALS: 'referrals' }));
const mockRefetch = jest.fn();
jest.mock('@apollo/client', () => ({ useQuery: () => ({ data: { myReferrals: mockReferrals }, refetch: mockRefetch }) }));
jest.mock('@react-navigation/native', () => ({ useNavigation: () => ({ navigate: mockNavigate }) }));
jest.mock('../../contexts/AccountContext', () => ({ useAccount: () => ({ activeAccount: mockAccount }) }));
jest.mock('../../contexts/AuthContext', () => ({ useAuth: () => ({ userProfile: mockProfile }) }));
jest.mock('../../services/analyticsService', () => ({
  AnalyticsService: { logFunnelEvent: (...args: unknown[]) => mockLogFunnel(...args) },
}));
jest.mock('../../utils/inviteLinks', () => ({
  buildInviteLink: ({ username }: { username: string }) => `https://confio.lat/invite/${username}`,
  buildReferralShareMessage: (username: string) => `Únete con @${username}`,
  normalizeInviteUsername: (username: string) => username,
}));

import { ReferralProgramCard } from '../ReferralProgramCard';

const texts = (tree: renderer.ReactTestRenderer) =>
  tree.root.findAllByType(RNText).map((n) => [n.props.children].flat(Infinity).join(''));
const pressText = async (tree: renderer.ReactTestRenderer, label: string) => {
  const node = tree.root.findAll((n) => typeof n.props.onPress === 'function'
    && n.findAllByType(RNText).some((t) => [t.props.children].flat(Infinity).join('') === label)).pop();
  if (!node) throw new Error(`nothing pressable says ${label}`);
  await act(async () => { await node.props.onPress(); });
};
async function mount(surface?: string, compact = false) {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<ReferralProgramCard surface={surface} compact={compact} />); });
  return tree;
}

beforeEach(() => {
  jest.clearAllMocks();
  mockAccount = { id: 'personal_0', type: 'personal' };
  mockProfile = { id: 7, username: 'ana', referralCount: 0 };
  mockReferrals = [];
  jest.spyOn(Linking, 'canOpenURL').mockResolvedValue(true);
  jest.spyOn(Linking, 'openURL').mockResolvedValue(undefined as never);
});

it('invites by WhatsApp with the person\'s own link, and says which screen the tap came from', async () => {
  const tree = await mount('invite');
  expect(texts(tree)).toEqual(expect.arrayContaining(['Invita a quienes confías', 'Invitar por WhatsApp', '¿Cómo funciona?']));
  // The fee share stopped 2026-12-06: no reward is promised anywhere.
  expect(texts(tree).join(' ')).not.toMatch(/comisi|%|te paga|ganar|US\$5/i);
  // Step 3 names the one question.
  expect(texts(tree).join(' ')).toContain('«¿Quién te invitó?»');
  // The old program screen is gone: no link to it.
  expect(texts(tree)).not.toContain('Ver instrucciones completas');
  await pressText(tree, 'Invitar por WhatsApp');
  expect(Linking.openURL).toHaveBeenCalledWith(`whatsapp://send?text=${encodeURIComponent('Únete con @ana')}`);
  expect(mockLogFunnel).toHaveBeenCalledWith('referral_whatsapp_share_tapped',
    { surface: 'invite', referral_code: 'ana' }, { sourceType: 'referral_link', channel: 'whatsapp' });
  await act(async () => tree.unmount());
});

it('its rows open what they name', async () => {
  mockProfile = { id: 7, username: 'user_8f3k2', referralCount: 0 };
  const tree = await mount();
  expect(texts(tree).join(' ')).not.toMatch(/Ya tienes|empezar a ganar/);
  // An auto-generated handle makes a poor code: offer to change it.
  await pressText(tree, 'Personalizar mi código');
  expect(mockNavigate).toHaveBeenLastCalledWith('UpdateUsername');
  // «¿Quién te invitó?» opens the modal here, not another screen.
  const modal = () => tree.root.findByType('ReferralInputModal' as any);
  expect(modal().props.visible).toBe(false);
  mockNavigate.mockClear();
  await pressText(tree, '¿Quién te invitó?');
  expect(mockNavigate).not.toHaveBeenCalled();
  expect(modal().props.visible).toBe(true);
  // Registering refreshes who invited them; closing hides it.
  await act(async () => { modal().props.onSuccess(); });
  expect(mockRefetch).toHaveBeenCalled();
  await act(async () => { modal().props.onClose(); });
  expect(modal().props.visible).toBe(false);
  await act(async () => tree.unmount());
});

it('compact (under the Cuenta inteligente card): no second WhatsApp button or how-it-works, own rows stay', async () => {
  mockProfile = { id: 7, username: 'user_8f3k2', referralCount: 0 };
  const tree = await mount('invite', true);
  const shown = texts(tree);
  expect(shown).toContain('Tu red en Confío');
  expect(shown).not.toContain('Invitar por WhatsApp');
  expect(shown).not.toContain('¿Cómo funciona?');
  expect(shown).toEqual(expect.arrayContaining(['Personalizar mi código', '¿Quién te invitó?']));
  // No badge noise (2026-12-07), in either mode.
  expect(shown.join(' ')).not.toMatch(/insignia|🏅|nivel/i);
  await act(async () => tree.unmount());
  const full = await mount('invite');
  expect(texts(full).join(' ')).not.toMatch(/insignia|🏅|nivel/i);
  await act(async () => full.unmount());
});

it('someone already invited is not asked again: they see who invited them', async () => {
  mockReferrals = [
    { referrerUser: { id: 3, username: 'julian' }, referredUser: { id: 7 }, refereeRewardStatus: 'ELIGIBLE', rewardRefereeConfio: '5.00' },
  ];
  const tree = await mount();
  expect(texts(tree)).not.toContain('¿Quién te invitó?');
  expect(texts(tree)).toContain('Te invitó @julian');
  expect(texts(tree)).not.toContain('Personalizar mi código');
  await act(async () => tree.unmount());
  // Compact too, and from the typed identifier when the user is not resolved.
  mockReferrals = [{ referrerUser: null, referrerIdentifier: '@ana_b', referredUser: { id: 7 } }];
  const compact = await mount('invite', true);
  expect(texts(compact)).toContain('Te invitó @ana_b');
  expect(texts(compact)).not.toContain('¿Quién te invitó?');
  await act(async () => compact.unmount());
});

it('someone who invited others (not invited themselves) is still asked', async () => {
  mockReferrals = [{ referrerUser: { id: 7, username: 'ana' }, referredUser: { id: 9, username: 'leo' } }];
  const tree = await mount();
  expect(texts(tree)).toContain('¿Quién te invitó?');
  expect(texts(tree).join(' ')).not.toMatch(/Te invitó @/);
  await act(async () => tree.unmount());
});

it('a business has no invitations of its own', async () => {
  mockAccount = { id: 'business_1_0', type: 'business' };
  const tree = await mount();
  expect(texts(tree)).toEqual([]);
  await act(async () => tree.unmount());
});
