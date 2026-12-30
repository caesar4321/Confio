import React from 'react';
import { Modal } from 'react-native';
import renderer, { act } from 'react-test-renderer';

import { ReferralSuccessModal } from '../ReferralSuccessModal';

it('gives its three seconds from when it is on screen, each time', async () => {
  jest.useFakeTimers();
  try {
    const closed = jest.fn();
    let tree!: renderer.ReactTestRenderer;
    const show = (visible: boolean) => act(async () => {
      const element = <ReferralSuccessModal visible={visible} onClose={() => closed()} />;
      if (tree) tree.update(element); else tree = renderer.create(element);
    });
    const wait = (ms: number) => act(async () => { jest.advanceTimersByTime(ms); });
    for (const times of [1, 2]) {
      await show(true);
      await wait(10_000); // behind another window
      expect(closed).toHaveBeenCalledTimes(times - 1);
      await act(async () => { tree.root.findByType(Modal).props.onShow(); });
      await wait(2_000);
      await show(true); // the screen under it renders again
      await wait(1_000);
      expect(closed).toHaveBeenCalledTimes(times);
      await show(false);
    }
    await act(async () => { tree.unmount(); });
  } finally { jest.useRealTimers(); }
});
