import { confirmedPose, chatPose } from '../fioSignals';
const idle = {listening: false, speaking: false, thinking: false, composing: false, meeting: false, error: false};
it('celebrates only settled receipts', () => {
  for (const s of ['PAID', 'CONFIRMED', 'completed']) expect(confirmedPose(s)).toBe('paid');
  for (const s of [undefined, 'SUBMITTED', 'CANCELLED', 'pending', 'unknown']) expect(confirmedPose(s)).toBeUndefined();
  expect(confirmedPose('REVERTED')).toBe('failed');
});
it('separates real task cues and prioritizes the current interaction', () => {
  expect(chatPose({...idle, meeting:true})).toBe('welcome');
  expect(chatPose({...idle, listening:true, signal:'deal'})).toBe('listen');
  expect(chatPose({...idle, thinking:true, signal:'search'})).toBe('search');
  expect(chatPose({...idle, thinking:true, signal:'deal'})).toBeUndefined();
  expect(chatPose({...idle, composing:true, signal:'brief'})).toBeUndefined();
  expect(chatPose({...idle, error:true, signal:'deal'})).toBe('failed');
  for (const signal of ['deal','negotiate','brief']) expect(chatPose({...idle, signal})).toBe(signal);
  for (const signal of ['search','paid','unknown']) expect(chatPose({...idle, signal})).toBeUndefined();
});
