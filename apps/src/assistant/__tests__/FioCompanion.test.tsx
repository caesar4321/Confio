import React from 'react';
import renderer, {act} from 'react-test-renderer';
import FioCompanion from '../FioCompanion';

jest.mock('../FioScene', () => 'FioScene');
jest.mock('../AssistantMascot', () => 'AssistantMascot');

it('greets, pays attention, rests, wakes and leaves operations alone', async () => {
  jest.useFakeTimers();
  let tree!: renderer.ReactTestRenderer;
  const show = (opts: Partial<React.ComponentProps<typeof FioCompanion>>) =>
    <FioCompanion active mood="idle" {...opts} />;
  const update = async (opts: Partial<React.ComponentProps<typeof FioCompanion>>) => {
    await act(async () => tree.update(show(opts)));
  };
  const pose = () => tree.root.findByProps({testID: 'fio-companion'}).props.children.props;
  const pet = async () => {
    await act(async () => {tree.root.findByProps({testID: 'fio-companion'}).props.onPress();});
  };
  try {
    await act(async () => {tree = renderer.create(show({entering: true}));});
    expect(pose().scene).toBe('welcome');
    await update({composing:true});
    expect(pose().mood).toBe('review');
    await update({mood:'thinking'});
    expect(pose().mood).toBe('listening');
    await act(async () => {jest.advanceTimersByTime(500);});
    expect(pose().mood).toBe('thinking');
    await update({reaction:'empathy'});
    expect(pose().mood).toBe('concerned');
    await update({reaction:'joy'});
    expect(pose().mood).toBe('happy');
    await update({reaction:'paid'});
    expect(pose().mood).toBe('idle');
    await act(async () => {jest.advanceTimersByTime(45001);});
    expect(pose().scene).toBe('sleep');
    await pet();
    expect(pose().mood).toBe('happy');
    await update({scene:'search', reaction:'joy'});
    await pet();
    expect(pose().scene).toBe('search');
    await update({protectedTurn:true, reaction:'joy'});
    await pet();
    expect(pose().mood).toBe('idle');
  } finally {
    await act(async () => tree.unmount());
    jest.useRealTimers();
  }
});
