/**
 * MigrationModal failure-prompt lifecycle (stranded-V1 lockout, 2026-09-10).
 *
 * The modal covers the whole app, so its prompts must never stack, must always
 * leave a way out that really ends the lockout, and nothing started for one
 * identity may act for another — including after logout unmounts the modal.
 */
import React from 'react';
import renderer, { act } from 'react-test-renderer';
import { Alert, AppState, Modal, Platform, TouchableOpacity } from 'react-native';

const mockCheck = jest.fn();
const mockPerform = jest.fn();
const mockSignOut = jest.fn();
const mockOAuth = jest.fn();
const mockEnsureBsc = jest.fn();
const mockNeedsDrive = jest.fn();
const mockReconnect = jest.fn();
let mockAuthState = { isAuthenticated: true, accountContextTick: 0 };

jest.mock('../../services/migrationService', () => {
  class DriveAuthorizationRequiredError extends Error {}
  return {
    DriveAuthorizationRequiredError,
    migrationService: {
      checkNeedsMigration: (...args: any[]) => mockCheck(...args),
      performMigration: (...args: any[]) => mockPerform(...args),
    },
  };
});
// Stubbed only so older versions of the modal still load; the modal must sign
// out through the auth context, never through this service.
jest.mock('../../services/authService', () => ({
  __esModule: true,
  default: {
    sessionMark: 0,
    signOut: jest.fn().mockResolvedValue(undefined),
    needsDriveReconnect: () => mockNeedsDrive(),
    reconnectDriveWallet: (...args: any[]) => mockReconnect(...args),
  },
  ensureBscAddressRegistered: () => mockEnsureBsc(),
}));
jest.mock('../../services/oauthStorageService', () => ({
  oauthStorage: { getOAuthSubject: (...args: any[]) => mockOAuth(...args) },
}));
jest.mock('../../config/env', () => ({ GOOGLE_CLIENT_IDS: { production: { web: 'web' } } }));
jest.mock('../../utils/accountManager', () => ({ AccountManager: {} }));
jest.mock('../../apollo/client', () => ({ apolloClient: { reFetchObservableQueries: jest.fn().mockResolvedValue([]) } }));
jest.mock('../../contexts/AuthContext', () => ({
  useAuth: () => ({ ...mockAuthState, signOut: (...args: any[]) => mockSignOut(...args) }),
}));

import { MigrationModal } from '../MigrationModal';
import { setAppLocked } from '../../setup/appLockGuard';
import { holdModalTurn, isDriveRecoveryOpen, noteWalletRestored, useWalletRestores, walletRestoreCount } from '../../setup/modalTurns';

const { DriveAuthorizationRequiredError } = jest.requireMock('../../services/migrationService');

let appStateHandler: (state: string) => void = () => {};
const alertSpy = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
jest.spyOn(AppState, 'addEventListener').mockImplementation(((_: string, handler: any) => {
  appStateHandler = handler;
  return { remove: jest.fn() };
}) as any);

const flush = () => act(async () => { await new Promise<void>(resolve => setImmediate(() => resolve())); });
const deferred = <T,>() => {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>(r => { resolve = r; });
  return { promise, resolve };
};
const promptTitle = (call: number) => alertSpy.mock.calls[call][0];
const promptButtons = (call: number) => (alertSpy.mock.calls[call][2] || []) as any[];
const button = (call: number, text: string) => promptButtons(call).find(b => b.text === text);
const modalVisible = (tree: renderer.ReactTestRenderer) => tree.root.findByType(Modal).props.visible;

const render = async () => {
  let tree!: renderer.ReactTestRenderer;
  await act(async () => { tree = renderer.create(<MigrationModal />); });
  await flush();
  await flush();
  return tree;
};
const switchAccount = async (tree: renderer.ReactTestRenderer, tick: number) => {
  mockAuthState = { isAuthenticated: true, accountContextTick: tick };
  await act(async () => { tree.update(<MigrationModal />); });
};

beforeEach(() => {
  alertSpy.mockClear();
  mockCheck.mockReset().mockResolvedValue({ needsMigration: true });
  mockPerform.mockReset().mockRejectedValue(new DriveAuthorizationRequiredError());
  mockEnsureBsc.mockReset().mockResolvedValue(true);
  mockNeedsDrive.mockReset().mockResolvedValue(false);
  mockReconnect.mockReset().mockResolvedValue(true);
  mockSignOut.mockReset().mockResolvedValue(undefined);
  mockOAuth.mockReset().mockResolvedValue({ provider: 'google', subject: 'sub' });
  mockAuthState = { isAuthenticated: true, accountContextTick: 0 };
});

it('says to restart the app when Google never answered', async () => {
  const { GoogleDriveUnansweredError } = require('../../services/googleDriveAuthPolicy');
  mockPerform.mockRejectedValue(new GoogleDriveUnansweredError());
  const tree = await render();
  expect(alertSpy.mock.calls[0][1]).toMatch(/^Google no respondió\. Cierra Confío/);
  expect(promptButtons(0).map(b => b.text)).toEqual(['Cerrar sesión', 'Reintentar']);
  await act(async () => { tree.unmount(); });
});

it('asks to sign in again when the Drive token is gone, never prompting for Drive itself', async () => {
  const tree = await render();

  expect(alertSpy).toHaveBeenCalledTimes(1);
  expect(promptTitle(0)).toBe('Inicia sesión de nuevo');
  expect(promptButtons(0).map(b => b.text)).toEqual(['Cerrar sesión']);
  await act(async () => { button(0, 'Cerrar sesión').onPress(); });
  expect(mockSignOut).toHaveBeenCalledTimes(1);
  await act(async () => { tree.unmount(); });
});

it('ends the lockout when the user signs out from a failure prompt', async () => {
  mockPerform.mockReset().mockResolvedValue(false);
  // What the real context does: its signOut flips isAuthenticated.
  mockSignOut.mockImplementation(async () => {
    mockAuthState = { ...mockAuthState, isAuthenticated: false };
  });
  const tree = await render();
  expect(modalVisible(tree)).toBe(true);

  await act(async () => { await button(0, 'Cerrar sesión').onPress(); });
  await act(async () => { tree.update(<MigrationModal />); });

  expect(modalVisible(tree)).toBe(false);
  await act(async () => { tree.unmount(); });
});

it('does not stack a second prompt when the app returns to the foreground', async () => {
  const tree = await render();

  await act(async () => { appStateHandler('active'); });
  await flush();

  expect(mockCheck).toHaveBeenCalledTimes(1);
  expect(alertSpy).toHaveBeenCalledTimes(1);
  await act(async () => { tree.unmount(); });
});

it('makes an old prompt inert once the user changes, and checks the new user', async () => {
  const tree = await render();

  mockAuthState = { isAuthenticated: false, accountContextTick: 0 };
  await act(async () => { tree.update(<MigrationModal />); });
  mockCheck.mockResolvedValue({ needsMigration: false });
  await switchAccount(tree, 1);
  await flush();

  expect(mockCheck).toHaveBeenCalledTimes(2);
  await act(async () => { button(0, 'Cerrar sesión').onPress(); });
  expect(mockSignOut).not.toHaveBeenCalled();
  await act(async () => { tree.unmount(); });
});

it('checks again after one that never answered, whose late answer no longer counts', async () => {
  const late = deferred<any>();
  mockCheck.mockReset().mockImplementationOnce(() => late.promise).mockResolvedValue({ needsMigration: false });
  jest.useFakeTimers({ doNotFake: ['setImmediate'] });
  try {
    const tree = await render();
    const comeBack = async () => { await act(async () => { appStateHandler('active'); }); await flush(); };
    await comeBack();
    expect(mockCheck).toHaveBeenCalledTimes(1); // still waiting for it
    await act(async () => { jest.advanceTimersByTime(60000); });
    await comeBack();
    expect(mockCheck).toHaveBeenCalledTimes(2);
    await act(async () => { late.resolve({ needsMigration: true }); });
    await flush();
    expect(mockPerform).not.toHaveBeenCalled();
    await comeBack();
    expect(mockCheck).toHaveBeenCalledTimes(3); // and it freed nobody else's turn
    await act(async () => { tree.unmount(); });
  } finally {
    jest.useRealTimers();
  }
});

it('offers no reconnect from an answer about the key that a newer check overtook', async () => {
  const late = deferred<boolean>();
  mockCheck.mockReset().mockResolvedValue({ needsMigration: false });
  mockNeedsDrive.mockReset().mockImplementationOnce(() => late.promise).mockResolvedValue(false);
  jest.useFakeTimers({ doNotFake: ['setImmediate'] });
  try {
    const tree = await render();
    await act(async () => { jest.advanceTimersByTime(60000); });
    mockCheck.mockImplementation(() => new Promise(() => {})); // it may bring the key back
    await act(async () => { appStateHandler('active'); });
    await flush();
    expect(mockCheck).toHaveBeenCalledTimes(2);
    await act(async () => { late.resolve(true); });
    await flush();
    expect(alertSpy).not.toHaveBeenCalled();
    await act(async () => { tree.unmount(); });
  } finally {
    jest.useRealTimers();
  }
});

it('checks the next person although the check of the one before never answered', async () => {
  mockCheck.mockReset().mockImplementationOnce(() => new Promise(() => {})).mockResolvedValue({ needsMigration: false });
  jest.useFakeTimers({ doNotFake: ['setImmediate'] });
  try {
    const tree = await render();
    mockOAuth.mockResolvedValue({ provider: 'google', subject: 'next' });
    await switchAccount(tree, 1);
    await act(async () => { jest.advanceTimersByTime(60000); });
    await flush();
    expect(mockCheck).toHaveBeenCalledTimes(2);
    expect(mockCheck.mock.calls[1][1]).toBe('next');
    await act(async () => { tree.unmount(); });
  } finally {
    jest.useRealTimers();
  }
});

it('drops a check whose identity changed while its OAuth lookup was pending', async () => {
  const lookup = deferred<any>();
  mockOAuth.mockReset()
    .mockReturnValueOnce(lookup.promise)
    .mockResolvedValue({ provider: 'google', subject: 'sub' });
  mockCheck.mockResolvedValue({ needsMigration: false });
  const tree = await render();

  await switchAccount(tree, 1); // turned away: the old check still waits on OAuth
  await act(async () => { lookup.resolve({ provider: 'google', subject: 'old-sub' }); });
  await flush();

  // The old check stopped at its first await; only the new identity was checked.
  expect(mockOAuth).toHaveBeenCalledTimes(2);
  expect(mockCheck).toHaveBeenCalledTimes(1);
  expect(mockCheck.mock.calls[0][1]).toBe('sub');
  await act(async () => { tree.unmount(); });
});

it('drops a pending check when logout unmounts the modal', async () => {
  const lookup = deferred<any>();
  mockOAuth.mockReset().mockReturnValue(lookup.promise);
  const tree = await render();

  await act(async () => { tree.unmount(); });
  await act(async () => { lookup.resolve({ provider: 'google', subject: 'sub' }); });
  await flush();

  expect(mockCheck).not.toHaveBeenCalled();
});

it('keeps the no-OAuth sign-in prompt single and bound to its identity', async () => {
  mockOAuth.mockReset().mockResolvedValue(null);
  const tree = await render();
  expect(promptTitle(0)).toBe('Actualización de Seguridad');

  await act(async () => { appStateHandler('active'); });
  await flush();
  expect(alertSpy).toHaveBeenCalledTimes(1);

  mockOAuth.mockResolvedValue({ provider: 'google', subject: 'sub' });
  mockCheck.mockResolvedValue({ needsMigration: false });
  await switchAccount(tree, 1);
  await flush();
  await act(async () => { await button(0, 'Iniciar Sesión').onPress(); });
  expect(mockSignOut).not.toHaveBeenCalled();
  await act(async () => { tree.unmount(); });
});

it('opens no prompt for a migration that fails after logout unmounts the modal', async () => {
  let failLate!: (error: Error) => void;
  mockPerform.mockReset().mockReturnValue(new Promise((_, reject) => { failLate = reject; }));
  const tree = await render();

  await act(async () => { tree.unmount(); });
  await act(async () => { failLate(new Error('network lost')); });
  await flush();

  expect(alertSpy).not.toHaveBeenCalled();
  expect(mockCheck).toHaveBeenCalledTimes(1);
});

it('never migrates on behalf of an identity that changed while its check ran', async () => {
  const oldCheck = deferred<any>();
  mockCheck.mockReset()
    .mockReturnValueOnce(oldCheck.promise)
    .mockResolvedValue({ needsMigration: false });
  const tree = await render();

  await switchAccount(tree, 1); // turned away: the old check is still running
  await act(async () => { oldCheck.resolve({ needsMigration: true }); });
  await flush();

  expect(mockPerform).not.toHaveBeenCalled();
  expect(mockCheck).toHaveBeenCalledTimes(2); // the denied check ran for the new identity
  await act(async () => { tree.unmount(); });
});

it('hides the modal and re-checks when the account changes mid-migration', async () => {
  const pending = deferred<boolean>();
  mockPerform.mockReset().mockReturnValue(pending.promise);
  const tree = await render();

  mockCheck.mockResolvedValue({ needsMigration: false });
  await switchAccount(tree, 1); // turned away: the old migration is still running
  await act(async () => { pending.resolve(false); });
  await flush();

  expect(alertSpy).not.toHaveBeenCalled();
  expect(mockCheck).toHaveBeenCalledTimes(2);
  await act(async () => { tree.unmount(); });
});

it("does not let an earlier success hide a later identity's migration", async () => {
  jest.useFakeTimers({ doNotFake: ['setImmediate', 'nextTick', 'queueMicrotask'] });
  try {
    const later = deferred<boolean>();
    mockPerform.mockReset().mockResolvedValueOnce(true).mockReturnValueOnce(later.promise);
    const tree = await render(); // the first identity migrates; its hide timer is pending

    await switchAccount(tree, 1); // the next identity starts its own migration
    await flush();
    expect(mockPerform).toHaveBeenCalledTimes(2);

    await act(async () => { jest.advanceTimersByTime(2000); });
    expect(modalVisible(tree)).toBe(true);
    await act(async () => { tree.unmount(); });
  } finally {
    jest.useRealTimers();
  }
});

it('shows a refusal with a way out instead of retrying on a timer', async () => {
  mockPerform.mockReset().mockResolvedValue(false);
  const tree = await render();

  expect(promptTitle(0)).toBe('Actualización Fallida');
  expect(promptButtons(0).map(b => b.text)).toEqual(['Cerrar sesión', 'Reintentar']);
  await act(async () => { button(0, 'Cerrar sesión').onPress(); });
  expect(mockSignOut).toHaveBeenCalledTimes(1);
  expect(mockPerform).toHaveBeenCalledTimes(1);
  await act(async () => { tree.unmount(); });
});

describe('retrying after a failed migration', () => {
  const failOnce = async () => {
    mockPerform.mockReset().mockResolvedValue(false);
    const tree = await render();
    expect(promptTitle(0)).toBe('Actualización Fallida');
    return tree;
  };
  const retry = async () => {
    await act(async () => { button(0, 'Reintentar').onPress(); });
    await flush();
    await flush();
  };

  it('checks again, and opens the app when the move had in fact gone through', async () => {
    const tree = await failOnce();
    mockCheck.mockResolvedValue({ needsMigration: false });
    await retry();
    expect(mockPerform).toHaveBeenCalledTimes(1); // the server would refuse a second move
    expect(modalVisible(tree)).toBe(false);
    expect(alertSpy).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('migrates again when it is still needed', async () => {
    const tree = await failOnce();
    await retry();
    expect(mockPerform).toHaveBeenCalledTimes(2);
    expect(promptTitle(1)).toBe('Actualización Fallida');
    await act(async () => { tree.unmount(); });
  });

  it('does not hold the app behind the cover while the check has no answer', async () => {
    const tree = await failOnce();
    mockOAuth.mockImplementation(() => new Promise(() => {}));
    await retry();
    expect(modalVisible(tree)).toBe(false);
    await act(async () => { tree.unmount(); });
  });

  it('never leaves the cover up without a button when the check itself fails', async () => {
    const tree = await failOnce();
    mockOAuth.mockRejectedValue(new Error('keystore busy'));
    await retry();
    expect(modalVisible(tree)).toBe(false);
    await act(async () => { tree.unmount(); });
  });
});

it('registers the BSC address once the check is over, and stops when the server has it', async () => {
  mockCheck.mockResolvedValue({ needsMigration: false });
  mockEnsureBsc.mockResolvedValueOnce(false).mockResolvedValue(true);
  const tree = await render();
  expect(mockEnsureBsc).toHaveBeenCalledTimes(1);
  for (let i = 0; i < 3; i++) {
    await act(async () => { appStateHandler('active'); });
    await flush();
    await flush();
  }
  expect(mockEnsureBsc).toHaveBeenCalledTimes(2);
  await act(async () => { tree.unmount(); });
});

it('gives up after three tries on a phone without the key, and never tries on an unknown status', async () => {
  mockCheck.mockResolvedValue({ needsMigration: false, statusUnknown: true });
  mockEnsureBsc.mockResolvedValue(false);
  const tree = await render();
  expect(mockEnsureBsc).not.toHaveBeenCalled();
  mockCheck.mockResolvedValue({ needsMigration: false });
  for (let i = 0; i < 5; i++) {
    await act(async () => { appStateHandler('active'); });
    await flush();
    await flush();
  }
  expect(mockEnsureBsc).toHaveBeenCalledTimes(3);
  // The next check finds the key in Block Store.
  mockEnsureBsc.mockResolvedValue(true);
  mockCheck.mockImplementationOnce(async () => { noteWalletRestored(); return { needsMigration: false }; });
  await act(async () => { appStateHandler('active'); });
  await flush();
  await flush();
  expect(mockEnsureBsc).toHaveBeenCalledTimes(4);
  await act(async () => { tree.unmount(); });
});

describe('a phone that lost its key while Drive still has the wallet', () => {
  const { apolloClient } = jest.requireMock('../../apollo/client');
  beforeEach(() => {
    mockCheck.mockResolvedValue({ needsMigration: false });
    mockNeedsDrive.mockResolvedValue(true);
    apolloClient.reFetchObservableQueries.mockClear();
  });

  it('offers to reconnect, restores without signing out, then registers and refreshes', async () => {
    mockEnsureBsc.mockResolvedValue(false);
    const restoring = deferred<boolean>();
    mockReconnect.mockImplementation((reading: (on: boolean) => void) => { reading(true); return restoring.promise; });
    const tree = await render();
    expect(promptTitle(0)).toBe('Recupera tu billetera');
    expect(promptButtons(0).map(b => b.text)).toEqual(['Ahora no', 'Reconectar']);

    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(modalVisible(tree)).toBe(true);
    // Google's sheet closing brings the app back: no second check or prompt.
    await act(async () => { appStateHandler('active'); });
    expect(mockCheck).toHaveBeenCalledTimes(1);

    mockEnsureBsc.mockClear().mockResolvedValue(true);
    await act(async () => { restoring.resolve(true); });
    await flush();
    await flush();
    expect(modalVisible(tree)).toBe(false);
    expect(mockCheck).toHaveBeenCalledTimes(2);
    expect(mockEnsureBsc).toHaveBeenCalledTimes(1);
    expect(apolloClient.reFetchObservableQueries).toHaveBeenCalledTimes(1);
    expect(apolloClient.reFetchObservableQueries.mock.invocationCallOrder[0])
      .toBeGreaterThan(mockEnsureBsc.mock.invocationCallOrder[0]);
    expect(mockSignOut).not.toHaveBeenCalled();
    expect(alertSpy).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('is not asked again until the next app start after "Ahora no"', async () => {
    const tree = await render();
    await act(async () => { button(0, 'Ahora no').onPress(); });
    await act(async () => { appStateHandler('active'); });
    await flush();
    await switchAccount(tree, 1);
    await flush();
    expect(mockCheck).toHaveBeenCalledTimes(3);
    expect(alertSpy).toHaveBeenCalledTimes(1);
    expect(mockNeedsDrive).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('asks again when Android closed the prompt to show another alert', async () => {
    const tree = await render();
    await act(async () => { (alertSpy.mock.calls[0] as any)[3].onDismiss(); });
    expect(alertSpy).toHaveBeenCalledTimes(1); // never over the other alert
    await act(async () => { appStateHandler('active'); });
    await flush();
    expect(alertSpy).toHaveBeenCalledTimes(2);
    expect(promptTitle(1)).toBe('Recupera tu billetera');
    await act(async () => { tree.unmount(); });
  });

  it('asks again when Android left the app before it could show the prompt', async () => {
    const os = Platform.OS;
    (Platform as any).OS = 'android';
    try {
      const tree = await render();
      expect(alertSpy).toHaveBeenCalledTimes(1);
      await act(async () => { appStateHandler('background'); });
      await act(async () => { appStateHandler('active'); });
      await flush();
      expect(alertSpy).toHaveBeenCalledTimes(2);
      // It had been shown after all, and the new one closed it.
      await act(async () => { (alertSpy.mock.calls[0] as any)[3].onDismiss(); });
      await act(async () => { appStateHandler('active'); });
      await flush();
      expect(alertSpy).toHaveBeenCalledTimes(2);
      // However long before: a busy app hears late that it was leaving.
      const now = Date.now();
      jest.spyOn(Date, 'now').mockReturnValue(now + 5000);
      await act(async () => { appStateHandler('background'); });
      await act(async () => { appStateHandler('active'); });
      await flush();
      expect(alertSpy).toHaveBeenCalledTimes(3);
      await act(async () => { tree.unmount(); });
    } finally {
      (Date.now as any).mockRestore?.();
      (Platform as any).OS = os;
    }
  });

  it.each(['Ahora no', 'Reconectar'])('goes by the answer (%s) to a prompt it had taken for lost', async answer => {
    const os = Platform.OS;
    (Platform as any).OS = 'android';
    try {
      const tree = await render();
      mockReconnect.mockImplementation(() => new Promise(() => {}));
      const asking = deferred<boolean>();
      mockNeedsDrive.mockImplementation(() => asking.promise);
      await act(async () => { appStateHandler('background'); });
      await act(async () => { appStateHandler('active'); });
      await flush();
      expect(mockNeedsDrive).toHaveBeenCalledTimes(2);
      await act(async () => { button(0, answer).onPress(); });
      await act(async () => { asking.resolve(true); });
      await flush();
      expect(alertSpy).toHaveBeenCalledTimes(1);
      expect(mockReconnect).toHaveBeenCalledTimes(answer === 'Reconectar' ? 1 : 0);
      await act(async () => { tree.unmount(); });
    } finally {
      (Platform as any).OS = os;
    }
  });

  it.each([[{ needsMigration: false, statusUnknown: true }], [{ needsMigration: false }], [null]])(
    'leaves a restore covered when an older check ends (%p)', async result => {
      const os = Platform.OS;
      (Platform as any).OS = 'android';
      try {
        const tree = await render();
        mockReconnect.mockImplementation((reading: any) => { reading(true); return new Promise(() => {}); });
        const checking = deferred<any>();
        mockCheck.mockImplementation(async () => {
          const state = await checking.promise;
          if (!state) throw new Error('offline');
          return state;
        });
        await act(async () => { appStateHandler('background'); });
        await act(async () => { appStateHandler('active'); });
        await flush();
        await act(async () => { button(0, 'Reconectar').onPress(); });
        await flush();
        expect(modalVisible(tree)).toBe(true);
        await act(async () => { checking.resolve(result); });
        await flush();
        expect(modalVisible(tree)).toBe(true);
        await act(async () => { tree.unmount(); });
      } finally {
        (Platform as any).OS = os;
      }
    });

  it('asks again too when the account had changed before Android closed the prompt', async () => {
    const tree = await render();
    await switchAccount(tree, 1);
    await flush();
    expect(alertSpy).toHaveBeenCalledTimes(1);
    await act(async () => { (alertSpy.mock.calls[0] as any)[3].onDismiss(); });
    await act(async () => { appStateHandler('active'); });
    await flush();
    expect(alertSpy).toHaveBeenCalledTimes(2);
    await act(async () => { tree.unmount(); });
  });

  it('still asks the next person when the previous one\'s restore ends after the change', async () => {
    mockCheck.mockResolvedValue({ needsMigration: false, statusUnknown: true });
    const restoring = deferred<boolean>();
    mockReconnect.mockImplementation(() => restoring.promise);
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    mockOAuth.mockResolvedValue({ provider: 'google', subject: 'next' });
    await switchAccount(tree, 1);
    await act(async () => { restoring.resolve(true); });
    await flush();
    await flush();
    expect(mockCheck.mock.calls[1][1]).toBe('next');
    expect(mockNeedsDrive).toHaveBeenCalledTimes(2);
    expect(alertSpy).toHaveBeenCalledTimes(2);
    expect(promptTitle(1)).toBe('Recupera tu billetera');
    await act(async () => { tree.unmount(); });
  });

  it('asks the next person once, even when their prompt closes the previous one', async () => {
    const tree = await render();
    mockOAuth.mockResolvedValue({ provider: 'google', subject: 'next' });
    await switchAccount(tree, 1);
    await flush();
    expect(alertSpy).toHaveBeenCalledTimes(2);
    await act(async () => { (alertSpy.mock.calls[0] as any)[3].onDismiss(); });
    await act(async () => { button(1, 'Ahora no').onPress(); });
    await act(async () => { appStateHandler('active'); });
    await flush();
    expect(alertSpy).toHaveBeenCalledTimes(2);
    await act(async () => { tree.unmount(); });
  });

  it('does not reopen the next person\'s prompt from the previous one left open', async () => {
    const tree = await render();
    mockOAuth.mockResolvedValue({ provider: 'google', subject: 'next' });
    await switchAccount(tree, 1);
    await flush();
    await act(async () => { button(1, 'Ahora no').onPress(); });
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(alertSpy).toHaveBeenCalledTimes(2);
    expect(mockReconnect).not.toHaveBeenCalled();
    await act(async () => { tree.unmount(); });
  });

  it.each([
    [403, 'storageQuotaExceeded', /Libera un poco/],
    [403, 'domainPolicy', /no permite que Confío use Drive/],
    [403, 'userRateLimitExceeded', /no está disponible temporalmente/],
    [403, 'rateLimitExceeded', /no está disponible temporalmente/],
    [503, null, /no está disponible temporalmente/],
    [0, 'network_error', /Revisa tu conexión/],
    [0, 'request_timeout', /Revisa tu conexión/],
    [0, 'incomplete_listing', /no está disponible temporalmente/],
  ])('says what is wrong when Drive answers %s %s', async (status, reason, expected) => {
    const { GoogleDriveStorageError } = jest.requireActual('../../services/googleDriveStorage');
    mockReconnect.mockRejectedValue(new GoogleDriveStorageError('list', status, reason));
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect((alertSpy.mock.calls[1] as any)[1]).toMatch(expected);
    await act(async () => { tree.unmount(); });
  });

  it('uncovers the app while Google asks again in the middle of a restore', async () => {
    let reading!: (on: boolean) => Promise<void>;
    const restoring = deferred<boolean>();
    mockReconnect.mockImplementation((cb: any) => { reading = cb; return restoring.promise; });
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    await act(async () => { void reading(true); });
    expect(modalVisible(tree)).toBe(true);
    await act(async () => { await reading(false); });
    expect(modalVisible(tree)).toBe(false);
    await act(async () => { void reading(true); });
    expect(modalVisible(tree)).toBe(true);
    await act(async () => { restoring.resolve(true); });
    await flush();
    expect(modalVisible(tree)).toBe(false);
    await act(async () => { tree.unmount(); });
  });

  it('keeps Google\'s sheet back while the app is locked', async () => {
    let reading!: (on: boolean) => Promise<void>;
    mockReconnect.mockImplementation((cb: any) => { reading = cb; return new Promise(() => {}); });
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    await act(async () => { void reading(true); });
    try {
      await act(async () => { setAppLocked(true); });
      let released = false;
      await act(async () => {
        void reading(false).then(() => { released = true; });
        await new Promise(resolve => setTimeout(resolve, 1200));
      });
      expect(released).toBe(false);
      await act(async () => { setAppLocked(false); });
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 1200)); });
      expect(released).toBe(true);
    } finally {
      await act(async () => { setAppLocked(false); });
    }
    await act(async () => { tree.unmount(); });
  });

  it('keeps Google\'s first screen back too, and gives up if the session ends under the lock', async () => {
    mockReconnect.mockImplementation(() => new Promise(() => {}));
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    const [, stillAsked, front] = mockReconnect.mock.calls[0];
    try {
      await act(async () => { setAppLocked(true); });
      let released = 0;
      const wait = (ms: number) => act(async () => { await new Promise(resolve => setTimeout(resolve, ms)); });
      void front().then(() => { released += 1; });
      await wait(350);
      expect(released).toBe(0);
      await act(async () => { setAppLocked(false); });
      await wait(350);
      expect([released, stillAsked()]).toEqual([1, true]);
      await act(async () => { setAppLocked(true); });
      void front().then(() => { released += 1; });
      await switchAccount(tree, 1);
      await wait(350);
      expect([released, stillAsked()]).toEqual([2, false]);
    } finally {
      await act(async () => { setAppLocked(false); });
    }
    await act(async () => { tree.unmount(); });
  });

  it('stops a restore when the session ends without a sign-out', async () => {
    mockReconnect.mockImplementation((reading: any) => { reading(true); return new Promise(() => {}); });
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    const stillAsked = mockReconnect.mock.calls[0][1];
    expect(stillAsked()).toBe(true);
    await act(async () => { tree.unmount(); });
    expect(stillAsked()).toBe(false);
  });

  it.each(['Ahora no', 'Reconectar'])('raises none after the unlock once the one left on screen was answered (%s)', async answer => {
    const os = Platform.OS;
    (Platform as any).OS = 'android';
    try {
      mockReconnect.mockImplementation(() => new Promise(() => {}));
      const tree = await render();
      expect(alertSpy).toHaveBeenCalledTimes(1);
      await act(async () => { appStateHandler('background'); setAppLocked(true); });
      await act(async () => { appStateHandler('active'); });
      await flush();
      await act(async () => { button(0, answer).onPress(); });
      await act(async () => { setAppLocked(false); });
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 700)); });
      expect(alertSpy).toHaveBeenCalledTimes(1);
      expect(mockReconnect).toHaveBeenCalledTimes(answer === 'Reconectar' ? 1 : 0);
      await act(async () => { tree.unmount(); });
    } finally {
      await act(async () => { setAppLocked(false); });
      (Platform as any).OS = os;
    }
  });

  it('waits for another modal on screen to be closed', async () => {
    const closed = holdModalTurn();
    try {
      const tree = await render();
      expect(mockNeedsDrive).toHaveBeenCalled();
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 700)); });
      expect(alertSpy).not.toHaveBeenCalled();
      closed();
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 700)); });
      expect(alertSpy).toHaveBeenCalledTimes(1);
      expect(promptTitle(0)).toBe('Recupera tu billetera');
      await act(async () => { tree.unmount(); });
    } finally {
      closed();
    }
  });

  it.each(['while the prompt waited', 'behind the prompt'])('asks for no Google account once the key was found on the phone %s', async when => {
    const closed = when === 'behind the prompt' ? () => {} : holdModalTurn();
    try {
      const tree = await render();
      if (when === 'behind the prompt') expect(alertSpy).toHaveBeenCalledTimes(1);
      await act(async () => { noteWalletRestored(); });
      closed();
      if (when === 'behind the prompt') await act(async () => { button(0, 'Reconectar').onPress(); });
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 700)); });
      expect(alertSpy).toHaveBeenCalledTimes(when === 'behind the prompt' ? 1 : 0);
      expect(mockReconnect).not.toHaveBeenCalled();
      expect(isDriveRecoveryOpen()).toBe(false);
      await act(async () => { tree.unmount(); });
    } finally {
      closed();
    }
  });

  it('tells nobody of a key that came back for a person who has left', async () => {
    const { default: auth } = jest.requireMock('../../services/authService');
    const restoring = deferred<boolean>();
    mockReconnect.mockImplementation(() => restoring.promise);
    const tree = await render();
    const before = walletRestoreCount();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    auth.sessionMark += 1; // signed out while the restore was cleaning up
    await act(async () => { restoring.resolve(true); });
    await flush();
    expect(walletRestoreCount()).toBe(before);
    await act(async () => { tree.unmount(); });
  });

  it('keeps a survey away from its prompt until the restore has ended', async () => {
    const restoring = deferred<boolean>();
    mockReconnect.mockImplementation((reading: (on: boolean) => void) => { reading(true); return restoring.promise; });
    const tree = await render();
    expect(isDriveRecoveryOpen()).toBe(true);
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(isDriveRecoveryOpen()).toBe(true);
    mockNeedsDrive.mockResolvedValue(false);
    await act(async () => { restoring.resolve(true); });
    await flush();
    expect(tree.root.findByType(Modal).props.visible).toBe(false);
    expect(isDriveRecoveryOpen()).toBe(true); // iOS is still closing it
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 600)); });
    expect(isDriveRecoveryOpen()).toBe(false);
    await act(async () => { tree.unmount(); });
  });

  it('lets a survey in once the prompt is answered with no, or its screen is gone', async () => {
    let tree = await render();
    await act(async () => { button(0, 'Ahora no').onPress(); });
    expect(isDriveRecoveryOpen()).toBe(false);
    await act(async () => { tree.unmount(); });
    tree = await render();
    expect(isDriveRecoveryOpen()).toBe(true);
    await act(async () => { tree.unmount(); });
    expect(isDriveRecoveryOpen()).toBe(false);
  });

  it.each([true, false])('says the key is back only when it is (%s)', async restored => {
    let restores = 0;
    const Count = () => { restores = useWalletRestores(); return null; };
    let count!: renderer.ReactTestRenderer;
    await act(async () => { count = renderer.create(<Count />); });
    const before = restores;
    mockReconnect.mockResolvedValue(restored);
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(restores).toBe(before + (restored ? 1 : 0));
    await act(async () => { tree.unmount(); count.unmount(); });
  });

  it('holds nothing back once its session is gone, even if its last prompt is answered later', async () => {
    mockReconnect.mockImplementation(async (reading: (on: boolean) => void) => { reading(true); return false; });
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(promptTitle(1)).toBe('No pudimos recuperar tu billetera');
    await act(async () => { tree.unmount(); }); // its cover is still closing
    expect(isDriveRecoveryOpen()).toBe(false);
    await act(async () => { button(1, 'Ahora no').onPress(); });
    expect(isDriveRecoveryOpen()).toBe(false);
    // Nor does an old one speak for the next session's.
    const old = await render();
    await act(async () => { old.unmount(); });
    const next = await render();
    expect(isDriveRecoveryOpen()).toBe(true);
    await act(async () => { button(2, 'Ahora no').onPress(); });
    expect(isDriveRecoveryOpen()).toBe(true);
    await act(async () => { next.unmount(); });
  });

  it('raises one prompt after the unlock, however often the app leaves while locked', async () => {
    const os = Platform.OS;
    (Platform as any).OS = 'android';
    try {
      await act(async () => { setAppLocked(true); });
      const tree = await render();
      await act(async () => { appStateHandler('background'); });
      await act(async () => { appStateHandler('active'); });
      await flush();
      expect(alertSpy).not.toHaveBeenCalled();
      await act(async () => { setAppLocked(false); });
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 700)); });
      expect(alertSpy).toHaveBeenCalledTimes(1);
      await act(async () => { tree.unmount(); });
    } finally {
      await act(async () => { setAppLocked(false); });
      (Platform as any).OS = os;
    }
  });

  it('does not act on an earlier prompt once a newer one was raised', async () => {
    const os = Platform.OS;
    (Platform as any).OS = 'android';
    try {
      const tree = await render();
      await act(async () => { appStateHandler('background'); });
      await act(async () => { appStateHandler('active'); });
      await flush();
      expect(alertSpy).toHaveBeenCalledTimes(2);
      await act(async () => { button(1, 'Ahora no').onPress(); });
      await act(async () => { button(0, 'Reconectar').onPress(); });
      await flush();
      expect(mockReconnect).not.toHaveBeenCalled();
      await act(async () => { tree.unmount(); });
    } finally {
      (Platform as any).OS = os;
    }
  });

  it('loads the restored wallet even when an older check is still running', async () => {
    const os = Platform.OS;
    (Platform as any).OS = 'android';
    mockEnsureBsc.mockResolvedValue(false); // no key to register an address from
    try {
      const tree = await render();
      const asking = deferred<boolean>();
      mockNeedsDrive.mockImplementation(() => asking.promise);
      await act(async () => { appStateHandler('background'); });
      await act(async () => { appStateHandler('active'); });
      await flush();
      mockEnsureBsc.mockResolvedValue(true);
      (apolloClient.reFetchObservableQueries as jest.Mock).mockClear();
      await act(async () => { button(0, 'Reconectar').onPress(); }); // the first prompt, not lost after all
      await flush();
      expect(mockReconnect).toHaveBeenCalledTimes(1);
      const checks = mockCheck.mock.calls.length;
      mockNeedsDrive.mockResolvedValue(false);
      await act(async () => { asking.resolve(true); });
      await flush();
      await flush();
      expect(mockCheck).toHaveBeenCalledTimes(checks + 1);
      expect(apolloClient.reFetchObservableQueries).toHaveBeenCalledTimes(1);
      expect(alertSpy).toHaveBeenCalledTimes(1);
      await act(async () => { tree.unmount(); });
    } finally {
      (Platform as any).OS = os;
    }
  });

  it('never asks to sign out over a restore started while the sign-in was being read', async () => {
    const os = Platform.OS;
    (Platform as any).OS = 'android';
    try {
      const tree = await render();
      const lookup = deferred<any>();
      mockOAuth.mockReturnValueOnce(lookup.promise);
      const restoring = deferred<boolean>();
      mockReconnect.mockImplementation((reading: (on: boolean) => void) => { reading(true); return restoring.promise; });
      await act(async () => { appStateHandler('background'); });
      await act(async () => { appStateHandler('active'); });
      await act(async () => { button(0, 'Reconectar').onPress(); }); // the first prompt, not lost after all
      await flush();
      expect(modalVisible(tree)).toBe(true);
      await act(async () => { lookup.resolve(null); }); // a read that failed
      await flush();
      expect(alertSpy).toHaveBeenCalledTimes(1);
      expect(modalVisible(tree)).toBe(true);
      mockNeedsDrive.mockResolvedValue(false);
      const checks = mockCheck.mock.calls.length;
      await act(async () => { restoring.resolve(true); });
      await flush();
      await flush();
      expect(mockCheck).toHaveBeenCalledTimes(checks + 1);
      expect(modalVisible(tree)).toBe(false);
      await act(async () => { tree.unmount(); });
    } finally {
      (Platform as any).OS = os;
    }
  });

  it('waits for the app to come back before asking on Android', async () => {
    const platform = Platform.OS;
    const state = AppState.currentState;
    try {
      (Platform as any).OS = 'android';
      (AppState as any).currentState = 'background';
      const tree = await render();
      expect(mockNeedsDrive).toHaveBeenCalledTimes(1);
      expect(alertSpy).not.toHaveBeenCalled();
      (AppState as any).currentState = 'active';
      await act(async () => { appStateHandler('active'); });
      await flush();
      expect(promptTitle(0)).toBe('Recupera tu billetera');
      await act(async () => { tree.unmount(); });
    } finally {
      (Platform as any).OS = platform;
      (AppState as any).currentState = state;
    }
  });

  it('asks again later when it could not tell', async () => {
    mockNeedsDrive.mockRejectedValueOnce(new Error('offline'));
    const tree = await render();
    expect(alertSpy).not.toHaveBeenCalled();
    await act(async () => { appStateHandler('active'); });
    await flush();
    expect(alertSpy).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it.each([
    ['another Google account', Object.assign(new Error('Seleccionaste otra cuenta'), { supportCode: 'DRIVE-ACCOUNT-MISMATCH' }), 'Seleccionaste otra cuenta'],
    ['no connection', Object.assign(new Error('raw detail'), { networkError: {} }), 'Revisa tu conexión'],
    ['an unexpected error', new Error('raw detail'), 'RECOVERY-UNEXPECTED'],
  ])('explains %s and lets the person retry', async (_name, error, text) => {
    mockReconnect.mockRejectedValueOnce(error);
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(modalVisible(tree)).toBe(false);
    expect(promptTitle(1)).toBe('No pudimos recuperar tu billetera');
    expect(alertSpy.mock.calls[1][1]).toContain(text);
    expect(alertSpy.mock.calls[1][1]).not.toContain('raw detail');
    await act(async () => { button(1, 'Reintentar').onPress(); });
    await flush();
    expect(mockReconnect).toHaveBeenCalledTimes(2);
    await act(async () => { tree.unmount(); });
  });

  it('loads the balance also when the address was registered while restoring', async () => {
    const registering = deferred<boolean>();
    const restoring = deferred<boolean>();
    mockEnsureBsc.mockReturnValue(registering.promise);
    mockReconnect.mockImplementation((reading: (on: boolean) => void) => { reading(true); return restoring.promise; });
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    await act(async () => { registering.resolve(true); });
    await flush();
    expect(apolloClient.reFetchObservableQueries).not.toHaveBeenCalled();
    await act(async () => { restoring.resolve(true); });
    await flush();
    await flush();
    expect(mockEnsureBsc).toHaveBeenCalledTimes(1);
    expect(apolloClient.reFetchObservableQueries).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('restores from Drive while Algorand cannot be reached', async () => {
    mockCheck.mockResolvedValue({ needsMigration: false, statusUnknown: true });
    const tree = await render();
    expect(promptTitle(0)).toBe('Recupera tu billetera');
    expect(mockEnsureBsc).not.toHaveBeenCalled();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    await flush();
    // Another phone may have registered another wallet: no address is filed
    // until a check can tell, and then the balance is loaded again.
    expect(mockEnsureBsc).not.toHaveBeenCalled();
    expect(apolloClient.reFetchObservableQueries).toHaveBeenCalledTimes(1);
    mockCheck.mockResolvedValue({ needsMigration: false });
    await act(async () => { appStateHandler('active'); });
    await flush();
    await flush();
    expect(mockEnsureBsc).toHaveBeenCalledTimes(1);
    expect(apolloClient.reFetchObservableQueries).toHaveBeenCalledTimes(2);
    expect(mockPerform).not.toHaveBeenCalled();
    await act(async () => { tree.unmount(); });
  });

  it('asks again when the account changed behind the prompt, instead of a dead button', async () => {
    const tree = await render();
    await switchAccount(tree, 1);
    await flush();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(mockReconnect).not.toHaveBeenCalled();
    expect(alertSpy).toHaveBeenCalledTimes(2);
    await act(async () => { button(1, 'Reconectar').onPress(); });
    await flush();
    expect(mockReconnect).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('takes the cover down when the account changes during a restore', async () => {
    const restoring = deferred<boolean>();
    mockReconnect.mockImplementation((reading: (on: boolean) => void) => { reading(true); return restoring.promise; });
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(modalVisible(tree)).toBe(true);
    await switchAccount(tree, 1);
    expect(modalVisible(tree)).toBe(false); // with the restore still running
    await flush();
    expect(mockReconnect.mock.calls[0][1]()).toBe(false); // given up: it keeps nothing
    expect(alertSpy).toHaveBeenCalledTimes(2); // and this account's check did not wait
    mockCheck.mockReturnValue(new Promise(() => {}));
    await act(async () => { restoring.resolve(false); });
    await flush();
    expect(modalVisible(tree)).toBe(false);
    await act(async () => { tree.unmount(); });
  });

  it('checks the next person although Google never answered the one who left', async () => {
    mockReconnect.mockImplementationOnce(() => new Promise(() => {})); // no cover yet
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(mockReconnect).toHaveBeenCalledTimes(1);
    mockAuthState = { isAuthenticated: false, accountContextTick: 0 };
    await act(async () => { tree.update(<MigrationModal />); });
    const checks = mockCheck.mock.calls.length;
    mockAuthState = { isAuthenticated: true, accountContextTick: 0 };
    await act(async () => { tree.update(<MigrationModal />); });
    await flush();
    await flush();
    expect(mockCheck.mock.calls.length).toBe(checks + 1);
    expect(alertSpy).toHaveBeenCalledTimes(2); // and offered their own
    await act(async () => { tree.unmount(); });
  });

  it('checks the next account on return although Google never answered the one before', async () => {
    mockReconnect.mockImplementationOnce(() => new Promise(() => {}));
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    const checks = mockCheck.mock.calls.length;
    await switchAccount(tree, 1);
    await flush();
    expect(mockCheck).toHaveBeenCalledTimes(checks); // Google's sheet may be open
    await act(async () => { appStateHandler('active'); });
    await flush();
    await flush();
    expect(mockCheck).toHaveBeenCalledTimes(checks + 1);
    expect(alertSpy).toHaveBeenCalledTimes(2);
    await act(async () => { tree.unmount(); });
  });

  it('keeps the wait of the person whose sheet it is when they come back', async () => {
    mockReconnect.mockImplementationOnce(() => new Promise(() => {}));
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    await act(async () => { appStateHandler('active'); });
    await flush();
    expect(mockReconnect.mock.calls[0][1]()).toBe(true); // still wanted
    await act(async () => { tree.unmount(); });
  });

  it.each(['Ahora no', 'Reconectar'])('still asks the next account after the unlock when an old prompt was answered (%s)', async answer => {
    const os = Platform.OS;
    (Platform as any).OS = 'android';
    try {
      const tree = await render();
      await act(async () => { appStateHandler('background'); setAppLocked(true); });
      mockOAuth.mockResolvedValue({ provider: 'google', subject: 'next' });
      await switchAccount(tree, 1);
      await act(async () => { appStateHandler('active'); });
      await flush();
      await flush();
      expect(alertSpy).toHaveBeenCalledTimes(1);
      await act(async () => { button(0, answer).onPress(); });
      await act(async () => { setAppLocked(false); });
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 700)); });
      expect(alertSpy).toHaveBeenCalledTimes(2);
      expect(mockReconnect).not.toHaveBeenCalled();
      await act(async () => { tree.unmount(); });
    } finally {
      await act(async () => { setAppLocked(false); });
      (Platform as any).OS = os;
    }
  });

  it('gives up a restore whose account changed behind Google\'s sheet', async () => {
    const restoring = deferred<boolean>();
    let reading!: (on: boolean) => Promise<void>;
    mockReconnect.mockImplementation((cb: any) => { reading = cb; return restoring.promise; });
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    await switchAccount(tree, 1);
    await flush();
    expect(alertSpy).toHaveBeenCalledTimes(1); // nothing over Google's sheet
    await act(async () => { await reading(true); });
    await flush();
    expect(modalVisible(tree)).toBe(false);
    expect(mockReconnect.mock.calls[0][1]()).toBe(false);
    expect(alertSpy).toHaveBeenCalledTimes(2);
    await act(async () => { restoring.resolve(false); });
    await flush();
    expect(alertSpy).toHaveBeenCalledTimes(2);
    await act(async () => { tree.unmount(); });
  });

  it('loads the balance after a restore even with no address to register', async () => {
    mockEnsureBsc.mockResolvedValue(false);
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    await flush();
    expect(apolloClient.reFetchObservableQueries).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('lets the person stop waiting for a restore, and tells it that nobody wants it', async () => {
    const running = deferred<boolean>();
    let stillAsked!: () => boolean;
    mockReconnect.mockImplementation(async (onReading: any, asked: any) => {
      stillAsked = asked;
      await onReading(true);
      return running.promise;
    });
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(modalVisible(tree)).toBe(true);
    expect(stillAsked()).toBe(true);
    await act(async () => { tree.root.findByType(TouchableOpacity).props.onPress(); });
    expect(modalVisible(tree)).toBe(false);
    expect(stillAsked()).toBe(false);
    await flush();
    expect(mockCheck).toHaveBeenCalledTimes(2); // checks go on without waiting for it
    await act(async () => { running.resolve(false); });
    await flush();
    await flush();
    expect(alertSpy).toHaveBeenCalledTimes(1); // no failure message for a wait they ended
    expect(modalVisible(tree)).toBe(false);
    expect(mockCheck).toHaveBeenCalledTimes(3);
    await act(async () => { tree.unmount(); });
  });

  it('checks the next person while a stopped restore is still ending, which then leaves theirs alone', async () => {
    const running = deferred<boolean>();
    mockReconnect.mockImplementation(async (onReading: any) => { await onReading(true); return running.promise; });
    const tree = await render();
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    await act(async () => { tree.root.findByType(TouchableOpacity).props.onPress(); });
    await flush();
    mockOAuth.mockResolvedValue({ provider: 'google', subject: 'next' });
    mockCheck.mockClear();
    mockCheck.mockResolvedValue({ needsMigration: true });
    mockPerform.mockReset().mockReturnValue(new Promise(() => {}));
    await switchAccount(tree, 1);
    await flush();
    expect(mockCheck.mock.calls[0][1]).toBe('next');
    expect(modalVisible(tree)).toBe(true);
    await act(async () => { running.resolve(false); });
    await flush();
    expect(modalVisible(tree)).toBe(true); // their migration's cover
    expect(mockPerform).toHaveBeenCalledTimes(1);
    await act(async () => { appStateHandler('active'); });
    await flush();
    expect(mockPerform).toHaveBeenCalledTimes(1);
    await act(async () => { tree.unmount(); });
  });

  it('offers no way out of a migration, which must not be interrupted', async () => {
    mockCheck.mockResolvedValue({ needsMigration: true });
    mockPerform.mockReset().mockReturnValue(new Promise(() => {}));
    const tree = await render();
    expect(modalVisible(tree)).toBe(true);
    expect(tree.root.findAllByType(TouchableOpacity)).toHaveLength(0);
    await act(async () => { tree.unmount(); });
  });

  it('files no BSC address beside a wallet another phone registered after the restore', async () => {
    const tree = await render();
    mockEnsureBsc.mockClear();
    apolloClient.reFetchObservableQueries.mockClear().mockResolvedValue([]);
    mockCheck.mockResolvedValue({ needsMigration: false, statusUnknown: true, walletMismatch: true });
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    await flush();
    expect(mockEnsureBsc).not.toHaveBeenCalled();
    expect(apolloClient.reFetchObservableQueries).toHaveBeenCalledTimes(1); // the balance still loads
    await act(async () => { tree.unmount(); });
  });

  it('does nothing for the previous person once the user changes', async () => {
    const tree = await render();
    mockNeedsDrive.mockResolvedValue(false);
    mockAuthState = { isAuthenticated: false, accountContextTick: 0 };
    await act(async () => { tree.update(<MigrationModal />); });
    await act(async () => { button(0, 'Reconectar').onPress(); });
    await flush();
    expect(mockReconnect).not.toHaveBeenCalled();
    await act(async () => { tree.unmount(); });
  });
});

it('takes the cover of a failed migration down with the account it was for', async () => {
  mockPerform.mockReset().mockResolvedValue(false);
  const tree = await render();
  expect(modalVisible(tree)).toBe(true);
  const lookup = deferred<any>();
  mockOAuth.mockImplementation(() => lookup.promise);
  await act(async () => { button(0, 'Reintentar').onPress(); });
  mockOAuth.mockResolvedValue(null);
  await switchAccount(tree, 1);
  expect(modalVisible(tree)).toBe(false);
  await act(async () => { lookup.resolve({ provider: 'google', subject: 'sub' }); });
  await flush();
  expect(promptTitle(1)).toBe('Actualización de Seguridad');
  expect(modalVisible(tree)).toBe(false);
  await act(async () => { tree.unmount(); });
});
