import { fcmText } from '../fcmData';

it('keeps string identifiers intact and rejects nested Firebase data as routing text', () => {
  expect(fcmText('000123')).toBe('000123');
  expect(fcmText({ id: '000123' })).toBeUndefined();
  expect(fcmText(['p2p/trade/3'])).toBeUndefined();
  expect(fcmText(undefined)).toBeUndefined();
});
