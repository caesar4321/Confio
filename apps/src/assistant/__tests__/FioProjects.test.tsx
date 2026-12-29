jest.mock('react-native-vector-icons/Feather', () => 'Icon');
import React from 'react';
import {shareProject, exportError, mime} from '../projectExport';
import {Platform, Pressable, Text} from 'react-native';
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
        chat={jest.fn()}
        invite={invite}
        refresh={jest.fn()}
      />,
    );
  });
  for (const label of ['Ver', 'Plantilla Excel']) {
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
  expect(mockExport.mock.calls[0][0].useInternalStorage).toBe(true);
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

import {openProject, proposalFor, ProjectChat} from '../ProjectChat';
it('saves the current proposal once, only after a tap, and keeps exporting in chat', async () => {
  Object.defineProperty(globalThis, 'crypto', {
    configurable: true,
    value: {getRandomValues: (a: Uint8Array) => a},
  });
  const book = {
    kind: 'trip',
    id: '',
    entries: [],
    currency: '',
    title: 'Viaje',
    version: '',
    reminder: '',
  };
  const scope = openProject(book, false);
  expect(scope.screen).toMatch(/^project:trip:0:es:/);
  expect(
    proposalFor(scope, JSON.stringify({...book, id: '4'})),
  ).toBeUndefined();
  expect(
    proposalFor(
      scope,
      'Si escaneo facturas, puedes hacer contabilidad y darme Excel archivo?',
    ),
  ).toBeUndefined();
  const proposal = proposalFor(
    scope,
    JSON.stringify({
      kind: 'trip',
      title: 'Guadalajara',
      date: '2026-12-29',
      note: 'Mercado a las 9',
    }),
  );
  const result = {
    ...book,
    title: 'Guadalajara',
    entries: [proposal],
    id: '3',
    version: 'v1',
  };
  mockMutate.mockClear().mockResolvedValueOnce({
    data: {fioProject: {result: JSON.stringify(result)}},
  });
  const change = jest.fn();
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(
      <ProjectChat
        scope={{...scope, proposal}}
        blocked={false}
        composing={false}
        br={false}
        change={change}
      />,
    );
  });
  expect(mockMutate).not.toHaveBeenCalled();
  const save = tree.root
    .findAllByType(Pressable)
    .find(b =>
      b.findAllByType(Text).some(t => t.props.children === 'Guardar'),
    )!;
  await act(async () => {
    save.props.onPress();
    save.props.onPress();
  });
  expect(mockMutate).toHaveBeenCalledTimes(1);
  expect(mockMutate.mock.calls[0][0].variables.op).toBe('start');
  expect(change.mock.calls[0][0].book).toEqual(result);
  const saved = change.mock.calls[0][0];
  await act(async () =>
    tree.update(
      <ProjectChat
        scope={saved}
        br={false}
        blocked={false}
        composing={false}
        change={change}
      />,
    ),
  );
  mockExport.mockClear();
  for (const [label, format] of [
    ['Excel', 'xlsx'],
    ['PDF', 'pdf'],
    ['CSV', 'csv'],
  ]) {
    mockMutate.mockResolvedValueOnce({
      data: {fioProject: {result: JSON.stringify({file: 'YWJj'})}},
    });
    const button = tree.root
      .findAllByType(Pressable)
      .find(b => b.findAllByType(Text).some(t => t.props.children === label))!;
    await act(async () => {
      button.props.onPress();
    });
    const variables =
      mockMutate.mock.calls[mockMutate.mock.calls.length - 1][0].variables;
    expect(variables.op).toBe('export');
    expect(JSON.parse(variables.data)).toEqual({
      id: '3',
      version: 'v1',
      format,
    });
  }
  expect(mockExport).toHaveBeenCalledTimes(3);
  for (const [opts] of mockExport.mock.calls) {
    expect(opts.useInternalStorage).toBe(true);
    expect(opts.failOnCancel).toBe(false);
  }
  act(() => tree.unmount());
});

it.each(['xlsx', 'pdf', 'csv'] as const)(
  'uses private cache and one extension for %s',
  async format => {
    const os = Platform.OS;
    try {
      for (const device of ['android', 'ios'] as const) {
        Object.assign(Platform, {OS: device});
        mockExport.mockResolvedValueOnce({dismissedAction: true});
        await shareProject(format, 'YWJj', 'ledger');
        const opts = mockExport.mock.calls[mockExport.mock.calls.length - 1][0];
        expect(opts).toMatchObject({
          type: mime[format],
          url: 'data:' + mime[format] + ';base64,YWJj',
          useInternalStorage: true,
          failOnCancel: false,
        });
        expect(opts.filename.split('.').slice(1)).toEqual(
          device === 'ios' ? [format] : [],
        );
      }
    } finally {
      Object.assign(Platform, {OS: os});
    }
  },
);

it('distinguishes a failed handoff from a stale or absent document', async () => {
  mockExport.mockClear();
  await expect(shareProject('csv', '')).rejects.toThrow('FIO_NO_FILE');
  expect(mockExport).not.toHaveBeenCalled();
  mockExport.mockRejectedValueOnce(new Error('private path'));
  await expect(shareProject('pdf', 'YWJj')).rejects.toThrow('FIO_SHARE_FAILED');
  expect(exportError(new Error('FIO_SHARE_FAILED'), false)).toContain(
    'menú para compartir',
  );
  expect(exportError(new Error('FIO_REFRESH'), true)).toContain(
    'projeto mudou',
  );
});

it('shows business tax details and the due date before saving', () => {
  const {details} = require('../LedgerTools');
  const row = {
    purpose: 'business',
    taxes: {IVA: '16.00'},
    pending: true,
    due: '2027-01-09',
  };
  expect(details(row, false)).toBe(
    'Negocio · IVA 16.00 · Pendiente 2027-01-09',
  );
  expect(details(row, true)).toContain('Negócio');
});

it('shares the accountant package as a private cached zip', async () => {
  await shareProject('zip', 'YWJj', 'ledger');
  expect(mockExport).toHaveBeenLastCalledWith(
    expect.objectContaining({
      type: 'application/zip',
      url: 'data:application/zip;base64,YWJj',
      useInternalStorage: true,
    }),
  );
});

it('separates open amounts from the book balance and labels unpaid rows', async () => {
  const book = {
    id: '7',
    version: 'v7',
    title: 'Caja',
    kind: 'ledger',
    currency: 'MXN',
    entries: [
      {date: '2026-01-10', note: 'Trabajo', amount: '300'},
      {date: '2026-01-11', note: 'Taxi', amount: '-70', pending: true},
    ],
  };
  mockMutate.mockReset().mockResolvedValueOnce({
    data: {fioProject: {result: JSON.stringify([book])}},
  });
  let view!: renderer.ReactTestRenderer;
  await act(async () => {
    view = renderer.create(
      <FioProjects
        br={false}
        chat={jest.fn()}
        invite={jest.fn()}
        refresh={jest.fn()}
      />,
    );
  });
  await act(async () => {
    view.root
      .findAllByType(Pressable)
      .find(b => b.findAllByType(Text).some(t => t.props.children === 'Ver'))!
      .props.onPress();
  });
  const rows = view.root
    .findAllByType(Text)
    .map(t => React.Children.toArray(t.props.children).join(''));
  expect(rows.some(x => x.includes('MXN 300.00'))).toBe(true);
  expect(rows.some(x => x.includes('Pendiente'))).toBe(true);
  expect(rows.some(x => x.includes('230.00'))).toBe(false);
});

it('confirms a correction in chat without adding another expense', async () => {
  const before = {date: '2026-01-10', note: 'Taxi', amount: '-80', key: 'k'};
  const book = {
    id: '7',
    version: 'v7',
    title: 'Caja',
    kind: 'ledger',
    currency: 'MXN',
    entries: [before],
    reminder: '',
  };
  const proposal = {...book, before, editKey: 'k', ...before, amount: '-90'};
  const scope = {...openProject(book, false), proposal};
  expect(scope.screen.endsWith(':v2')).toBe(true);
  mockMutate.mockReset().mockResolvedValueOnce({
    data: {fioProject: {result: JSON.stringify(book)}},
  });
  let view!: renderer.ReactTestRenderer;
  await act(async () => {
    view = renderer.create(
      <ProjectChat
        scope={scope}
        br={false}
        change={jest.fn()}
        blocked={false}
        composing={false}
      />,
    );
  });
  expect(mockMutate).not.toHaveBeenCalled();
  await act(async () => {
    view.root
      .findAllByType(Pressable)
      .find(b =>
        b.findAllByType(Text).some(t => t.props.children === 'Corregir'),
      )!
      .props.onPress();
  });
  expect(mockMutate.mock.calls[0][0].variables.op).toBe('edit');
});

it('opens analysis once from the book and releases the chat lock', async () => {
  const book = {
    id: '7',
    version: 'v7',
    title: 'Caja',
    kind: 'ledger',
    currency: 'MXN',
    entries: [],
    reminder: '',
    openAnalysis: true,
  };
  const scope = openProject(book, false);
  const lock = {current: false};
  const stats = {
    months: [],
    unknown: 0,
    matches: {},
    payable: '0',
    receivable: '0',
  };
  mockMutate
    .mockReset()
    .mockResolvedValueOnce({
      data: {fioProject: {result: JSON.stringify(stats)}},
    });
  let view!: renderer.ReactTestRenderer;
  const render = (blocked: boolean) => (
    <ProjectChat
      scope={scope}
      lock={lock}
      br={false}
      change={jest.fn()}
      blocked={blocked}
      composing={false}
    />
  );
  await act(async () => {
    view = renderer.create(render(false));
  });
  expect(mockMutate.mock.calls[0][0].variables.op).toBe('analysis');
  expect(lock.current).toBe(false);
  await act(async () => {
    view.update(render(true));
  });
  await act(async () => {
    view.update(render(false));
  });
  expect(mockMutate).toHaveBeenCalledTimes(1);
});
