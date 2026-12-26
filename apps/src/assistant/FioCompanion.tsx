import React, {useEffect, useState} from 'react';
import {Pressable} from 'react-native';
import AssistantMascot, {type MascotMood} from './AssistantMascot';
import FioScene, {type Scene} from './FioScene';
import {cueLabel} from './fioSignals';

type Props = {
  active: boolean;
  mood: MascotMood;
  scene?: Scene;
  reaction?: string | null;
  size?: number;
  entering?: boolean;
  composing?: boolean;
  protectedTurn?: boolean;
  onPet?: () => void;
  onOpenTasks?: () => void;
  portuguese?: boolean;
};

export default function FioCompanion({
  active,
  mood,
  scene,
  reaction,
  size = 48,
  entering,
  composing,
  protectedTurn,
  onPet,
  onOpenTasks,
  portuguese,
}: Props) {
  const [tap, setTap] = useState(0);
  const [petting, setPetting] = useState(false);
  const [rest, setRest] = useState(false);
  const [ears, setEars] = useState(false);
  const busy = !!scene || mood !== 'idle' || protectedTurn;
  useEffect(() => {
    if (!active || busy) setPetting(false);
    if (!petting) return;
    const timer = setTimeout(() => setPetting(false), 1250);
    return () => clearTimeout(timer);
  }, [active, busy, petting, tap]);
  useEffect(() => {
    setRest(false);
    if (!active || busy || composing || entering) return;
    const timer = setTimeout(() => setRest(true), 45000);
    return () => clearTimeout(timer);
  }, [active, busy, composing, entering, tap, reaction]);
  useEffect(() => {
    const listen = active && mood === 'thinking' && !scene;
    setEars(listen);
    if (!listen) return;
    const timer = setTimeout(() => setEars(false), 480);
    return () => clearTimeout(timer);
  }, [active, mood, scene]);

  const [depart, setDepart] = useState(false);
  useEffect(() => {
    if (!active || mood !== 'thinking' || scene || protectedTurn) {
      setDepart(false);
      return;
    }
    setDepart(true);
    const timer = setTimeout(() => setDepart(false), 1250);
    return () => clearTimeout(timer);
  }, [active, mood, scene, protectedTurn]);
  let body = scene || (depart && mood === 'thinking' && onPet ? ('welcome' as const) : undefined);
  let face = mood;
  if (ears && mood === 'thinking' && !scene) face = 'listening';
  if (!busy) {
    if (petting) face = reaction === 'empathy' ? 'listening' : 'happy';
    else if (composing) face = 'review';
    else if (entering) body = 'welcome';
    else if (rest) body = 'sleep';
    else if (reaction === 'empathy') face = 'concerned';
    else if (reaction === 'playful' || reaction === 'joy') face = 'happy';
    else if (reaction === 'curious') face = 'review';
  }
  const picture = body ? (
    <FioScene key={tap} scene={body} size={size} active={active} />
  ) : (
    <AssistantMascot key={tap} size={Math.round(size * 0.86)} mood={face} animated={active} />
  );
  // Even on a payment card a tap can only replay the current pose.
  return (
    <Pressable
      testID="fio-companion"
      accessibilityRole="button"
      accessibilityLabel={body && cueLabel[body] ? 'Fío · ' + cueLabel[body] : 'Fío'}
      accessibilityHint={
        onOpenTasks ? (portuguese ? 'Abrir minhas tarefas' : 'Abrir mis tareas') : portuguese
          ? busy
            ? 'Repetir o gesto'
            : 'Abrir minhas tarefas'
          : busy
            ? 'Repetir el gesto'
            : 'Abrir mis tareas'
      }
      disabled={!active}
      onPress={() => {
        if (onOpenTasks) {
          onOpenTasks();
          return;
        }
        if (!busy && !composing && onPet) {
          onPet();
          return;
        }
        setTap(n => n + 1);
        setPetting(!busy);
      }}
      style={{width: size, height: size, alignItems: 'center', justifyContent: 'center'}}
    >
      {picture}
    </Pressable>
  );
}
