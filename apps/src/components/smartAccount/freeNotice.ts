// "Desde hoy tu Cuenta inteligente es gratis" (decision D15): shown once on
// the account's home to someone who paid for it before it became free. The
// device remembers the × in the keychain (never AsyncStorage). Read when the
// home opens, never at startup: keystore reads can be slow on some phones.
// One entry per Confío user: several people may sign in on one phone.
const service = (userId: string) => `confio_smart_account_free_notice_${userId}`;

/** True once this device closed the notice. An unreadable keychain reads as not closed. */
export async function freeNoticeClosed(userId: string): Promise<boolean> {
  if (!userId) return true;  // not known yet: never show it to the wrong person
  try {
    const Keychain = await import('react-native-keychain');
    const stored = await Keychain.getGenericPassword({ service: service(userId) });
    return !!stored && stored.password === 'closed';
  } catch {
    return false;
  }
}

export async function closeFreeNotice(userId: string): Promise<void> {
  if (!userId) return;
  try {
    const Keychain = await import('react-native-keychain');
    await Keychain.setGenericPassword('free_notice', 'closed', { service: service(userId) });
  } catch {
    // Not remembered: the notice may show again, nothing else depends on it.
  }
}
