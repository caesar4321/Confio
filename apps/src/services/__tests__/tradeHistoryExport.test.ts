const mockQuery = jest.fn();
const mockOpen = jest.fn();
jest.mock('../../apollo/client', () => ({ apolloClient: { query: (...args: any[]) => mockQuery(...args) } }));
jest.mock('react-native-share', () => ({ __esModule: true, default: { open: (...args: any[]) => mockOpen(...args) } }));

import { Buffer } from 'buffer';
import { cappedNotice, downloadTradeHistory, resetTradeHistoryExport, shareFileName } from '../tradeHistoryExport';

const ok = (csv: string) => ({ data: { tradeHistoryCsv: {
  success: true, error: null, message: null, filename: 'confio_futuros_trades_20261128.csv',
  contentType: 'text/csv', csv, rowCount: 1, capped: false,
} } });

describe('tradeHistoryExport', () => {
  beforeEach(() => { mockQuery.mockReset(); mockOpen.mockReset(); resetTradeHistoryExport(); });

  it('shares the server CSV as a .csv file, never cached', async () => {
    const csv = 'time_utc,symbol\n2026-11-27T10:00:00Z,BTC — ñ\n';
    mockQuery.mockResolvedValueOnce(ok(csv));
    mockOpen.mockResolvedValueOnce({ success: true });
    await expect(downloadTradeHistory('futuros')).resolves.toEqual({ kind: 'shared', capped: false, rowCount: 1 });
    expect(mockQuery.mock.calls[0][0]).toMatchObject({ variables: { product: 'futuros' }, fetchPolicy: 'no-cache',
      context: { queryTimeoutMs: 90_000, queryDeduplication: false } });
    const opts = mockOpen.mock.calls[0][0];
    expect(opts.type).toBe('text/csv');
    expect(opts.useInternalStorage).toBe(true);
    // The jest preset runs as iOS, where the file keeps its .csv name.
    expect(opts.filename).toBe('confio_futuros_trades_20261128.csv');
    expect(Buffer.from(opts.url.replace('data:text/csv;base64,', ''), 'base64').toString('utf8')).toBe(csv);
  });

  it("shows the server's message when it refuses", async () => {
    mockQuery.mockResolvedValueOnce({ data: { tradeHistoryCsv: {
      success: false, error: 'personal_only', message: 'Futuros es solo para tu cuenta personal.', csv: null,
    } } });
    await expect(downloadTradeHistory('futuros')).resolves.toEqual({
      kind: 'error', message: 'Futuros es solo para tu cuenta personal.' });
    expect(mockOpen).not.toHaveBeenCalled();
  });

  it('a server without the query fails only this call', async () => {
    mockQuery.mockRejectedValueOnce(new Error('Cannot query field "tradeHistoryCsv"'));
    const outcome = await downloadTradeHistory('stocks');
    expect(outcome.kind).toBe('error');
  });

  it('closing the share sheet is not an error', async () => {
    mockQuery.mockResolvedValueOnce(ok('a\n'));
    mockOpen.mockResolvedValueOnce({ success: false, dismissedAction: true });
    await expect(downloadTradeHistory('crypto')).resolves.toEqual({ kind: 'dismissed' });
  });

  it('a share sheet that fails to open is reported', async () => {
    mockQuery.mockResolvedValueOnce(ok('a\n'));
    mockOpen.mockRejectedValueOnce(new Error('No app can handle this'));
    const outcome = await downloadTradeHistory('crypto');
    expect(outcome.kind).toBe('error');
  });

  it('says when the file holds only the newest trades', async () => {
    const capped = ok('a\n');
    capped.data.tradeHistoryCsv.capped = true;
    capped.data.tradeHistoryCsv.rowCount = 5000;
    mockQuery.mockResolvedValueOnce(capped);
    mockOpen.mockResolvedValueOnce({ success: true });
    await expect(downloadTradeHistory('stocks')).resolves.toEqual({ kind: 'shared', capped: true, rowCount: 5000 });
    expect(cappedNotice(5000)).toContain('5000 operaciones más recientes');
    expect(cappedNotice(5000, 'futuros', (n) => n.toLocaleString('en-US'))).toContain('5,000 posiciones más recientes');
  });

  it('names the file safely without its extension', () => {
    expect(shareFileName(null, 'stocks', 'android')).toBe('confio-stocks-history');
    expect(shareFileName(null, 'stocks', 'ios')).toBe('confio-stocks-history.csv');
    // iOS writes the file under this exact name, so it keeps its extension there.
    expect(shareFileName('confio_stocks_trades_20261128.csv', 'stocks', 'ios')).toBe('confio_stocks_trades_20261128.csv');
    expect(shareFileName('mi historial.csv', 'stocks', 'android')).toBe('mi_historial');
  });

  it('one export at a time, from any button', async () => {
    let resolve!: (v: any) => void;
    mockQuery.mockReturnValueOnce(new Promise((done) => { resolve = done; }));
    mockOpen.mockResolvedValue({ success: true });
    const first = downloadTradeHistory('stocks');
    await expect(downloadTradeHistory('futuros')).resolves.toEqual({ kind: 'busy' });
    resolve(ok('a\n'));
    await expect(first).resolves.toMatchObject({ kind: 'shared' });
    mockQuery.mockResolvedValueOnce(ok('a\n'));
    await expect(downloadTradeHistory('futuros')).resolves.toMatchObject({ kind: 'shared' });
  });

  it('never opens the share sheet once the person left the button', async () => {
    mockQuery.mockResolvedValueOnce(ok('a\n'));
    await expect(downloadTradeHistory('stocks', () => false)).resolves.toEqual({ kind: 'left' });
    expect(mockOpen).not.toHaveBeenCalled();
  });

  it('an export the person left gives its turn to a new tap, and its file is dropped', async () => {
    let resolveOld!: (v: any) => void;
    let leftOld = false;
    mockQuery.mockReturnValueOnce(new Promise((done) => { resolveOld = done; }));
    mockOpen.mockResolvedValue({ success: true });
    const old = downloadTradeHistory('stocks', () => !leftOld);
    await expect(downloadTradeHistory('futuros')).resolves.toEqual({ kind: 'busy' });
    leftOld = true;
    mockQuery.mockResolvedValueOnce(ok('b\n'));
    await expect(downloadTradeHistory('futuros')).resolves.toMatchObject({ kind: 'shared' });
    resolveOld(ok('a\n'));
    await expect(old).resolves.toEqual({ kind: 'left' });
    expect(mockOpen).toHaveBeenCalledTimes(1);
  });

  it('a taken-over export never opens a sheet even if its screen comes back', async () => {
    let resolveOld!: (v: any) => void;
    let wantedOld = true;
    mockQuery.mockReturnValueOnce(new Promise((done) => { resolveOld = done; }));
    let resolveNew!: (v: any) => void;
    const old = downloadTradeHistory('stocks', () => wantedOld);
    wantedOld = false;
    mockQuery.mockReturnValueOnce(new Promise((done) => { resolveNew = done; }));
    const next = downloadTradeHistory('crypto');
    wantedOld = true; // back on the old screen while the new export runs
    resolveOld(ok('a\n'));
    await expect(old).resolves.toEqual({ kind: 'left' });
    mockOpen.mockResolvedValue({ success: true });
    resolveNew(ok('b\n'));
    await expect(next).resolves.toMatchObject({ kind: 'shared' });
    expect(mockOpen).toHaveBeenCalledTimes(1);
  });

  it('an export that fails after the person left, or after its turn was taken, says nothing', async () => {
    let rejectOld!: (e: any) => void;
    let leftOld = false;
    mockQuery.mockReturnValueOnce(new Promise((_, fail) => { rejectOld = fail; }));
    const old = downloadTradeHistory('stocks', () => !leftOld);
    leftOld = true;
    mockQuery.mockResolvedValueOnce({ data: { tradeHistoryCsv: { success: false, message: 'No disponible.' } } });
    await expect(downloadTradeHistory('crypto')).resolves.toEqual({ kind: 'error', message: 'No disponible.' });
    rejectOld(new Error('timeout'));
    await expect(old).resolves.toEqual({ kind: 'left' });
    mockQuery.mockResolvedValueOnce({ data: { tradeHistoryCsv: { success: false, message: 'No disponible.' } } });
    await expect(downloadTradeHistory('stocks', () => false)).resolves.toEqual({ kind: 'left' });
  });

  it('a taken-over export answers at once, so its button is free again', async () => {
    let leftOld = false;
    mockQuery.mockReturnValueOnce(new Promise(() => {})); // never answers
    const old = downloadTradeHistory('stocks', () => !leftOld);
    leftOld = true;
    mockQuery.mockReturnValueOnce(new Promise(() => {}));
    void downloadTradeHistory('futuros');
    await expect(old).resolves.toEqual({ kind: 'left' });
    // and its request is cancelled, not left to download a file nobody will see
    expect(mockQuery.mock.calls[0][0].context.fetchOptions.signal.aborted).toBe(true);
    expect(mockQuery.mock.calls[1][0].context.fetchOptions.signal.aborted).toBe(false);
  });

  it("Apollo sends a second identical export instead of joining the aborted one", async () => {
    // The real client: what queryDeduplication: false buys against an abort that rejects a macrotask later.
    const { ApolloClient, ApolloLink, InMemoryCache, Observable, gql } = jest.requireActual('@apollo/client');
    let calls = 0;
    const link = new ApolloLink((operation: any) => new Observable((observer: any) => {
      calls += 1;
      const signal: AbortSignal | undefined = operation.getContext().fetchOptions?.signal;
      const onAbort = () => setTimeout(() => observer.error(new Error('Aborted')), 0);
      signal?.addEventListener('abort', onAbort);
      if (!signal) setTimeout(() => { observer.next({ data: { ping: 'pong' } }); observer.complete(); }, 5);
      else setTimeout(() => { if (!signal.aborted) { observer.next({ data: { ping: 'pong' } }); observer.complete(); } }, 5);
    }));
    const client = new ApolloClient({ link, cache: new InMemoryCache() });
    const QUERY = gql`query Ping($p: String!) { ping(p: $p) }`;
    const first = new AbortController();
    const old = client.query({ query: QUERY, variables: { p: 'x' }, fetchPolicy: 'no-cache',
      context: { fetchOptions: { signal: first.signal }, queryDeduplication: false } });
    first.abort();
    const next = client.query({ query: QUERY, variables: { p: 'x' }, fetchPolicy: 'no-cache',
      context: { fetchOptions: { signal: new AbortController().signal }, queryDeduplication: false } });
    await expect(old).rejects.toThrow('Aborted');
    await expect(next).resolves.toMatchObject({ data: { ping: 'pong' } });
    expect(calls).toBe(2);
  });

  it('a takeover between the file arriving and the sheet opening opens no sheet', async () => {
    mockQuery.mockResolvedValueOnce(ok('a\n'));
    // Wanted when the file arrives, gone by the time the share module has loaded.
    const stillWanted = jest.fn().mockReturnValueOnce(true).mockReturnValue(false);
    await expect(downloadTradeHistory('stocks', stillWanted)).resolves.toEqual({ kind: 'left' });
    expect(mockOpen).not.toHaveBeenCalled();
  });
});
