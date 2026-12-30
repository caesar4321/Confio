import { useEffect, useState, useSyncExternalStore } from 'react';

/**
 * The modals the app raises by itself (the server's survey or rating, the
 * automatic conversion, the claim on a Cuenta inteligente, a new version, the
 * notifications, an invitation, why someone left) and the wallet's
 * Drive recovery take turns: the recovery opens Google's sheet, which nothing
 * may cover. Two of them wanted at once need no turns: iOS shows the second once
 * the first has closed (our patch of RCTModalHostViewManager), and Android both.
 */
const openModals = new Set<object>();
let driveRecoveryOpen = false;
let walletRestores = 0;
const listeners = new Set<() => void>();
const tell = () => listeners.forEach(listener => listener());

/** Called when one is wanted on screen; what it returns, when it no longer is. */
export const holdModalTurn = () => {
  const modal = {};
  openModals.add(modal);
  return () => { openModals.delete(modal); };
};
export const isAutomaticModalOpen = () => openModals.size > 0;

/** From the recovery's prompt until any restore has ended and its cover closed. */
export const setDriveRecoveryOpen = (next: boolean) => {
  if (driveRecoveryOpen === next) return;
  driveRecoveryOpen = next;
  tell();
};
export const isDriveRecoveryOpen = () => driveRecoveryOpen;
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};

/** The key is back on this phone, from Drive or from Block Store. */
export const noteWalletRestored = () => {
  walletRestores += 1;
  tell();
};
export const walletRestoreCount = () => walletRestores;
export const useWalletRestores = () => useSyncExternalStore(subscribe, walletRestoreCount);
export const useDriveRecoveryOpen = () => useSyncExternalStore(subscribe, isDriveRecoveryOpen);

/** Whether a modal the app wants up may show now. It holds its turn while it does. */
export const useModalTurn = (wanted: boolean) => {
  const shown = !useDriveRecoveryOpen() && wanted;
  useEffect(() => {
    if (shown) return holdModalTurn();
  }, [shown]);
  return shown;
};

const SPINNER_LIMIT_MS = 90_000;
/**
 * For a spinner that covers the app while `running`: up no longer than any
 * answer takes. What never answers goes on without it, and without keeping the
 * wallet's recovery waiting. `startedAt` when another screen may have started it.
 */
export const useSpinnerLimit = (running: boolean, startedAt?: number) => {
  const [overdue, setOverdue] = useState(false);
  useEffect(() => {
    setOverdue(false);
    if (!running) return;
    const left = startedAt === undefined ? SPINNER_LIMIT_MS : startedAt + SPINNER_LIMIT_MS - Date.now();
    const limit = setTimeout(() => setOverdue(true), Math.max(left, 0));
    return () => clearTimeout(limit);
  }, [running, startedAt]);
  // Not even for a moment on a screen opened later.
  const late = startedAt !== undefined && Date.now() - startedAt >= SPINNER_LIMIT_MS;
  return running && !overdue && !late;
};
