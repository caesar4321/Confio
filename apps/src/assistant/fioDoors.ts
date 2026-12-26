// Drawer and chat can mount on different navigation ticks. No message data crosses accounts.
export type Door = 'desk' | 'day' | 'connections';
type Entry = {account: string; door: Door; until: number; timer: ReturnType<typeof setTimeout>; unavailable?: () => void};
let pending: Entry | undefined;
let listener: (() => void) | undefined;
export function openFioDoor(account: string, door: Door, unavailable?: () => void) {
  if (pending) clearTimeout(pending.timer);
  const timer = setTimeout(() => {
    if (pending?.timer !== timer) return;
    pending = undefined;
    unavailable?.();
  }, 3500);
  pending = {account, door, until: Date.now() + 3500, timer, unavailable};
  listener?.();
}
export function listenDoor(account: string, open: (door: Door) => void) {
  const take = () => {
    const request = pending;
    if (!request || request.account !== account) return;
    pending = undefined;
    clearTimeout(request.timer);
    if (request.until > Date.now()) open(request.door);
    else request.unavailable?.();
  };
  listener = take;
  take();
  return () => {
    if (listener === take) listener = undefined;
  };
}
