const mockMutate = jest.fn();
jest.mock('../../apollo/client', () => ({ apolloClient: { mutate: (...args: any[]) => mockMutate(...args) } }));

import { NativeModules } from 'react-native';
import {
  FACE_STEP_UP_MESSAGE,
  FaceCheckError,
  ensureFaceCheck,
  ensureFaceCheckSession,
  isFaceCheckActive,
  isFaceCaptureRunning,
  isFaceStepUpRequired,
  registerFaceCheckPresenter,
  runFaceCapture,
  withFaceStepUp,
} from '../faceStepUp';

const started = {
  data: {
    startFaceCheck: {
      success: true, sessionId: 'sess-1', region: 'eu-west-1', accessKeyId: 'AK',
      secretAccessKey: 'SK', sessionToken: 'ST', expiration: '2026-09-29T20:15:00+00:00',
    },
  },
};
const completed = (passed: boolean, error?: string) => ({
  data: { completeFaceCheck: { success: error === undefined || passed, passed, error } },
});
const pending = {
  data: { completeFaceCheck: {
    success: false, passed: false,
    error: 'Todavía estamos procesando tu verificación. Intenta de nuevo en unos segundos.',
  } },
};

describe('faceStepUp', () => {
  it('marks server-triggered captures active so app resume does not add an unlock scan', async () => {
    let finish!: (passed: boolean) => void;
    registerFaceCheckPresenter(() => new Promise(resolve => { finish = resolve; }));
    const capture = ensureFaceCheck('withdrawal');
    expect(isFaceCheckActive()).toBe(true);
    finish(true);
    await expect(capture).resolves.toBe(true);
    expect(isFaceCheckActive()).toBe(false);
  });
  const start = jest.fn();

  beforeEach(() => {
    jest.useRealTimers();
    mockMutate.mockReset();
    start.mockReset().mockResolvedValue('complete');
    (NativeModules as any).ConfioFaceLiveness = { start };
    registerFaceCheckPresenter(null);
  });

  it('recognizes both ways the server asks for a face', () => {
    expect(isFaceStepUpRequired('face_check')).toBe(true);
    expect(isFaceStepUpRequired(FACE_STEP_UP_MESSAGE)).toBe(true);
    expect(isFaceStepUpRequired('rate_limited')).toBe(false);
    expect(isFaceStepUpRequired(undefined)).toBe(false);
  });

  it('passes scoped credentials to the native capture and returns the server grade', async () => {
    mockMutate.mockResolvedValueOnce(started).mockResolvedValueOnce(completed(true));
    await expect(runFaceCapture('withdrawal')).resolves.toEqual({ outcome: 'passed' });
    expect(start).toHaveBeenCalledWith('sess-1', 'eu-west-1', {
      accessKeyId: 'AK', secretAccessKey: 'SK', sessionToken: 'ST',
      expirationEpochSeconds: Math.floor(Date.parse('2026-09-29T20:15:00+00:00') / 1000),
    });
  });

  it('keeps asking while AWS is still processing the video', async () => {
    jest.useFakeTimers();
    mockMutate.mockResolvedValueOnce(started).mockResolvedValueOnce(pending).mockResolvedValueOnce(completed(true));
    const result = runFaceCapture('on_ramp');
    await jest.advanceTimersByTimeAsync(1600);
    await expect(result).resolves.toEqual({ outcome: 'passed' });
    expect(mockMutate).toHaveBeenCalledTimes(3);
  });

  it('reports a cancelled capture without asking the server to grade it', async () => {
    mockMutate.mockResolvedValueOnce(started);
    start.mockRejectedValueOnce(Object.assign(new Error('Cancelled'), { code: 'UserCancelledException' }));
    await expect(runFaceCapture('on_ramp')).resolves.toEqual({ outcome: 'cancelled' });
    expect(mockMutate).toHaveBeenCalledTimes(1);
  });

  it('explains a denied camera instead of grading an empty session', async () => {
    mockMutate.mockResolvedValueOnce(started);
    start.mockRejectedValueOnce(Object.assign(new Error('denied'), { code: 'camera_permission_denied' }));
    const result = await runFaceCapture('withdrawal');
    expect(result.outcome).toBe('unavailable');
    expect(result.message).toMatch(/cámara/);
    expect(mockMutate).toHaveBeenCalledTimes(1);
  });

  it('gives up on a start request that never answers', async () => {
    jest.useFakeTimers();
    mockMutate.mockReturnValueOnce(new Promise(() => {}));
    const result = runFaceCapture('on_ramp');
    await jest.advanceTimersByTimeAsync(20001);
    await expect(result).resolves.toMatchObject({ outcome: 'unavailable' });
    expect(start).not.toHaveBeenCalled();
  });

  it('stops grading after hung requests instead of spinning forever', async () => {
    jest.useFakeTimers();
    mockMutate.mockResolvedValueOnce(started).mockReturnValue(new Promise(() => {}));
    const result = runFaceCapture('on_ramp');
    await jest.advanceTimersByTimeAsync(8 * (15000 + 1500) + 100);
    await expect(result).resolves.toMatchObject({ outcome: 'failed' });
  });

  it('is unavailable on an app build without the native module', async () => {
    (NativeModules as any).ConfioFaceLiveness = undefined;
    const result = await runFaceCapture('on_ramp');
    expect(result.outcome).toBe('unavailable');
    expect(mockMutate).not.toHaveBeenCalled();
  });

  it('retries the action once after a passed check', async () => {
    registerFaceCheckPresenter(async () => true);
    const action = jest.fn()
      .mockResolvedValueOnce({ nextStep: 'face_check' })
      .mockResolvedValueOnce({ nextStep: 'ok' });
    await expect(withFaceStepUp('on_ramp', action, (r: any) => isFaceStepUpRequired(r.nextStep)))
      .resolves.toEqual({ nextStep: 'ok' });
    expect(action).toHaveBeenCalledTimes(2);
  });

  it('stops when the person declines the check', async () => {
    registerFaceCheckPresenter(async () => false);
    const action = jest.fn().mockResolvedValue({ nextStep: 'face_check' });
    await expect(withFaceStepUp('withdrawal', action, (r: any) => isFaceStepUpRequired(r.nextStep)))
      .rejects.toBeInstanceOf(FaceCheckError);
    expect(action).toHaveBeenCalledTimes(1);
  });

  it('flags only the native capture as running (the resume lock skips just that)', async () => {
    let during: boolean | undefined;
    start.mockImplementationOnce(async () => { during = isFaceCaptureRunning(); return 'complete'; });
    mockMutate.mockResolvedValueOnce(started).mockResolvedValueOnce(completed(true));
    const now = jest.spyOn(Date, 'now');
    const t0 = 1_800_000_000_000;
    now.mockReturnValue(t0);
    await runFaceCapture('withdrawal');
    expect(during).toBe(true);
    // Still flagged while the capture screen closes, then clear.
    expect(isFaceCaptureRunning()).toBe(true);
    now.mockReturnValue(t0 + 3001);
    expect(isFaceCaptureRunning()).toBe(false);
    now.mockRestore();
  });

  it('returns the id of the session that passed, for mutations that take it', async () => {
    mockMutate.mockResolvedValueOnce(started).mockResolvedValueOnce(completed(true));
    registerFaceCheckPresenter(async (purpose, backend) =>
      (await runFaceCapture(purpose, undefined, backend)).outcome === 'passed');
    await expect(ensureFaceCheckSession('agent_api_key')).resolves.toBe('sess-1');
    expect(mockMutate.mock.calls[0][0].variables).toEqual({ purpose: 'agent_api_key' });
  });

  it('returns no session when the check does not pass', async () => {
    mockMutate.mockResolvedValueOnce(started).mockResolvedValueOnce(completed(false, 'No coincide'));
    registerFaceCheckPresenter(async (purpose, backend) =>
      (await runFaceCapture(purpose, undefined, backend)).outcome === 'passed');
    await expect(ensureFaceCheckSession('agent_api_key')).resolves.toBeNull();
  });

  it('returns the session the server passed, not the last one started', async () => {
    const startedB = { data: { startFaceCheck: { ...started.data.startFaceCheck, sessionId: 'sess-2' } } };
    mockMutate
      .mockResolvedValueOnce(started).mockResolvedValueOnce(completed(false, 'No coincide'))
      .mockResolvedValueOnce(startedB).mockResolvedValueOnce(completed(true))
      // A late start answering after the retry passed must not replace it.
      .mockResolvedValueOnce(started);
    registerFaceCheckPresenter(async (purpose, backend) => {
      await runFaceCapture(purpose, undefined, backend);
      const second = await runFaceCapture(purpose, undefined, backend);
      await backend!.start(purpose);
      return second.outcome === 'passed';
    });
    await expect(ensureFaceCheckSession('agent_api_key')).resolves.toBe('sess-2');
  });

  it('never passes without a mounted presenter', async () => {
    await expect(ensureFaceCheck('withdrawal')).resolves.toBe(false);
  });
});
