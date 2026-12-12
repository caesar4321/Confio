// Pure rules of the Enviar screen's contacts reads, kept apart so they can be
// tested without the screen.

// Android answers NEVER_ASK_AGAIN both when it showed no dialog (Settings is
// the only way) and when she ticked "don't ask again" in one. Settings-only
// only when the answer came at once (no dialog was shown) or it is the second
// such answer in a row.
export const ANDROID_INSTANT_ANSWER_MS = 500;

export const androidBlockedIsSettingsOnly = (elapsedMs: number, neverAskInARow: number): boolean =>
  elapsedMs <= ANDROID_INSTANT_ANSWER_MS || neverAskInARow >= 2;

// The count of NEVER_ASK_AGAIN answers in a row; an error leaves it alone.
export const nextNeverAskInARow = (
  result: 'granted' | 'denied' | 'blocked' | 'error',
  inARow: number,
): number => {
  if (result === 'error') return inARow;
  return result === 'blocked' ? inARow + 1 : 0;
};

export type QuietReadState = {
  joining: boolean;
  // The last good read started before the app's last trip to the background.
  lastOkPredatesBackground?: boolean;
  // Even then, at least this long between good reads (quick app switches).
  returnFloorMs?: number;
  owner: string | null;
  now: number;
  minGapMs: number;
  lastOk: number;
  lastOkOwner: string | null;
  lastFailed: number;
  lastFailedOwner: string | null;
  failedRetryMs: number;
};

// A trip away at least this long may have been to add someone.
export const REAL_TRIP_AWAY_MS = 3000;

// The least time between good reads when the last one started before she
// left the app: none for an owed read or a real trip away, else floorMs
// (an Android share sheet or dialog flicker).
export const returnFloor = (owed: boolean, tripAwayMs: number, floorMs: number): number =>
  owed || tripAwayMs >= REAL_TRIP_AWAY_MS ? 0 : floorMs;

// Time since a stamp; a clock moved back (stamp in the future) counts as
// long ago, so a corrected clock never holds reads.
export const since = (now: number, stamp: number) => (now >= stamp ? now - stamp : Infinity);

// A quiet read joins one already running; otherwise it waits out a success
// for this same person (minGapMs, cut to returnFloorMs when that read started
// before she left the app) and a failure for them (failedRetryMs).
export const quietReadAllowed = (s: QuietReadState): boolean => {
  if (s.joining) return true;
  const gap = s.lastOkPredatesBackground ? Math.min(s.minGapMs, s.returnFloorMs ?? 0) : s.minGapMs;
  if (s.lastOkOwner === s.owner && since(s.now, s.lastOk) < gap) return false;
  if (s.lastFailedOwner === s.owner && since(s.now, s.lastFailed) < s.failedRetryMs) return false;
  return true;
};
