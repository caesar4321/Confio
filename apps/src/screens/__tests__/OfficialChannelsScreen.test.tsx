import React from 'react';
import { Linking, Pressable } from 'react-native';
import renderer, { act } from 'react-test-renderer';
import OfficialChannelsScreen from '../OfficialChannelsScreen';

let mockLanguage = 'es';
jest.mock('../../i18n/useAppLanguage', () => ({ useAppLanguage: () => mockLanguage }));
jest.mock('../../assistant/FioFace', () => 'FioFace');
jest.mock('react-native-vector-icons/Feather', () => 'Icon');
jest.mock('@react-navigation/native', () => ({ useNavigation: () => ({}) }));
jest.mock('../../components/common/AppText', () => ({ Text: require('react-native').Text }));
jest.mock('../../navigation/Header', () => ({ Header: 'Header' }));
jest.mock('../../services/homeNavAnalytics', () => ({ logHomeNav: jest.fn() }));

it.each(['es', 'pt'])('opens the correct official links in %s and switches locally', async lang => {
  mockLanguage = lang;
  const open = jest.spyOn(Linking, 'openURL').mockResolvedValue(true as any);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<OfficialChannelsScreen />); });
  for (const br of [lang === 'pt', lang !== 'pt']) {
    const links = tree.root.findAllByType(Pressable).filter(n => n.props.accessibilityRole === 'link' && typeof n.props.onPress === 'function');
    expect(links).toHaveLength(4);
    open.mockClear();
    links.forEach(n => n.props.onPress());
    const handle = br ? 'confio4brasil' : 'confio4world';
    expect(open.mock.calls.map(c => c[0])).toEqual([
      'https://www.tiktok.com/@' + handle, 'https://www.instagram.com/' + handle + '/',
      'https://www.youtube.com/channel/' + (br ? 'UCX1uLqWxvP4u1mR3UAtwS6A' : 'UCNiWc8tG8ZRpMjXNlpBXRYg'),
      'https://www.facebook.com/' + (br ? '1496253223571435' : '105522788079123'),
    ]);
    await act(async () => tree.root.findAll(n => n.props.accessibilityState?.selected === false && typeof n.props.onPress === 'function')[0].props.onPress());
  }
  await act(async () => tree.unmount());
  open.mockRestore();
});
