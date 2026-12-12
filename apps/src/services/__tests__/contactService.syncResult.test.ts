/// <reference types="jest" />

const mockGetAll = jest.fn();
const mockGetInternetCredentials = jest.fn().mockResolvedValue(false);
const mockSetInternetCredentials = jest.fn().mockResolvedValue(true);
const mockCheck = jest.fn().mockResolvedValue(true);
const mockRequest = jest.fn().mockResolvedValue('granted');

jest.mock('react-native-contacts', () => ({
  getAll: (...args: any[]) => mockGetAll(...args),
  checkPermission: jest.fn().mockResolvedValue('authorized'),
}));

jest.mock('react-native-keychain', () => ({
  getInternetCredentials: (...args: any[]) => mockGetInternetCredentials(...args),
  setInternetCredentials: (...args: any[]) => mockSetInternetCredentials(...args),
}));

jest.mock('react-native', () => ({
  Platform: { OS: 'android' },
  PermissionsAndroid: {
    PERMISSIONS: { READ_CONTACTS: 'android.permission.READ_CONTACTS' },
    RESULTS: { GRANTED: 'granted', DENIED: 'denied', NEVER_ASK_AGAIN: 'never_ask_again' },
    check: (...args: any[]) => mockCheck(...args),
    request: (...args: any[]) => mockRequest(...args),
  },
}));

import {
  contactService,
  setDefaultPhoneRegion,
  type ContactSyncProgress,
} from '../contactService';

const contacts = [{
  recordID: 'c-1',
  givenName: 'Ana',
  familyName: 'Pérez',
  phoneNumbers: [{ number: '3130000001' }],
  hasThumbnail: false,
}];

describe('contact sync result', () => {
  let consoleErrorSpy: jest.SpyInstance;

  beforeAll(() => {
    consoleErrorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterAll(() => {
    consoleErrorSpy.mockRestore();
  });

  beforeEach(async () => {
    jest.useRealTimers();
    jest.clearAllMocks();
    mockGetAll.mockReset();
    mockRequest.mockReset();
    mockCheck.mockResolvedValue(true);
    mockGetInternetCredentials.mockResolvedValue(false);
    mockSetInternetCredentials.mockResolvedValue(true);
    setDefaultPhoneRegion('CO');
    await contactService.setContactOwner(null);
    await contactService.setContactOwner('sender-1', 'CO');
  });

  it('names the owner whose contacts are loaded', async () => {
    expect(contactService.contactOwner).toBe('sender-1');
    await contactService.setContactOwner(null);
    expect(contactService.contactOwner).toBeNull();
  });

  it('is ok when the address book was read and saved', async () => {
    mockGetAll.mockResolvedValue(contacts);
    await expect(contactService.syncContactsResult()).resolves.toBe('ok');
  });

  it('is failed when the address book cannot be read', async () => {
    mockGetAll.mockRejectedValue(new Error('read error'));
    await expect(contactService.syncContactsResult()).resolves.toBe('failed');
  });

  it('is skipped, not failed, without permission', async () => {
    mockCheck.mockResolvedValue(false);
    await expect(contactService.syncContactsResult()).resolves.toBe('skipped');
    expect(mockGetAll).not.toHaveBeenCalled();
  });

  it('is skipped, not failed, before the contacts owner is known', async () => {
    await contactService.setContactOwner(null);
    await expect(contactService.syncContactsResult()).resolves.toBe('skipped');
  });

  it('is skipped, not failed, when a newer sync replaces it, even if it then errors', async () => {
    let rejectFirst: (error: Error) => void = () => {};
    mockGetAll
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectFirst = reject; }))
      .mockResolvedValueOnce(contacts);
    const first = contactService.syncContactsResult();
    await new Promise(resolve => setTimeout(resolve, 0));
    const second = contactService.syncContactsResult();
    // The newer read replaces the first once it has started reading.
    await new Promise(resolve => setTimeout(resolve, 0));
    rejectFirst(new Error('late error'));
    await expect(first).resolves.toBe('skipped');
    await expect(second).resolves.toBe('ok');
  });

  it("a replaced sync's late read writes nothing", async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }))
      .mockResolvedValueOnce(contacts);
    const first = contactService.syncContactsResult();
    await new Promise(resolve => setTimeout(resolve, 0));
    await expect(contactService.syncContactsResult()).resolves.toBe('ok');
    const writes = mockSetInternetCredentials.mock.calls.length;
    resolveFirst([{ ...contacts[0], recordID: 'stale' }]);
    await expect(first).resolves.toBe('skipped');
    expect(mockSetInternetCredentials.mock.calls.length).toBe(writes);
  });

  it('keeps syncContacts as a plain yes/no', async () => {
    mockGetAll.mockResolvedValue(contacts);
    await expect(contactService.syncContacts()).resolves.toBe(true);
    mockGetAll.mockRejectedValue(new Error('read error'));
    await expect(contactService.syncContacts()).resolves.toBe(false);
  });

  it('a second read for the same person joins the one running: one native read', async () => {
    let resolveRead: (value: unknown) => void = () => {};
    mockGetAll.mockImplementationOnce(() => new Promise((resolve) => { resolveRead = resolve; }));
    const firstEvents: ContactSyncProgress[] = [];
    const secondEvents: ContactSyncProgress[] = [];
    const first = contactService.readContacts(progress => firstEvents.push(progress));
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(contactService.isReadingContacts).toBe(true);
    const second = contactService.readContacts(progress => secondEvents.push(progress));
    resolveRead(contacts);
    await expect(first).resolves.toBe('ok');
    await expect(second).resolves.toBe('ok');
    expect(mockGetAll).toHaveBeenCalledTimes(1);
    expect(secondEvents.some(event => event.phase === 'saving')).toBe(true);
    expect(contactService.isReadingContacts).toBe(false);
  });

  it('a read joined for another person is not reused', async () => {
    let resolveRead: (value: unknown) => void = () => {};
    mockGetAll
      .mockImplementationOnce(() => new Promise((resolve) => { resolveRead = resolve; }))
      .mockResolvedValueOnce(contacts);
    const forA = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    await contactService.setContactOwner('sender-2', 'CO');
    expect(contactService.isReadingContacts).toBe(false);
    const forB = contactService.readContacts();
    resolveRead(contacts);
    await expect(forA).resolves.toBe('skipped');
    await expect(forB).resolves.toBe('ok');
    expect(mockGetAll).toHaveBeenCalledTimes(2);
  });

  it('a joiner reads again when the read it joined was replaced', async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }))
      .mockResolvedValueOnce(contacts);
    const first = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    const joiner = contactService.readContacts();
    // Same person, new phone country: the running read is replaced.
    setDefaultPhoneRegion('MX');
    await contactService.setContactOwner('sender-1', 'MX');
    resolveFirst(contacts);
    // Both end on the one fresh read: nobody is left with the replaced one.
    await expect(first).resolves.toBe('ok');
    await expect(joiner).resolves.toBe('ok');
    expect(mockGetAll).toHaveBeenCalledTimes(2);
  });

  it('each call removes only its own progress listener, even the same function', async () => {
    let resolveRead: (value: unknown) => void = () => {};
    mockGetAll.mockImplementationOnce(() => new Promise((resolve) => { resolveRead = resolve; }));
    const events: ContactSyncProgress[] = [];
    const listener = (progress: ContactSyncProgress) => events.push(progress);
    const first = contactService.readContacts(listener);
    await new Promise(resolve => setTimeout(resolve, 0));
    const second = contactService.readContacts(listener);
    expect(contactService.readProgressListenerCount).toBe(2);
    resolveRead(contacts);
    await Promise.all([first, second]);
    expect(contactService.readProgressListenerCount).toBe(0);
  });

  it('the read that was replaced for the same person reads again, too', async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }))
      .mockResolvedValueOnce(contacts);
    const first = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    setDefaultPhoneRegion('MX');
    await contactService.setContactOwner('sender-1', 'MX');
    resolveFirst(contacts);
    await expect(first).resolves.toBe('ok');
    expect(mockGetAll).toHaveBeenCalledTimes(2);
  });

  it('a read for a later change waits for an older one, then reads afresh', async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }))
      .mockResolvedValueOnce(contacts);
    const first = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    const second = contactService.readContacts(undefined, { fromSeq: contactService.nextReadSeq });
    resolveFirst(contacts);
    await expect(first).resolves.toBe('ok');
    await expect(second).resolves.toBe('ok');
    expect(mockGetAll).toHaveBeenCalledTimes(2);
  });

  it('a read replaced by clearing the list is not read again', async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll.mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }));
    const first = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    try {
      await contactService.clearContacts();
    } finally {
      resolveFirst(contacts);
    }
    await expect(first).resolves.toBe('skipped');
    expect(mockGetAll).toHaveBeenCalledTimes(1);
  });

  it('knows whether the last good read started after a given point', async () => {
    const before = contactService.nextReadSeq;
    expect(contactService.lastOkReadStartedFrom(before)).toBe(false);
    await expect(contactService.readContacts()).resolves.toBe('ok');
    expect(contactService.lastOkReadStartedFrom(before)).toBe(true);
    expect(contactService.lastOkReadStartedFrom(contactService.nextReadSeq)).toBe(false);
  });

  it('tells whether a read started from a given point is running', async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll.mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }));
    const from = contactService.nextReadSeq;
    const first = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    try {
      expect(contactService.isReadingFrom(from)).toBe(true);
      expect(contactService.isReadingFrom(from + 1)).toBe(false);
    } finally {
      resolveFirst(contacts);
    }
    await first;
  });

  it('waiting for an older read does not use up a try', async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll.mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }));
    const first = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    const fromSeq = contactService.nextReadSeq;
    // The call's own reads (getAll calls 2, 4, 6): the first two are replaced
    // by a raw read started from inside them; raw reads (3, 5) are not.
    let call = 1;
    mockGetAll.mockImplementation(async () => {
      call += 1;
      if (call === 2 || call === 4) {
        const raw = contactService.syncContactsResult();
        raw.catch(() => {});
      }
      return contacts;
    });
    const second = contactService.readContacts(undefined, { fromSeq });
    resolveFirst(contacts);
    await first;
    await expect(second).resolves.not.toBe('skipped');
  });

  it('a clear while permission is checked stops the read', async () => {
    let allow: (value: boolean) => void = () => {};
    mockCheck.mockImplementationOnce(() => new Promise((resolve) => { allow = resolve; }));
    mockGetAll.mockResolvedValue(contacts);
    const read = contactService.syncContactsResult();
    await new Promise(resolve => setTimeout(resolve, 0));
    await contactService.clearContacts();
    allow(true);
    await expect(read).resolves.toBe('skipped');
    expect(mockGetAll).not.toHaveBeenCalled();
  });

  it('a new owner while permission is checked: not this read to do', async () => {
    let allow: (value: boolean) => void = () => {};
    mockCheck.mockImplementationOnce(() => new Promise((resolve) => { allow = resolve; }));
    mockGetAll.mockResolvedValue(contacts);
    const read = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    await contactService.setContactOwner('sender-2', 'CO');
    allow(true);
    await expect(read).resolves.toBe('not_ready');
    expect(mockGetAll).not.toHaveBeenCalled();
  });

  it('a new owner while waiting for an older read: skipped', async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll.mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }));
    const first = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    const waiting = contactService.readContacts(undefined, { fromSeq: contactService.nextReadSeq });
    await contactService.setContactOwner('sender-2', 'CO');
    resolveFirst(contacts);
    await first;
    await expect(waiting).resolves.toBe('skipped');
  });

  it('a new owner or a clear forgets the last good read', async () => {
    const before = contactService.nextReadSeq;
    mockGetAll.mockResolvedValue(contacts);
    await expect(contactService.readContacts()).resolves.toBe('ok');
    await contactService.setContactOwner('sender-1', 'MX');
    expect(contactService.lastOkReadStartedFrom(before)).toBe(false);
    await contactService.setContactOwner('sender-1', 'CO');
    await expect(contactService.readContacts()).resolves.toBe('ok');
    expect(contactService.lastOkReadStartedFrom(before)).toBe(true);
    await contactService.clearContacts();
    expect(contactService.lastOkReadStartedFrom(before)).toBe(false);
  });

  it('a clear while waiting for an older read stops the call', async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }))
      .mockResolvedValue(contacts);
    const first = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    const waiting = contactService.readContacts(undefined, { fromSeq: contactService.nextReadSeq });
    await contactService.clearContacts();
    resolveFirst(contacts);
    await first;
    await expect(waiting).resolves.toBe('skipped');
    expect(mockGetAll).toHaveBeenCalledTimes(1);
  });

  it('a read numbered exactly fromSeq is joined, not waited for', async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll.mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }));
    const from = contactService.nextReadSeq;
    const first = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    const second = contactService.readContacts(undefined, { fromSeq: from });
    resolveFirst(contacts);
    await expect(first).resolves.toBe('ok');
    await expect(second).resolves.toBe('ok');
    expect(mockGetAll).toHaveBeenCalledTimes(1);
  });

  it("another person's good read does not count", async () => {
    const before = contactService.nextReadSeq;
    mockGetAll.mockResolvedValue(contacts);
    await expect(contactService.readContacts()).resolves.toBe('ok');
    await contactService.setContactOwner('sender-2', 'CO');
    expect(contactService.lastOkReadStartedFrom(before)).toBe(false);
  });

  it("after A, B and back to A, A's old read is not joined", async () => {
    let resolveFirst: (value: unknown) => void = () => {};
    mockGetAll
      .mockImplementationOnce(() => new Promise((resolve) => { resolveFirst = resolve; }))
      .mockResolvedValue(contacts);
    const first = contactService.readContacts();
    await new Promise(resolve => setTimeout(resolve, 0));
    try {
      await contactService.setContactOwner('sender-2', 'CO');
      await contactService.setContactOwner('sender-1', 'CO');
      expect(contactService.isReadingContacts).toBe(false);
      await expect(contactService.readContacts()).resolves.toBe('ok');
      expect(mockGetAll).toHaveBeenCalledTimes(2);
    } finally {
      resolveFirst(contacts);
    }
    await first;
  });

  it('a later failure does not hide the last good read', async () => {
    const before = contactService.nextReadSeq;
    mockGetAll.mockResolvedValueOnce(contacts).mockRejectedValueOnce(new Error('read error'));
    await expect(contactService.readContacts()).resolves.toBe('ok');
    const failedSeq = contactService.nextReadSeq;
    await expect(contactService.readContacts()).resolves.toBe('failed');
    expect(contactService.lastOkReadStartedFrom(before)).toBe(true);
    expect(contactService.lastOkReadStartedFrom(failedSeq)).toBe(false);
  });

  it('a read with nothing to read yet is not retried', async () => {
    mockCheck.mockResolvedValue(false);
    await expect(contactService.readContacts()).resolves.toBe('not_ready');
    expect(mockCheck).toHaveBeenCalledTimes(1);
    expect(mockGetAll).not.toHaveBeenCalled();
  });

  it('a listener that throws does not fail the read', async () => {
    mockGetAll.mockResolvedValue(contacts);
    await expect(contactService.readContacts(() => { throw new Error('screen gone'); }))
      .resolves.toBe('ok');
  });

  it('reports a failed request as error, not as a no', async () => {
    mockRequest.mockRejectedValueOnce(new Error('not attached to an Activity'));
    await expect(contactService.requestContactPermissionResult()).resolves.toBe('error');
  });

  it('tells a plain no from one only Settings can undo (Android)', async () => {
    mockRequest.mockResolvedValueOnce('granted');
    await expect(contactService.requestContactPermissionResult()).resolves.toBe('granted');
    mockRequest.mockResolvedValueOnce('denied');
    await expect(contactService.requestContactPermissionResult()).resolves.toBe('denied');
    mockRequest.mockResolvedValueOnce('never_ask_again');
    await expect(contactService.requestContactPermissionResult()).resolves.toBe('blocked');
    mockRequest.mockResolvedValueOnce('never_ask_again');
    await expect(contactService.requestContactPermission()).resolves.toBe(false);
  });
});
