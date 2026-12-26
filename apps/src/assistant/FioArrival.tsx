import React, {useEffect, useRef, useState, useSyncExternalStore} from 'react';
import {AccessibilityInfo, Animated, AppState, Dimensions, Easing, StyleSheet, View} from 'react-native';
import FioScene, {type Scene} from './FioScene';
import {cancelFioLaunch, claimLaunch, launchAvailable, releaseLaunch} from './fioLaunchGate';

let nextId = 0;
type Dock = {id: number; waiting: boolean; node: View; opacity: Animated.Value; scene?: Scene};
let dock: Dock | null = null;
const listeners = new Set<() => void>();
const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
};
const snapshot = () => dock;
function publish(next: Dock | null) {
  dock = next;
  listeners.forEach(fn => fn());
}

// Only the visible conversation's real profile can be a landing point.
export function FioDock({
  children,
  active,
  waiting = false,
  scene,
  size,
}: {
  children: React.ReactNode;
  active: boolean;
  waiting?: boolean;
  scene?: Scene;
  size: number;
}) {
  const ref = useRef<View>(null);
  const [opacity] = useState(() => new Animated.Value(1));
  const pose = useRef(scene);
  pose.current = scene;
  React.useLayoutEffect(() => {
    if (!active || !ref.current || !launchAvailable()) return;
    const target = {
      id: ++nextId,
      waiting,
      node: ref.current,
      opacity,
      get scene() {
        return pose.current;
      },
    };
    publish(target);
    return () => {
      if (dock !== target) return;
      if (!waiting) {
        publish(null);
        return;
      }
      // FlatList can mount the avatar a few frames after the loading slot
      // disappears. A new dock always supersedes this bounded handoff.
      setTimeout(() => {
        if (dock === target) {
          publish(null);
          cancelFioLaunch();
        }
      }, 350);
    };
  }, [active, opacity, waiting]);
  return (
    <Animated.View ref={ref} collapsable={false} style={{opacity, width: size, height: size}}>
      {children}
    </Animated.View>
  );
}

export function arrivalPose(scene: Scene | undefined, hour: number): Scene {
  if (scene === 'brief' || scene === 'deal' || scene === 'negotiate') return scene;
  if (hour < 5 || hour >= 22) return 'sleep';
  return hour < 10 ? 'brief' : 'welcome';
}

type Landing = {x: number; y: number; width: number; height: number; diameter: number};
export function landing(root: number[], avatar: number[]): Landing | null {
  const [left, top, width, height] = root;
  const [x, y, w, h] = avatar;
  if (
    ![...root, ...avatar].every(Number.isFinite) ||
    width < 200 ||
    height < 240 ||
    w <= 0 ||
    h <= 0 ||
    x < left ||
    y < top ||
    x + w > left + width ||
    y + h > top + height
  )
    return null;
  return {x: x - left + w / 2, y: y - top + h / 2, width, height, diameter: Math.min(w, h)};
}

// Below the lock screen, outside the inverted/clipped message list. Nothing
// here participates in navigation, layout, touch handling or splash timing.
export function FioArrival() {
  const target = useSyncExternalStore(subscribe, snapshot);
  const [allowed, setAllowed] = useState<boolean | null>(null);
  const ended = allowed === false;
  useEffect(() => {
    if (ended || !launchAvailable()) return;
    let live = true;
    const abort = () => {
      cancelFioLaunch();
      if (live) setAllowed(false);
    };
    const app = AppState.addEventListener('change', state => {
      if (state === 'background') abort();
    });
    const pref = AccessibilityInfo.addEventListener('reduceMotionChanged', reduced => {
      if (reduced) abort();
    });
    const initialWidth = Dimensions.get('window').width;
    const resize = Dimensions.addEventListener('change', ({window}) => {
      if (Math.abs(window.width - initialWidth) > 32) abort();
    });
    AccessibilityInfo.isReduceMotionEnabled()
      .then(reduced => {
        if (!live) return;
        if (reduced || AppState.currentState === 'background') abort();
        else setAllowed(true);
      })
      .catch(() => {
        if (live) abort();
      });
    const timer = setTimeout(abort, 12000);
    return () => {
      live = false;
      clearTimeout(timer);
      app.remove();
      pref.remove();
      resize.remove();
    };
  }, [ended]);
  return allowed && target ? <Flight target={target} /> : null;
}

function Flight({target}: {target: Dock}) {
  const layer = useRef<View>(null);
  const [destination, setDestination] = useState<{id: number; point: Landing} | null>(null);
  const [origin, setOrigin] = useState<Landing | null>(null);
  const point = destination?.id === target.id ? destination.point : null;
  const [loaded, setLoaded] = useState(false);
  const [done, setDone] = useState(false);
  const [progress] = useState(() => new Animated.Value(0));
  const [pose, setPose] = useState<Scene>('welcome');
  const [showPose, setShowPose] = useState(false);
  React.useLayoutEffect(() => {
    // The loading slot and real profile swap in one commit. Keep the same
    // sprite mounted while the profile settles in the inverted list.
    let live = true;
    let tries = 0;
    let timer: ReturnType<typeof setTimeout>;
    const measure = () => {
      if (!live) return;
      if (++tries < 15) timer = setTimeout(measure, 100);
      layer.current?.measureInWindow((...root) => {
        if (live)
          target.node?.measureInWindow((...avatar) => {
            const next = landing(root, avatar);
            if (live && next) {
              live = false;
              clearTimeout(timer);
              if (target.waiting) setOrigin(next);
              else setDestination({id: target.id, point: next});
            }
          });
      });
    };
    const stop = setTimeout(() => {
      if (live && !target.waiting) {
        live = false;
        setDone(true);
        cancelFioLaunch();
      }
    }, 1600);
    const frame = requestAnimationFrame(measure);
    return () => {
      live = false;
      clearTimeout(timer);
      clearTimeout(stop);
      cancelAnimationFrame(frame);
    };
  }, [target]);

  useEffect(() => {
    if (!target.waiting || !loaded || done) return;
    const idle = setTimeout(() => setPose('listen'), 1060);
    return () => clearTimeout(idle);
  }, [target.waiting, loaded, done]);

  React.useLayoutEffect(() => {
    if (!loaded || !origin || done) return;
    target.opacity.setValue(0);
    return () => target.opacity.setValue(1);
  }, [target, loaded, origin, done]);

  useEffect(() => {
    if (!point || !loaded || done) return;
    if (!claimLaunch(() => setDone(true))) {
      setDone(true);
      return;
    }
    let live = true;
    const options = {duration: origin ? 620 : 1580, useNativeDriver: true, isInteraction: false};
    const run = Animated.parallel([
      Animated.timing(progress, {...options, toValue: 1, easing: Easing.linear}),
      Animated.timing(target.opacity, {...options, toValue: 1, delay: origin ? 430 : 1390, duration: 180}),
    ]);
    target.opacity.setValue(0);
    const change = origin
      ? undefined
      : setTimeout(() => {
          setPose(arrivalPose(target.scene, new Date().getHours()));
        }, 610);
    run.start(({finished}) => {
      if (live && finished) setDone(true);
    });
    return () => {
      live = false;
      releaseLaunch();
      clearTimeout(change);
      run.stop();
      target.opacity.setValue(1);
    };
  }, [point, loaded, done, progress, target, origin]);
  if (done) return null;

  const {width, height, x, y, diameter} = point || {width: 0, height: 0, x: 0, y: 0, diameter: 0};
  const size = origin?.diameter ?? Math.min(184, width * 0.44, height * 0.3);
  const mid = width / 2,
    floor = height * 0.55;
  const curve = (inputRange: number[], outputRange: number[]) =>
    progress.interpolate({inputRange, outputRange, extrapolate: 'clamp'});
  return (
    <View
      ref={layer}
      collapsable={false}
      style={StyleSheet.absoluteFill}
      pointerEvents="none"
      accessibilityElementsHidden
      importantForAccessibility="no-hide-descendants">
      {(origin || point) && (
        <Animated.View
          testID="fio-arrival"
          style={{
            position: 'absolute',
            left: -size / 2,
            top: -size / 2,
            opacity: curve([0, 0.89, 1], [1, 1, 0]),
            transform: origin
              ? [
                  {translateX: curve([0, 0.14, 0.82, 1], [origin.x, origin.x, x, x])},
                  {
                    translateY: curve(
                      [0, 0.1, 0.34, 0.84, 1],
                      [origin.y, origin.y + 4, origin.y + (y - origin.y) * 0.25 - 28, y, y],
                    ),
                  },
                  {scale: curve([0, 0.1, 0.24, 0.85, 1], [1, 0.95, 1.04, diameter / size, diameter / size])},
                  {
                    rotate: progress.interpolate({
                      inputRange: [0, 0.38, 0.85, 1],
                      outputRange: ['0deg', x < origin.x ? '-9deg' : '9deg', '0deg', '0deg'],
                    }),
                  },
                ]
              : [
                  {
                    translateX: curve(
                      [0, 0.18, 0.31, 0.39, 0.44, 0.69, 0.78, 0.91, 1],
                      [-size, mid * 0.35, mid * 0.88, mid + 8, mid, mid, mid + (x - mid) * 0.15, x, x],
                    ),
                  },
                  {
                    translateY: curve(
                      [0, 0.12, 0.19, 0.26, 0.33, 0.38, 0.43, 0.69, 0.78, 0.91, 1],
                      [
                        floor,
                        floor - 18,
                        floor,
                        floor - 15,
                        floor,
                        floor - 8,
                        floor,
                        floor,
                        Math.min(floor, y) - 36,
                        y,
                        y,
                      ],
                    ),
                  },
                  {
                    scale: curve(
                      [0, 0.36, 0.4, 0.48, 0.69, 0.76, 0.91, 1],
                      [0.76, 1, 0.93, 1, 1, 1.06, diameter / size, diameter / size],
                    ),
                  },
                  {
                    rotate: progress.interpolate({
                      inputRange: [0, 0.35, 0.41, 0.5, 0.7, 0.8, 0.93],
                      outputRange: ['10deg', '8deg', '-6deg', '0deg', '0deg', '-12deg', '0deg'],
                    }),
                  },
                ],
          }}>
          {!showPose && (
            <FioScene
              scene="welcome"
              size={size}
              slideIn={false}
              waiting={!!origin}
              onReady={() => setLoaded(true)}
            />
          )}
          {pose !== 'welcome' && (
            <View style={StyleSheet.absoluteFill}>
              <FioScene
                scene={pose}
                size={size}
                slideIn={false}
                waiting={!!origin}
                onReady={() => setShowPose(true)}
              />
            </View>
          )}
        </Animated.View>
      )}
    </View>
  );
}
