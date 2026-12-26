import React from 'react';
import {Pressable, ScrollView, StyleSheet, Text, TextInput} from 'react-native';
import renderer, {act} from 'react-test-renderer';
import FioWorkPanel from '../FioWorkPanel';
const mockShare = jest.fn().mockResolvedValue({});
const mockBoard = {
  username: 'ana',
  suggested: null,
  pending: [],
  recent: [{id: '1', messageId: '2', kind: 'group', createdAt: '2026-12-25T10:00:00Z'}],
  week: [{kind: 'group', count: 1}],
};
const mockFetch = jest.fn().mockResolvedValue({});
jest.mock('@apollo/client', () => ({
  gql: (t: string[]) => t[0],
  useQuery: () => ({data: {fioBoard: mockBoard}, refetch: mockFetch}),
  useMutation: (doc: string) => [
    async () => ({
      data: doc.includes('FioPreview')
        ? {fioPreview: {kind: 'group', username: 'ana', token: 'abc'}}
        : {fioTap: {ok: true}},
    }),
  ],
}));
jest.mock('react-native-safe-area-context', () => ({SafeAreaView: 'SafeAreaView'}));
jest.mock('react-native-share', () => ({open: (opts: any) => mockShare(opts)}));
jest.mock('react-native-get-random-values', () => ({}));
jest.mock('react-native-qrcode-svg', () => 'QRCode');
jest.mock('../FioScene', () => 'FioScene');
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('react-native-view-shot', () => {
  const R = require('react');
  return R.forwardRef((p: any, r: any) => {
    R.useImperativeHandle(r, () => ({capture: async () => 'file://mock.png'}));
    return p.children;
  });
});
it.each(['new', 'returning'])('keeps the %s onboarding examples in the same menu', async entryPath => {
  const saved = {...mockBoard};
  Object.assign(mockBoard, {entryPath, week: [], recent: []});
  let tree!: renderer.ReactTestRenderer;
  try {
    await act(async () => {
      tree = renderer.create(
        <FioWorkPanel
          embedded
          inline
          br={false}
          openSeq={0}
          onDraft={jest.fn()}
          recommendations={[{label: 'Pagar un QR', run: jest.fn()}]}
        />,
      );
    });
    const labels = tree.root
      .findByProps({testID: 'fio-home-menu'})
      .findAllByType(Text)
      .map(t => t.props.children);
    expect(labels).toEqual([
      entryPath === 'new' ? 'Ayúdame a responder' : 'Consultar el cambio',
      'Dividir la cuenta',
      'Pagar un QR',
      '+ Más tareas',
    ]);
    expect(
      tree.root.findAllByType(Text).some(t => String(t.props.children).includes('Tu dinero y tu día')),
    ).toBe(false);
  } finally {
    await act(async () => tree?.unmount());
    Object.assign(mockBoard, saved, {entryPath: undefined});
  }
});
it.each([false, true])('limits the home to three unique recommendations and one menu, pt=%s', async br => {
  const run = jest.fn();
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <FioWorkPanel
        embedded
        inline
        br={br}
        openSeq={0}
        onDraft={jest.fn()}
        openStocks={run}
        recommendations={['A', 'a', 'B', 'C', 'D'].map(label => ({label, run}))}
      />,
    );
  });
  const menu = tree.root.findByProps({testID: 'fio-home-menu'});
  expect(menu.findAllByType(Text).map(t => t.props.children)).toEqual([
    'A',
    'B',
    'C',
    br ? '+ Mais tarefas' : '+ Más tareas',
  ]);
  expect(tree.root.findAllByType(Text).some(t => String(t.props.children).includes('Probar una tarea'))).toBe(
    false,
  );
  act(() => menu.findAllByType(Pressable)[3].props.onPress());
  expect(tree.root.findAllByType(Text).some(t =>
    t.props.children === (br ? 'Ações dos EUA' : 'Acciones de EE.UU.'),
  )).toBe(true);
  expect(run).not.toHaveBeenCalled();
  expect(
    tree.root
      .findAllByType(Text)
      .some(t => t.props.children === (br ? 'Resultados recentes' : 'Resultados recientes')),
  ).toBe(true);
  await act(async () => tree.unmount());
});

it('shows a real completed task and keeps group text out of the default share', async () => {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <FioWorkPanel
        br={false}
        lastId="2"
        lastBody="private group info"
        openSeq={0}
        inline
        onDraft={jest.fn()}
      />,
    );
  });
  const click = async (text: string) => {
    const item = tree.root
      .findAllByType(Pressable)
      .find(b => b.findAllByType(Text).some(t => String(t.props.children).includes(text)));
    expect(item).toBeTruthy();
    await act(async () => {
      await item!.props.onPress();
    });
  };
  await click('Ver mis resultados');
  await click('Vista previa');
  expect(mockShare).not.toHaveBeenCalled();
  await click('Compartir…');
  expect(mockShare).toHaveBeenCalledTimes(1);
  const {message} = mockShare.mock.calls[0][0];
  expect(message).not.toContain('private group info');
  expect(message).toContain('/invite/ANA?utm_medium=fio');
  expect(message).toContain('utm_term=abc');
  await act(async () => tree.unmount());
});

it.each([false, true])('keeps tasks reachable and lets Fío play without starting work, pt=%s', async br => {
  const draft = jest.fn();
  const connect = jest.fn();
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <FioWorkPanel
        embedded
        inline
        br={br}
        openSeq={0}
        recommendations={[]}
        onDraft={draft}
        connect={connect}
      />,
    );
  });
  try {
    const press = (text: string) => {
      const button = tree.root
        .findAllByType(Pressable)
        .find(b => b.findAllByType(Text).some(t => t.props.children === text));
      expect(button).toBeDefined();
      act(() => button!.props.onPress());
    };
    press(br ? '+ Mais tarefas' : '+ Más tareas');
    const scroll = tree.root.findByType(ScrollView);
    expect(StyleSheet.flatten(scroll.props.style).flex).toBe(1);
    expect(scroll.props.automaticallyAdjustKeyboardInsets).toBe(true);
    expect(scroll.props.nestedScrollEnabled).toBe(true);
    const labels = scroll.findAllByType(Text).map(t => t.props.children);
    expect(labels).toContain(br ? 'Resultados recentes' : 'Resultados recientes');
    expect(labels).toContain(br ? 'WhatsApp, e-mail e calendário' : 'WhatsApp, correo y calendario');
    const tap = () => act(() => tree.root.findByProps({testID: 'fio-task-mascot'}).props.onPress());
    tap();
    expect(tree.root.findByProps({scene: 'deal'})).toBeTruthy();
    tap();
    expect(tree.root.findByProps({scene: 'listen'})).toBeTruthy();
    expect(draft).not.toHaveBeenCalled();
    expect(connect).not.toHaveBeenCalled();
    press(br ? 'Dividir a conta' : 'Dividir la cuenta');
    const amount = tree.root.findByProps({placeholder: '100,00'});
    act(() => amount.props.onChangeText('125'));
    tap();
    expect(tree.root.findAllByType(TextInput)[0].props.value).toBe('125');
    press(br ? 'Voltar' : 'Volver');
    press(br ? 'Montar um roteiro' : 'Armar un itinerario');
    expect(tree.root.findAllByType(TextInput)[1].props.value).toBe('09:00');
  } finally {
    await act(async () => tree.unmount());
  }
});
