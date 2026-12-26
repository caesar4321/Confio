import {forgetImport, listenImport, offerImport, unpack} from '../fioImport';

test('only accepts a supported item paired with this share', () => {
  expect(unpack('FIO1|abc|reply|uno|dos', 'abc')).toEqual({kind: 'reply', value: 'uno|dos'});
  expect(unpack('FIO1|def|reply|uno', 'abc')).toBeUndefined();
  expect(unpack('FIO1|abc|pay|100', 'abc')).toBeUndefined();
  expect(unpack('FIO1|abc|reply|' + 'a'.repeat(4001), 'abc')).toBeUndefined();
});

test('queued share is consumed once and stale items expire', () => {
  jest.useFakeTimers();
  const receive = jest.fn();
  const item = {kind: 'audio' as const, value: 'test'};
  offerImport(item);
  listenImport(receive)();
  listenImport(receive)();
  offerImport(item);
  jest.advanceTimersByTime(120001);
  listenImport(receive)();
  expect(receive).toHaveBeenCalledTimes(1);
  forgetImport();
  jest.useRealTimers();
});
