import React from 'react';
import {AccessibilityInfo, AppState, Pressable} from 'react-native';
import renderer, {act} from 'react-test-renderer';
import {LoginPreview} from '../LoginPreview';

jest.mock(
  '../../assistant/FioScene',
  () =>
    ({scene}: {scene: string}) =>
      require('react').createElement('View', {testID: scene}),
);
jest.mock('react-native-vector-icons/Feather', () => 'Icon');

let tree: renderer.ReactTestRenderer;
const state = AppState.currentState;
beforeEach(() => {
  jest.useFakeTimers();
  AppState.currentState = 'active';
  jest.spyOn(AccessibilityInfo, 'isReduceMotionEnabled').mockResolvedValue(false);
  jest.spyOn(AccessibilityInfo, 'isScreenReaderEnabled').mockResolvedValue(false);
});
afterEach(() => {
  act(() => tree?.unmount());
  AppState.currentState = state;
  jest.restoreAllMocks();
  jest.useRealTimers();
});
async function show(br = false) {
  await act(async () => {
    tree = renderer.create(<LoginPreview active compact br={br} />);
  });
}
const see = (id: string) => expect(tree.root.findByProps({testID: id})).toBeTruthy();
const advance = () => act(() => jest.advanceTimersByTime(8500));
it('starts with negotiation and rotates through all four scenes', async () => {
  await show();
  see('negotiate');
  for (const scene of ['brief', 'search', 'wait', 'negotiate']) {
    advance();
    see(scene);
  }
});
it('keeps the chosen Pix example on screen', async () => {
  await show(true);
  const pix = tree.root.findAllByType(Pressable).find((x) => x.props.accessibilityLabel === 'Pix')!;
  act(() => pix.props.onPress());
  advance();
  see('wait');
  expect(JSON.stringify(tree.toJSON())).toContain('Café da Praça');
});
it.each(['reader', 'motion', 'inactive'])('does not rotate when %s', async (flag) => {
  if (flag === 'reader') jest.spyOn(AccessibilityInfo, 'isScreenReaderEnabled').mockResolvedValue(true);
  if (flag === 'motion') jest.spyOn(AccessibilityInfo, 'isReduceMotionEnabled').mockResolvedValue(true);
  if (flag === 'inactive') AppState.currentState = 'background';
  await show();
  advance();
  see('negotiate');
});
