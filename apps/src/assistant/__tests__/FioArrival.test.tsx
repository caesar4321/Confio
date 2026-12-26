import React from 'react';
import renderer, {act} from 'react-test-renderer';
import {AccessibilityInfo, AppState, Animated, View} from 'react-native';
import {FioArrival, FioDock, arrivalPose, landing} from '../FioArrival';
import {cancelFioLaunch, launchAvailable} from '../fioLaunchGate';

jest.mock('../FioScene', () => 'FioScene');

it('uses local time unless a real activity takes priority', () => {
  expect([4, 5, 9, 10, 21, 22].map(hour => arrivalPose(undefined, hour))).toEqual([
    'sleep',
    'brief',
    'brief',
    'welcome',
    'welcome',
    'sleep',
  ]);
  for (const pose of ['brief', 'deal', 'negotiate'] as const) expect(arrivalPose(pose, 23)).toBe(pose);
});

it('measures relative to the overlay, skipping clipped and unlaid out targets', () => {
  const root = [5, 32, 390, 750];
  expect(landing(root, [20, 550, 48, 48])).toMatchObject({x: 39, y: 542, diameter: 48});
  expect(landing(root, [20, 80, 104, 104])).toMatchObject({x: 67, y: 100, diameter: 104});
  for (const y of [0, -300, 750, NaN]) expect(landing(root, [20, y, 48, 48])).toBeNull();
  expect(landing(root, [20, 50, 0, 0])).toBeNull();
});

it('waits for a real image, runs once, and yields to a tap without blocking the chat', async () => {
  jest.useFakeTimers();
  const state = AppState.currentState;
  AppState.currentState = 'active';
  jest.spyOn(AccessibilityInfo, 'isReduceMotionEnabled').mockResolvedValue(false);
  const timing = jest.spyOn(Animated, 'timing');
  const setup = (
    <>
      <FioDock active size={48} scene="deal">
        {null}
      </FioDock>
      <FioArrival />
    </>
  );
  let tree!: renderer.ReactTestRenderer;
  try {
    await act(async () => {
      tree = renderer.create(setup);
    });
    for (const view of tree.root.findAllByType(View)) {
      view.instance.measureInWindow.mockImplementation((cb: (...coords: number[]) => void) => {
        if (view.props.pointerEvents === 'none') cb(0, 40, 375, 730);
        else cb(15, 410, 48, 48);
      });
    }
    act(() => {
      jest.advanceTimersByTime(40);
    });
    const welcome = tree.root.findByProps({scene: 'welcome'});
    expect(welcome.props.slideIn).toBe(false);
    expect(launchAvailable()).toBe(true);
    act(() => welcome.props.onReady());
    expect(launchAvailable()).toBe(false);
    expect(timing).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({
        useNativeDriver: true,
        isInteraction: false,
      }),
    );
    act(() => {
      jest.advanceTimersByTime(630);
    });
    expect(tree.root.findAllByProps({scene: 'deal', slideIn: false})).toHaveLength(1);
    act(() => cancelFioLaunch());
    expect(tree.root.findAllByProps({testID: 'fio-arrival'})).toHaveLength(0);
    act(() => tree.unmount());
    await act(async () => {
      tree = renderer.create(setup);
    });
    act(() => {
      jest.advanceTimersByTime(100);
    });
    expect(tree.root.findAllByProps({testID: 'fio-arrival'})).toHaveLength(0);
  } finally {
    act(() => tree?.unmount());
    AppState.currentState = state;
    jest.restoreAllMocks();
    jest.useRealTimers();
  }
});
