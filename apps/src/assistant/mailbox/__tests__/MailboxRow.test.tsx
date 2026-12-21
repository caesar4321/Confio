import React from 'react';
import { act, create } from 'react-test-renderer';

import MailboxRow from '../MailboxRow';

const mockQuery = jest.fn();
jest.mock('@apollo/client', () => ({ gql: () => ({}), useApolloClient: () => ({ query: mockQuery }) }));
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('../../../components/common/AppText', () => {
  const RN = require('react-native');
  return { Text: RN.Text };
});

const texts = (tree: ReturnType<typeof create>) => tree.root.findAllByType(require('react-native').Text)
  .map((node) => [].concat(node.props.children).join(''));

async function render(answer: unknown) {
  mockQuery.mockReset();
  mockQuery.mockResolvedValue(answer);
  let tree!: ReturnType<typeof create>;
  await act(async () => { tree = create(<MailboxRow onOpen={jest.fn()} />); });
  return tree;
}

describe('MailboxRow', () => {
  it('is always there, even before or without an answer from the server', async () => {
    const older = await render({ data: undefined, errors: [{ message: 'Cannot query field' }] });
    expect(texts(older)).toEqual(expect.arrayContaining(['Correo de Confío IA', 'Tu propia dirección de correo']));
    const off = await render({ data: { agentMailbox: { available: false, address: null, unread: 0 } } });
    expect(texts(off)).toEqual(expect.arrayContaining(['Abrir mi correo']));
  });

  it('shows the address and how many are unread', async () => {
    const tree = await render({ data: { agentMailbox: { available: true, address: 'maria.k7qz@ia.confio.lat', unread: 3 } } });
    expect(texts(tree)).toEqual(expect.arrayContaining(['maria.k7qz@ia.confio.lat', '3', 'Abrir mi correo']));
    expect(mockQuery).toHaveBeenCalledWith(expect.objectContaining({ errorPolicy: 'all', variables: { offset: 0, limit: 1 } }));
  });

  it('asks her to pick an address before there is one', async () => {
    const tree = await render({ data: { agentMailbox: { available: false, needsAddress: true, domain: 'ia.confio.lat', address: null, unread: 0 } } });
    expect(texts(tree)).toEqual(expect.arrayContaining(['Elige tu dirección @ia.confio.lat', 'Elegir mi dirección']));
  });

  it('survives a failed read', async () => {
    mockQuery.mockReset();
    mockQuery.mockRejectedValue(new Error('offline'));
    let tree!: ReturnType<typeof create>;
    await act(async () => { tree = create(<MailboxRow onOpen={jest.fn()} />); });
    expect(texts(tree)).toEqual(expect.arrayContaining(['Correo de Confío IA']));
  });
});
