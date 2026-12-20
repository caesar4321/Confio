import {useSyncExternalStore} from 'react';
import {AppState, Image, type ImageSourcePropType} from 'react-native';
import bundled from './fio/bundled.json';

// Public, anonymous assets. Only an app-defined slot and an opaque content ID
// cross this boundary. Server strings never select a host or run as code.
export const FIO_ROOT = 'https://confio.lat/graphql/fio/v1/';
type Slot = keyof typeof bundled;
type Asset = typeof bundled[Slot];
type Pack = Record<Slot, Asset>;
const slots = Object.keys(bundled) as Slot[];
const integer = (n: unknown, low: number, high: number) =>
  typeof n === 'number' && Number.isInteger(n) && n >= low && n <= high;

export function parsePack(input: unknown): Pack {
  const data = input as {schema: number; version: string; assets: Pack};
  if (data?.schema !== 1 || !/^[0-9a-f]{16}$/.test(data.version)) throw Error('Fío version');
  const pack = {...bundled};
  for (const slot of slots) {
    const a = data.assets?.[slot];
    const face = slot.startsWith('face.');
    if (!a || typeof a.sha !== 'string' || !/^[0-9a-f]{64}$/.test(a.sha)
      || typeof a.name !== 'string' || !/^[a-z][a-z0-9_-]{0,47}$/.test(a.name)
      || !integer(a.cols, 1, 16) || !integer(a.rows, 1, face ? 1 : 16)
      || !integer(a.ms, 120, 6000) || !integer(a.cycles, face ? 0 : 1, 6)
      || !integer(a.cell, 32, 512) || a.cols * a.rows > 64
      || a.cell * Math.max(a.cols, a.rows) > 2048) throw Error('Fío asset');
    const original = bundled[slot];
    if (a.sha === original.sha && (a.cols !== original.cols || a.rows !== original.rows || a.cell !== original.cell))
      throw Error('Fío layout');
    pack[slot] = a;
  }
  return pack;
}

const listeners = new Set<() => void>();
let current: Pack = bundled;
let running = false;
let checked = 0;
let retry = false;
let etag = '';
const uri = (a: Asset) => FIO_ROOT + a.sha + '.png';
const notify = () => listeners.forEach(fn => fn());
const subscribe = (notifyChange: () => void) => {
  listeners.add(notifyChange);
  return () => { listeners.delete(notifyChange); };
};

async function ready(a: Asset) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    await Promise.race([
      new Promise<void>((resolve, reject) => {
        timer = setTimeout(() => reject(Error('Fío image timeout')), 10000);
      }),
      Image.prefetch(uri(a)).then(ok => {
        if (!ok) throw Error('Fío download');
        return new Promise<void>((resolve, reject) => Image.getSize(uri(a), (w, h) => {
          if (w === a.cell * a.cols && h === a.cell * a.rows) resolve();
          else reject(Error('Fío dimensions'));
        }, reject));
      }),
    ]);
  } finally { clearTimeout(timer); }
}

export async function refreshFio() {
  if (running || Date.now() - checked < 60000 || AppState.currentState === 'background') return;
  running = true;
  checked = Date.now();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(FIO_ROOT + 'manifest.json', {
      credentials: 'omit', signal: controller.signal,
      headers: etag && !retry ? {'If-None-Match': etag} : {},
    });
    if (response.status === 304 || !response.ok) return;
    const text = await response.text();
    if (text.length > 32768) return;
    const next = parsePack(JSON.parse(text));
    const pending = slots.filter(s => next[s].sha !== bundled[s].sha && next[s].sha !== current[s].sha);
    // Prepare the whole release before activating it. Two downloads at a time.
    for (let i = 0; i < pending.length; i += 2) {
      await Promise.all(pending.slice(i, i + 2).map(s => ready(next[s])));
    }
    etag = response.headers.get('etag') || '';
    retry = false;
    current = next;
    notify();
  } catch {
    // Offline, invalid or partial release. Retain the previous pack.
    retry = true;
  } finally {
    clearTimeout(timer);
    running = false;
  }
}

export function watchFio() {
  void refreshFio();
  const app = AppState.addEventListener('change', state => {
    if (state === 'active') void refreshFio();
  });
  const timer = setInterval(() => { if (AppState.currentState === 'active') void refreshFio(); }, 900000);
  return () => { app.remove(); clearInterval(timer); };
}

export function useFioAsset(slot: Slot, local: ImageSourcePropType) {
  const asset = useSyncExternalStore(subscribe, () => current[slot]);
  const remote = asset.sha !== bundled[slot].sha;
  const source = remote ? {uri: uri(asset)} : local;
  const onError = () => {
    if (!remote || current[slot] !== asset) return;
    current = {...current, [slot]: bundled[slot]};
    retry = true;
    notify();
  };
  return {...asset, source, onError};
}
