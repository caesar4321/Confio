import React from 'react';
import { act, create } from 'react-test-renderer';

const mockStore = new Map<string, { username: string; password: string }>();
jest.mock('react-native-keychain', () => ({
  ACCESSIBLE: { WHEN_UNLOCKED_THIS_DEVICE_ONLY: 'x' },
  getGenericPassword: jest.fn(async ({ service }: any) => mockStore.get(service) ?? false),
  setGenericPassword: jest.fn(async (username: string, password: string, { service }: any) => {
    mockStore.set(service, { username, password });
    return true;
  }),
  resetGenericPassword: jest.fn(async ({ service }: any) => mockStore.delete(service)),
}));
const mockMutate = jest.fn();
let mockMemory: any = null;
jest.mock('@apollo/client', () => ({
  gql: () => ({}),
  useMutation: () => [mockMutate],
  useQuery: () => ({ data: mockMemory ? { assistantPhoneCalendar: mockMemory } : undefined }),
}));
let mockSaved: string[] | null = null;
let mockAccess = true;
jest.mock('../consent', () => ({ readCalendarConsent: jest.fn(async () => mockSaved) }));
jest.mock('../deviceCalendar', () => ({ hasCalendarAccess: jest.fn(async () => mockAccess) }));

import { forgetPending, useCalendarRelink, useRememberCalendar } from '../relink';

const flush = () => new Promise<void>((resolve) => { setImmediate(() => resolve()); });
let seen: boolean | undefined;
function Probe() {
  seen = useCalendarRelink('7', true);
  return null;
}
let tell: (connected: boolean) => Promise<boolean>;
function Teller() {
  tell = useRememberCalendar('7');
  return null;
}
const ok = { data: { rememberAssistantPhoneCalendar: { success: true } } };

beforeEach(() => {
  mockStore.clear();
  mockMutate.mockReset();
  mockMemory = null;
  mockSaved = null;
  mockAccess = true;
  seen = undefined;
});

it('connected before and gone from this phone: offered back; still here: not', async () => {
  mockMemory = { connectedBefore: true, googleCalendarViaGmail: false };
  await act(async () => { create(<Probe />); await flush(); });
  expect(seen).toBe(true);
  mockSaved = ['c'];
  await act(async () => { create(<Probe />); await flush(); });
  expect(seen).toBe(false);
});

it('never connected, or the server cannot say: nothing', async () => {
  await act(async () => { create(<Probe />); await flush(); });
  expect(seen).toBeUndefined();
  mockMemory = { connectedBefore: false, googleCalendarViaGmail: false };
  await act(async () => { create(<Probe />); await flush(); });
  expect(seen).toBe(false);
});

it('a disconnect the server never heard is kept, sent again, and nothing is offered meanwhile', async () => {
  await act(async () => { create(<Teller />); });
  mockMutate.mockRejectedValueOnce(new Error('offline'));
  await act(async () => { expect(await tell(false)).toBe(false); });
  expect(await forgetPending('7')).toBe(true);
  mockMemory = { connectedBefore: true, googleCalendarViaGmail: false };
  mockMutate.mockResolvedValue(ok);
  await act(async () => { create(<Probe />); await flush(); await flush(); });
  expect(seen).toBe(false);
  expect(mockMutate).toHaveBeenLastCalledWith({ variables: { connected: false } });
  expect(await forgetPending('7')).toBe(false);
});

it('calls go one at a time, in order', async () => {
  const order: string[] = [];
  mockMutate.mockImplementation(async ({ variables }: any) => {
    order.push(`start ${variables.connected}`);
    await flush();
    order.push(`end ${variables.connected}`);
    return ok;
  });
  await act(async () => { create(<Teller />); });
  await act(async () => { await Promise.all([tell(true), tell(false)]); });
  expect(order).toEqual(['start true', 'end true', 'start false', 'end false']);
});

it('offline, a disconnect is retried a bounded number of times, never in a loop', async () => {
  await act(async () => { create(<Teller />); });
  mockMutate.mockRejectedValue(new Error('offline'));
  await act(async () => { await tell(false); });
  mockMemory = { connectedBefore: true, googleCalendarViaGmail: false };
  await act(async () => {
    create(<Probe />);
    for (let i = 0; i < 10; i += 1) {
      await flush();
    }
  });
  expect(mockMutate).toHaveBeenCalledTimes(2);
  expect(seen).toBe(false);
});

it('a connect replaces an old disconnect the server never heard', async () => {
  await act(async () => { create(<Teller />); });
  mockMutate.mockRejectedValue(new Error('offline'));
  await act(async () => { await tell(false); });
  await act(async () => { await tell(true); });
  expect(await forgetPending('7')).toBe(false);
});

it('one person per record on a shared phone', async () => {
  await act(async () => { create(<Teller />); });
  mockMutate.mockRejectedValue(new Error('offline'));
  await act(async () => { await tell(false); });
  expect(await forgetPending('7')).toBe(true);
  expect(await forgetPending('8')).toBe(false);
});
