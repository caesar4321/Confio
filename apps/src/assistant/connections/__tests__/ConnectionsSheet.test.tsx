import React from 'react';
import { act, create } from 'react-test-renderer';

import type { Connections, GmailState } from '../api';
import ConnectionsHost, { ConnectionsSheet } from '../ConnectionsHost';

jest.mock('../../../i18n/useAppLanguage',()=>({useAppLanguage:()=> 'es'}));
jest.mock('../../memory/MemoryEntry',()=> 'MemoryEntry');
let mockTyped: string | undefined;
const mockAnswer = jest.fn(async () => ({ data: { answerAssistantMailConnection: { success: true } } }));
jest.mock('@apollo/client', () => ({ gql: () => ({}), useMutation: () => [mockAnswer] }));
jest.mock('react-native-safe-area-context', () => ({ SafeAreaProvider: 'SafeAreaProvider', SafeAreaView: 'SafeAreaView' }));
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../../components/common/AppText', () => {
  const RN = require('react-native');
  return { Text: RN.Text, TextInput: RN.TextInput };
});
jest.mock('../../calendar/CalendarConnectSheet', () => 'CalendarConnectSheet');
jest.mock('../../mail/MailSheet', () => 'MailSheet');
jest.mock('../../mailbox/MailboxRow', () => 'MailboxRow');
jest.mock('../../mailbox/MailboxSheet', () => 'MailboxSheet');
jest.mock('../../mail/session', () => ({ mailSession: () => ({ open: false }), closeMailSession: jest.fn() }));
jest.mock('../store', () => ({
  closeConnections: jest.fn(), useWhatsAppRequested: () => false, useConnectionsOpen: () => true, keepTypedEmail: jest.fn(),
  typedEmail: () => mockTyped, takeCalendarRequest: () => false,
}));
let mockMemory: { connectedBefore: boolean; googleCalendarViaGmail: boolean } | null = null;
const mockTellCalendar = jest.fn(async () => true);
jest.mock('../../calendar/relink', () => ({
  useRememberedCalendar: () => ({
    known: !!mockMemory, remembered: !!mockMemory?.connectedBefore, googleCalendarViaGmail: !!mockMemory?.googleCalendarViaGmail,
  }),
  useRememberCalendar: () => mockTellCalendar,
}));
jest.mock('../useConnections', () => ({ useViewer: () => '42', useConnections: jest.fn() }));
let mockLink: any = null;
jest.mock('../../whatsapp/useWhatsApp', () => ({ useWhatsApp: () => ({ link: mockLink, refetch: jest.fn(async () => ({})) }) }));
jest.mock('../../whatsapp/WhatsAppSheet', () => 'WhatsAppSheet');
const mockWhatsAppSession = { open: false };
jest.mock('../../whatsapp/session', () => ({
  whatsAppSession: () => mockWhatsAppSession,
  closeWhatsAppSession: () => { mockWhatsAppSession.open = false; },
}));
jest.mock('../../calendar/consent', () => ({ readCalendarConsent: jest.fn(async () => null) }));
jest.mock('../../calendar/deviceCalendar', () => ({ hasCalendarAccess: jest.fn(async () => true), calendarSupported: () => true }));

function show(gmail: GmailState, mail = false, calendar = false) {
  const data: Connections = {
    gmail, gmailAnswered: false, googleEmail: null, suggestedEmail: 'ana@gmail.com', calendar: 'soon', calendarAnswered: false,
  };
  let tree: any;
  act(() => {
    tree = create(<ConnectionsSheet userId="1" data={data} build={{ mail, calendar }} refresh={jest.fn()} />);
  });
  const words = () => JSON.stringify(tree.toJSON());
  const press = async (label: string) => {
    const target = tree.root.findAll((node: any) => typeof node.props.onPress === 'function'
      && node.findAll((child: any) => child.props.children === label).length > 0);
    await act(async () => {
      // Innermost, and the first one (Gmail comes before the calendar).
      await target.find((node: any) => !target.some((other: any) => other !== node
        && node.findAll((child: any) => child === other).length > 0)).props.onPress();
    });
  };
  return { words, press, root: () => tree.root };
}

beforeEach(() => {
  mockMemory = null;
  mockAnswer.mockClear();
  mockTyped = undefined;
  mockLink = null;
});

beforeEach(() => {
  mockWhatsAppSession.open = false;
});

it('opens pairing without waiting for mail and returns directly to chat', async () => {
  mockWhatsAppSession.open = true;
  let tree: any;
  await act(async () => { tree = create(<ConnectionsHost where="home" />); });
  const sheet = tree.root.findByType('WhatsAppSheet');
  expect(sheet.props.userId).toBe('42');
  await act(async () => { sheet.props.onClose(); });
  expect(mockWhatsAppSession.open).toBe(false);
  expect(require('../store').closeConnections).toHaveBeenCalled();
  await act(async () => tree.unmount());
});

it('one full-screen sheet at a time: the list hides while a sheet is open', async () => {
  mockLink = { state: 'none', phoneHint: null, consentOutdated: false, consentVersion: 1, reasonMessage: null } as any;
  const { words, press, root } = show('soon');
  await press('Vincular WhatsApp');
  const modal = root().findAll((node: any) => node.props && node.props.onRequestClose && 'visible' in node.props)[0];
  expect(modal.props.visible).toBe(false);
  expect(words()).toContain('WhatsAppSheet');
});

it('an older server without WhatsApp shows no WhatsApp row', () => {
  expect(show('soon').words()).not.toContain('Vincular WhatsApp');
});

it('WhatsApp: anyone can open the way to link it', async () => {
  mockLink = {
    state: 'none', code: null, codeAt: null, phoneHint: null, reason: null, reasonMessage: null, linkedAt: null,
    lastSyncAt: null, ownPhoneHint: null, suggestedPhone: null, consentVersion: 4, consentOutdated: false, notices: [],
  };
  const { words, press } = show('soon');
  expect(words()).toContain('respondes desde aquí');
  await press('Vincular WhatsApp');
  expect(words()).toContain('WhatsAppSheet');
});

it('Gmail linking is closed: no list, no sign-up, only someone already linked sees it', () => {
  for (const state of ['off', 'soon', 'full', 'request', 'waiting', 'waiting_full', 'left'] as GmailState[]) {
    const words = show(state).words();
    expect(words).not.toContain('Avisos de facturas, vencimientos y viajes');
    expect(words).not.toContain('Sí, avísame: Gmail');
  }
  expect(show('paused', true).words()).toContain('Avisos de facturas, vencimientos y viajes');
  expect(show('connected', true).words()).toContain('Abrir mi correo');
});

it('Gmail linking is closed: an invitation from before offers no way to link', () => {
  // Founder, 2026-12-21: Gmail linking is not going to be used; her own mail comes by forwarding instead.
  for (const ready of [false, true]) {
    const { words } = show('invited', ready);
    expect(words()).not.toContain('Conectar Gmail');
    expect(words()).not.toContain('Tienes cupo');
  }
});

it('a calendar connected before, lost on this phone: says so and offers it back', async () => {
  mockMemory = { connectedBefore: true, googleCalendarViaGmail: true };
  const { words } = show('connected', true, true);
  await act(async () => {
    await new Promise<void>((resolve) => { setImmediate(() => resolve()); });
  });
  expect(words()).toContain('Ya no está conectado en este teléfono');
  expect(words()).toContain('Volver a conectar');
  expect(words()).toContain('Tu Google Calendar ya lo leo a través de tu Gmail.');
});

it('never connected: the plain way in', async () => {
  const { words } = show('connected', true, true);
  await act(async () => {
    await new Promise<void>((resolve) => { setImmediate(() => resolve()); });
  });
  expect(words()).toContain('Conectar calendario');
  expect(words()).not.toContain('Ya no está conectado');
});
