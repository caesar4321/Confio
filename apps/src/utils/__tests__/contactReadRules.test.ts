import {
  androidBlockedIsSettingsOnly,
  nextNeverAskInARow,
  quietReadAllowed,
  QuietReadState,
  returnFloor,
} from '../contactReadRules';

describe('Android never-ask-again', () => {
  it('an instant answer means no dialog was shown: Settings only', () => {
    expect(androidBlockedIsSettingsOnly(120, 1)).toBe(true);
  });
  it('a slow first answer came from the dialog: not Settings yet', () => {
    expect(androidBlockedIsSettingsOnly(3000, 1)).toBe(false);
  });
  it('the second in a row is Settings only', () => {
    expect(androidBlockedIsSettingsOnly(3000, 2)).toBe(true);
  });
  it('counts blocked answers, resets on others, keeps on error', () => {
    expect(nextNeverAskInARow('blocked', 0)).toBe(1);
    expect(nextNeverAskInARow('blocked', 1)).toBe(2);
    expect(nextNeverAskInARow('error', 1)).toBe(1);
    expect(nextNeverAskInARow('denied', 1)).toBe(0);
    expect(nextNeverAskInARow('granted', 2)).toBe(0);
  });
});

describe('quiet contact reads', () => {
  const base: QuietReadState = {
    joining: false, owner: 'a', now: 1_000_000, minGapMs: 600_000,
    lastOk: 0, lastOkOwner: null, lastFailed: 0, lastFailedOwner: null, failedRetryMs: 60_000,
  };
  it('reads when nothing was read before', () => {
    expect(quietReadAllowed(base)).toBe(true);
  });
  it('waits out a recent success for the same person', () => {
    expect(quietReadAllowed({ ...base, lastOk: base.now - 1000, lastOkOwner: 'a' })).toBe(false);
  });
  it("another person's success does not count", () => {
    expect(quietReadAllowed({ ...base, lastOk: base.now - 1000, lastOkOwner: 'b' })).toBe(true);
  });
  it('waits a minute after a failure, then reads', () => {
    expect(quietReadAllowed({ ...base, lastFailed: base.now - 1000, lastFailedOwner: 'a' })).toBe(false);
    expect(quietReadAllowed({ ...base, lastFailed: base.now - 61_000, lastFailedOwner: 'a' })).toBe(true);
  });
  it('a good read from before she left the app holds the next one only a minute', () => {
    const left = { ...base, lastOkOwner: 'a', lastOkPredatesBackground: true, returnFloorMs: 60_000 };
    expect(quietReadAllowed({ ...left, lastOk: base.now - 1000 })).toBe(false);
    expect(quietReadAllowed({ ...left, lastOk: base.now - 61_000 })).toBe(true);
    expect(quietReadAllowed({ ...left, lastOk: base.now - 61_000, lastOkPredatesBackground: false })).toBe(false);
    expect(quietReadAllowed({
      ...base, lastOkPredatesBackground: true, lastFailed: base.now - 1000, lastFailedOwner: 'a',
    })).toBe(false);
  });
  it('no floor for an owed read or a real trip away', () => {
    expect(returnFloor(true, 0, 60_000)).toBe(0);
    expect(returnFloor(false, 5000, 60_000)).toBe(0);
    expect(returnFloor(false, 1000, 60_000)).toBe(60_000);
    expect(quietReadAllowed({
      ...base, lastOk: base.now - 1000, lastOkOwner: 'a', lastOkPredatesBackground: true, returnFloorMs: 0,
    })).toBe(true);
  });

  it('a clock moved back does not hold reads', () => {
    expect(quietReadAllowed({ ...base, lastOk: base.now + 3_600_000, lastOkOwner: 'a' })).toBe(true);
    expect(quietReadAllowed({ ...base, lastFailed: base.now + 3_600_000, lastFailedOwner: 'a' })).toBe(true);
  });

  it('always joins a read already running', () => {
    expect(quietReadAllowed({ ...base, joining: true, lastOk: base.now, lastOkOwner: 'a' })).toBe(true);
  });
});
