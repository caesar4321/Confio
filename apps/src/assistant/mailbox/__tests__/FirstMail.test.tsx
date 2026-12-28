import React from 'react';
import {Pressable, Text} from 'react-native';
import renderer, {act} from 'react-test-renderer';
import FirstMail from '../FirstMail';

let mockLanguage = 'es';
jest.mock('../../../i18n/useAppLanguage', () => ({useAppLanguage: () => mockLanguage}));
jest.mock('../../../components/common/AppText', () => ({Text: require('react-native').Text}));
jest.mock('../../AssistantMascot', () => 'Fio');
jest.mock('react-native-vector-icons/Feather', () => 'Icon');

it.each(['es', 'pt'])('offers a choice without triggering an action on mount (%s)', async language => {
  mockLanguage = language;
  const copy = jest.fn(), guide = jest.fn(), draft = jest.fn();
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(<FirstMail copied={false} copy={copy} guide={guide} draft={draft} />);
  });
  const labels = tree.root.findAllByType(Text).map(t => t.props.children);
  expect(labels).toContain(language === 'pt' ? 'Escrever com o Fío' : 'Redactar con Fío');
  const buttons = tree.root.findAllByType(Pressable);
  expect(buttons).toHaveLength(3);
  [copy, guide, draft].forEach((fn, i) => {
    expect(fn).not.toHaveBeenCalled();
    buttons[i].props.onPress();
    expect(fn).toHaveBeenCalledTimes(1);
  });
  await act(async () => {
    tree.update(<FirstMail copied copy={copy} guide={guide} />);
  });
  expect(tree.root.findAllByType(Pressable)).toHaveLength(2);
  await act(async () => {tree.unmount();});
});
