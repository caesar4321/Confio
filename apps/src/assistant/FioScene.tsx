import {useFioAsset} from './fioRemote';
import React, {useEffect, useState} from 'react';
import {AccessibilityInfo, AppState, Image, View, useWindowDimensions} from 'react-native';
import Animated, {
  Easing,
  cancelAnimation,
  useAnimatedStyle,
  useSharedValue,
  withRepeat,
  withTiming,
} from 'react-native-reanimated';

// The bundled sheets have 4 columns × 3 rows. Only short, bounded runs, even on long-lived tabs.
const clips = {
  welcome: [require('./fio/body/welcome.png'), 520, 3],
  brief: [require('./fio/body/brief.png'), 1300, 2],
  listen: [require('./fio/body/listen.png'), 1040, 6],
  search: [require('./fio/body/search.png'), 930, 4],
  negotiate: [require('./fio/body/negotiate.png'), 1250, 4],
  deal: [require('./fio/body/deal.png'), 840, 3],
  wait: [require('./fio/body/wait.png'), 1750, 2],
  paid: [require('./fio/body/paid.png'), 760, 2],
  alert: [require('./fio/body/alert.png'), 1100, 2],
  failed: [require('./fio/body/failed.png'), 1600, 1],
  sleep: [require('./fio/body/sleep.png'), 2400, 2],
} as const;
export type Scene = keyof typeof clips;

export default function FioScene({
  scene,
  size = 72,
  active = true,
  slideIn = true,
  waiting = false,
  onReady,
}: {
  scene: Scene;
  size?: number;
  active?: boolean;
  slideIn?: boolean;
  waiting?: boolean;
  onReady?: () => void;
}) {
  const {
    source,
    onError,
    ms: duration,
    cycles,
    cols,
    rows,
    sha,
  } = useFioAsset(`body.${scene}`, clips[scene][0]);
  const frames = cols * rows;
  const [motion, setMotion] = useState(false);
  const [front, setFront] = useState(AppState.currentState !== 'background');
  const {width} = useWindowDimensions();
  const position = useSharedValue(0);
  const entry = useSharedValue(0);
  useEffect(() => {
    let pending = true;
    const app = AppState.addEventListener('change', s => setFront(s === 'active'));
    const pref = AccessibilityInfo.addEventListener('reduceMotionChanged', reduced => {
      pending = false;
      setMotion(!reduced);
    });
    AccessibilityInfo.isReduceMotionEnabled()
      .then(r => {
        if (pending) setMotion(!r);
      })
      .catch(() => {});
    return () => {
      pending = false;
      app.remove();
      pref.remove();
    };
  }, []);
  useEffect(() => {
    position.value = 0;
    entry.value = 0;
    if (!motion || !active || !front) return;
    if ((slideIn || waiting) && scene === 'welcome') {
      entry.value = waiting ? -Math.min(width / 2 + size, 340) : -width;
      entry.value = withTiming(0, {duration: waiting ? 420 : 840, easing: Easing.out(Easing.quad)});
    }
    position.value = withRepeat(
      withTiming(frames, {duration: waiting ? Math.max(scene === 'listen' ? 1720 : 1050, duration) : duration, easing: Easing.linear}),
      waiting ? -1 : cycles,
    );
    return () => {
      cancelAnimation(position);
      cancelAnimation(entry);
    };
  }, [active, motion, front, slideIn, waiting, scene, sha, frames, duration, cycles, width, size, position, entry]);
  const slide = useAnimatedStyle(() => ({transform: [{translateX: entry.value}]}));
  const frame = useAnimatedStyle(() => {
    const n = Math.floor(position.value) % frames;
    return {transform: [{translateX: -(n % cols) * size}, {translateY: -Math.floor(n / cols) * size}]};
  });
  return (
    <Animated.View
      testID={'fio-' + scene}
      pointerEvents="none"
      style={[{width: size, height: size, direction: 'ltr', overflow: 'hidden'}, slide]}>
      <Animated.View style={[{width: size * cols, height: size * rows}, frame]}>
        <Image
          key={scene + sha}
          onLoad={onReady}
          onError={onError}
          accessible={false}
          fadeDuration={0}
          source={source}
          resizeMode="stretch"
          style={{width: size * cols, height: size * rows}}
        />
      </Animated.View>
    </Animated.View>
  );
}
