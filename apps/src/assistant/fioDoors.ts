// Drawer and chat can mount on different navigation ticks. No message data crosses accounts.
export type Door = 'desk' | 'day' | 'connections';
type Entry = {account: string; door: Door; until: number};
let pending: Entry | undefined;
let listener: (() => void) | undefined;
export function openFioDoor(account: string, door: Door) {
  pending = {account, door, until: Date.now() + 3500};
  listener?.();
}
export function listenDoor(account: string, open: (door: Door) => void) {
  const take = () => {
    const request = pending;
    pending = undefined;
    if (request && request.account === account && request.until > Date.now()) open(request.door);
  };
  listener = take;
  take();
  return () => {
    if (listener === take) listener = undefined;
  };
}
