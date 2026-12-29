jest.mock('react-native-vector-icons/Feather', () => 'Icon');
import React from 'react';
import {Pressable, Text} from 'react-native';
import renderer, {act} from 'react-test-renderer';
import {
  invoiceDraft,
  FioProjects,
  projectNote,
  projectType,
} from '../FioProjects';

const mockMutate = jest.fn();
const mockExport = jest.fn();
jest.mock('@apollo/client', () => ({
  gql: (s: string[]) => s[0],
  useApolloClient: () => ({mutate: mockMutate}),
}));
jest.mock('react-native-share', () => ({
  open: (opts: any) => mockExport(opts),
}));

it('normalizes dictated notes and handles long messages safely', () => {
  expect(projectNote('Hola\n\t mundo')).toBe('Hola mundo');
  expect(projectNote('a'.repeat(219) + '🌷')).toHaveLength(219);
  expect(projectType('Gasté 45 en tela')).toBe('ledger');
  expect(projectType('viagem a São Paulo')).toBe('trip');
});

it('exports a blank workbook separately from an invitation', async () => {
  const invite = jest.fn();
  const reply = (data: any) => ({
    data: {fioProject: {result: JSON.stringify(data)}},
  });
  mockMutate
    .mockResolvedValueOnce(
      reply([
        {
          id: '1',
          version: 'v1',
          title: 'Taller',
          currency: 'USD',
          kind: 'ledger',
          entries: [],
        },
      ]),
    )
    .mockResolvedValueOnce(reply({work: '3', file: 'YWJj'}));
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <FioProjects
        br={false}
        source=""
        answer=""
        draft={jest.fn()}
        invite={invite}
        refresh={jest.fn()}
      />,
    );
  });
  for (const label of ['Taller', 'Plantilla Excel']) {
    const b = tree.root
      .findAllByType(Pressable)
      .find(x =>
        x
          .findAllByType(Text)
          .some(t => String(t.props.children).includes(label)),
      );
    await act(async () => {
      b!.props.onPress();
    });
  }
  expect(mockMutate.mock.calls[1][0].variables.op).toBe('export');
  expect(mockExport.mock.calls[0][0].url).toContain(';base64,YWJj');
  expect(invite).not.toHaveBeenCalled();
  act(() => tree.unmount());
});

it('routes the actual invoice question to Caja and leaves uncertain totals blank', () => {
  expect(
    projectType(
      'Si escaneo facturas, puedes hacer contabilidad y darme Excel archivo?',
    ),
  ).toBe('ledger');
  const row = 'Caja | 2026-12-05 | Taller | MXN | 350,50';
  expect(invoiceDraft(row)).toEqual({
    date: '2026-12-05',
    note: 'Taller',
    amount: '350.50',
    currency: 'MXN',
  });
  for (const bad of [
    row + '\n' + row,
    row.replace('12-05', '02-31'),
    row.replace('MXN', '$'),
    row.replace('350,50', '3.500,50'),
  ])
    expect(invoiceDraft(bad)).toBeUndefined();
});

it('walks from a blank list to invoice review, explicit save, and export without an automatic invite', async () => {
  const answer = 'Caja | 2026-12-05 | Taller | MXN | 350.50';
  const book = {
    id: '4',
    title: 'Ventas',
    entries: [],
    currency: 'MXN',
    kind: 'ledger',
    version: 'v1',
  };
  const reply = (data: any) => ({
    data: {fioProject: {result: JSON.stringify(data)}},
  });
  mockMutate
    .mockClear()
    .mockResolvedValueOnce(reply([]))
    .mockResolvedValueOnce(reply(book))
    .mockResolvedValueOnce(
      reply({
        ...book,
        version: 'v2',
        entries: [{date: '2026-12-05', note: 'Taller', amount: '-350.50'}],
      }),
    );
  const invite = jest.fn();
  const back = {current: null} as React.MutableRefObject<
    null | (() => boolean)
  >;
  Object.defineProperty(globalThis, 'crypto', {
    configurable: true,
    value: {getRandomValues: (a: Uint8Array) => a},
  });
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <FioProjects
        br={false}
        backRef={back}
        source=""
        answer={answer}
        draft={jest.fn()}
        invite={invite}
        refresh={jest.fn()}
      />,
    );
  });
  const tap = async (label: string) => {
    const b = tree.root
      .findAllByType(Pressable)
      .find(x =>
        x
          .findAllByType(Text)
          .some(t => String(t.props.children).includes(label)),
      );
    expect(b).toBeDefined();
    await act(async () => {
      b!.props.onPress();
    });
  };
  await tap('Caja');
  act(() =>
    tree.root
      .findByProps({accessibilityLabel: 'Nombre'})
      .props.onChangeText('Ventas'),
  );
  await tap('Crear · Caja');
  expect(JSON.parse(mockMutate.mock.calls[1][0].variables.data).currency).toBe(
    'MXN',
  );
  await tap('Revisar factura');
  expect(mockMutate).toHaveBeenCalledTimes(2);
  await tap('Confirmar y guardar');
  expect(JSON.parse(mockMutate.mock.calls[2][0].variables.data)).toMatchObject({
    date: '2026-12-05',
    note: 'Taller',
    amount: '-350.50',
  });
  await tap('Exportar a Excel');
  expect(
    tree.root
      .findAllByType(Text)
      .some(x => x.props.children === 'Excel · XLSX'),
  ).toBe(true);
  act(() => {
    back.current!();
  });
  expect(
    tree.root.findAllByType(Text).some(x => x.props.children === 'Ventas'),
  ).toBe(true);
  expect(invite).not.toHaveBeenCalled();
  act(() => tree.unmount());
});
