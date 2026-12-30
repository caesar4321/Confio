import React from 'react';
import { Alert, Linking } from 'react-native';
import { act, create } from 'react-test-renderer';

import WhatsAppSheet from '../WhatsAppSheet';

let mockLink: any = null;
const mockMutate = jest.fn();
const mockSetString = jest.fn();
const mockQuery = jest.fn();
const mockClient = { mutate: (...args: unknown[]) => mockMutate(...args), query: (...args: unknown[]) => mockQuery(...args) };
jest.mock('../../AssistantMascot', () => 'AssistantMascot');
jest.mock('@apollo/client', () => ({ gql: () => ({}), useApolloClient: () => mockClient }));
jest.mock('@react-native-clipboard/clipboard', () => ({ setString: (value: string) => mockSetString(value) }));
jest.mock('react-native-safe-area-context', () => ({ SafeAreaProvider: 'SafeAreaProvider', SafeAreaView: 'SafeAreaView' }));
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../../components/common/AppText', () => {
  const RN = require('react-native');
  return { Text: RN.Text, TextInput: RN.TextInput };
});
const mockFunnel = jest.fn(async (..._args: unknown[]) => undefined);
jest.mock('../../../services/analyticsService', () => ({
  AnalyticsService: { logFunnelEvent: (...args: unknown[]) => mockFunnel(...args) },
}));
jest.mock('../useWhatsApp', () => ({ useWhatsApp: () => ({ link: mockLink, refetch: jest.fn(async () => ({})) }) }));

const link = (over: Record<string, unknown> = {}) => ({
  state: 'none', code: null, codeAt: null, phoneHint: '4567', reason: null, reasonMessage: null, linkedAt: null,
  lastSyncAt: null, ownPhoneHint: '4567', suggestedPhone: '+59171234567', consentVersion: 4, consentOutdated: false,
  notices: [], ...over,
});
const notice = { id: '7', kind: 'order', chat: 'Farmacia Central', preview: 'Su pedido está listo', summary: 'Pedido listo', time: '10:01', createdAt: '' };

const mounted: any[] = [];
// Unmounted after each test: a sheet left open keeps polling a message on its way.
afterEach(() => {
  act(() => mounted.splice(0).forEach((tree) => tree.unmount()));
});

function open() {
  let tree: any;
  act(() => {
    tree = create(<WhatsAppSheet userId="1" onClose={jest.fn()} />);
  });
  mounted.push(tree);
  const words = () => JSON.stringify(tree.toJSON());
  const press = async (label: string) => {
    const target = tree.root.findAll((node: any) => typeof node.props.onPress === 'function'
      && node.findAll((child: any) => child.props.children === label).length > 0);
    await act(async () => {
      await target[target.length - 1].props.onPress();
    });
  };
  const type = (text: string) => act(() => {
    tree.root.findByProps({ placeholder: 'Escribe tu respuesta' }).props.onChangeText(text);
  });
  return { words, press, type, tree };
}

beforeEach(() => {
  jest.clearAllMocks();
  mockMutate.mockResolvedValue({ data: {} });
  mockQuery.mockResolvedValue({ data: { whatsAppDraft: null } });
  require('../session').forgetWhatsAppSession('1');
});

it('consent first, then the pairing asks for the code of the accepted text', async () => {
  mockLink = link();
  mockMutate.mockResolvedValue({ data: { startWhatsAppLink: { success: true } } });
  const { words, press } = open();
  // No warning on the screen or behind "Cómo funciona" (founder, 2026-11-25): what WhatsApp may do to an
  // account is in the Terms of Service.
  expect(words()).not.toContain('restringir');
  expect(words()).not.toContain('alert-triangle');
  // What is read, by an AI, for how long: in sight before the button, not behind a toggle.
  expect(words()).toContain('Guardamos cifrados los últimos 30 días de cada chat');
  expect(words()).not.toContain('«Chrome»');  // the long text waits behind "Cómo funciona"
  await press('Cómo funciona');
  expect(words()).toContain('«Chrome»');
  expect(words()).not.toContain('restringir');
  await press('Vincular WhatsApp');
  expect(mockMutate).toHaveBeenCalledWith(expect.objectContaining({ variables: { phone: '+59171234567', consentVersion: 6, country: 'BO' } }));
});

it('pairing: the code, copied as WhatsApp takes it, and the steps', async () => {
  mockLink = link({ state: 'pairing', code: 'ABCD-EFGH' });
  const { words, press } = open();
  expect(words()).toContain('Código A B C D E F G H');  // one cell per character, read out one by one
  expect(words()).toContain('Vincular con el número de teléfono');
  mockFunnel.mockClear();
  await press('Solo copiar');
  expect(words()).toContain('Nunca lo pegues en un chat');
  expect(mockSetString).toHaveBeenCalledWith('ABCDEFGH');
  const openURL = jest.spyOn(Linking, 'openURL').mockResolvedValue(undefined);
  mockSetString.mockClear();
  await press('Copiar y abrir WhatsApp');
  expect(mockSetString).toHaveBeenCalledWith('ABCDEFGH');
  expect(openURL).toHaveBeenCalledWith('whatsapp://');
  openURL.mockRestore();
  // Where people stop on the way to a link: only the step is sent, never the code.
  expect(mockFunnel.mock.calls).toEqual([
    ['whatsapp_link_funnel', { stage: 'code_copied' }],
    ['whatsapp_link_funnel', { stage: 'code_copied' }],
    ['whatsapp_link_funnel', { stage: 'whatsapp_opened' }],
  ]);
});

it('pairing: WhatsApp\'s own notice first, then the menus of this phone', () => {
  const { Platform } = require('react-native');
  const os = Platform.OS;
  mockLink = link({ state: 'pairing', code: 'ABCD-EFGH' });
  try {
    Platform.OS = 'android';
    const android = open().words();
    expect(android.indexOf('Toca el aviso de WhatsApp')).toBeGreaterThan(-1);
    expect(android.indexOf('Toca el aviso de WhatsApp')).toBeLessThan(android.indexOf('¿No te llegó el aviso?'));
    expect(android).toContain('tres puntos');
    Platform.OS = 'ios';
    expect(open().words()).toContain('Ajustes');
  } finally {
    Platform.OS = os;
  }
});

it('pairing: a code that changed after it was copied says so, until the new one is copied', async () => {
  mockLink = link({ state: 'pairing', code: 'ABCD-EFGH' });
  const before = open();
  expect(before.words()).not.toContain('El código cambió');
  await before.press('Solo copiar');
  // The app lock drops the sheet while they are in WhatsApp: it comes back as a new one.
  act(() => before.tree.unmount());
  mounted.splice(0);
  mockLink = link({ state: 'pairing', code: 'WXYZ-1234' });
  const { words, press } = open();
  expect(words()).toContain('El código cambió');
  await press('Solo copiar');
  expect(mockSetString).toHaveBeenLastCalledWith('WXYZ1234');
  expect(words()).not.toContain('El código cambió');
});

it('pairing: Android starts WhatsApp as its icon does, and says so when it could not be opened', async () => {
  const { NativeModules, Platform } = require('react-native');
  const os = Platform.OS;
  Platform.OS = 'android';
  const launch = jest.fn().mockResolvedValue(true);
  NativeModules.ConfioAppLauncher = { open: launch };
  const openURL = jest.spyOn(Linking, 'openURL').mockRejectedValue(new Error('no app answers that link'));
  try {
    mockLink = link({ state: 'pairing', code: 'ABCD-EFGH' });
    const { words, press } = open();
    await press('Copiar y abrir WhatsApp');
    expect(launch).toHaveBeenCalledWith(['com.whatsapp', 'com.whatsapp.w4b']);
    expect(openURL).not.toHaveBeenCalled();
    expect(words()).not.toContain('No pude abrir WhatsApp');
    await press('Copiar y abrir Business');
    expect(launch).toHaveBeenLastCalledWith(['com.whatsapp.w4b']);
    launch.mockResolvedValueOnce(false);
    await press('Copiar y abrir Business');
    expect(openURL).not.toHaveBeenCalled();
    expect(words()).toContain('Abre WhatsApp Business manualmente');
    // No WhatsApp found and the link unanswered: the person is told, not left pressing.
    launch.mockResolvedValue(false);
    await press('Copiar y abrir WhatsApp');
    expect(openURL).toHaveBeenCalledWith('whatsapp://');
    expect(words()).toContain('No pude abrir WhatsApp desde aquí');
  } finally {
    Platform.OS = os;
    delete NativeModules.ConfioAppLauncher;
    openURL.mockRestore();
  }
});

it('opening the screen is counted once, and not for someone already linked', () => {
  mockFunnel.mockClear();
  mockLink = link();
  open();
  expect(mockFunnel.mock.calls).toEqual([['whatsapp_link_funnel', { stage: 'sheet_opened' }]]);
  mockFunnel.mockClear();
  mockLink = link({ state: 'linked' });
  const { tree } = open();
  expect(mockFunnel).not.toHaveBeenCalled();
  // Unlinking inside the screen is still that same opening, not a new one on the way to a link.
  mockLink = link();
  act(() => tree.update(<WhatsAppSheet userId="1" onClose={jest.fn()} />));
  expect(mockFunnel).not.toHaveBeenCalled();
});

it('unlinking asks first', async () => {
  mockLink = link({ state: 'linked' });
  const alert = jest.spyOn(Alert, 'alert').mockImplementation(() => undefined);
  const { press } = open();
  await press('Desvincular WhatsApp');
  expect(alert).toHaveBeenCalled();
  expect(mockMutate).not.toHaveBeenCalledWith(expect.objectContaining({ variables: undefined, mutation: expect.anything() }));
});

it('a newer consent than this build knows: update, never the old text', () => {
  mockLink = link({ consentVersion: 7 });
  expect(open().words()).toContain('Actualiza la app');
});

it('the number is typed with its country: the account number only fills it in, a pasted +code picks the country', async () => {
  mockLink = link({ suggestedPhone: null });
  mockMutate.mockResolvedValue({ data: { startWhatsAppLink: { success: true } } });
  let tree: any;
  act(() => {
    tree = create(<WhatsAppSheet userId="1" onClose={jest.fn()} />);
  });
  mounted.push(tree);
  const field = () => tree.root.findByProps({ accessibilityLabel: 'Tu número de WhatsApp, con el código de país' });
  const button = () => tree.root.findAll((node: any) => node.props.accessibilityRole === 'button'
    && node.findAll((child: any) => child.props.children === 'Vincular WhatsApp').length > 0)[0];
  expect(button().props.disabled).toBe(true);
  act(() => field().props.onChangeText('71234567'));
  expect(button().props.disabled).toBe(true);  // no country picked: no number to link
  expect(JSON.stringify(tree.toJSON())).toContain('Elige el país');
  act(() => field().props.onChangeText('+58 414 765 4321'));
  expect(button().props.disabled).toBe(false);
  await act(async () => {
    await button().props.onPress();
  });
  expect(mockMutate).toHaveBeenCalledWith(expect.objectContaining({ variables: { phone: '+584147654321', consentVersion: 6, country: 'VE' } }));
});
it('linked: the screen only manages the link; messages are told in the conversation', async () => {
  mockLink = link({ state: 'linked', notices: [notice], lastSyncAt: new Date().toISOString() });
  const onClose = jest.fn();
  let tree: any;
  act(() => {
    tree = create(<WhatsAppSheet userId="1" onClose={onClose} />);
  });
  mounted.push(tree);
  const words = JSON.stringify(tree.toJSON());
  expect(words).toContain('Te aviso de lo importante en nuestra conversación.');
  expect(words).not.toContain('Farmacia Central');  // no inbox here any more
  expect(words).not.toContain('Responder');
  const go = tree.root.findAll((n: any) => typeof n.props.onPress === 'function'
    && n.findAll((c: any) => c.props.children === 'Ir a mi conversación').length > 0);
  act(() => go[go.length - 1].props.onPress());
  expect(onClose).toHaveBeenCalled();
});


it('a timeout shows the path before requesting another code', () => {
  mockLink = link({state: 'failed', reason: 'timeout'});
  const {words} = open();
  expect(words()).toContain('Retoma la conexión');
  expect(words()).toContain('concerned');
  expect(words()).toContain('Dispositivos vinculados');
  expect(words()).toContain('Pedir un código nuevo');
  expect(words()).toContain('Usa solo el código nuevo');
  expect(mockMutate).not.toHaveBeenCalled();
});

it('never displays or counts a stale pairing code', () => {
  mockLink = link({state:'pairing', code:'ABCD-EFGH', pairingUntil:new Date(Date.now()-5000).toISOString()});
  const {words} = open();
  expect(words()).toContain('Sesión vencida');
  expect(words()).toContain('Comprobar conexión');
  expect(words()).not.toContain('Solo copiar');
  expect(mockFunnel).not.toHaveBeenCalledWith('whatsapp_link_funnel',{stage:'code_visible'});
});

it('rechecks expiry before copying even between ticks', async () => {
  const now = Date.now();
  mockLink = link({state:'pairing', code:'ABCD-EFGH', pairingUntil:new Date(now+60000).toISOString()});
  const {press} = open();
  const clock = jest.spyOn(Date, 'now').mockReturnValue(now+61000);
  try {
    await press('Solo copiar');
    expect(mockSetString).not.toHaveBeenCalled();
  } finally {
    clock.mockRestore();
  }
});

it('shows the session clock while waiting and switches warnings before expiry', () => {
  jest.useFakeTimers();
  try {
    mockLink = link({state:'pairing',code:'ABCD-EFGH',pairingUntil:new Date(Date.now()+61000).toISOString()});
    const {words}=open();
    expect(words()).toContain('01:01');
    expect(words()).toContain('Tiempo para vincular');
    act(()=>{jest.advanceTimersByTime(1000);});
    expect(words()).toContain('Último minuto');
    act(()=>{jest.advanceTimersByTime(45000);});
    expect(words()).toContain('Últimos segundos');
    expect(words()).toContain('00:15');
    act(()=>{jest.advanceTimersByTime(15000);});
    expect(words()).toContain('Tiempo agotado');
    expect(words()).not.toContain('Solo copiar');
  } finally {jest.useRealTimers();}
});
