import type * as Gate from '../fioLaunchGate';

function freshGate() {
  let gate!: typeof Gate;
  jest.isolateModules(() => {
    gate = require('../fioLaunchGate');
  });
  return gate;
}

it('cannot start after a deep link, interruption or touch while the image loads', () => {
  const gate = freshGate();
  gate.cancelFioLaunch();
  expect(gate.claimLaunch(jest.fn())).toBe(false);
});

it('cannot replay on a remount, and releases the interruption callback', () => {
  const gate = freshGate();
  const cancel = jest.fn();
  expect(gate.claimLaunch(cancel)).toBe(true);
  gate.releaseLaunch();
  gate.cancelFioLaunch();
  expect(cancel).not.toHaveBeenCalled();
  expect(gate.claimLaunch(cancel)).toBe(false);
});

it('does not surprise a user who returns later', () => {
  const gate = freshGate();
  const clock = jest.spyOn(Date, 'now').mockReturnValue(Date.now() + 16000);
  try {
    expect(gate.launchAvailable()).toBe(false);
  } finally {
    clock.mockRestore();
  }
});
