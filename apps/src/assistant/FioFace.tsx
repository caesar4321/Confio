import {useFioAsset} from './fioRemote';
import React from 'react';
import { Image, View } from 'react-native';
import Animated, { type SharedValue, useAnimatedStyle } from 'react-native-reanimated';

// Rendered from the florist film's Fío rig. Frame zero is also the reduced-motion pose.
const portraits = {
  idle: [require('./fio/idle.png'), 1],
  listening: [require('./fio/listening.png'), 5],
  thinking: [require('./fio/thinking.png'), 5],
  talking: [require('./fio/talking.png'), 5],
  review: [require('./fio/review.png'), 1],
  working: [require('./fio/working.png'), 5],
  happy: [require('./fio/happy.png'), 5],
  concerned: [require('./fio/concerned.png'), 1],
  muted: [require('./fio/muted.png'), 1],
} as const;

export type MascotMood = keyof typeof portraits;

type Props = { size: number; mood: MascotMood; phase?: SharedValue<number> };

function Strip({ size, mood, phase }: Required<Props>) {
  const {source, cols: frames, onError, sha} = useFioAsset(`face.${mood}`, portraits[mood][0]);
  const step = useAnimatedStyle(() => ({
    transform: [{ translateX: -size * Math.round(phase.value * (frames - 1)) }],
  }));
  return (
    <Animated.View style={[{ width: size * frames, height: size }, step]}>
      <Image key={sha} onError={onError} accessible={false} fadeDuration={0} source={source} resizeMode="stretch" style={{ width: size * frames, height: size }} />
    </Animated.View>
  );
}

export default function FioFace({ size, mood, phase }: Props) {
  const {source, cols: frames, onError, sha} = useFioAsset(`face.${mood}`, portraits[mood][0]);
  return (
    <View pointerEvents="none" style={{ width: size, height: size, overflow: 'hidden', direction: 'ltr' }}>
      {phase && frames > 1 ? <Strip key={mood} size={size} phase={phase} mood={mood} /> :
        <Image key={mood + sha} onError={onError} accessible={false} fadeDuration={0} source={source} resizeMode="stretch" style={{ width: size * frames, height: size }} />}
    </View>
  );
}
