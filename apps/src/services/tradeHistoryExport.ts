/**
 * Download your own trade history as a CSV file (one per product) and hand
 * it to the phone's share sheet, where the person saves or sends it.
 *
 * The server builds the file (cusd_plus/trade_export.py, tradeHistoryCsv):
 * own data from the JWT, settled trades, newest first, header even when
 * empty. Its own operation, never a field on a shared query: a server without
 * it fails only this call.
 */
import { gql } from '@apollo/client';
import { Platform } from 'react-native';
import { Buffer } from 'buffer';

export type TradeHistoryProduct = 'futuros' | 'stocks' | 'crypto';

export const TRADE_HISTORY_CSV = gql`
  query TradeHistoryCsv($product: String!) {
    tradeHistoryCsv(product: $product) {
      success
      error
      message
      filename
      contentType
      csv
      rowCount
      capped
    }
  }
`;

export const PRODUCT_LABELS: Record<TradeHistoryProduct, string> = {
  stocks: 'Acciones',
  crypto: 'Oro y Bitcoin',
  futuros: 'Futuros',
};

const FALLBACK_ERROR = 'No pudimos preparar tu historial. Intenta de nuevo.';
// Up to 5000 rows (1–2 MB of CSV) on a slow phone connection: well past the app's 20 s query limit.
export const EXPORT_TIMEOUT_MS = 90_000;

const SHARE_ERROR = 'No pudimos abrir tu archivo para guardarlo o compartirlo. Intenta de nuevo.';

export type TradeHistoryOutcome =
  // capped: the server kept only the newest rowCount trades.
  | { kind: 'shared'; capped: boolean; rowCount: number }
  | { kind: 'dismissed' }
  // Another download is still running (any button, any screen).
  | { kind: 'busy' }
  // The person left the button before the file was ready, or a newer tap took the turn: nothing is shown.
  | { kind: 'left' }
  | { kind: 'error'; message: string };


/** What the person is told when the file holds only the newest rows (Futuros: one row per position). */
export const cappedNotice = (
  rowCount: number,
  product: TradeHistoryProduct = 'stocks',
  // The person's own number format (utils/numberFormatting useNumberFormat): 5.000 or 5,000 by country.
  format: (n: number) => string = String,
): string =>
  `Tu archivo trae tus ${format(rowCount)} ${product === 'futuros' ? 'posiciones' : 'operaciones'} más recientes, `
  + 'el máximo que incluimos en una descarga.';

/**
 * react-native-share on Android adds the extension from the type; on iOS it
 * writes the file under exactly this name, so there it carries .csv itself.
 */
export const shareFileName = (
  filename: string | null | undefined,
  product: TradeHistoryProduct,
  os: string = Platform.OS,
): string => {
  const base = String(filename || '').replace(/\.csv$/i, '').replace(/[^A-Za-z0-9._-]/g, '_')
    || `confio-${product}-history`;
  return os === 'ios' ? `${base}.csv` : base;
};

// One export at a time in the whole app: each can be up to 5000 rows, and two share sheets cannot be open at
// once. An export whose person left its button no longer holds the turn: a new tap takes it, and the old one's
// file is dropped when it arrives.
type Turn = { id: number; stillWanted: () => boolean; drop: () => void };
let current: Turn | null = null;
let nextId = 0;

export const downloadTradeHistory = async (
  product: TradeHistoryProduct,
  // Asked before the share sheet opens: false when the person has left the button's screen.
  stillWanted: () => boolean = () => true,
): Promise<TradeHistoryOutcome> => {
  if (current && current.stillWanted()) return { kind: 'busy' };
  // The taken-over export answers 'left' at once (its button is free again) and its request is cancelled.
  current?.drop();
  const abort = new AbortController();
  let drop!: () => void;
  const dropped = new Promise<TradeHistoryOutcome>((done) => {
    drop = () => { abort.abort(); done({ kind: 'left' }); };
  });
  const turn: Turn = { id: ++nextId, stillWanted, drop };
  current = turn;
  const wanted = () => current === turn && stillWanted();
  try {
    const outcome = await Promise.race([exportOnce(product, wanted, abort.signal), dropped]);
    // Nothing at all for a person who left or whose turn was taken: no sheet, and no error alert either.
    return outcome.kind === 'error' && !wanted() ? { kind: 'left' } : outcome;
  } finally {
    if (current === turn) current = null;
  }
};

/** Tests only: no export holds the turn. */
export const resetTradeHistoryExport = () => { current?.drop(); current = null; };

const exportOnce = async (
  product: TradeHistoryProduct,
  stillWanted: () => boolean,
  signal?: AbortSignal,
): Promise<TradeHistoryOutcome> => {
  let payload: any;
  try {
    const { apolloClient } = await import('../apollo/client');
    const { data } = await apolloClient.query({
      query: TRADE_HISTORY_CSV,
      variables: { product },
      fetchPolicy: 'no-cache',
      // Never merged into an identical request in flight: after a takeover for the same product that one is the
      // aborted request, and the new export would get its AbortError instead of a file.
      context: { queryTimeoutMs: EXPORT_TIMEOUT_MS, fetchOptions: { signal }, queryDeduplication: false },
    });
    payload = data?.tradeHistoryCsv;
  } catch {
    return { kind: 'error', message: FALLBACK_ERROR };
  }
  if (!payload?.success || typeof payload.csv !== 'string') {
    return { kind: 'error', message: payload?.message || FALLBACK_ERROR };
  }
  if (!stillWanted()) return { kind: 'left' };
  const base64 = Buffer.from(payload.csv, 'utf8').toString('base64');
  try {
    // Loaded on tap: the native module is not there in tests or on screens that never download.
    const { default: Share } = await import('react-native-share');
    // Again after the last await: the person can leave, or a new tap take the turn, while the module loads.
    if (!stillWanted() || signal?.aborted) return { kind: 'left' };
    // failOnCancel false: closing the sheet resolves (dismissedAction); only a real failure rejects.
    // useInternalStorage is read by the Android module (ShareIntent.getFileShare) but missing from its types.
    const options = {
      title: `Historial de ${PRODUCT_LABELS[product]}`,
      url: `data:text/csv;base64,${base64}`,
      type: 'text/csv',
      filename: shareFileName(payload.filename, product),
      failOnCancel: false,
      // Android: the app's private cache, not shared external storage where other apps could read it.
      useInternalStorage: true,
    };
    const result: any = await Share.open(options as Parameters<typeof Share.open>[0]);
    if (result?.dismissedAction || result?.success === false) return { kind: 'dismissed' };
    return { kind: 'shared', capped: !!payload.capped, rowCount: Number(payload.rowCount) || 0 };
  } catch {
    return { kind: 'error', message: SHARE_ERROR };
  }
};
