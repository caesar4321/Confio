import React from 'react';
import renderer, { act } from 'react-test-renderer';
import { Alert, Platform, Text, TextInput } from 'react-native';

const mockRefetch = jest.fn().mockResolvedValue({});
const mockMutate = jest.fn();
const mockFaceSession = jest.fn();
const mockNavigation = { navigate: jest.fn(), goBack: jest.fn() };
let mockStatus: any;
let mockOwner: string | null = '0x' + 'a'.repeat(40);
let mockAnchors: any = undefined; // overrides the anchors query result when set
let mockStatusQuery: any = undefined; // overrides the status query result when set
let mockAuthReady = true;
let mockFuturos: any = null; // futurosAgentSetup
const mockRefetchFuturos = jest.fn().mockResolvedValue({});
const mockRefetchAnchors = jest.fn().mockResolvedValue({});
let mockFocus: (() => (() => void) | void) | undefined;
// The focus callback's cleanup, run as a blur.
let mockBlur: (() => void) | undefined;
jest.mock('@apollo/client', () => ({
  gql: (parts: TemplateStringsArray) => parts.join(''),
  useQuery: (query: string, options?: { skip?: boolean }) => (String(query).includes('futurosAgentSetup')
    ? (options?.skip ? { data: undefined, refetch: mockRefetchFuturos }
      : { data: { futurosAgentSetup: mockFuturos }, refetch: mockRefetchFuturos })
    : options?.skip
    ? { data: undefined, loading: false, error: undefined, refetch: String(query) === 'anchors' ? mockRefetchAnchors : mockRefetch }
    : String(query) === 'anchors'
    ? (mockAnchors ?? { data: { myWalletAnchors: mockOwner ? { bscAddress: mockOwner } : null }, refetch: mockRefetchAnchors })
    : (mockStatusQuery ?? { data: { agentApiKey: mockStatus }, loading: false, error: undefined, refetch: mockRefetch })),
  useApolloClient: () => ({ mutate: (...args: any[]) => mockMutate(...args) }),
}));
jest.mock('../../apollo/queries', () => ({ GET_MY_WALLET_ANCHORS: 'anchors' }));
jest.mock('@react-navigation/native', () => ({
  useNavigation: () => mockNavigation,
  useFocusEffect: (callback: () => (() => void) | void) => {
    mockFocus = () => { const cleanup = callback(); mockBlur = cleanup || undefined; return cleanup; };
  },
}));
jest.mock('../../contexts/AuthContext', () => ({ useAuthReady: () => mockAuthReady }));
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('@react-native-clipboard/clipboard', () => ({ setString: jest.fn(), getString: jest.fn() }));
jest.mock('../../navigation/Header', () => ({ Header: 'Header' }));
jest.mock('../../components/common/Button', () => ({ Button: 'Button' }));
jest.mock('../../services/appUpdate', () => ({ openAppStore: jest.fn().mockResolvedValue(undefined) }));
jest.mock('../../services/faceStepUp', () => ({
  ensureFaceCheckSession: (...args: any[]) => mockFaceSession(...args),
  isFaceStepUpRequired: (step?: string | null) => step === 'face_check',
}));

import { AgentApiKeyScreen, resultMessage } from '../AgentApiKeyScreen';
import { cleanRegistration } from '../../services/agentApiKey';

const BOT = '0x' + 'b'.repeat(40);
const SIG = '0x' + 'c'.repeat(130);
const button = (tree: renderer.ReactTestRenderer, title: string) =>
  tree.root.findAll((n: any) => n.type === 'Button' && n.props.title === title)[0];
const copy = (tree: renderer.ReactTestRenderer) =>
  tree.root.findAllByType(Text).map((n) => n.props.children).flat().join(' ');
const input = (tree: renderer.ReactTestRenderer, id: string) =>
  tree.root.findAll((n: any) => n.type === TextInput && n.props.testID === id)[0];
const fill = async (tree: renderer.ReactTestRenderer) => {
  await act(async () => {
    input(tree, 'agent-key-address').props.onChangeText(`  ${BOT} `);
    input(tree, 'agent-key-signature').props.onChangeText(SIG);
    input(tree, 'agent-key-signed-at').props.onChangeText('1764370000');
  });
};
const mount = async () => {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<AgentApiKeyScreen />); });
  await act(async () => { mockFocus?.(); });
  return tree;
};

describe('AgentApiKeyScreen', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockOwner = '0x' + 'a'.repeat(40);
    mockAnchors = undefined;
    mockStatusQuery = undefined;
    mockAuthReady = true;
    mockStatus = { hasKey: false, canRegister: true, docsUrl: 'https://confio.lat/api/agent/v1/' };
    jest.spyOn(Alert, 'alert').mockImplementation(() => undefined);
  });

  it('shows the server message, never its error code', () => {
    expect(resultMessage({ success: false, error: 'bad_registration', message: 'La firma no es válida.' })).toBe('La firma no es válida.');
    expect(resultMessage({ success: false, error: 'no_key' })).not.toContain('no_key');
  });

  it('an empty value spends no Face check', async () => {
    expect(cleanRegistration({ address: BOT, signature: ' ', signedAt: '1' })).toBeNull();
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(mockFaceSession).not.toHaveBeenCalled();
    expect(Alert.alert).toHaveBeenCalledWith('Clave de API', 'Pega la dirección de tu bot, la firma y signedAt.');
    await act(async () => { tree.unmount(); });
  });

  it('shows the wallet the bot signs for, then registers the pasted values after Face', async () => {
    const Clipboard = require('@react-native-clipboard/clipboard');
    mockFaceSession.mockResolvedValueOnce('sess-1');
    mockMutate.mockResolvedValueOnce({ data: { registerAgentApiKey: { success: true, address: BOT } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    expect(copy(tree)).toContain(mockOwner);
    const copyOwner = tree.root.findAll((n: any) => n.props.testID === 'agent-key-copy-owner' && n.props.onPress)[0];
    await act(async () => { copyOwner.props.onPress(); });
    expect(Clipboard.setString).toHaveBeenCalledWith(mockOwner);
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(mockFaceSession).toHaveBeenCalledWith('agent_api_key');
    expect(mockMutate.mock.calls[0][0]).toMatchObject({
      variables: { address: BOT, signature: SIG, signedAt: '1764370000', faceSessionId: 'sess-1' },
      fetchPolicy: 'no-cache',
    });
    expect(String(mockMutate.mock.calls[0][0].mutation)).toContain('registerAgentApiKey');
    expect(Alert.alert).toHaveBeenCalledWith('Clave de API', 'Listo: tu bot ya puede usar su clave.');
    expect(tree.root.findAll((n: any) => n.props.testID === 'agent-key-form')).toHaveLength(0);
    await act(async () => { tree.unmount(); });
  });

  it('a refused registration keeps the form and shows the Spanish message', async () => {
    mockFaceSession.mockResolvedValueOnce('sess-1');
    mockMutate.mockResolvedValueOnce({ data: { registerAgentApiKey: {
      success: false, error: 'bad_registration', message: 'La firma de registro no es válida.' } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(Alert.alert).toHaveBeenCalledWith('Clave de API', 'La firma de registro no es válida.');
    expect(input(tree, 'agent-key-address').props.value).toContain(BOT);
    await act(async () => { tree.unmount(); });
  });

  it('a check the server no longer accepts asks to confirm again', async () => {
    mockFaceSession.mockResolvedValueOnce('sess-1');
    mockMutate.mockResolvedValueOnce({ data: { registerAgentApiKey: {
      success: false, error: 'face_required', nextStep: 'face_check', message: 'Confirma que eres tú con tu rostro.' } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(Alert.alert).toHaveBeenCalledWith('Confirma que eres tú', 'Confirma que eres tú con tu rostro.');
    await act(async () => { tree.unmount(); });
  });

  it('replacing a key uses replaceAgentApiKey', async () => {
    mockStatus = { hasKey: true, address: BOT, keyHint: '0xbbbb…bbbb', canRegister: true, docsUrl: 'x' };
    mockFaceSession.mockResolvedValueOnce('sess-2');
    mockMutate.mockResolvedValueOnce({ data: { replaceAgentApiKey: { success: true } } });
    const tree = await mount();
    expect(copy(tree)).toContain('0xbbbb…bbbb');
    await act(async () => { button(tree, 'Cambiar clave').props.onPress(); });
    await fill(tree);
    const submit = tree.root.findAll((n: any) => n.type === 'Button' && n.props.title === 'Cambiar clave');
    await act(async () => { submit[submit.length - 1].props.onPress(); });
    expect(String(mockMutate.mock.calls[0][0].mutation)).toContain('replaceAgentApiKey');
    expect(mockMutate.mock.calls[0][0].variables.faceSessionId).toBe('sess-2');
    expect(Alert.alert).toHaveBeenLastCalledWith('Clave de API',
      'Listo: tu bot ya puede usar su nueva clave. La anterior dejó de funcionar y sus órdenes pendientes se cancelaron.');
    await act(async () => { tree.unmount(); });
  });

  it('no registering without the wallet address the bot must sign for', async () => {
    mockOwner = null;
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    expect(button(tree, 'Registrar clave').props.disabled).toBe(true);
    await act(async () => { tree.unmount(); });
  });

  it('a double tap spends one Face check', async () => {
    let resolve!: (value: any) => void;
    mockFaceSession.mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    const press = button(tree, 'Registrar clave').props.onPress;
    await act(async () => { press(); press(); });
    await act(async () => { resolve(null); });
    expect(mockFaceSession).toHaveBeenCalledTimes(1);
    // A cancelled or failed check sends nothing.
    expect(mockMutate).not.toHaveBeenCalled();
    await act(async () => { tree.unmount(); });
  });

  it('revoking confirms, says pending orders are cancelled, and spends no Face check', async () => {
    mockStatus = { hasKey: true, keyHint: '0xbbbb…bbbb', canRegister: true, docsUrl: 'x' };
    mockMutate.mockResolvedValueOnce({ data: { revokeAgentApiKey: { success: false, error: 'no_key', message: 'Todavía no tienes una clave de API.' } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Revocar').props.onPress(); });
    const [, text, buttons] = (Alert.alert as jest.Mock).mock.calls[0];
    expect(text).toContain('se cancelan las órdenes pendientes de tu bot');
    expect(text).toContain('Podrás registrar una nueva');
    await act(async () => { buttons.find((b: any) => b.text === 'Revocar').onPress(); });
    expect(mockFaceSession).not.toHaveBeenCalled();
    expect(mockMutate.mock.calls[0][0].variables).toBeUndefined();
    expect(Alert.alert).toHaveBeenLastCalledWith('Clave de API', 'Todavía no tienes una clave de API.');
    await act(async () => { tree.unmount(); });
  });

  it.each([
    ['subscription_required', 'Ver Cuenta inteligente', ['SmartAccountOffer', { door: 'chip', trigger: 'agent_api_key' }]],
    ['kyc_required', 'Verificar identidad', ['Verification']],
  ])('%s offers the way to fix it and promises no new key', async (code, title, nav) => {
    mockStatus = { hasKey: true, keyHint: '0xbbbb…bbbb', canRegister: false, docsUrl: 'x',
      refusalCode: code, refusalMessage: 'Mensaje del servidor.' };
    const tree = await mount();
    await act(async () => { button(tree, title).props.onPress(); });
    expect(mockNavigation.navigate).toHaveBeenCalledWith(...nav);
    expect(button(tree, 'Cambiar clave')).toBeUndefined();
    await act(async () => { button(tree, 'Revocar').props.onPress(); });
    expect((Alert.alert as jest.Mock).mock.calls[0][1]).not.toContain('Podrás registrar');
    await act(async () => { tree.unmount(); });
  });

  it('update_required offers the store', async () => {
    mockStatus = { hasKey: false, canRegister: false, docsUrl: 'x', refusalCode: 'update_required',
      refusalMessage: 'Actualiza Confío desde Google Play.' };
    const tree = await mount();
    expect(copy(tree)).toContain('Actualiza Confío desde Google Play.');
    expect(button(tree, 'Actualizar Confío')).toBeTruthy();
    expect(button(tree, 'Registrar la clave de mi bot')).toBeUndefined();
    await act(async () => { tree.unmount(); });
  });

  it('copies the API address instead of opening JSON in a browser', async () => {
    const Clipboard = require('@react-native-clipboard/clipboard');
    const tree = await mount();
    const link = tree.root.findAll((n: any) => n.props.testID === 'agent-key-copy-docs' && n.props.onPress)[0];
    await act(async () => { link.props.onPress(); });
    expect(Clipboard.setString).toHaveBeenCalledWith('https://confio.lat/api/agent/v1/');
    await act(async () => { tree.unmount(); });
  });

  it('refreshes the status and the wallet address when the screen comes back into focus, not on the first visit', async () => {
    const tree = await mount();
    expect(mockRefetch).not.toHaveBeenCalled();
    await act(async () => { mockFocus?.(); });
    expect(mockRefetch).toHaveBeenCalledTimes(1);
    expect(mockRefetchAnchors).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('a refusal that came before Face reuses the passed check on the next try', async () => {
    mockFaceSession.mockResolvedValueOnce('sess-1');
    mockMutate
      .mockResolvedValueOnce({ data: { registerAgentApiKey: { success: false, error: 'bad_registration', message: 'Firma vencida.' } } })
      .mockResolvedValueOnce({ data: { registerAgentApiKey: { success: true } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(mockFaceSession).toHaveBeenCalledTimes(1);
    expect(mockMutate.mock.calls[1][0].variables.faceSessionId).toBe('sess-1');
    await act(async () => { tree.unmount(); });
  });

  it('a check the server says is not usable is never reused', async () => {
    mockFaceSession.mockResolvedValueOnce('sess-1').mockResolvedValueOnce('sess-2');
    mockMutate
      .mockResolvedValueOnce({ data: { registerAgentApiKey: { success: false, error: 'face_required', nextStep: 'face_check', message: 'x' } } })
      .mockResolvedValueOnce({ data: { registerAgentApiKey: { success: true } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(mockFaceSession).toHaveBeenCalledTimes(2);
    expect(mockMutate.mock.calls[1][0].variables.faceSessionId).toBe('sess-2');
    await act(async () => { tree.unmount(); });
  });

  it('the form follows the live status: a key revoked elsewhere makes it a registration', async () => {
    mockStatus = { hasKey: true, keyHint: '0xbbbb…bbbb', canRegister: true, docsUrl: 'x' };
    mockFaceSession.mockResolvedValueOnce('sess-1');
    mockMutate.mockResolvedValueOnce({ data: { registerAgentApiKey: { success: true } } });
    let tree = await mount();
    await act(async () => { button(tree, 'Cambiar clave').props.onPress(); });
    await fill(tree);
    mockStatus = { hasKey: false, canRegister: true, docsUrl: 'x' };
    await act(async () => { tree.update(<AgentApiKeyScreen />); });
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(String(mockMutate.mock.calls[0][0].mutation)).toContain('registerAgentApiKey');
    await act(async () => { tree.unmount(); });
  });

  it('replacing warns that pending orders are cancelled', async () => {
    mockStatus = { hasKey: true, keyHint: '0xbbbb…bbbb', canRegister: true, docsUrl: 'x' };
    const tree = await mount();
    await act(async () => { button(tree, 'Cambiar clave').props.onPress(); });
    expect(copy(tree)).toContain('se cancelan las órdenes pendientes de tu bot');
    await act(async () => { tree.unmount(); });
  });

  it('a successful revoke closes the form and refreshes the status', async () => {
    mockStatus = { hasKey: true, keyHint: '0xbbbb…bbbb', canRegister: true, docsUrl: 'x' };
    mockMutate.mockResolvedValueOnce({ data: { revokeAgentApiKey: { success: true } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Cambiar clave').props.onPress(); });
    await act(async () => { button(tree, 'Revocar').props.onPress(); });
    const buttons = (Alert.alert as jest.Mock).mock.calls[0][2];
    await act(async () => { buttons.find((b: any) => b.text === 'Revocar').onPress(); });
    expect(tree.root.findAll((n: any) => n.props.testID === 'agent-key-form')).toHaveLength(0);
    expect(mockRefetch).toHaveBeenCalled();
    expect(Alert.alert).toHaveBeenLastCalledWith('Clave de API',
      'Revocaste la clave: tu bot ya no puede usarla y sus órdenes pendientes se cancelaron.');
    await act(async () => { tree.unmount(); });
  });

  it('a missing reference selfie offers to verify identity again', async () => {
    mockStatus = { hasKey: false, canRegister: false, docsUrl: 'x', refusalCode: 'face_unavailable',
      refusalMessage: 'Necesitamos actualizar tu verificación de identidad antes de continuar.' };
    let tree = await mount();
    await act(async () => { button(tree, 'Verificar identidad').props.onPress(); });
    expect(mockNavigation.navigate).toHaveBeenCalledWith('Verification');
    await act(async () => { tree.unmount(); });
    mockStatus = { ...mockStatus, refusalMessage: 'La verificación con tu rostro no está disponible por ahora.' };
    tree = await mount();
    expect(button(tree, 'Verificar identidad')).toBeUndefined();
    await act(async () => { tree.unmount(); });
  });

  it('pull to refresh reloads the wallet address too', async () => {
    const tree = await mount();
    const scroll = tree.root.findAll((n: any) => n.props.refreshControl)[0];
    await act(async () => { scroll.props.refreshControl.props.onRefresh(); });
    expect(mockRefetchAnchors).toHaveBeenCalled();
    await act(async () => { tree.unmount(); });
  });

  it('while the address loads it says so, and without one it does not ask to retry', async () => {
    const { ActivityIndicator } = require('react-native');
    mockAnchors = { data: undefined, loading: true, refetch: mockRefetchAnchors };
    let tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    expect(copy(tree)).not.toContain('No pudimos cargar');
    expect(tree.root.findAllByType(ActivityIndicator).length).toBeGreaterThan(0);
    await act(async () => { tree.unmount(); });
    mockAnchors = { data: undefined, loading: false, error: new Error('network'), refetch: mockRefetchAnchors };
    tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    expect(copy(tree)).toContain('No pudimos cargar la dirección de tu billetera');
    await act(async () => { tree.unmount(); });
    mockAnchors = { data: { myWalletAnchors: { bscAddress: null } }, loading: false, refetch: mockRefetchAnchors };
    tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    expect(copy(tree)).toContain('todavía no tiene una billetera');
    expect(copy(tree)).not.toContain('Desliza hacia abajo');
    expect(button(tree, 'Registrar clave').props.disabled).toBe(true);
    await act(async () => { tree.unmount(); });
  });

  it('a kept check expires after 10 minutes, and Cancel drops it', async () => {
    const now = jest.spyOn(Date, 'now');
    now.mockReturnValue(1_000_000);
    mockFaceSession.mockResolvedValueOnce('sess-1').mockResolvedValueOnce('sess-2').mockResolvedValueOnce('sess-3');
    mockMutate.mockResolvedValue({ data: { registerAgentApiKey: { success: false, error: 'bad_registration', message: 'x' } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    now.mockReturnValue(1_000_000 + 10 * 60_000 + 1);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(mockFaceSession).toHaveBeenCalledTimes(2);
    await act(async () => { button(tree, 'Cancelar').props.onPress(); });
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(mockFaceSession).toHaveBeenCalledTimes(3);
    now.mockRestore();
    await act(async () => { tree.unmount(); });
  });

  it('a network error drops the kept check', async () => {
    mockFaceSession.mockResolvedValueOnce('sess-1').mockResolvedValueOnce('sess-2');
    mockMutate
      .mockResolvedValueOnce({ data: { registerAgentApiKey: { success: false, error: 'bad_registration', message: 'x' } } })
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ data: { registerAgentApiKey: { success: true } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); }); // reuses sess-1, network fails
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(mockFaceSession).toHaveBeenCalledTimes(2);
    expect(mockMutate.mock.calls[2][0].variables.faceSessionId).toBe('sess-2');
    await act(async () => { tree.unmount(); });
  });

  it('a key added elsewhere: key_exists, then the next tap replaces with the same check', async () => {
    mockFaceSession.mockResolvedValueOnce('sess-1');
    mockMutate
      .mockResolvedValueOnce({ data: { registerAgentApiKey: { success: false, error: 'key_exists', message: 'Ya tienes una clave.' } } })
      .mockResolvedValueOnce({ data: { replaceAgentApiKey: { success: true } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    mockStatus = { hasKey: true, keyHint: '0xdddd…dddd', canRegister: true, docsUrl: 'x' };
    await act(async () => { tree.update(<AgentApiKeyScreen />); });
    const submit = tree.root.findAll((n: any) => n.type === 'Button' && n.props.title === 'Cambiar clave');
    await act(async () => { submit[submit.length - 1].props.onPress(); });
    expect(String(mockMutate.mock.calls[1][0].mutation)).toContain('replaceAgentApiKey');
    expect(mockMutate.mock.calls[1][0].variables.faceSessionId).toBe('sess-1');
    expect(mockFaceSession).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('leaving the screen drops a kept check', async () => {
    mockFaceSession.mockResolvedValueOnce('sess-1').mockResolvedValueOnce('sess-2');
    mockMutate.mockResolvedValue({ data: { registerAgentApiKey: { success: false, error: 'bad_registration', message: 'x' } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    await act(async () => { mockBlur?.(); mockFocus?.(); });
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(mockFaceSession).toHaveBeenCalledTimes(2);
    await act(async () => { tree.unmount(); });
  });

  it('a blur while the request is in flight keeps nothing for later', async () => {
    let resolve!: (v: any) => void;
    mockFaceSession.mockResolvedValueOnce('sess-1').mockResolvedValueOnce('sess-2');
    mockMutate.mockReturnValueOnce(new Promise((done) => { resolve = done; }))
      .mockResolvedValueOnce({ data: { registerAgentApiKey: { success: true } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    await act(async () => { mockBlur?.(); });
    await act(async () => { resolve({ data: { registerAgentApiKey: { success: false, error: 'bad_registration', message: 'x' } } }); });
    await act(async () => { mockFocus?.(); });
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(mockFaceSession).toHaveBeenCalledTimes(2);
    expect(mockMutate.mock.calls[1][0].variables.faceSessionId).toBe('sess-2');
    await act(async () => { tree.unmount(); });
  });

  it('a form the server would no longer take closes, and comes back empty', async () => {
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    mockStatus = { hasKey: false, canRegister: false, docsUrl: 'x', refusalCode: 'subscription_required', refusalMessage: 'm' };
    await act(async () => { tree.update(<AgentApiKeyScreen />); });
    mockStatus = { hasKey: false, canRegister: true, docsUrl: 'x' };
    await act(async () => { tree.update(<AgentApiKeyScreen />); });
    expect(tree.root.findAll((n: any) => n.props.testID === 'agent-key-form')).toHaveLength(0);
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    expect(input(tree, 'agent-key-address').props.value).toBe('');
    await act(async () => { tree.unmount(); });
  });

  it('pull to refresh waits for auth', async () => {
    mockAuthReady = false;
    const tree = await mount();
    const scroll = tree.root.findAll((n: any) => n.props.refreshControl)[0];
    await act(async () => { scroll.props.refreshControl.props.onRefresh(); });
    expect(mockRefetch).not.toHaveBeenCalled();
    expect(mockRefetchAnchors).not.toHaveBeenCalled();
    await act(async () => { tree.unmount(); });
  });

  it('the status loading and failure states', async () => {
    const { ActivityIndicator } = require('react-native');
    mockStatusQuery = { data: undefined, loading: true, error: undefined, refetch: mockRefetch };
    let tree = await mount();
    expect(tree.root.findAllByType(ActivityIndicator).length).toBeGreaterThan(0);
    await act(async () => { tree.unmount(); });
    mockStatusQuery = { data: undefined, loading: false, error: new Error('x'), refetch: mockRefetch };
    tree = await mount();
    expect(copy(tree)).toContain('No pudimos cargar tu clave');
    await act(async () => { tree.unmount(); });
    mockStatusQuery = { data: { agentApiKey: null }, loading: false, error: undefined, refetch: mockRefetch };
    tree = await mount();
    expect(copy(tree)).toContain('no está disponible para esta cuenta');
    await act(async () => { tree.unmount(); });
  });

  it('before auth it shows loading, and auth arriving is the first visit (no extra fetch)', async () => {
    const { ActivityIndicator } = require('react-native');
    mockAuthReady = false;
    let tree!: renderer.ReactTestRenderer;
    await act(async () => { tree = renderer.create(<AgentApiKeyScreen />); });
    await act(async () => { mockFocus?.(); });
    expect(tree.root.findAllByType(ActivityIndicator).length).toBeGreaterThan(0);
    expect(copy(tree)).not.toContain('no está disponible');
    mockAuthReady = true;
    await act(async () => { tree.update(<AgentApiKeyScreen />); });
    // useFocusEffect re-runs on its dependencies: cleanup, then the new callback.
    await act(async () => { mockBlur?.(); mockFocus?.(); });
    expect(mockRefetch).not.toHaveBeenCalled();
    expect(mockRefetchAnchors).not.toHaveBeenCalled();
    await act(async () => { tree.unmount(); });
  });

  it('a form closed while its request was in flight keeps no check', async () => {
    let resolve!: (v: any) => void;
    mockFaceSession.mockResolvedValueOnce('sess-1').mockResolvedValueOnce('sess-2');
    mockMutate.mockReturnValueOnce(new Promise((done) => { resolve = done; }))
      .mockResolvedValueOnce({ data: { registerAgentApiKey: { success: true } } });
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    // A refresh during the request: the subscription lapsed, the form closes.
    mockStatus = { hasKey: false, canRegister: false, docsUrl: 'x', refusalCode: 'subscription_required', refusalMessage: 'm' };
    await act(async () => { tree.update(<AgentApiKeyScreen />); });
    await act(async () => { resolve({ data: { registerAgentApiKey: { success: false, error: 'subscription_required', message: 'm' } } }); });
    mockStatus = { hasKey: false, canRegister: true, docsUrl: 'x' };
    await act(async () => { tree.update(<AgentApiKeyScreen />); });
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    expect(mockFaceSession).toHaveBeenCalledTimes(2);
    expect(mockMutate.mock.calls[1][0].variables.faceSessionId).toBe('sess-2');
    await act(async () => { tree.unmount(); });
  });

  it('a form closed during the Face check sends nothing', async () => {
    let resolve!: (v: any) => void;
    mockFaceSession.mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    await fill(tree);
    await act(async () => { button(tree, 'Registrar clave').props.onPress(); });
    mockStatus = { hasKey: false, canRegister: false, docsUrl: 'x', refusalCode: 'subscription_required', refusalMessage: 'm' };
    await act(async () => { tree.update(<AgentApiKeyScreen />); });
    await act(async () => { resolve('sess-1'); });
    expect(mockMutate).not.toHaveBeenCalled();
    await act(async () => { tree.unmount(); });
  });

  it('"Dirección copiada" belongs to the form that copied it', async () => {
    const tree = await mount();
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    const copyOwner = () => tree.root.findAll((n: any) => n.props.testID === 'agent-key-copy-owner' && n.props.onPress)[0];
    await act(async () => { copyOwner().props.onPress(); });
    expect(copy(tree)).toContain('Dirección copiada');
    await act(async () => { button(tree, 'Cancelar').props.onPress(); });
    await act(async () => { button(tree, 'Registrar la clave de mi bot').props.onPress(); });
    expect(copy(tree)).toContain('Copiar mi dirección');
    await act(async () => { tree.unmount(); });
  });

  describe('Futuros para tu bot', () => {
    const os = Platform.OS;
    const futuros = (fields: object = {}) => ({ available: true, grantedKeys: [], openRound: null, ...fields });
    beforeEach(() => { Platform.OS = 'android'; mockFuturos = null; });
    afterEach(() => { Platform.OS = os; });
    const entry = (tree: renderer.ReactTestRenderer) =>
      tree.root.findAll((n: any) => n.props.testID === 'agent-key-futuros' && n.props.onPress)[0];

    it('the entry shows on Android with a key when Futuros for the bot is available, and opens the screen', async () => {
      mockStatus = { hasKey: true, address: BOT, keyHint: '0xbbbb…bbbb', canRegister: true, docsUrl: 'x' };
      mockFuturos = futuros();
      const tree = await mount();
      expect(copy(tree)).toContain('Futuros para tu bot');
      await act(async () => { entry(tree).props.onPress(); });
      expect(mockNavigation.navigate).toHaveBeenCalledWith('FuturosAgent');
      await act(async () => { tree.unmount(); });
    });

    it('no entry without a key, when not available, or on iOS', async () => {
      mockStatus = { hasKey: false, canRegister: true, docsUrl: 'x' };
      mockFuturos = futuros();
      let tree = await mount();
      expect(entry(tree)).toBeUndefined();
      await act(async () => { tree.unmount(); });
      mockStatus = { hasKey: true, address: BOT, canRegister: true, docsUrl: 'x' };
      mockFuturos = futuros({ available: false });
      tree = await mount();
      expect(entry(tree)).toBeUndefined();
      await act(async () => { tree.unmount(); });
      Platform.OS = 'ios';
      mockFuturos = futuros();
      tree = await mount();
      expect(entry(tree)).toBeUndefined();
      await act(async () => { tree.unmount(); });
    });

    it('with the key gone, the entry stays while a key still has access there', async () => {
      mockStatus = { hasKey: false, canRegister: true, docsUrl: 'x' };
      mockFuturos = futuros({ available: false, grantedKeys: [BOT] });
      const tree = await mount();
      expect(entry(tree)).toBeDefined();
      await act(async () => { tree.unmount(); });
    });

    it('revoking a key that still has access offers taking it away there', async () => {
      mockStatus = { hasKey: true, address: BOT, keyHint: '0xbbbb…bbbb', canRegister: true, docsUrl: 'x' };
      mockFuturos = futuros({ grantedKeys: [BOT.toUpperCase().replace('0X', '0x')] });
      mockMutate.mockResolvedValueOnce({ data: { revokeAgentApiKey: { success: true } } });
      const tree = await mount();
      await act(async () => { button(tree, 'Revocar').props.onPress(); });
      const confirm = (Alert.alert as jest.Mock).mock.calls[0][2];
      await act(async () => { confirm.find((b: any) => b.text === 'Revocar').onPress(); });
      const [title, message, buttons] = (Alert.alert as jest.Mock).mock.calls.slice(-1)[0];
      expect(title).toBe('Clave de API');
      expect(message).toContain('Esa clave todavía puede operar en tu cuenta de Futuros.');
      await act(async () => { buttons.find((b: any) => b.text === 'Quitar acceso del bot').onPress(); });
      expect(mockNavigation.navigate).toHaveBeenCalledWith('FuturosAgent', { revokeKey: BOT });
      expect(mockRefetchFuturos).toHaveBeenCalled();
      await act(async () => { tree.unmount(); });
    });

    it('replacing a key that still has access offers it too; a key without access gets the plain message', async () => {
      mockStatus = { hasKey: true, address: BOT, keyHint: '0xbbbb…bbbb', canRegister: true, docsUrl: 'x' };
      mockFuturos = futuros({ grantedKeys: [BOT] });
      mockFaceSession.mockResolvedValueOnce('sess-2');
      mockMutate.mockResolvedValueOnce({ data: { replaceAgentApiKey: { success: true } } });
      let tree = await mount();
      await act(async () => { button(tree, 'Cambiar clave').props.onPress(); });
      await fill(tree);
      let submit = tree.root.findAll((n: any) => n.type === 'Button' && n.props.title === 'Cambiar clave');
      await act(async () => { submit[submit.length - 1].props.onPress(); });
      expect((Alert.alert as jest.Mock).mock.calls.slice(-1)[0][2].map((b: any) => b.text)).toEqual(['Ahora no', 'Quitar acceso del bot']);
      await act(async () => { tree.unmount(); });

      (Alert.alert as jest.Mock).mockClear();
      mockFuturos = futuros({ grantedKeys: ['0x' + 'd'.repeat(40)] });
      mockFaceSession.mockResolvedValueOnce('sess-3');
      mockMutate.mockResolvedValueOnce({ data: { replaceAgentApiKey: { success: true } } });
      tree = await mount();
      await act(async () => { button(tree, 'Cambiar clave').props.onPress(); });
      await fill(tree);
      submit = tree.root.findAll((n: any) => n.type === 'Button' && n.props.title === 'Cambiar clave');
      await act(async () => { submit[submit.length - 1].props.onPress(); });
      expect(Alert.alert).toHaveBeenLastCalledWith('Clave de API',
        'Listo: tu bot ya puede usar su nueva clave. La anterior dejó de funcionar y sus órdenes pendientes se cancelaron.');
      await act(async () => { tree.unmount(); });
    });
  });
});
