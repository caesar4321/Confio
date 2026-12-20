import {useFioAsset} from './fioRemote';
import React, { useEffect, useState } from 'react';
import { AccessibilityInfo, AppState } from 'react-native';
import Animated, { cancelAnimation, Easing, useAnimatedStyle, useSharedValue, withRepeat, withSequence, withTiming } from 'react-native-reanimated';
import FioFace, { type MascotMood } from './FioFace';
export type { MascotMood } from './FioFace';

export function callMood(state: string, muted: boolean): MascotMood {
  if (state === 'speaking') return 'talking';
  if (state === 'thinking') return 'thinking';
  if (state === 'connecting') return 'working';
  if (muted) return 'muted';
  return state === 'listening' ? 'listening' : 'idle';
}

// Degrees, lift, period in ms, repetitions. Only active operations loop.
const motion: Record<MascotMood, [number, number, number, number]> = {
  idle: [4, 1, 760, 1], thinking: [-9, 1, 760, -1], listening: [7, 2, 550, -1],
  talking: [-2, 3, 180, -1], working: [0, 3, 450, -1], happy: [5, 5, 240, 2],
  concerned: [-6, 0, 360, 1], review: [-10, -2, 450, 1], muted: [0, 0, 0, 0],
};

type Props = { size?: number; mood?: MascotMood; animated?: boolean };
export default function AssistantMascot({ size = 56, mood = 'idle', animated = true }: Props) {
  if (!animated) return <FioFace size={size} mood={mood} />;
  return <MovingFio size={size} mood={mood} />;
}

function MovingFio({ size, mood }: Required<Omit<Props, 'animated'>>) {
  const [active, setActive] = useState(AppState.currentState !== 'background');
  const [reduced, setReduced] = useState(true);
  const phase = useSharedValue(0);
  const [tilt, lift, , defaultCount] = motion[mood];
  const {ms: duration, cycles, sha} = useFioAsset(`face.${mood}`, 0);
  const count = mood === 'muted' ? 0 : cycles || defaultCount;
  useEffect(() => {
    let live = true;
    const app = AppState.addEventListener('change', s => setActive(s === 'active'));
    const pref = AccessibilityInfo.addEventListener('reduceMotionChanged', value => {
      live = false;
      setReduced(value);
    });
    AccessibilityInfo.isReduceMotionEnabled().then(value => { if (live) setReduced(value); }).catch(() => {});
    return () => { live = false; app.remove(); pref.remove(); };
  }, []);
  useEffect(() => {
    phase.value = 0;
    if (!active || reduced || !count) return;
    const opts = { duration, easing: Easing.inOut(Easing.quad) };
    phase.value = withRepeat(withSequence(withTiming(1, opts), withTiming(0, opts)), count);
    return () => cancelAnimation(phase);
  }, [active, reduced, phase, mood, sha, duration, count]);
  const style = useAnimatedStyle(() => ({
    transform: [{ translateY: -phase.value * size * lift / 112 }, { rotate: (phase.value * tilt) + 'deg' as `${number}deg` }],
  }));
  return <Animated.View pointerEvents="none" style={[{ width: size, height: size }, style]}>
    <FioFace size={size} mood={mood} phase={phase} />
  </Animated.View>;
}
