import React from 'react';
import {AccessibilityInfo} from 'react-native';
import renderer, {act} from 'react-test-renderer';
import FioScene, {type Scene} from '../FioScene';

const mockRepeat = jest.fn((p, _cycles) => p);
const mockTiming = jest.fn(v => v);
jest.mock('react-native-reanimated', () => ({
  __esModule: true,
  default: {View: require('react-native').View},
  useSharedValue: (v: number) => ({value: v}),
  useAnimatedStyle: (fn: () => object) => fn(),
  Easing: {linear: 'linear', quad: 'quad', out: () => 'out'},
  withRepeat: (...args: [number, number]) => mockRepeat(...args),
  withTiming: (v: number) => mockTiming(v),
  cancelAnimation: jest.fn(),
}));

afterEach(() => {
  jest.restoreAllMocks();
  jest.clearAllMocks();
});
const run = async (scene: Scene, reduced = false, active = true) => {
  jest.spyOn(AccessibilityInfo, 'isReduceMotionEnabled').mockResolvedValue(reduced);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(<FioScene scene={scene} active={active} />);
  });
  expect(tree.root.findAllByProps({testID: 'fio-' + scene}).length).toBeGreaterThan(0);
  await act(async () => tree.unmount());
};
it.each([
  'welcome',
  'brief',
  'listen',
  'search',
  'negotiate',
  'deal',
  'wait',
  'paid',
  'alert',
  'failed',
  'sleep',
] as Scene[])('runs a bounded 12-frame sequence for %s', async scene => {
  await run(scene);
  expect(mockRepeat).toHaveBeenCalledWith(12, expect.any(Number));
  expect(mockRepeat.mock.calls.every(([, n]) => n > 0 && n <= 6)).toBe(true);
  if (scene === 'welcome') expect(mockTiming).toHaveBeenCalledWith(0);
});
it('loops only for the visible cold start and stops when inactive', async () => {
  jest.spyOn(AccessibilityInfo, 'isReduceMotionEnabled').mockResolvedValue(false);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(<FioScene scene="listen" waiting slideIn={false} />);
  });
  expect(mockRepeat).toHaveBeenCalledWith(12, -1);
  mockRepeat.mockClear();
  await act(async () => {
    tree.update(<FioScene scene="listen" waiting slideIn={false} active={false} />);
  });
  expect(mockRepeat).not.toHaveBeenCalled();
  await act(async () => tree.unmount());
});

it('does not start movement under reduced motion', async () => {
  await run('welcome', true);
  expect(mockTiming).not.toHaveBeenCalled();
});
it('keeps inactive scenes still', async () => {
  await run('search', false, false);
  expect(mockTiming).not.toHaveBeenCalled();
});

it('leaves the horizontal path to the cold-start overlay while still cycling the sprite', async () => {
  jest.spyOn(AccessibilityInfo, 'isReduceMotionEnabled').mockResolvedValue(false);
  let tree!: renderer.ReactTestRenderer;
  await act(async () => {
    tree = renderer.create(<FioScene scene="welcome" slideIn={false} />);
  });
  expect(mockTiming).toHaveBeenCalledWith(12);
  expect(mockTiming).not.toHaveBeenCalledWith(0);
  await act(async () => tree.unmount());
});
