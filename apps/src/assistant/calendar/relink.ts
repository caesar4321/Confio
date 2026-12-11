// A phone calendar she connected before (the server keeps only that yes) that this phone no longer has: a reinstall
// or a new phone wiped it without a word (founder 2026-12-11). The app offers it back once.
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useMutation, useQuery } from '@apollo/client';
import * as Keychain from 'react-native-keychain';

import { GET_PHONE_CALENDAR, REMEMBER_PHONE_CALENDAR } from './api';
import { readCalendarConsent } from './consent';
import { hasCalendarAccess } from './deviceCalendar';

export type PhoneCalendarMemory = { connectedBefore: boolean; googleCalendarViaGmail: boolean };

// Bumped when the sheet connects or disconnects: every mounted check reads again.
let version = 0;
const listeners = new Set<() => void>();
export function calendarChanged() {
  version += 1;
  listeners.forEach((listener) => listener());
}
const useVersion = () => useSyncExternalStore((listener) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}, () => version);

/** null until read, or when the server cannot say (an older server, the switch off). */
export function usePhoneCalendarMemory(enabled: boolean): PhoneCalendarMemory | null {
  const { data } = useQuery(GET_PHONE_CALENDAR, {
    skip: !enabled,
    fetchPolicy: 'cache-and-network',
    nextFetchPolicy: 'cache-first',
    errorPolicy: 'ignore',
  });
  return data?.assistantPhoneCalendar ?? null;
}

// A disconnect the server has not confirmed yet (offline, an error): kept on the phone and sent again, and until
// then nothing is offered back.
// One record per person: on a shared phone, one person's pending forget never overwrites another's.
const pendingService = (userId: string) => `com.confio.assistant.calendar.forget.${userId}`;

export async function forgetPending(userId: string): Promise<boolean> {
  try {
    const stored = await Keychain.getGenericPassword({ service: pendingService(userId) });
    return !!stored && stored.username === userId;
  } catch {
    return false;
  }
}

export async function setForgetPending(userId: string, pending: boolean): Promise<void> {
  try {
    if (pending) {
      await Keychain.setGenericPassword(userId, '1', {
        service: pendingService(userId), accessible: Keychain.ACCESSIBLE.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
      });
    } else {
      await Keychain.resetGenericPassword({ service: pendingService(userId) });
    }
  } catch {
    // Worst case: the card offers it back once, and «Ahora no» holds.
  }
}

// Forgotten by the server in this session: what the cache still says is never offered back.
const forgotten = new Set<string>();

// One at a time, in order: a quick connect-then-disconnect must not land the other way round.
let chain: Promise<unknown> = Promise.resolve();

/** Tells the server she connected (true) or disconnected (false). A disconnect it never heard is sent again. */
export function useRememberCalendar(userId: string) {
  const [mutate] = useMutation(REMEMBER_PHONE_CALENDAR, {
    fetchPolicy: 'no-cache', refetchQueries: ['GetAssistantPhoneCalendar'],
  });
  const latest = useRef(mutate);
  latest.current = mutate;
  return useCallback((connected: boolean): Promise<boolean> => {
    const run = async () => {
      // A connect replaces a disconnect never heard: that old forget must not erase this yes later.
      await setForgetPending(userId, !connected);
      let saved = false;
      try {
        const result = await latest.current({ variables: { connected } });
        saved = !!result?.data?.rememberAssistantPhoneCalendar?.success;
      } catch {
        saved = false;
      }
      if (connected) {
        forgotten.delete(userId);
      } else {
        // Gone here at once, heard or not: nothing offers it back in this session.
        forgotten.add(userId);
      }
      if (saved) {
        await setForgetPending(userId, false);
      }
      // Only a change the server heard makes the checks read again: a failure must not loop them.
      if (saved) {
        calendarChanged();
      }
      return saved;
    };
    const next = chain.then(run, run);
    chain = next.catch(() => undefined);
    return next;
  }, [userId]);
}

/** true: connected before and not on this phone now. undefined until known. */
export function useCalendarRelink(userId: string, enabled: boolean): boolean | undefined {
  const forget = useRememberCalendar(userId);
  const memory = usePhoneCalendarMemory(enabled);
  const remembered = !!memory?.connectedBefore;
  const changed = useVersion();
  const [lost, setLost] = useState<boolean | undefined>(undefined);
  // Once per mount: a disconnect the server never heard is sent again. Only for someone with a yes on the server:
  // everyone else's opening never touches the keystore (it has one lock and can be slow).
  const settled = useRef(false);
  useEffect(() => {
    if (!enabled || !remembered) {
      return undefined;
    }
    let current = true;
    setLost(undefined);
    (async () => {
      try {
        if (await forgetPending(userId)) {
          // She disconnected and the server never heard it: say it again (once), offer nothing.
          if (!settled.current) {
            settled.current = true;
            await forget(false);
          }
          if (current) {
            setLost(false);
          }
          return;
        }
        const ids = await readCalendarConsent(userId);
        const here = !!ids?.length && (await hasCalendarAccess());
        if (current) {
          setLost(!here);
        }
      } catch {
        // Unknown: never nag on a guess.
        if (current) {
          setLost(false);
        }
      }
    })();
    return () => { current = false; };
  }, [enabled, remembered, userId, changed, forget]);
  if (!enabled || !memory) {
    return undefined;
  }
  if (!remembered || forgotten.has(userId)) {
    return false;
  }
  return lost;
}

/** The server's yes, minus a disconnect made here it may not have heard yet. */
export function useRememberedCalendar(userId: string, enabled: boolean) {
  const memory = usePhoneCalendarMemory(enabled);
  useVersion();
  const [pending, setPending] = useState(false);
  const remembered = !!memory?.connectedBefore;
  useEffect(() => {
    let current = true;
    if (remembered) {
      forgetPending(userId).then((value) => { if (current) { setPending(value); } }).catch(() => undefined);
    }
    return () => { current = false; };
  }, [remembered, userId]);
  return {
    known: !!memory,
    remembered: remembered && !pending && !forgotten.has(userId),
    googleCalendarViaGmail: !!memory?.googleCalendarViaGmail,
  };
}
