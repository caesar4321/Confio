// «¿Quién te invitó?»: one answer, set once. It is also the person's
// invitation to Cuenta inteligente when they need one. No bonuses, no program.
import React from 'react';
import { Text as RNText, TextInput as RNTextInput } from 'react-native';
import renderer, { act } from 'react-test-renderer';

const mockCheck = jest.fn();
const mockSet = jest.fn();
jest.mock('@apollo/client', () => ({
  gql: (s: TemplateStringsArray) => s.join(''),
  useMutation: (doc: string) => (doc.includes('CheckReferralStatus')
    ? [mockCheck, { loading: false }]
    : [mockSet, { loading: false }]),
}));
jest.mock('react-native-safe-area-context', () => ({ useSafeAreaInsets: () => ({ top: 0, bottom: 0, left: 0, right: 0 }) }));
jest.mock('../common/AppText', () => ({ Text: require('react-native').Text, TextInput: require('react-native').TextInput }));
jest.mock('../common/Button', () => {
  const { TouchableOpacity, Text } = require('react-native');
  return { Button: ({ title, onPress }: any) => <TouchableOpacity onPress={onPress}><Text>{title}</Text></TouchableOpacity> };
});

import { ReferralInputModal } from '../ReferralInputModal';

const texts = (tree: renderer.ReactTestRenderer) =>
  tree.root.findAllByType(RNText).map((n) => [n.props.children].flat(Infinity).join(''));
const press = async (tree: renderer.ReactTestRenderer, label: string) => {
  const node = tree.root.findAll((n) => typeof n.props.onPress === 'function'
    && n.findAllByType(RNText).some((t) => [t.props.children].flat(Infinity).join('') === label)).pop();
  if (!node) throw new Error(`nothing pressable says ${label}`);
  await act(async () => { await node.props.onPress(); });
};

async function mount() {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<ReferralInputModal visible onClose={jest.fn()} />); });
  return tree;
}

beforeEach(() => {
  jest.clearAllMocks();
  mockCheck.mockResolvedValue({ data: { checkReferralStatus: { existingReferrer: null } } });
});

it('asks «¿Quién te invitó?», says it counts for Cuenta inteligente, and promises nothing', async () => {
  const tree = await mount();
  const shown = texts(tree).join(' ');
  expect(texts(tree)).toContain('¿Quién te invitó?');
  expect(shown).toMatch(/Cuenta inteligente/);
  expect(shown).toMatch(/una vez/);
  expect(shown).not.toMatch(/bono|programa|en cualquier momento|referidor|US\$|recompensa/i);
  await act(async () => tree.unmount());
});

it('registers the @usuario and says who invited them', async () => {
  mockSet.mockResolvedValue({ data: { setReferrer: { success: true } } });
  const tree = await mount();
  await act(async () => { tree.root.findByType(RNTextInput).props.onChangeText('julian'); });
  await press(tree, 'Registrar');
  expect(mockSet).toHaveBeenCalledWith({ variables: { referrerIdentifier: '@julian', referralType: 'friend' } });
  const shown = texts(tree);
  expect(shown).toEqual(expect.arrayContaining(['Listo.', 'Te invitó @julian.']));
  expect(shown.join(' ')).not.toMatch(/Referidor Registrado/i);
  await act(async () => tree.unmount());
});

it('someone already invited sees who, and cannot set it again', async () => {
  mockCheck.mockResolvedValue({ data: { checkReferralStatus: { existingReferrer: 'ana' } } });
  const tree = await mount();
  expect(texts(tree)).toContain('Te invitó @ana.');
  expect(tree.root.findAllByType(RNTextInput)).toHaveLength(0);
  await act(async () => tree.unmount());
});
