import {listenDoor, openFioDoor} from '../fioDoors';

it('waits for the right account, cancels superseded requests and reports timeouts once', () => {
  jest.useFakeTimers();
  const unavailable = jest.fn();
  const open = jest.fn();
  try {
    const stop = listenDoor('old', open);
    openFioDoor('active', 'day', unavailable);
    expect(open).not.toHaveBeenCalled();
    stop();
    openFioDoor('active', 'desk', unavailable);
    listenDoor('active', open)();
    expect(open).toHaveBeenCalledWith('desk');
    jest.advanceTimersByTime(4000);
    expect(unavailable).not.toHaveBeenCalled();
    openFioDoor('active', 'day', unavailable);
    jest.advanceTimersByTime(4000);
    expect(unavailable).toHaveBeenCalledTimes(1);
    listenDoor('active', open)();
    expect(open).toHaveBeenCalledTimes(1);
  } finally {
    jest.useRealTimers();
  }
});
