// A bank withdrawal made in the conversation, with the withdrawal screen's own checks and money code.
import React from 'react';
import { Text as RNText, TextInput as RNTextInput } from 'react-native';
import renderer, { act } from 'react-test-renderer';

const mockNavigate = jest.fn();
const mockCreate = jest.fn();
const mockFund = jest.fn();
const mockResume = jest.fn();
const mockAuth = jest.fn(async () => true);
let mockKept: any;
let mockKeptNow: any;
const mockRefetchKept = jest.fn(async () => ({ data: { assistantWithdrawal: mockKeptNow ?? mockKept } }));
const mockRefetchAccounts = jest.fn(async () => ({ data: { userBankAccounts: [] as any[] } }));
let mockAvailability: any;
let mockIdentity = true;
let mockAddress: any;
let mockAccounts: any[];
let mockPortfolio: any;
let mockActive: any;
let mockReplaced = false;
let mockParams: any;

jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../components/common/AppText', () => {
  const { Text, TextInput } = require('react-native');
  return { Text, TextInput };
});
jest.mock('../../components/AddPayoutMethodModal', () => ({ AddPayoutMethodModal: 'AddPayoutMethodModal' }));
jest.mock('../../apollo/mutations', () => ({ selectCreateRampOrderMutation: () => 'createOrder' }));
jest.mock('../../apollo/queries', () => ({
  GET_ME: 'me', GET_MY_IDENTITY_STATUS: 'identity', GET_MY_PERSONAL_KYC_STATUS: 'kyc', GET_MY_RAMP_ADDRESS: 'address',
  GET_RAMP_AVAILABILITY: 'availability', GET_RAMP_TEST_IDENTITY: 'testIdentity', GET_USER_BANK_ACCOUNTS: 'accounts',
}));
jest.mock('@apollo/client', () => ({
  gql: (strings: TemplateStringsArray) => (strings[0].includes('assistantWithdrawal') ? 'kept' : 'params'),
  useMutation: () => [(...a: unknown[]) => mockCreate(...a)],
  useQuery: (query: string) => ({
    loading: false,
    refetch: query === 'kept' ? () => mockRefetchKept() : query === 'accounts' ? () => mockRefetchAccounts() : async () => ({ data: {} }),
    data: query === 'availability' ? { rampAvailability: mockAvailability }
      : query === 'address' ? { myRampAddress: mockAddress }
      : query === 'accounts' ? { userBankAccounts: mockAccounts }
      : query === 'params' ? mockParams
      : query === 'kept' ? (mockKept ? { assistantWithdrawal: mockKept } : undefined) : {},
  }),
}));
jest.mock('../../config/env', () => ({ isKoyweRoutingEnabledForCountry: (c: string | null) => !!c && c !== 'VE' }));
jest.mock('../../contexts/AccountContext', () => ({ useAccount: () => ({ activeAccount: mockActive }) }));
jest.mock('../../hooks/useKoyweReplaced', () => ({ useKoyweReplaced: () => ({ topUp: false, withdraw: mockReplaced }) }));
jest.mock('../../hooks/useRampCountry', () => ({ useRampCountry: () => ({ countryCode: 'AR', loading: false }) }));
jest.mock('../../hooks/useSavingsPortfolio', () => ({ useSavingsPortfolio: () => mockPortfolio }));
jest.mock('../../hooks/useSavingsResume', () => ({ useSavingsResume: () => ({ mintingSavings: false }) }));
jest.mock('../../hooks/useRampQuoteFlow', () => ({
  useRampQuoteFlow: ({ amount }: { amount: string }) => ({
    parsedAmount: Number(amount) || 0, amountReady: Number(amount) > 0, quoteLoading: false, quoteError: null,
    quote: Number(amount) > 0 ? { amountOut: '15000', feeAmount: '100', networkFeeAmount: '0', feeCurrency: 'ARS', confioFeeAmount: '0.09', confioFeeBps: 90 } : null,
  }),
  validateRampContinue: ({ amountReady, amountError }: any) => (!amountReady ? 'Monto inválido' : amountError || ''),
}));
jest.mock('../../navigation/RootNavigation', () => ({
  navigationRef: { isReady: () => true, navigate: (...a: unknown[]) => mockNavigate(...a) },
}));
jest.mock('../../services/faceStepUp', () => {
  class FaceCheckError extends Error {}
  return { FaceCheckError, isFaceStepUpRequired: () => false, withFaceStepUp: async (_p: string, run: () => Promise<unknown>) => run() };
});
jest.mock('../../services/savingsLegC', () => ({ resumeSavingsMints: (...a: unknown[]) => mockResume(...a) }));
jest.mock('../../services/koyweOffRampService', () => ({ tryFundKoyweSavingsOffRampInBackground: (...a: unknown[]) => mockFund(...a) }));
jest.mock('../../utils/koyweTestIdentity', () => ({ hasKoyweTestIdentity: () => false }));
jest.mock('../../utils/numberLocale', () => ({
  sanitizeAmountInput: (value: string) => value, normalizeAmountInput: (value: string) => value,
  getSeparators: () => ({ decimal: '.' }), formatPercent: (value: number) => String(value),
}));
jest.mock('../../utils/rampErrors', () => ({ getFriendlyRampError: (message?: string) => message || 'No se pudo crear la orden.' }));
jest.mock('../../utils/rampFlow', () => ({ requestRampCriticalAuth: (...a: unknown[]) => mockAuth(...(a as [])) }));
jest.mock('../../utils/rampFormat', () => ({ USD_UNIT: 'US$', formatRampMoney: (value: string, unit: string) => `${unit} ${value}` }));
jest.mock('../../utils/rampIdentity', () => ({ hasRampIdentity: () => mockIdentity, needsCountryDocument: () => false }));
jest.mock('../AddressForm', () => ({ AddressForm: 'AddressForm' }));
jest.mock('../WithdrawOrderCard', () => ({ WithdrawOrderCard: 'WithdrawOrderCard' }));

import { WithdrawForm } from '../WithdrawForm';

const texts = (tree: renderer.ReactTestRenderer) =>
  tree.root.findAllByType(RNText).map((n) => [n.props.children].flat(Infinity).join('')).join(' | ');
const press = async (tree: renderer.ReactTestRenderer, label: string) => {
  const node = tree.root.findAll((n) => n.props.accessibilityLabel === label && typeof n.props.onPress === 'function')[0];
  if (!node) throw new Error(`no button ${label}; ${texts(tree)}`);
  await act(async () => { await node.props.onPress(); });
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
};
const type = async (tree: renderer.ReactTestRenderer, value: string) => {
  await act(async () => { tree.root.findByType(RNTextInput).props.onChangeText(value); });
};
const cards = (tree: renderer.ReactTestRenderer) => tree.root.findAll((n) => (n.type as any) === 'WithdrawOrderCard');
async function mount(props: Partial<React.ComponentProps<typeof WithdrawForm>> = {}) {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<WithdrawForm messageId="77" label="Retirar a mi banco" {...props} />); });
  return tree;
}
const saved = (id: string, method = 'm-1', extra = {}) => ({
  id, accountHolderName: 'Ana', summaryText: `CBU ${id}`, isDefault: false, rampPaymentMethod: { id: method }, ...extra,
});

beforeEach(() => {
  jest.clearAllMocks();
  mockKept = { status: 'none' };
  mockKeptNow = null;
  mockIdentity = true;
  mockReplaced = false;
  mockAddress = { isComplete: true };
  mockAccounts = [saved('b1'), saved('b2', 'm-1', { isDefault: true }), saved('other', 'm-9')];
  mockPortfolio = { savings: { balanceUsd: 40 }, cusdBalanceUsd: 10, usdtBalanceUsd: 0, loading: false, refetch: jest.fn() };
  mockActive = { id: 'personal_0', type: 'personal' };
  mockParams = { cusdPlusConvertParams: { vaultAddress: '0xV', cusdAddress: '0xC' } };
  mockAvailability = {
    countryCode: 'AR', fiatCurrency: 'ARS', offRampEnabled: true,
    offRampMethods: [{ code: 'WIREAR', paymentMethodId: 'm-1', displayName: 'Transferencia', offRampMinAmount: '5', offRampMaxAmount: '1000' }],
  };
  mockCreate.mockResolvedValue({ data: { createRampOrder: {
    success: true, orderId: 'o-1', nextStep: 'WAIT_FOR_USDC_TRANSFER', amountOut: '15000', paymentDetails: '{"depositAddress":"0xD"}',
  } } });
  mockFund.mockResolvedValue({ status: 'submitted' });
});

it('approves, orders and sends one same amount, to the account chosen', async () => {
  const tree = await mount();
  await type(tree, '10.5');
  expect(texts(tree)).toContain('Comisión de Confío');
  await press(tree, 'Transferencia, CBU b1');
  await press(tree, 'Retirar');
  expect((mockAuth.mock.calls[0] as any)[0]).toMatchObject({ amount: 10.5, actionLabel: 'retiro' });
  expect(mockCreate.mock.calls[0][0].variables).toEqual({
    direction: 'OFF_RAMP', amount: '10.5', countryCode: 'AR', fiatCurrency: 'ARS', paymentMethodCode: 'WIREAR',
    bankInfoId: 'b1', destination: 'cusd_plus',
  });
  expect(mockFund).toHaveBeenCalledTimes(1);
  expect(mockFund.mock.calls[0][0]).toMatchObject({ amountMicros: 10_500_000n, vaultAddress: '0xV', cusdAddress: '0xC', walletContext: { type: 'personal', index: 0 } });
  expect(cards(tree)[0].props.order).toMatchObject({ orderId: 'o-1', sent: true, warning: null, destination: 'CBU b1' });
});

it('the default account is the one chosen, and one of another method is not offered', async () => {
  const tree = await mount();
  expect(texts(tree)).not.toContain('CBU other');
  await type(tree, '10');
  await press(tree, 'Retirar');
  expect(mockCreate.mock.calls[0][0].variables.bankInfoId).toBe('b2');
});

it('an outcome nobody knows leaves its order with the warning, and no second try', async () => {
  mockFund.mockResolvedValue({ status: 'unknown' });
  const tree = await mount();
  await type(tree, '10');
  await press(tree, 'Retirar');
  expect(cards(tree)[0].props.order.sent).toBe(false);
  expect(cards(tree)[0].props.order.warning).toContain('Es posible que ya se haya enviado');
  expect(tree.root.findAllByType(RNTextInput)).toHaveLength(0);
});

it('a message that already has its withdrawal shows it, never the form', async () => {
  mockKept = { status: 'order', orderId: 'o-9', countryCode: 'AR', fiatCurrency: 'ARS', fiatAmount: '900' };
  const tree = await mount();
  expect(cards(tree)[0].props.order).toMatchObject({ orderId: 'o-9', amountOut: '900' });
  expect(tree.root.findAllByType(RNTextInput)).toHaveLength(0);
});

it('asks the server again right before: a withdrawal made elsewhere stops this one', async () => {
  const tree = await mount();
  await type(tree, '10');
  mockKeptNow = { status: 'order', orderId: 'o-2' };
  await press(tree, 'Retirar');
  expect(mockAuth).not.toHaveBeenCalled();
  expect(mockCreate).not.toHaveBeenCalled();
});

it('one made elsewhere while the person was approving stops it too', async () => {
  const tree = await mount();
  await type(tree, '10');
  mockAuth.mockImplementationOnce(async () => { mockKeptNow = { status: 'creating' }; return true; });
  await press(tree, 'Retirar');
  expect(mockAuth).toHaveBeenCalledTimes(1);
  expect(mockCreate).not.toHaveBeenCalled();
});

it('two forms never make two at once', async () => {
  let finish!: (value: unknown) => void;
  mockCreate.mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
  const first = await mount();
  const second = await mount({ messageId: '78' });
  await type(first, '10');
  await type(second, '10');
  const button = first.root.findAll((n) => n.props.accessibilityLabel === 'Retirar' && typeof n.props.onPress === 'function')[0];
  await act(async () => { button.props.onPress(); await new Promise((resolve) => setTimeout(resolve, 0)); });
  await press(second, 'Retirar');
  expect(texts(second)).toContain('Ya hay un retiro creándose');
  expect(mockCreate).toHaveBeenCalledTimes(1);
  await act(async () => { finish({ data: { createRampOrder: { success: false, error: 'no' } } }); await new Promise((resolve) => setTimeout(resolve, 0)); });
  // Refused: the next one may be tried.
  await press(second, 'Retirar');
  expect(mockCreate).toHaveBeenCalledTimes(2);
});

it('one still being created is said so, never the form', async () => {
  mockKept = { status: 'creating' };
  const tree = await mount();
  expect(texts(tree)).toContain('se está creando');
  expect(tree.root.findAllByType(RNTextInput)).toHaveLength(0);
  await act(async () => tree.unmount());
});

it('a stopped conversion is started again', async () => {
  mockPortfolio = { ...mockPortfolio, usdtBalanceUsd: 20 };
  const tree = await mount();
  await type(tree, '10');
  await press(tree, 'Retirar');
  expect(mockResume).toHaveBeenCalledWith('0xV', '0xC');
});

it('a lost answer sends no money and looks for the order it may have made', async () => {
  mockCreate.mockRejectedValue(new Error('network'));
  const tree = await mount();
  await type(tree, '10');
  await press(tree, 'Retirar');
  expect(mockFund).not.toHaveBeenCalled();
  expect(mockRefetchKept).toHaveBeenCalledTimes(3);
  expect(texts(tree)).toContain('network');
});

it('stops before any order when something is missing', async () => {
  const cases: Array<[string, () => void, string, string]> = [
    ['no amount', () => {}, '', 'Monto inválido'],
    ['over the balance', () => {}, '60', 'Tu saldo disponible es US$ 50.'],
    ['under the minimum', () => {}, '2', 'El mínimo por operación es US$ 5.'],
    ['no account', () => { mockAccounts = []; }, '10', 'Agrega la cuenta o billetera'],
    ['identity', () => { mockIdentity = false; }, '10', 'validar tu identidad'],
    ['still converting', () => { mockPortfolio = { ...mockPortfolio, usdtBalanceUsd: 20 }; }, '10', 'preparar tus dólares'],
    ['balance not loaded', () => { mockPortfolio = { ...mockPortfolio, loading: true }; }, '10', 'cargando tu saldo'],
    ['no contracts yet', () => { mockParams = undefined; }, '10', 'preparando tu retiro'],
  ];
  for (const [name, arrange, amount, said] of cases) {
    arrange();
    const tree = await mount();
    if (amount) await type(tree, amount);
    await press(tree, 'Retirar');
    expect([name, texts(tree)]).toEqual([name, expect.stringContaining(said)]);
    mockAccounts = [saved('b1')];
    mockIdentity = true;
    mockPortfolio = { ...mockPortfolio, usdtBalanceUsd: 0, loading: false };
    mockParams = { cusdPlusConvertParams: { vaultAddress: '0xV', cusdAddress: '0xC' } };
  }
  expect(mockCreate).not.toHaveBeenCalled();
});

it('a missing address is filled in right there', async () => {
  mockAddress = { isComplete: false };
  const tree = await mount();
  await type(tree, '10');
  await press(tree, 'Retirar');
  expect(tree.root.findAll((n) => (n.type as any) === 'AddressForm')).toHaveLength(1);
  expect(mockCreate).not.toHaveBeenCalled();
});

it('an account added over the chat is the one chosen', async () => {
  const tree = await mount();
  await press(tree, 'Agregar cuenta');
  const modal = tree.root.findAll((n) => (n.type as any) === 'AddPayoutMethodModal')[0];
  expect(modal.props.allowedPaymentMethodIds).toEqual(['m-1']);
  mockAccounts = [...mockAccounts, saved('new')];
  mockRefetchAccounts.mockResolvedValue({ data: { userBankAccounts: mockAccounts } });
  await act(async () => { modal.props.onSuccess(); await new Promise((resolve) => setTimeout(resolve, 0)); });
  await type(tree, '10');
  await press(tree, 'Retirar');
  expect(mockCreate.mock.calls[0][0].variables.bankInfoId).toBe('new');
});

it('"Todo" writes the exact balance, floored', async () => {
  mockPortfolio = { ...mockPortfolio, savings: { balanceUsd: 40.1234567 }, cusdBalanceUsd: 0 };
  const tree = await mount();
  await press(tree, 'Retirar todo lo disponible');
  expect(tree.root.findByType(RNTextInput).props.value).toBe('40.123456');
});

it('in the floating chat it hands over to the screen with the amount', async () => {
  const leave = jest.fn();
  const tree = await mount({ onLeaveBox: leave });
  await type(tree, '10');
  await press(tree, 'Continuar en Retirar');
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 300)); });
  expect(leave).toHaveBeenCalled();
  expect(mockNavigate).toHaveBeenCalledWith('Sell', { destination: 'cusd_plus', amount: '10' });
  expect(mockCreate).not.toHaveBeenCalled();
});

it('says so when it cannot be used here', async () => {
  mockActive = { type: 'business' };
  expect(texts(await mount())).toContain('cambia a tu cuenta personal');
  mockActive = { type: 'personal' };
  mockKept = { status: 'expired' };
  expect(texts(await mount())).toContain('venció');
  mockKept = { status: 'none' };
  mockReplaced = true;
  expect(texts(await mount())).toContain('Ábrelo en su pantalla');
});
