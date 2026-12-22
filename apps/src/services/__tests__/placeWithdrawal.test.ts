// The one copy of "create the order, then fund it once" (withdrawal screen and chat form).
const mockFace = jest.fn(async (_purpose: string, run: () => Promise<unknown>) => run());
jest.mock('../faceStepUp', () => {
  class FaceCheckError extends Error {}
  return { FaceCheckError, isFaceStepUpRequired: () => false, withFaceStepUp: (p: string, run: any) => mockFace(p, run) };
});
import { FaceCheckError } from '../faceStepUp';
import { fundingWarning, placeWithdrawal, withdrawalMicros } from '../placeWithdrawal';

const answer = (order: any) => async () => ({ data: { createRampOrder: order } });
const ORDER = { success: true, orderId: 'o-1', nextStep: 'WAIT_FOR_USDC_TRANSFER', paymentDetails: '{}' };

beforeEach(() => mockFace.mockClear());

it('orders what was typed, never above the balance, floored', () => {
  expect(withdrawalMicros(10_000_000n, 25)).toBe(10_000_000n);
  expect(withdrawalMicros(30_000_000n, 25.1234567)).toBe(25_123_456n);
  expect(withdrawalMicros(30_000_000n, 0)).toBe(30_000_000n);
});

it('funds a created order once and says nothing when it went out', async () => {
  const fund = jest.fn(async () => ({ status: 'submitted' }));
  const placed = await placeWithdrawal({ createOrder: answer(ORDER), fund });
  expect(placed).toMatchObject({ kind: 'created', warning: null, order: { orderId: 'o-1' } });
  expect(fund).toHaveBeenCalledTimes(1);
  expect(mockFace.mock.calls[0][0]).toBe('withdrawal');
});

it('never funds an order that was refused, or one that asks for no transfer', async () => {
  const fund = jest.fn(async () => ({ status: 'submitted' }));
  expect(await placeWithdrawal({ createOrder: answer({ success: false, error: 'no' }), fund })).toEqual({ kind: 'refused', error: 'no' });
  expect(await placeWithdrawal({ createOrder: answer(null), fund })).toMatchObject({ kind: 'refused' });
  expect(await placeWithdrawal({ createOrder: answer({ ...ORDER, nextStep: 'WAIT' }), fund })).toMatchObject({ kind: 'created', funding: null });
  expect(fund).not.toHaveBeenCalled();
});

it('a cancelled face check is no withdrawal; a lost answer is thrown and funds nothing', async () => {
  const fund = jest.fn();
  mockFace.mockRejectedValueOnce(new (FaceCheckError as any)('x'));
  expect(await placeWithdrawal({ createOrder: answer(ORDER), fund })).toEqual({ kind: 'cancelled' });
  await expect(placeWithdrawal({ createOrder: async () => { throw new Error('network'); }, fund })).rejects.toThrow('network');
  expect(fund).not.toHaveBeenCalled();
});

it('an unknown outcome is never told as a failure', () => {
  expect(fundingWarning({ status: 'unknown' })).toContain('Es posible que ya se haya enviado');
  expect(fundingWarning({ status: 'skipped' })).toContain('no enviamos nada');
  expect(fundingWarning({ status: 'failed', reason: 'x' })).toContain('No pudimos iniciar');
  expect(fundingWarning({ status: 'submitted' })).toBeNull();
  expect(fundingWarning(null)).toBeNull();
});
