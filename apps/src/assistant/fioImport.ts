export type Incoming = {
  kind: 'reply' | 'audio' | 'receipt' | 'paste';
  value: string;
};
let pending: Incoming | undefined;
let listener: ((input: Incoming) => void) | undefined;
let timer: ReturnType<typeof setTimeout> | undefined;

export function unpack(text: string, id: string): Incoming | undefined {
  const prefix = 'FIO1|' + id + '|';
  if (!text.startsWith(prefix)) return;
  const body = text.slice(prefix.length);
  const first = body.indexOf('|');
  const kind = body.slice(0, first);
  const value = body.slice(first + 1);
  if (
    (kind === 'reply' || kind === 'receipt' || kind === 'audio') &&
    value &&
    value.length <= (kind === 'reply' ? 4000 : 2400000)
  )
    return {kind, value};
}

export function forgetImport() {
  clearTimeout(timer);
  pending = undefined;
}

export function offerImport(input: Incoming) {
  forgetImport();
  if (listener) return listener(input);
  pending = input;
  timer = setTimeout(forgetImport, 120000);
}

export function listenImport(receive: (value: Incoming) => void) {
  listener = receive;
  if (pending) {
    const value = pending;
    forgetImport();
    receive(value);
  }
  return () => {
    if (listener === receive) listener = undefined;
  };
}
