import { summarizeInvestments, InvestmentsSummaryInput } from '../useInvestmentsSummary';

jest.mock('../useCrypto', () => ({}));
jest.mock('../useSavingsPortfolio', () => ({}));
jest.mock('../usePerps', () => ({}));

const ASSETS = [
  { name: 'Bitcoin', category: 'crypto' },
  { name: 'Tether Gold', category: 'metal' },
];
const btc = (valueUsd: number | null, units = '1000') => ({
  address: '0xbtc', custody: 'binance_peg', listed: true, symbol: 'BTCB', ticker: 'BTC', name: 'Bitcoin', category: 'crypto', units, decimals: 18, valueUsd, dayChangePct: 1,
});
const gold = (valueUsd: number | null) => ({
  address: '0xgold', custody: 'token', listed: true, symbol: 'XAUT', ticker: 'XAUT', name: 'Tether Gold', category: 'metal', units: '5', decimals: 6, valueUsd, dayChangePct: 0,
});

const base: InvestmentsSummaryInput = {
  stocksEnabled: false,
  stockPositionCount: 0,
  stocksTotalUsd: 0,
  cryptoEnabled: false,
  cryptoHoldings: [],
  cryptoAssets: ASSETS,
};

describe('summarizeInvestments gating matrix', () => {
  it('hides the row when nothing is enabled and nothing is held', () => {
    expect(summarizeInvestments(base).visible).toBe(false);
  });

  it('stocks only: invites to stocks', () => {
    const s = summarizeInvestments({ ...base, stocksEnabled: true });
    expect(s).toMatchObject({ visible: true, holds: false, totalUsd: 0, totalKnown: true });
    expect(s.subtitle).toBe('Acciones desde US$1');
  });

  it('crypto only (e.g. Ondo-ineligible): invites to gold and bitcoin from the market', () => {
    const s = summarizeInvestments({ ...base, cryptoEnabled: true });
    expect(s.visible).toBe(true);
    expect(s.subtitle).toBe('Bitcoin y oro desde US$1');
  });

  it('both enabled, nothing held', () => {
    expect(summarizeInvestments({ ...base, stocksEnabled: true, cryptoEnabled: true }).subtitle)
      .toBe('Acciones, bitcoin y oro desde US$1');
  });

  it('holdings: one total and a short count line', () => {
    const s = summarizeInvestments({
      ...base, stocksEnabled: true, cryptoEnabled: true, stockPositionCount: 3, stocksTotalUsd: 30,
      cryptoHoldings: [gold(20), btc(10)],
    });
    expect(s).toMatchObject({ visible: true, holds: true, totalUsd: 60, totalKnown: true });
    expect(s.subtitle).toBe('3 acciones · oro · bitcoin');
  });

  it('a holder stays visible after crypto is switched off (selling is never gated)', () => {
    const s = summarizeInvestments({ ...base, cryptoHoldings: [btc(10)] });
    expect(s).toMatchObject({ visible: true, holds: true, totalUsd: 10 });
    expect(s.subtitle).toBe('bitcoin');
  });

  it('stock positions never count for a blocked geo', () => {
    const s = summarizeInvestments({ ...base, stockPositionCount: 2, stocksTotalUsd: 50 });
    expect(s).toMatchObject({ visible: false, totalUsd: 0 });
  });

  it('unknown crypto is never zero: totalKnown false, known parts still summed', () => {
    const unknown = summarizeInvestments({
      ...base, stocksEnabled: true, cryptoEnabled: true, stocksTotalUsd: 5, stockPositionCount: 1, cryptoHoldings: null,
    });
    expect(unknown).toMatchObject({ totalUsd: 5, totalKnown: false });
    const unpriced = summarizeInvestments({ ...base, cryptoEnabled: true, cryptoHoldings: [btc(null)] });
    expect(unpriced).toMatchObject({ holds: true, totalKnown: false, totalUsd: 0 });
  });

  it('an older server (no crypto at all) never turns the stocks row into "—"', () => {
    const s = summarizeInvestments({ ...base, stocksEnabled: true, stocksTotalUsd: 7, stockPositionCount: 1, cryptoHoldings: null });
    expect(s).toMatchObject({ totalKnown: true, totalUsd: 7, subtitle: '1 acción' });
  });

  it('a zero-unit row is not a holding', () => {
    expect(summarizeInvestments({ ...base, cryptoHoldings: [btc(0, '0')] }).visible).toBe(false);
  });
});

describe('Futuros', () => {
  const pos = (state: string, valueUsd: number | null, marginUsd = 100) =>
    ({ id: '1', state, valueUsd, marginUsd, marginUsedUsd: null } as any);
  it('counts a held position at its own money (margin and result), never the leveraged exposure', () => {
    const s = summarizeInvestments({ ...base, perpsPositions: [pos('open', 112)] });
    expect(s.holds).toBe(true);
    expect(s.totalUsd).toBe(112);
    expect(s.subtitle).toBe('futuros');
  });
  it('never counts money already back on BSC (it is in the dollars)', () => {
    const s = summarizeInvestments({ ...base, perpsPositions: [pos('landed', 99)] });
    expect(s.holds).toBe(false);
    expect(s.totalUsd).toBe(0);
  });
  it('a return on its way is unknown, never counted twice', () => {
    const s = summarizeInvestments({ ...base, perpsPositions: [pos('returning', 99)] });
    expect(s.totalKnown).toBe(false);
  });
  it('an unreadable Futuros balance makes the total unknown, never a known zero', () => {
    const s = summarizeInvestments({ ...base, stocksEnabled: true, stockPositionCount: 1, stocksTotalUsd: 50,
      perpsPositions: null, perpsUnreadable: true });
    expect(s.totalKnown).toBe(false);
    expect(s.holds).toBe(true);
    expect(summarizeInvestments({ ...base, perpsPositions: null }).totalKnown).toBe(true);  // still loading
  });

  it('an open on the bridge counts nothing (it may still be in the dollars) and reads unknown', () => {
    const s = summarizeInvestments({ ...base, perpsPositions: [{ ...pos('open', 100), state: 'bridging', valueUsd: null }] });
    expect(s.totalUsd).toBe(0);
    expect(s.totalKnown).toBe(false);
  });

  it('never invites to Futuros on Home', () => {
    expect(summarizeInvestments({ ...base, perpsPositions: [] }).visible).toBe(false);
  });
});

describe('a binary without the DEX surfaces (iOS)', () => {
  const pos = { id: '1', state: 'open', valueUsd: 50, marginUsd: 40, marginUsedUsd: null } as any;
  it('counts held crypto and Futuros in the total, named "otros"', () => {
    const s = summarizeInvestments({
      ...base, stocksEnabled: true, stockPositionCount: 2, stocksTotalUsd: 10,
      cryptoHoldings: [btc(20), gold(5)], perpsPositions: [pos], namesDex: false,
    });
    expect(s.totalUsd).toBe(85);
    expect(s.subtitle).toBe('2 acciones · otros');
  });

  it('never invites to them, and stocks-only reads as before', () => {
    expect(summarizeInvestments({ ...base, namesDex: false }).visible).toBe(false);
    expect(summarizeInvestments({ ...base, stocksEnabled: true, stockPositionCount: 1, stocksTotalUsd: 3, namesDex: false })
      .subtitle).toBe('1 acción');
  });
});
