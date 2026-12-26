import React from 'react';
import renderer, {act} from 'react-test-renderer';
import {Pressable, Text} from 'react-native';
import {FioCommunity} from '../FioCommunity';
const mockEvent = jest.fn();
const mockNavigate = jest.fn();
jest.mock('../../services/fioCommunity', () => ({communityEvent: (s: string) => mockEvent(s)}));
jest.mock('../../contexts/AccountContext', () => ({
  useAccount: () => ({activeAccount: {id: '1', type: 'personal'}}),
}));
jest.mock('../../i18n/useAppLanguage', () => ({useAppLanguage: () => 'es'}));
jest.mock('@react-navigation/native', () => ({useNavigation: () => ({navigate: mockNavigate})}));
jest.mock('../common/AppText', () => ({Text: require('react-native').Text}));
jest.mock('../../assistant/FioScene', () => 'Scene');
jest.mock('../../assistant/FioWorkPanel', () => 'Panel');
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('@apollo/client', () => ({
  gql: () => '',
  useQuery: () => ({
    data: {
      discoverFeed: {
        items: [{id: '15', sourceName: 'Ana', body: '#ConFio Una experiencia'}],
        hasMore: false,
      },
    },
  }),
}));
it('counts only visible visits, distinguishes trials, details, compose and stats', async () => {
  let tree!: renderer.ReactTestRenderer;
  const render = (visible: boolean) => (
    <FioCommunity visible={visible} refresh={0} stats={<Text>Stats</Text>} />
  );
  await act(async () => {
    tree = renderer.create(render(false));
  });
  expect(mockEvent).not.toHaveBeenCalled();
  await act(async () => {
    tree.update(render(true));
  });
  const press = (label: string) =>
    act(() => {
      tree.root
        .findAllByType(Pressable)
        .find(p => p.findAllByType(Text).some(t => String(t.props.children).includes(label)))!
        .props.onPress();
    });
  expect(tree.root.findAllByProps({children: 'Stats'})).toHaveLength(0);
  press('Confío en cifras');
  expect(tree.root.findAllByProps({children: 'Stats'}).length).toBeGreaterThan(0);
  press('Dividir la cuenta');
  press('Probar con Fío');
  const panel = tree.root.findByType('Panel' as any);
  expect(panel.props.example).toBe('split');
  act(() => {
    panel.props.onComplete();
    panel.props.dismiss();
  });
  press('Experiencias');
  press('Una experiencia');
  expect(mockNavigate).toHaveBeenCalledWith('DiscoverPostDetail', {contentItemId: 15});
  press('Contar mi experiencia');
  expect(mockNavigate).toHaveBeenCalledWith('CommunityCompose', {fioStory: true});
  expect(mockEvent.mock.calls.map(([action]) => action)).toEqual([
    'visit',
    'stats',
    'ideas',
    'try_split',
    'done_split',
    'stories',
    'story_open',
    'compose',
  ]);
  act(() => tree.unmount());
});
