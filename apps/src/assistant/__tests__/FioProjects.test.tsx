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
