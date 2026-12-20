import { Image } from 'react-native';
import bundled from '../fio/bundled.json';
import { FIO_ROOT, parsePack, refreshFio } from '../fioRemote';

const pack = () => ({schema: 1, version: '0123456789abcdef', assets: JSON.parse(JSON.stringify(bundled))});
it('accepts new named variations without allowing arbitrary file locations or unbounded layouts', () => {
  const data = pack();
  const key = 'body.search';
  data.assets[key].name = 'nose_v2';
  expect(parsePack(data)[key].name).toBe('nose_v2');
  for (const invalid of [{sha: 'https://invalid'}, {ms: -1}, {cycles: 7}, {cols: 99}, {cell: 1}, {rows: 2}]) {
    expect(() => parsePack({...data, assets:{...data.assets, [key]:{...data.assets[key], ...invalid}}})).toThrow();
  }
  expect(() => parsePack({...data, schema: 2})).toThrow();
});
it('loads only changed PNGs, rejects bad dimensions, retries and restores bundled assets', async () => {
  const old = globalThis.fetch;
  const data = pack();
  const sha = 'd'.repeat(64);
  data.assets['body.search'].sha = sha;
  data.assets['face.idle'].ms = 940;
  const get = jest.fn(async () => ({status:200, ok:true, text:async()=>JSON.stringify(data), headers:{get:()=>null}}));
  const prefetch = jest.spyOn(Image, 'prefetch').mockResolvedValue(true);
  let good = false;
  jest.spyOn(Image, 'getSize').mockImplementation(((_uri: string, cb: (w:number,h:number)=>void) =>
    cb(good ? 768 : 10, 576)) as typeof Image.getSize);
  let clock = 100000;
  jest.spyOn(Date, 'now').mockImplementation(()=>clock);
  try {
    globalThis.fetch = get as any;
    await refreshFio();
    expect(prefetch).toHaveBeenCalledWith(FIO_ROOT+sha+'.png');
    good = true;
    for (let i = 0; i < 2; i++) {clock += 61000; await refreshFio();}
    expect(prefetch).toHaveBeenCalledTimes(2);
    data.assets = pack().assets;
    clock += 61000;
    await refreshFio();
    expect(prefetch).toHaveBeenCalledTimes(2);
  } finally {globalThis.fetch = old; jest.restoreAllMocks();}
});
