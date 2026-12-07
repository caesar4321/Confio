// Free with an invitation (spec decisions 43 to 45): the offer and the home.
import { closeFreeNoticeMock, nav, resetMocks, setFreeNoticeClosed, setRouteParams } from '../../components/smartAccount/testing/mocks';
import React from 'react';
import renderer, { act } from 'react-test-renderer';
import * as service from '../../services/smartAccount';
import { account, flush, hasTappable, offer, ok, text } from '../../components/smartAccount/testing/fixtures';
import { SmartAccountOfferScreen } from '../SmartAccountOfferScreen';
import { SmartAccountHomeScreen } from '../SmartAccountHomeScreen';
import { SmartAccountBillingScreen } from '../SmartAccountBillingScreen';
import { cleanUsernameInput, invitationsLeftText } from '../../components/smartAccount/Invitations';
import { helpAccount, HELP_BILLING_FREE } from '../../components/smartAccount/help';
import { shareReferralOnWhatsApp } from '../../services/referralShare';
import InviteScreen from '../InviteScreen';

jest.mock('../../services/referralShare', () => ({ shareReferralOnWhatsApp: jest.fn() }));
// For "Compartir mi usuario" (ConfioAddressScreen).
jest.mock('../../contexts/AuthContext', () => ({ useAuth: () => ({ userProfile: { username: 'ana' } }) }));
jest.mock('../../components/ReferralInputModal', () => ({ ReferralInputModal: () => null }));
const mockReferralCard = jest.fn((_props: any) => null);
jest.mock('../../components/ReferralProgramCard', () => ({ ReferralProgramCard: (props: any) => mockReferralCard(props) }));

const api = service as jest.Mocked<typeof service>;
let tree: renderer.ReactTestRenderer;

const invitations = (over: Partial<service.SmartAccountInvitations> = {}): service.SmartAccountInvitations => ({
  isFree: true, required: false, reason: null, reasonMessage: null, inviterUsername: null,
  canInvite: true, left: 10, perPerson: 10, username: 'ana', ...over,
});
const freeOffer = () => offer({
  plans: [{ key: 'annual', priceUsd: '0.00', periodDays: 365, nextPriceUsd: null, nextPriceEffectiveAt: null, isDefault: true }],
});

beforeEach(() => {
  resetMocks();
  setRouteParams({ door: 'billeteras' });
  api.fetchSmartAccountOffer.mockResolvedValue(ok(freeOffer()));
  api.fetchSmartAccountEntry.mockResolvedValue(ok(null));
  api.fetchBeneficiaryDesignations.mockResolvedValue(ok([]));
  api.fetchSmartAccount.mockResolvedValue(ok(account()));
});
afterEach(async () => { if (tree) { await act(async () => tree.unmount()); } });

const mountOffer = async () => {
  await act(async () => { tree = renderer.create(<SmartAccountOfferScreen />); });
  await flush();
};
const mountHome = async () => {
  await act(async () => { tree = renderer.create(<SmartAccountHomeScreen />); });
  await flush();
};

it('a free offer has no plan to choose and says it is free', async () => {
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations()));
  await mountOffer();
  const out = text(tree);
  expect(out).not.toContain('Elige tu plan');
  expect(out).toContain('Gratis');
  expect(out).toContain('No se cobra ningún plan.');
  expect(out).not.toContain('US$0.00');
});

it('someone without a working invitation can name who invites them', async () => {
  api.fetchSmartAccountOffer.mockResolvedValue(ok({
    ...freeOffer(), canSubscribe: false, blockedCode: 'invitation_needed',
    blockedReason: 'Necesitas una invitación de alguien que ya tenga su Cuenta inteligente.',
  }));
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations({
    required: true, reason: 'invitation_needed', canInvite: false, left: 0,
  })));
  (api as any).chooseSmartAccountInviter.mockResolvedValue({ success: true });
  await mountOffer();
  expect(text(tree)).toContain('¿Quién te invitó?');
  const input = tree.root.findAll((n) => n.props.testID === 'inviter-username' && typeof n.props.onChangeText === 'function')[0];
  await act(async () => { input.props.onChangeText('@luis'); });
  await act(async () => { tree.root.findAll((n) => n.props.testID === 'inviter-save')[0].props.onPress(); });
  await flush();
  expect((api as any).chooseSmartAccountInviter).toHaveBeenCalledWith('luis');
  // Both reads again, so the screen shows the new state.
  expect(api.fetchSmartAccountInvitations.mock.calls.length).toBeGreaterThan(1);
});

it('an older server (no invitations query) keeps the paid screen as it was', async () => {
  api.fetchSmartAccountOffer.mockResolvedValue(ok(offer()));
  await mountOffer();
  expect(text(tree)).toContain('Elige tu plan');
  expect(hasTappable(tree, 'inviter-save')).toBe(false);
});

it('the home shows invitations left and a free account', async () => {
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations({ left: 7 })));
  await mountHome();
  const out = text(tree);
  expect(out).toContain('Te quedan 7 de 10 invitaciones.');
  expect(out).toContain('Tu cuenta');
  expect(out).not.toContain('Se renueva el');
  expect(hasTappable(tree, 'invite-share')).toBe(true);
});

it('a free account has no plan to change and no charge copy', async () => {
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations()));
  api.fetchSmartAccountCharges.mockResolvedValue(ok({ items: [], hasNextPage: false } as any));
  await act(async () => { tree = renderer.create(<SmartAccountBillingScreen />); });
  await flush();
  const all = text(tree);
  expect(all).toContain('Gratis');
  expect(all).not.toContain('próximo cobro');
  expect(all).not.toContain('Se cobra de los dólares');
  expect(tree.root.findAll((n) => n.props.testID === 'billing-change')).toHaveLength(0);
  expect(tree.root.findAll((n) => n.props.testID === 'billing-keep')).toHaveLength(0);
});

it('counts invitations in plain words', () => {
  expect(invitationsLeftText(0, 10)).toBe('Ya usaste tus 10 invitaciones.');
  expect(invitationsLeftText(1, 10)).toBe('Te queda 1 de 10 invitaciones.');
  expect(invitationsLeftText(4, 10)).toBe('Te quedan 4 de 10 invitaciones.');
});

// ── design review 2026-12-06 (D3 to D19) ────────────────────────────────

const blockedOffer = (code = 'invitation_needed') => ok({
  ...freeOffer(), canSubscribe: false, blockedCode: code,
  blockedReason: 'Necesitas una invitación de alguien que ya tenga su Cuenta inteligente.',
});
const needs = (over: Partial<service.SmartAccountInvitations> = {}) => ok(invitations({
  required: true, reason: 'invitation_needed', canInvite: false, left: 0, ...over,
}));
const field = () => tree.root.findAll((n) => n.props.testID === 'inviter-username' && typeof n.props.onChangeText === 'function')[0];
const press = async (id: string) => {
  await act(async () => { tree.root.findAll((n) => n.props.testID === id && typeof n.props.onPress === 'function')[0].props.onPress(); });
  await flush();
};
const has = (id: string) => tree.root.findAll((n) => n.props.testID === id).length > 0;

it('a needed invitation puts the field first and the bar button goes to it, with no grey notice (D3)', async () => {
  api.fetchSmartAccountOffer.mockResolvedValue(blockedOffer());
  api.fetchSmartAccountInvitations.mockResolvedValue(needs());
  await mountOffer();
  expect(has('inviter-slot')).toBe(true);
  expect(has('offer-blocked')).toBe(false);
  expect(text(tree)).toContain('Escribir quién me invita');
  expect(hasTappable(tree, 'offer-write-inviter')).toBe(true);
  expect(hasTappable(tree, 'offer-continue')).toBe(false);
});

it('looks the @usuario up and saves only after "Sí, es esta persona" (D8)', async () => {
  api.fetchSmartAccountOffer.mockResolvedValue(blockedOffer());
  api.fetchSmartAccountInvitations.mockResolvedValue(needs());
  (api as any).fetchSmartAccountInviterPreview.mockResolvedValue({
    ok: true, username: 'luis', displayName: null, errorCode: null, errorMessage: null,
  });
  (api as any).chooseSmartAccountInviter.mockResolvedValue({ success: true });
  await mountOffer();
  await act(async () => { field().props.onChangeText(' @luis '); });
  await press('inviter-save');
  expect((api as any).fetchSmartAccountInviterPreview).toHaveBeenCalledWith('luis');
  expect((api as any).chooseSmartAccountInviter).not.toHaveBeenCalled();
  // No name unless they moved money with each other: the @usuario alone.
  expect(text(tree)).toContain('Te invita @luis');
  await press('inviter-confirm-yes');
  expect((api as any).chooseSmartAccountInviter).toHaveBeenCalledWith('luis');
  expect(text(tree)).toContain('Listo. Te invita @luis.');
});

it('shows the name beside the @usuario when the server gives one, and "Cambiar" goes back', async () => {
  api.fetchSmartAccountOffer.mockResolvedValue(blockedOffer());
  api.fetchSmartAccountInvitations.mockResolvedValue(needs());
  (api as any).fetchSmartAccountInviterPreview.mockResolvedValue({
    ok: true, username: 'ana', displayName: 'Ana Pérez', errorCode: null, errorMessage: null,
  });
  await mountOffer();
  await act(async () => { field().props.onChangeText('ana'); });
  await press('inviter-save');
  expect(text(tree)).toContain('Te invita Ana Pérez');
  expect(text(tree)).toContain('@ana');
  await press('inviter-change');
  expect(field()).toBeTruthy();
  expect((api as any).chooseSmartAccountInviter).not.toHaveBeenCalled();
});

it('a typo is a red error under the field; a status is a calm notice (D9)', async () => {
  api.fetchSmartAccountOffer.mockResolvedValue(blockedOffer());
  api.fetchSmartAccountInvitations.mockResolvedValue(needs());
  (api as any).fetchSmartAccountInviterPreview.mockResolvedValueOnce({
    ok: false, username: null, displayName: null, errorCode: 'not_found', errorMessage: 'No encontramos ese @usuario en Confío.',
  });
  await mountOffer();
  await act(async () => { field().props.onChangeText('nadie'); });
  await press('inviter-save');
  expect(has('inviter-username-error')).toBe(true);
  expect(has('inviter-status')).toBe(false);

  (api as any).fetchSmartAccountInviterPreview.mockResolvedValueOnce({
    ok: false, username: null, displayName: null, errorCode: 'full', errorMessage: 'Esa persona ya usó sus invitaciones.',
  });
  await act(async () => { field().props.onChangeText('ana'); });
  await press('inviter-save');
  expect(has('inviter-status')).toBe(true);
  expect(has('inviter-username-error')).toBe(false);
  expect(text(tree)).toContain('Esa persona ya usó sus invitaciones.');
});

it('while the invitations load the field slot is a skeleton, and a failed read offers a retry (D9)', async () => {
  api.fetchSmartAccountOffer.mockResolvedValue(blockedOffer());
  api.fetchSmartAccountInvitations.mockReturnValue(new Promise(() => {}) as any);
  await mountOffer();
  expect(has('inviter-slot')).toBe(true);
  expect(has('smart-skeleton')).toBe(true);
  await act(async () => tree.unmount());

  api.fetchSmartAccountInvitations.mockResolvedValue({ ok: false });
  await mountOffer();
  expect(has('inviter-slot')).toBe(true);
  expect(text(tree)).toContain('Reintentar');
});

it('names who invited, and a full inviter by name (D4)', async () => {
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations({
    required: true, canInvite: false, left: 0, inviterUsername: 'ana',
  })));
  await mountOffer();
  expect(text(tree)).toContain('@ana te invitó. Es gratis para ti.');
  await act(async () => tree.unmount());

  api.fetchSmartAccountOffer.mockResolvedValue(blockedOffer('invitation_full'));
  api.fetchSmartAccountInvitations.mockResolvedValue(needs({ reason: 'invitation_full', inviterUsername: 'ana' }));
  await mountOffer();
  expect(text(tree)).toContain('@ana ya usó sus 10 invitaciones. Pide una a otra persona.');
});

it('a free offer carries the tag and the invitations to give (D5, D6); a paid one neither', async () => {
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations({ left: 7 })));
  await mountOffer();
  expect(text(tree)).toContain('Gratis · solo por invitación');
  // Why it is free, said in the hero itself, never a price.
  expect(text(tree)).toContain('Es gratis y crece de persona a persona: quien la tiene invita a quien confía.');
  expect(text(tree)).not.toMatch(/US\$/);
  expect(text(tree)).toContain('Tienes 7 invitaciones para dar.');
  await press('offer-invites-left');
  expect(nav.navigate).toHaveBeenCalledWith('Invite');
  await act(async () => tree.unmount());

  api.fetchSmartAccountOffer.mockResolvedValue(ok(offer()));
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(null as any));
  await mountOffer();
  expect(text(tree)).not.toContain('Gratis · solo por invitación');
  expect(text(tree)).not.toContain('crece de persona a persona');
  expect(text(tree)).not.toContain('invitaciones para dar');
});

it('the home lists who used an invitation; all used says thanks with no button (D10)', async () => {
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations({ left: 8 })));
  (api as any).fetchSmartAccountInvitees.mockResolvedValue(ok([
    { username: 'luis', state: 'opening' }, { username: 'eva', state: 'open' },
  ]));
  await mountHome();
  expect(text(tree)).toContain('@luis');
  expect(text(tree)).toContain('Abriendo su cuenta');
  expect(text(tree)).toContain('Cuenta abierta');
  expect(hasTappable(tree, 'invite-copy')).toBe(true);
  await act(async () => tree.unmount());

  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations({ left: 0 })));
  await mountHome();
  expect(text(tree)).toContain('Ya usaste tus 10 invitaciones. Gracias por traer a tu gente.');
  expect(hasTappable(tree, 'invite-share')).toBe(false);
  expect(hasTappable(tree, 'invite-copy')).toBe(false);
});

it('someone who paid before it was free is told once, and the × remembers (D15)', async () => {
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations()));
  (api as any).fetchSmartAccountPaidBefore.mockResolvedValue(ok(true));
  await mountHome();
  expect(text(tree)).toContain('Desde hoy tu Cuenta inteligente es gratis.');
  await press('free-notice-close');
  expect(closeFreeNoticeMock).toHaveBeenCalled();
  expect(text(tree)).not.toContain('Desde hoy tu Cuenta inteligente es gratis.');
  await act(async () => tree.unmount());

  setFreeNoticeClosed(true);
  await mountHome();
  expect(text(tree)).not.toContain('Desde hoy');
});

it('an account that never paid never sees "desde hoy es gratis"', async () => {
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations({ required: true })));
  (api as any).fetchSmartAccountPaidBefore.mockResolvedValue(ok(false));
  await mountHome();
  expect(text(tree)).not.toContain('Desde hoy');
});

it('Invitar shows the invitations card to someone who may invite (D6)', async () => {
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations({ left: 3 })));
  await act(async () => { tree = renderer.create(<InviteScreen />); });
  await flush();
  const shown = text(tree);
  expect(shown).toContain('Te quedan 3 de 10 invitaciones.');
  // One card that names the product, says it is free and why, never a price (2026-12-07).
  expect(shown).toContain('Regala Cuenta inteligente');
  expect(shown).toContain('Gratis · solo por invitación');
  expect(shown).toContain('Gratis para quien invites.');
  expect(shown).toContain('La invitación cuenta cuando abre su cuenta.');
  // Why so few, in the brand's words (2026-12-07).
  expect(shown).toContain('¿Por qué 10? Porque la confianza ya existe entre personas, y no se reparte a cualquiera.');
  expect(shown).not.toMatch(/US\$/);
  // The referral card below keeps no second WhatsApp button.
  expect(mockReferralCard).toHaveBeenLastCalledWith(expect.objectContaining({ compact: true }));
  await act(async () => tree.unmount());

  api.fetchSmartAccountInvitations.mockResolvedValue(ok(null as any));
  await act(async () => { tree = renderer.create(<InviteScreen />); });
  await flush();
  expect(has('invite-card')).toBe(false);
  expect(mockReferralCard).toHaveBeenLastCalledWith(expect.objectContaining({ compact: false }));
});

it('Invitar never draws the old WhatsApp button before the invitations answer; a failed read gets it', async () => {
  let answer!: (v: any) => void;
  api.fetchSmartAccountInvitations.mockReturnValue(new Promise((r) => { answer = r; }));
  await act(async () => { tree = renderer.create(<InviteScreen />); });
  expect(mockReferralCard).toHaveBeenLastCalledWith(expect.objectContaining({ compact: true }));
  await act(async () => { answer(ok(invitations({ left: 3 }))); });
  await flush();
  expect(mockReferralCard).toHaveBeenLastCalledWith(expect.objectContaining({ compact: true }));
  await act(async () => tree.unmount());

  api.fetchSmartAccountInvitations.mockResolvedValue({ ok: false } as any);
  await act(async () => { tree = renderer.create(<InviteScreen />); });
  await flush();
  expect(mockReferralCard).toHaveBeenLastCalledWith(expect.objectContaining({ compact: false }));
});

it('help says free and how invitations work; never the charge line (D7, D16)', () => {
  const free = helpAccount(true, { perPerson: 10 }).paragraphs.join(' ');
  expect(free).not.toContain('se cobra');
  expect(free).toContain('10 personas');
  expect(free).toContain('al cumplir su año');
  expect(helpAccount(false, { perPerson: 10 }).paragraphs.join(' ')).not.toContain('beneficiario');
  expect(helpAccount(true).paragraphs.join(' ')).toContain('El plan se cobra');
  expect(HELP_BILLING_FREE.paragraphs.join(' ')).not.toContain('reembolso');
});

it('keeps a pasted @usuario whole: no spaces, at most 20 characters (D17)', () => {
  expect(cleanUsernameInput(' @ana ')).toBe('@ana');
  expect(cleanUsernameInput('ana lopez')).toBe('analopez');
  expect(cleanUsernameInput('@abcdefghijklmnopqrstuvwxyz')).toBe('@abcdefghijklmnopqrst');
});

it('the card invites with the one Confío invitation, with the gift block (2026-12-07)', async () => {
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations({ left: 3 })));
  await mountHome();
  await press('invite-share');
  await flush();
  expect(shareReferralOnWhatsApp).toHaveBeenCalledWith('ana', 'smart_account_home', true);
});

it('"Compartir mi usuario" explains invitations in the same words as Invitar, and opens Invitar', async () => {
  const { ConfioAddressScreen } = require('../ConfioAddressScreen');
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(invitations({ left: 4 })));
  await act(async () => { tree = renderer.create(<ConfioAddressScreen />); });
  await flush();
  const shown = text(tree);
  expect(shown).toContain('TU @USUARIO');
  expect(shown).not.toMatch(/PROGRAMA DE REFERIDOS|insignia/);
  // Only about sharing the @usuario: «¿Quién te invitó?» lives in Invitar.
  expect(shown).not.toMatch(/Te invitó alguien|Quién te invitó/);
  expect(shown).toContain('Te quedan 4 de 10 invitaciones.');
  expect(shown).toContain('¿Por qué 10? Porque la confianza ya existe entre personas');
  expect(shown).toContain('La invitación cuenta cuando abre su cuenta.');
  await press('summary-open');
  expect(nav.navigate).toHaveBeenCalledWith('Invite');
  await act(async () => tree.unmount());

  // An older server: no card, a plain way to Invitar.
  api.fetchSmartAccountInvitations.mockResolvedValue(ok(null as any));
  await act(async () => { tree = renderer.create(<ConfioAddressScreen />); });
  await flush();
  expect(has('invitations-summary')).toBe(false);
  expect(text(tree)).toContain('Invita a quien confías');
});
