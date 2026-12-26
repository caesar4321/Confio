import React from 'react';
import renderer, {act} from 'react-test-renderer';
import {AccessibilityInfo, AppState, Animated, View} from 'react-native';
import {FioArrival, FioDock} from '../FioArrival';
import {cancelFioLaunch, launchAvailable} from '../fioLaunchGate';

jest.mock('../FioScene', () => 'FioScene');

it('keeps the same figure through a slow load and a gap before the avatar mounts', async () => {
  jest.useFakeTimers();
  const old = AppState.currentState;
  AppState.currentState = 'active';
  jest.spyOn(AccessibilityInfo, 'isReduceMotionEnabled').mockResolvedValue(false);
  const timing = jest.spyOn(Animated, 'timing');
  const show = (stage: 'loading' | 'gap' | 'chat') => (
    <>
      {stage !== 'gap' && (
        <FioDock key={stage} active waiting={stage === 'loading'} size={stage === 'loading' ? 124 : 48}>
          {null}
        </FioDock>
      )}
      <FioArrival />
    </>
  );
  let tree!: renderer.ReactTestRenderer;
  const measure = (loading: boolean) => {
    for (const v of tree.root.findAllByType(View)) {
      // React Native's test views share a prototype mock. Measure each node independently.
      v.instance.measureInWindow = jest.fn((cb: (...dims: number[]) => void) => {
        if (v.props.pointerEvents === 'none') cb(0, 40, 375, 730);
        else if (loading) cb(125, 300, 124, 124);
        else cb(15, 410, 48, 48);
      });
    }
    act(() => {
      jest.advanceTimersByTime(40);
    });
  };
  try {
    await act(async () => {
      tree = renderer.create(show('loading'));
    });
    measure(true);
    act(() => tree.root.findByProps({scene: 'welcome'}).props.onReady());
    act(() => {
      jest.advanceTimersByTime(3500);
    });
    const idle = tree.root.findByProps({scene: 'listen'});
    expect(idle.props.waiting).toBe(true);
    act(() => idle.props.onReady());
    expect(launchAvailable()).toBe(true);
    act(() => tree.update(show('gap')));
    act(() => {
      jest.advanceTimersByTime(120);
    });
    await act(async () => {
      tree.update(show('chat'));
    });
    measure(false);

    expect(tree.root.findByProps({scene: 'listen'})).toBe(idle);
    expect(tree.root.findAllByProps({scene: 'welcome'})).toHaveLength(0);
    expect(launchAvailable()).toBe(false);
    expect(timing).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({duration: 620}));
    act(() => cancelFioLaunch());
    expect(tree.root.findAllByProps({testID: 'fio-arrival'})).toHaveLength(0);
  } finally {
    act(() => tree?.unmount());
    AppState.currentState = old;
    jest.restoreAllMocks();
    jest.useRealTimers();
  }
});
