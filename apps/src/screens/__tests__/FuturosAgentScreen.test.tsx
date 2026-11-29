import React from 'react';
import renderer, { act } from 'react-test-renderer';
import { Alert, Platform, Text, TextInput } from 'react-native';

const mockRefetch = jest.fn().mockResolvedValue({});
const mockMutate = jest.fn();
const mockFaceSession = jest.fn();
const mockFlowStart = jest.fn();
const mockPrepareCardRule = jest.fn();
const mockNavigation = { navigate: jest.fn(), goBack: jest.fn() };
let mockRouteParams: any = {};
let mockSetup: any;
let mockWallet = { address: '0x19E7E376E7C213B7E7E7E46CC70A5DD086DAFF2A', privKeyHex: '11'.repeat(32) };
let mockFocus: (() => void) | undefined;
let mockBlur: (() => void) | undefined;
jest.mock('@apollo/client', () => ({
  gql: (parts: TemplateStringsArray, ...values: unknown[]) =>
    parts.reduce((out, part, i) => out + part + (i < values.length ? String(values[i]) : ''), ''),
  useQuery: () => ({ data: { futurosAgentSetup: mockSetup }, loading: false, error: undefined, refetch: mockRefetch }),
  useApolloClient: () => ({ mutate: (...args: any[]) => mockMutate(...args) }),
}));
jest.mock('@react-navigation/native', () => ({
  useNavigation: () => mockNavigation,
  useRoute: () => ({ params: mockRouteParams }),
  useFocusEffect: (callback: () => (() => void) | void) => {
    mockFocus = () => { const cleanup = callback(); mockBlur = cleanup || undefined; };
  },
}));
jest.mock('../../contexts/AuthContext', () => ({ useAuthReady: () => true }));
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../navigation/Header', () => ({ Header: 'Header' }));
jest.mock('../../components/common/Button', () => ({ Button: 'Button' }));
jest.mock('../../components/smartAccount/SignFlowSheet', () => ({ SignFlowSheet: 'SignFlowSheet' }));
jest.mock('../../components/smartAccount/useSignFlow', () => ({
  useSignFlow: () => ({ start: (...args: any[]) => mockFlowStart(...args), state: { phase: 'idle' } }),
}));
jest.mock('../../services/smartAccount', () => ({
  prepareSmartAccountCardRule: (...args: any[]) => mockPrepareCardRule(...args),
}));
jest.mock('../../services/faceStepUp', () => ({
  ensureFaceCheckSession: (...args: any[]) => mockFaceSession(...args),
}));
jest.mock('../../services/secureDeterministicWallet', () => ({
  getActiveEvmWallet: jest.fn(async () => mockWallet),
}));

import { FuturosAgentScreen } from '../FuturosAgentScreen';
import { getActiveEvmWallet } from '../../services/secureDeterministicWallet';

// The server's own typed data (futuros_agent/abi.py), and eth_account's signatures of it with the owner's key.
const RAW = {
  "grant": "{\"types\": {\"EIP712Domain\": [{\"name\": \"name\", \"type\": \"string\"}, {\"name\": \"version\", \"type\": \"string\"}, {\"name\": \"chainId\", \"type\": \"uint256\"}, {\"name\": \"verifyingContract\", \"type\": \"address\"}], \"Grant\": [{\"name\": \"key\", \"type\": \"address\"}, {\"name\": \"maxLeverage\", \"type\": \"uint32\"}, {\"name\": \"maxMargin\", \"type\": \"uint64\"}, {\"name\": \"assets\", \"type\": \"uint32[]\"}, {\"name\": \"nonce\", \"type\": \"uint256\"}, {\"name\": \"deadline\", \"type\": \"uint64\"}]}, \"primaryType\": \"Grant\", \"domain\": {\"name\": \"ConfioHyperAccount\", \"version\": \"1\", \"chainId\": 999, \"verifyingContract\": \"0xABaBaBaBABabABabAbAbABAbABabababaBaBABaB\"}, \"message\": {\"key\": \"0x2222222222222222222222222222222222222222\", \"maxLeverage\": 5, \"maxMargin\": 250000000, \"assets\": [0, 1, 5], \"nonce\": 170141183460469231731687303715884118073, \"deadline\": 1764400000}}",
  "revoke": "{\"types\": {\"EIP712Domain\": [{\"name\": \"name\", \"type\": \"string\"}, {\"name\": \"version\", \"type\": \"string\"}, {\"name\": \"chainId\", \"type\": \"uint256\"}, {\"name\": \"verifyingContract\", \"type\": \"address\"}], \"Revoke\": [{\"name\": \"key\", \"type\": \"address\"}, {\"name\": \"nonce\", \"type\": \"uint256\"}, {\"name\": \"deadline\", \"type\": \"uint64\"}]}, \"primaryType\": \"Revoke\", \"domain\": {\"name\": \"ConfioHyperAccount\", \"version\": \"1\", \"chainId\": 999, \"verifyingContract\": \"0xABaBaBaBABabABabAbAbABAbABabababaBaBABaB\"}, \"message\": {\"key\": \"0x2222222222222222222222222222222222222222\", \"nonce\": 7, \"deadline\": 1764400000}}",
  "close": "{\"types\": {\"EIP712Domain\": [{\"name\": \"name\", \"type\": \"string\"}, {\"name\": \"version\", \"type\": \"string\"}, {\"name\": \"chainId\", \"type\": \"uint256\"}, {\"name\": \"verifyingContract\", \"type\": \"address\"}], \"Close\": [{\"name\": \"asset\", \"type\": \"uint32\"}, {\"name\": \"limitPx\", \"type\": \"uint64\"}, {\"name\": \"sz\", \"type\": \"uint64\"}, {\"name\": \"tif\", \"type\": \"uint8\"}, {\"name\": \"cloid\", \"type\": \"uint128\"}, {\"name\": \"nonce\", \"type\": \"uint256\"}, {\"name\": \"deadline\", \"type\": \"uint64\"}]}, \"primaryType\": \"Close\", \"domain\": {\"name\": \"ConfioHyperAccount\", \"version\": \"1\", \"chainId\": 999, \"verifyingContract\": \"0xABaBaBaBABabABabAbAbABAbABabababaBaBABaB\"}, \"message\": {\"asset\": 3, \"limitPx\": 9876543210, \"sz\": 123400000, \"tif\": 3, \"cloid\": 0, \"nonce\": 1267650600228229401496703205376, \"deadline\": 1764400000}}",
  "sweep": "{\"types\": {\"EIP712Domain\": [{\"name\": \"name\", \"type\": \"string\"}, {\"name\": \"version\", \"type\": \"string\"}, {\"name\": \"chainId\", \"type\": \"uint256\"}, {\"name\": \"verifyingContract\", \"type\": \"address\"}], \"Sweep\": [{\"name\": \"nonce\", \"type\": \"uint256\"}, {\"name\": \"deadline\", \"type\": \"uint64\"}]}, \"primaryType\": \"Sweep\", \"domain\": {\"name\": \"ConfioHyperAccount\", \"version\": \"1\", \"chainId\": 999, \"verifyingContract\": \"0xABaBaBaBABabABabAbAbABAbABabababaBaBABaB\"}, \"message\": {\"nonce\": 99, \"deadline\": 1764400000}}"
};
const SIG = {
  "grant": "0x709bbfe6cac5e27c2947258949ff3179386bf30dd3fafd71ad5e4dbbd3ac1c1d3b461a6db8ed587f3450ed20fed3ca125ef31e704af7175f38185e0763dea7e41c",
  "revoke": "0x24e30e926d2fd43ee1128f4f350f3c3ed4cd9fc6dba3d8eb56c2145bf8b197c130634b2e6a95691899d26a680e0388ea3a20f365ee8b5379063bb8de671483931b",
  "close": "0xca7a7ce9d56d1bd4a942724e3d8581cd4dd2976bcc315ef8ccba6567c4ea0452213b0a7895c1b5db878979012e09c1379199209dea43b71d78e4a0c2ab15443a1b",
  "sweep": "0x563233f26d7d258c8dc749a27a7f679e804d7437541591c1f5c237431db659c76b971d05b163d5468dd08ea9803a6165e8c90728b7eacb9872890d35878ba8df1c"
};
const OWNER = '0x19e7e376e7c213b7e7e7e46cc70a5dd086daff2a';
const ACCOUNT = '0xabababababababababababababababababababab';
const BOT = '0x2222222222222222222222222222222222222222';
const OLD_BOT = '0x' + '33'.repeat(20);
const SPENDER = '0x' + '55'.repeat(20);
// The vectors' deadline is 1764400000: "now" is a day before it.
const NOW_MS = (1764400000 - 86_400) * 1000;

const ok = (fields: object) => ({ success: true, error: null, message: null, nextStep: null, ...fields });
const refused = (message: string, nextStep: string | null = null) =>
  ({ success: false, error: 'x', message, nextStep, hyperAccount: null, typedData: null });
const answer = (field: string, payload: object) => Promise.resolve({ data: { [field]: payload } });
const opName = (call: any[]) => String(call[0].mutation).match(/mutation (\w+)/)?.[1];
const ops = () => mockMutate.mock.calls.map(opName);

const button = (tree: renderer.ReactTestRenderer, title: string) =>
  tree.root.findAll((n: any) => n.type === 'Button' && n.props.title === title);
const byId = (tree: renderer.ReactTestRenderer, id: string) =>
  tree.root.findAll((n: any) => n.props?.testID === id && typeof n.props.onPress === 'function')[0];
const input = (tree: renderer.ReactTestRenderer, id: string) =>
  tree.root.findAll((n: any) => n.type === TextInput && n.props.testID === id)[0];
const copy = (tree: renderer.ReactTestRenderer) =>
  tree.root.findAllByType(Text).map((n) => n.props.children).flat(5).join(' ');
const mounted: renderer.ReactTestRenderer[] = [];
const mount = async () => {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<FuturosAgentScreen />); });
  mounted.push(tree);
  await act(async () => { mockFocus?.(); });
  return tree;
};
const press = async (node: any) => { await act(async () => { await node.props.onPress(); }); };
const lastAlert = () => (Alert.alert as jest.Mock).mock.calls.slice(-1)[0];
const pressAlert = async (text: string) => {
  const buttons = lastAlert()?.[2] as any[];
  await act(async () => { await buttons.find((b) => b.text === text).onPress(); });
};

const fillGrant = async (tree: renderer.ReactTestRenderer) => {
  await act(async () => {
    input(tree, 'futuros-leverage').props.onChangeText('5');
    input(tree, 'futuros-margin').props.onChangeText('250');
  });
  await press(byId(tree, 'futuros-markets-open'));
  for (const asset of [0, 1, 5]) await press(byId(tree, `futuros-market-${asset}`));
  await press(byId(tree, 'futuros-markets-done'));
};

describe('FuturosAgentScreen', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    jest.spyOn(Date, 'now').mockReturnValue(NOW_MS);
    jest.spyOn(Alert, 'alert').mockImplementation(() => undefined);
    Platform.OS = 'android';
    mockRouteParams = {};
    mockWallet = { address: '0x19E7E376E7C213B7E7E7E46CC70A5DD086DAFF2A', privKeyHex: '11'.repeat(32) };
    mockFaceSession.mockResolvedValue('face-1');
    mockSetup = {
      available: true, refusalCode: null, refusalMessage: null, apiKeyAddress: BOT, ownerAddress: OWNER,
      hyperAccount: ACCOUNT, spenderAddress: SPENDER, cardRule: { ruleId: 'rule-uuid', capUsd: '300', frequency: 'monthly' },
      grant: null, grantedKeys: [BOT, OLD_BOT], openRound: null,
      markets: [{ asset: 0, coin: 'BTC', maxLeverage: 40 }, { asset: 1, coin: 'ETH', maxLeverage: 25 },
        { asset: 5, coin: 'SOL', maxLeverage: 20 }],
    };
  });
  afterEach(async () => {
    // The market list renders in batches: unmounted here, nothing renders after the test.
    for (const tree of mounted.splice(0)) await act(async () => { tree.unmount(); });
    jest.restoreAllMocks();
  });

  it('shows the bot key, the owner, the Futuros account and the fee line', async () => {
    const tree = await mount();
    const text = copy(tree);
    expect(text).toContain(BOT);
    expect(text).toContain(OWNER);
    expect(text).toContain(ACCOUNT);
    expect(text).toContain('Tu bot opera futuros con tu dinero, dentro de los límites que firmas aquí.');
    expect(text).toContain('0,9 % al salir y al volver');
    expect(text).toContain('Hoy: hasta US$300.00 cada 28 días');
  });

  it('starts the bot limits from the live Grant, leverage 5 when there is none', async () => {
    let tree = await mount();
    expect(input(tree, 'futuros-leverage').props.value).toBe('5');
    mockSetup.grant = { key: BOT, maxLeverage: 10, maxMarginUsd: '75.5', assets: [1] };
    tree = await mount();
    expect(input(tree, 'futuros-leverage').props.value).toBe('10');
    expect(input(tree, 'futuros-margin').props.value).toBe('75.5');
    expect(copy(tree)).toContain('ETH');
  });

  it('is Android only', async () => {
    Platform.OS = 'ios';
    const tree = await mount();
    expect(copy(tree)).toContain('disponible en Android');
    expect(button(tree, 'Firmar límites del bot')).toHaveLength(0);
  });

  it('signs the cap as a Card rule paying the Futuros spender, with Face, updating the live rule', async () => {
    const tree = await mount();
    await act(async () => { input(tree, 'futuros-cap-input').props.onChangeText('500'); });
    await press(button(tree, 'Firmar con Confío Face')[0]);
    expect(mockFlowStart).toHaveBeenCalledTimes(1);
    const request = mockFlowStart.mock.calls[0][0];
    expect(request.faceStepUp).toBe(true);
    request.prepare(0);
    expect(mockPrepareCardRule).toHaveBeenCalledWith({
      ruleId: 'rule-uuid', spender: SPENDER, amountUsd: '500.00', frequency: 'monthly',
    });
  });

  it('Límites del bot: prepare, sign with the personal key, a fresh Face check, then submit', async () => {
    mockMutate
      .mockImplementationOnce(() => answer('prepareFuturosAgentGrant', ok({ grantId: 'g-1', hyperAccount: ACCOUNT, typedData: RAW.grant })))
      .mockImplementationOnce(() => answer('submitFuturosAgentGrant', ok({ hyperAccount: ACCOUNT })));
    const tree = await mount();
    await fillGrant(tree);
    await press(button(tree, 'Firmar límites del bot')[0]);
    expect(ops()).toEqual(['PrepareFuturosAgentGrant', 'SubmitFuturosAgentGrant']);
    expect(mockMutate.mock.calls[0][0].variables).toEqual({ maxLeverage: 5, maxMarginUsd: '250.00', assets: [0, 1, 5] });
    expect(getActiveEvmWallet).toHaveBeenCalledWith({ type: 'personal', index: 0 });
    expect(mockFaceSession).toHaveBeenCalledWith('agent_api_key');
    expect(mockMutate.mock.calls[1][0].variables).toEqual({ grantId: 'g-1', signature: SIG.grant, faceSessionId: 'face-1' });
    expect(lastAlert()[1]).toContain('Listo: tu bot ya puede operar dentro de estos límites.');
    expect(mockRefetch).toHaveBeenCalled();
  });

  it('never signs limits other than the ones chosen', async () => {
    mockMutate.mockImplementationOnce(() => answer('prepareFuturosAgentGrant', ok({ grantId: 'g-1', hyperAccount: ACCOUNT, typedData: RAW.grant })));
    const tree = await mount();
    await fillGrant(tree);
    await act(async () => { input(tree, 'futuros-leverage').props.onChangeText('6'); });
    await press(button(tree, 'Firmar límites del bot')[0]);
    expect(ops()).toEqual(['PrepareFuturosAgentGrant']);
    expect(mockFaceSession).not.toHaveBeenCalled();
    expect(lastAlert()[1]).toContain('no lo firmamos');
  });

  it('never signs for another account than the one shown, nor with a wallet that is not the owner', async () => {
    mockMutate.mockImplementation(() => answer('prepareFuturosAgentGrant', ok({ grantId: 'g-1', hyperAccount: '0x' + 'cd'.repeat(20), typedData: RAW.grant })));
    let tree = await mount();
    await fillGrant(tree);
    await press(button(tree, 'Firmar límites del bot')[0]);
    expect(mockFaceSession).not.toHaveBeenCalled();
    expect(lastAlert()[1]).toContain('no lo firmamos');

    mockMutate.mockReset();
    mockMutate.mockImplementation(() => answer('prepareFuturosAgentGrant', ok({ grantId: 'g-1', hyperAccount: ACCOUNT, typedData: RAW.grant })));
    mockWallet = { address: '0x' + '99'.repeat(20), privKeyHex: '22'.repeat(32) };
    tree = await mount();
    await fillGrant(tree);
    await press(button(tree, 'Firmar límites del bot')[0]);
    expect(ops()).toEqual(['PrepareFuturosAgentGrant']);
    expect(mockFaceSession).not.toHaveBeenCalled();
  });

  it('a cancelled Face check sends nothing', async () => {
    mockFaceSession.mockResolvedValue(null);
    mockMutate.mockImplementationOnce(() => answer('prepareFuturosAgentGrant', ok({ grantId: 'g-1', hyperAccount: ACCOUNT, typedData: RAW.grant })));
    const tree = await mount();
    await fillGrant(tree);
    await press(button(tree, 'Firmar límites del bot')[0]);
    expect(ops()).toEqual(['PrepareFuturosAgentGrant']);
    expect(Alert.alert).not.toHaveBeenCalled();
  });

  it('a screen left during the Face check sends nothing, and says so', async () => {
    mockFaceSession.mockImplementation(async () => { mockBlur?.(); return 'face-1'; });
    mockMutate.mockImplementationOnce(() => answer('prepareFuturosAgentGrant', ok({ grantId: 'g-1', hyperAccount: ACCOUNT, typedData: RAW.grant })));
    const tree = await mount();
    await fillGrant(tree);
    await press(button(tree, 'Firmar límites del bot')[0]);
    expect(ops()).toEqual(['PrepareFuturosAgentGrant']);
    expect(lastAlert()[1]).toContain('No se envió');
  });

  it('a granted market no longer listed is never signed again unseen', async () => {
    mockSetup.grant = { key: BOT, maxLeverage: 5, maxMarginUsd: '250', assets: [0, 1, 5, 77] };
    mockMutate.mockImplementationOnce(() => answer('prepareFuturosAgentGrant', refused('No.')));
    const tree = await mount();
    await press(button(tree, 'Firmar límites del bot')[0]);
    expect(mockMutate.mock.calls[0][0].variables.assets).toEqual([0, 1, 5]);
  });

  it('at most 64 markets', async () => {
    mockSetup.markets = Array.from({ length: 70 }, (_, i) => ({ asset: i, coin: `C${i}`, maxLeverage: 10 }));
    mockSetup.grant = { key: BOT, maxLeverage: 5, maxMarginUsd: '10', assets: Array.from({ length: 64 }, (_, i) => i) };
    const tree = await mount();
    await press(byId(tree, 'futuros-markets-open'));
    await act(async () => { input(tree, 'futuros-markets-search').props.onChangeText('c65'); });
    await press(byId(tree, 'futuros-market-65'));
    expect(lastAlert()[1]).toBe('Puedes elegir hasta 64 mercados.');
  });

  it('offers only what the server takes in the round\'s state', async () => {
    mockSetup.openRound = JSON.stringify({ state: 'bridging', asset: 3 });
    let tree = await mount();
    expect(button(tree, 'Cerrar ahora')).toHaveLength(0);
    expect(button(tree, 'Traer el dinero')).toHaveLength(0);
    mockSetup.openRound = JSON.stringify({ state: 'open', asset: 3 });
    tree = await mount();
    expect(button(tree, 'Cerrar ahora')).toHaveLength(1);
    expect(button(tree, 'Traer el dinero')).toHaveLength(0);
    mockSetup.openRound = JSON.stringify({ state: 'unfilled', asset: 3 });
    tree = await mount();
    expect(button(tree, 'Cerrar ahora')).toHaveLength(0);
    expect(button(tree, 'Traer el dinero')).toHaveLength(1);    for (const [state, error_code, shown] of [['attention', 'sweep_stuck', 1], ['attention', 'sweep_needs_signature', 1],
      ['attention', 'pull_failed', 0], ['funded', null, 0]] as const) {
      mockSetup.openRound = JSON.stringify({ state, error_code, asset: 3 });
      tree = await mount();
      expect(button(tree, 'Traer el dinero')).toHaveLength(shown);
    }
  });

  it('only the key being revoked shows as busy', async () => {
    let release!: (v: unknown) => void;
    mockMutate.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const tree = await mount();
    await press(button(tree, 'Quitar acceso')[1]);
    await act(async () => { (lastAlert()[2] as any[]).find((b) => b.text === 'Quitar acceso').onPress(); });
    expect(button(tree, 'Quitar acceso').map((b) => b.props.loading)).toEqual([false, true]);
    await act(async () => { release({ data: { prepareFuturosAgentRevoke: refused('No.') } }); });
  });

  it("shows the server's Spanish message as is", async () => {
    mockMutate.mockImplementationOnce(() => answer('prepareFuturosAgentGrant', refused('Primero firma tu límite de Futuros en la app, con Confío Face.')));
    const tree = await mount();
    await fillGrant(tree);
    await press(button(tree, 'Firmar límites del bot')[0]);
    expect(lastAlert()[1]).toBe('Primero firma tu límite de Futuros en la app, con Confío Face.');
  });

  it('checks the form before asking the server', async () => {
    const tree = await mount();
    await act(async () => { input(tree, 'futuros-leverage').props.onChangeText('80'); });
    await press(button(tree, 'Firmar límites del bot')[0]);
    expect(lastAlert()[1]).toBe('El apalancamiento va de 1 a 50.');
    expect(mockMutate).not.toHaveBeenCalled();
  });

  it('Quitar acceso del bot: confirm, sign the Revoke, submit without Face', async () => {
    mockMutate
      .mockImplementationOnce(() => answer('prepareFuturosAgentRevoke', ok({ revokeId: 'r-1', hyperAccount: ACCOUNT, typedData: RAW.revoke })))
      .mockImplementationOnce(() => answer('submitFuturosAgentRevoke', ok({ hyperAccount: ACCOUNT })));
    const tree = await mount();
    await press(button(tree, 'Quitar acceso')[0]);
    expect(lastAlert()[0]).toBe('Quitar acceso del bot');
    await pressAlert('Quitar acceso');
    expect(ops()).toEqual(['PrepareFuturosAgentRevoke', 'SubmitFuturosAgentRevoke']);
    expect(mockMutate.mock.calls[0][0].variables).toEqual({ key: BOT });
    expect(mockMutate.mock.calls[1][0].variables).toEqual({ revokeId: 'r-1', signature: SIG.revoke });
    expect(mockFaceSession).not.toHaveBeenCalled();
  });

  it("opened from the key screen after a key change: offers taking that key's access away", async () => {
    mockRouteParams = { revokeKey: OLD_BOT.toUpperCase().replace('0X', '0x') };
    await mount();
    expect(lastAlert()[0]).toBe('Quitar acceso del bot');
    expect(lastAlert()[1]).toContain(OLD_BOT.slice(0, 8));
  });

  it('a live round: Cerrar ahora signs the one Close and submits its message', async () => {
    mockSetup.openRound = JSON.stringify({ id: 'x', state: 'open', asset: 3, margin_usd: '100' });
    mockSetup.markets.push({ asset: 3, coin: 'DOGE', maxLeverage: 10 });
    mockMutate
      .mockImplementationOnce(() => answer('prepareFuturosAgentOwnerAction', ok({ hyperAccount: ACCOUNT, typedData: RAW.close })))
      .mockImplementationOnce(() => answer('submitFuturosAgentOwnerAction', ok({ hyperAccount: ACCOUNT })));
    const tree = await mount();
    expect(copy(tree)).toContain('DOGE');
    await press(button(tree, 'Cerrar ahora')[0]);
    await pressAlert('Cerrar ahora');
    expect(ops()).toEqual(['PrepareFuturosAgentOwnerAction', 'SubmitFuturosAgentOwnerAction']);
    const vars = mockMutate.mock.calls[1][0].variables;
    expect(vars.action).toBe('close');
    expect(vars.signatures).toEqual([SIG.close]);
    expect(JSON.parse(vars.messages)).toEqual({
      asset: 3, limitPx: 9876543210, sz: 123400000, tif: 3, cloid: 0, nonce: '1267650600228229401496703205376', deadline: 1764400000,
    });
  });

  it('Traer el dinero signs every Sweep and submits them in order', async () => {
    mockSetup.openRound = JSON.stringify({ id: 'x', state: 'unfilled', asset: 3 });
    const sweeps = `[${RAW.sweep}, ${RAW.sweep.replace('"nonce": 99', '"nonce": 100')}]`;
    mockMutate
      .mockImplementationOnce(() => answer('prepareFuturosAgentOwnerAction', ok({ hyperAccount: ACCOUNT, typedData: sweeps })))
      .mockImplementationOnce(() => answer('submitFuturosAgentOwnerAction', ok({ hyperAccount: ACCOUNT })));
    const tree = await mount();
    await press(button(tree, 'Traer el dinero')[0]);
    const vars = mockMutate.mock.calls[1][0].variables;
    expect(vars.action).toBe('sweep');
    expect(JSON.parse(vars.messages)).toEqual([{ nonce: 99, deadline: 1764400000 }, { nonce: 100, deadline: 1764400000 }]);
    expect(vars.signatures).toHaveLength(2);
    expect(vars.signatures[0]).toBe(SIG.sweep);
    expect(vars.signatures[1]).not.toBe(SIG.sweep);
  });

  it("a Close that is not of the live round's market is never signed", async () => {
    mockSetup.openRound = JSON.stringify({ state: 'open', asset: 4 });
    mockMutate.mockImplementationOnce(() => answer('prepareFuturosAgentOwnerAction', ok({ hyperAccount: ACCOUNT, typedData: RAW.close })));
    const tree = await mount();
    await press(button(tree, 'Cerrar ahora')[0]);
    await pressAlert('Cerrar ahora');
    expect(ops()).toEqual(['PrepareFuturosAgentOwnerAction']);
    expect(lastAlert()[1]).toContain('no lo firmamos');
  });

  it('with the key gone: no limits to sign, but a granted key can still be taken away', async () => {
    mockSetup = { ...mockSetup, available: false, refusalCode: 'no_key', refusalMessage: 'Registra primero la clave de tu bot.',
      apiKeyAddress: null, markets: [], grantedKeys: [OLD_BOT] };
    const tree = await mount();
    expect(copy(tree)).toContain('Registra primero la clave de tu bot.');
    expect(button(tree, 'Firmar límites del bot')).toHaveLength(0);
    expect(button(tree, 'Firmar con Confío Face')).toHaveLength(0);
    expect(button(tree, 'Quitar acceso')).toHaveLength(1);
  });

  it('one signing at a time', async () => {
    let release!: (v: unknown) => void;
    mockMutate.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const tree = await mount();
    await fillGrant(tree);
    const sign = button(tree, 'Firmar límites del bot')[0];
    await act(async () => { sign.props.onPress(); sign.props.onPress(); });
    await act(async () => { release({ data: { prepareFuturosAgentGrant: refused('No.') } }); });
    expect(mockMutate).toHaveBeenCalledTimes(1);
  });
});
