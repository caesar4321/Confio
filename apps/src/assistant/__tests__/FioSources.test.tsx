import React from 'react';
import {Pressable, Text, TextInput} from 'react-native';
import renderer, {act} from 'react-test-renderer';
import FioSources, {ConnectedTask, ConnectionHint} from '../FioSources';
const mockRun = jest.fn();
const mockQueries = jest.fn();
jest.mock('@apollo/client', () => ({
  gql: (parts: string[]) => parts[0],
  useQuery: (query: string, opts: any) => mockQueries(query, opts),
  useMutation: () => [mockRun],
}));
const data = {
  whatsAppLink: {state: 'linked', notices: [{id: '8', chat: 'Hotel', preview: 'Hola'}]},
  agentMailbox: {
    address: 'user@example.com',
    available: true,
    mails: [
      {id: '9', sender: 'Hotel', subject: 'Booking', verifiedDomain: 'example.com'},
      {id: '10', sender: 'Private', codeUsed: true, verifiedDomain: 'example.com'},
    ],
  },
};
let tree: renderer.ReactTestRenderer;
beforeEach(() => {
  jest.clearAllMocks();
  mockQueries.mockReturnValue({data});
});
afterEach(() => {
  act(() => tree.unmount());
});
async function press(label: string) {
  const p = tree.root
    .findAllByType(Pressable)
    .find(b => b.findAllByType(Text).some(t => t.props.children === label));
  expect(p).toBeTruthy();
  await act(async () => {
    await p!.props.onPress();
  });
}
it.each(['wa', 'mail'] as const)('prepares %s only for a selected item', async source => {
  const finish = jest.fn();
  act(() => {
    tree = renderer.create(
      <FioSources br={false} source={source} finish={finish} change={jest.fn()} lock={jest.fn()} />,
    );
  });
  expect(mockQueries.mock.calls.slice(0, 2).map(q => q[1].skip)).toEqual([
    source !== 'wa',
    source !== 'mail',
  ]);
  expect(tree.root.findAllByType(Text).some(t => t.props.children === 'Private')).toBe(false);
  await press('Hotel');
  expect(mockRun).not.toHaveBeenCalled();
  if (source === 'wa') {
    act(() => tree.root.findByType(TextInput).props.onChangeText('Confirmar'));
    mockRun.mockResolvedValueOnce({data: {prepareWhatsAppReply: {success: true}}});
    await press('Preparar borrador en el chat');
    expect(mockRun).toHaveBeenCalledWith({
      variables: {noticeId: '8', instructions: 'Confirmar'},
      refetchQueries: ['GetAssistantThread'],
    });
    expect(finish).toHaveBeenCalledWith();
  } else {
    mockRun.mockResolvedValueOnce({
      data: {fioMailReplyPreview: {sender: 'hotel@example.com', draft: 'Hola'}},
    });
    await press('Crear borrador con Fío');
    expect(finish).not.toHaveBeenCalled();
    await press('Revisé el texto · Llevar al chat');
    expect(finish).toHaveBeenCalledWith(expect.stringContaining('hotel@example.com'));
    expect(mockRun).toHaveBeenCalledTimes(1);
  }
});
it.each(['group', 'search', 'quote', 'mail'])('stages %s in the composer', async task => {
  const stage = jest.fn();
  act(() => {
    tree = renderer.create(<ConnectedTask br task={task} stage={stage} />);
  });
  act(() => tree.root.findByType(TextInput).props.onChangeText('Hotel'));
  await press('Revisar no chat');
  expect(stage).toHaveBeenCalledWith(expect.stringContaining('Hotel'));
  expect(mockRun).not.toHaveBeenCalled();
});

it('hides stale previews when WhatsApp requires consent again', () => {
  mockQueries.mockReturnValue({data: {whatsAppLink: {...data.whatsAppLink, consentOutdated: true}}});
  act(() => {
    tree = renderer.create(
      <FioSources br={false} source="wa" finish={jest.fn()} change={jest.fn()} lock={jest.fn()} />,
    );
  });
  const labels = tree.root.findAllByType(Text).map(t => t.props.children);
  expect(labels).not.toContain('Hotel');
  expect(labels).toContain('Renueva el permiso de WhatsApp.');
});

it('offers permission review only for a relevant disconnected service and keeps paste optional', async () => {
  const connect = jest.fn();
  const paste = jest.fn();
  const show = (request: string) => <ConnectionHint request={request} br={false} connect={connect} paste={paste}/>;
  act(() => { tree = renderer.create(show('Busca en mi WhatsApp')); });
  expect(tree.root.findAllByType(Pressable)).toHaveLength(0);
  mockQueries.mockReturnValue({data: {whatsAppLink: {state: 'gone'}}});
  act(() => tree.update(show('No quiero conectar WhatsApp')));
  expect(tree.root.findAllByType(Pressable)).toHaveLength(0);
  act(() => tree.update(show('Lee mis mensajes de WhatsApp')));
  await press('Pegar para responder');
  expect(paste).toHaveBeenCalledTimes(1);
  expect(connect).not.toHaveBeenCalled();
  await press('Revisar permisos');
  expect(connect).toHaveBeenCalledTimes(1);
});
