import {cents, clock, formatParts, fioCopy} from '../fioTasks';
test('rejects ambiguous amounts and times', () => {
  expect(cents('1.234,56')).toBe(-1);
  expect(cents('15,06')).toBe(1506);
  expect(clock('24:00')).toBe(-1);
  expect(clock('09:05')).toBe(545);
});
test('uses local stops and Portuguese placeholders', () => {
  expect(formatParts([545], ['Cusco'], true, false)).toBe('09:05  Cusco');
  expect(formatParts([123], [], false, true)).toBe('Pessoa 1  ·  1,23');
  expect(Object.keys(fioCopy(true))).toEqual(Object.keys(fioCopy(false)));
});
