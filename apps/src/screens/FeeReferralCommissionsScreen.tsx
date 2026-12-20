import { inAppLanguage } from '../i18n/dates';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ActivityIndicator, FlatList, StyleSheet, TouchableOpacity, View } from 'react-native';
import Icon from 'react-native-vector-icons/Feather';
import Svg, { Defs, LinearGradient as SvgLinearGradient, Rect, Stop, Circle } from 'react-native-svg';
import { gql, useQuery } from '@apollo/client';
import { useNavigation } from '@react-navigation/native';
import { Text } from '../components/common/AppText';
import { Header } from '../navigation/Header';
import { colors } from '../config/theme';
import { formatSmallAmount } from '../utils/savingsFormat';

/** "Mis comisiones", history only: the referral fee share stopped for
 *  everyone on 2026-12-06 (cusd_plus/fee_referral.py). What the member
 *  already received stays here: totals, months and each payout, all their
 *  OWN money. Payouts carry no name, operation or hash. The list is paged
 *  on the server, never capped. */

const PAGE = 30;

const DASHBOARD = gql`
  query FeeReferralHistory {
    feeReferralSummary {
      monthTotalUsd
      totalEarnedUsd
      today
      monthly {
        month
        amountUsd
      }
    }
  }
`;

const PAYOUTS = gql`
  query FeeReferralPayouts($limit: Int, $offset: Int, $month: String) {
    feeReferralPayouts(limit: $limit, offset: $offset, month: $month) {
      id
      amountUsd
      paidAt
      localDate
      localTime
    }
  }
`;

type Payout = { id: string; amountUsd: string; paidAt: string; localDate: string; localTime: string };
type Row =
  | { kind: 'day'; key: string; label: string; total: number }
  | { kind: 'payout'; key: string; payout: Payout };

const MONTHS = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
const MONTHS_FULL = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre',
  'octubre', 'noviembre', 'diciembre'];
const monthName = (key: string): string => inAppLanguage(MONTHS_FULL)[Number(key.split('-')[1]) - 1] ?? '';

const usd = (value: number | string): string => `US$${formatSmallAmount(Number(value) || 0)}`;

/** Day labels from the server's local dates (the member's own time zone,
 *  the same zone as the month bars), never the phone's clock. */
const shiftDay = (ymd: string, days: number): string => {
  const [y, m, d] = ymd.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + days));
  return `${dt.getUTCFullYear()}-${String(dt.getUTCMonth() + 1).padStart(2, '0')}-${String(dt.getUTCDate()).padStart(2, '0')}`;
};

const dayLabel = (localDate: string, today: string): string => {
  if (today && localDate === today) return 'Hoy';
  if (today && localDate === shiftDay(today, -1)) return 'Ayer';
  const [y, m, d] = localDate.split('-').map(Number);
  const sameYear = today ? Number(today.slice(0, 4)) === y : true;
  return `${d} de ${inAppLanguage(MONTHS)[m - 1] ?? ''}${sameYear ? '' : ` ${y}`}`;
};

/** Last six months as bars. The month on show is solid, the rest faded;
 *  tapping a month shows its total and filters the list to it, tapping it
 *  again goes back to the full history. */
const MonthBars: React.FC<{
  monthly: { month: string; amountUsd: string }[];
  selected: string;
  onSelect: (month: string) => void;
}> = ({ monthly, selected, onSelect }) => {
  const values = monthly.map((m) => Number(m.amountUsd) || 0);
  const max = Math.max(...values, 0);
  return (
    <View style={styles.bars}>
      {monthly.map((m, i) => {
        const value = values[i];
        const height = max > 0 ? Math.max(4, Math.round((value / max) * 44)) : 4;
        const active = m.month === selected;
        const monthIndex = Number(m.month.split('-')[1]) - 1;
        return (
          <TouchableOpacity
            key={m.month}
            style={styles.barColumn}
            onPress={() => onSelect(m.month)}
            accessibilityRole="button"
            accessibilityState={{ selected: active }}
            accessibilityLabel={`${monthName(m.month)}: ${usd(value)}`}
            hitSlop={{ top: 8, bottom: 8 }}
          >
            <View style={styles.barTrack}>
              <View style={[styles.bar, { height, opacity: active ? 1 : 0.4 }]} />
            </View>
            <Text style={[styles.barLabel, active && styles.barLabelCurrent]}>{inAppLanguage(MONTHS)[monthIndex] ?? ''}</Text>
          </TouchableOpacity>
        );
      })}
    </View>
  );
};

export const FeeReferralCommissionsScreen: React.FC = () => {
  const navigation = useNavigation();
  const [payoutsDone, setPayoutsDone] = useState(false);
  const [fieldSize, setFieldSize] = useState({ width: 0, height: 0 });
  // '' = the all-time total in the hero and the full history in the list.
  const [selectedMonth, setSelectedMonth] = useState('');

  const dashboard = useQuery(DASHBOARD, { fetchPolicy: 'cache-and-network', errorPolicy: 'ignore' });
  const summary = dashboard.data?.feeReferralSummary;

  const payoutsQuery = useQuery(PAYOUTS, {
    variables: { limit: PAGE, offset: 0, month: selectedMonth },
    fetchPolicy: 'cache-and-network',
    errorPolicy: 'ignore',
    notifyOnNetworkStatusChange: true,
  });
  const payouts: Payout[] = payoutsQuery.data?.feeReferralPayouts ?? [];

  useEffect(() => { setPayoutsDone(false); }, [selectedMonth]);
  const payoutMonth = useRef(selectedMonth);
  payoutMonth.current = selectedMonth;

  const monthly: { month: string; amountUsd: string }[] = summary?.monthly ?? [];
  const shownMonthEntry = monthly.find((m) => m.month === selectedMonth);
  useEffect(() => {
    if (selectedMonth && monthly.length && !monthly.some((m) => m.month === selectedMonth)) setSelectedMonth('');
  }, [selectedMonth, monthly]);
  // Tapping the month already shown goes back to the full history.
  const selectMonth = useCallback((month: string) => {
    setSelectedMonth((prev) => (month === prev ? '' : month));
  }, []);

  // FlatList pagination (CLAUDE.md): the next page at the end of the list.
  const loadMore = useCallback(async () => {
    if (payoutsDone || payoutsQuery.loading || payouts.length < PAGE) return;
    const requestedMonth = selectedMonth;
    try {
      await payoutsQuery.fetchMore({
        variables: { limit: PAGE, offset: payouts.length, month: selectedMonth },
        updateQuery: (prev, { fetchMoreResult }) => {
          if (payoutMonth.current !== requestedMonth) return prev;  // month changed meanwhile
          const next: Payout[] = fetchMoreResult?.feeReferralPayouts ?? [];
          if (next.length < PAGE) setPayoutsDone(true);
          const seen = new Set((prev?.feeReferralPayouts ?? []).map((p: Payout) => p.id));
          return { feeReferralPayouts: [...(prev?.feeReferralPayouts ?? []), ...next.filter((p) => !seen.has(p.id))] };
        },
      });
    } catch {
      // a failed page is retried on the next scroll to the end
    }
  }, [payoutsDone, payoutsQuery, payouts.length, selectedMonth]);

  const refresh = useCallback(() => {
    setPayoutsDone(false);
    dashboard.refetch();
    payoutsQuery.refetch();
  }, [dashboard, payoutsQuery]);

  const rows: Row[] = useMemo(() => {
    const out: Row[] = [];
    const today: string = summary?.today ?? '';
    const totals = new Map<string, number>();
    payouts.forEach((p) => totals.set(p.localDate, (totals.get(p.localDate) ?? 0) + (Number(p.amountUsd) || 0)));
    let lastDay = '';
    payouts.forEach((p) => {
      const key = p.localDate;
      if (key !== lastDay) {
        out.push({ kind: 'day', key: `d-${key}`, label: dayLabel(key, today), total: totals.get(key) ?? 0 });
        lastDay = key;
      }
      out.push({ kind: 'payout', key: `p-${p.id}`, payout: p });
    });
    return out;
  }, [payouts, summary?.today]);

  const header = (
    <View>
      {/* Hero field, Profile's grammar: house heroField gradient continuing
          the header, coin ring fully inside the field (measured size, keyed
          so the SVG redraws), the member's own money as the big number. */}
      <View
        style={styles.hero}
        onLayout={(e) => {
          const { width, height } = e.nativeEvent.layout;
          setFieldSize((prev) => (prev.width === width && prev.height === height ? prev : { width, height }));
        }}
      >
        <Svg
          key={`commissionsField-${fieldSize.width}x${fieldSize.height}`}
          width={fieldSize.width || '100%'}
          height={fieldSize.height || '100%'}
          style={StyleSheet.absoluteFill}
        >
          <Defs>
            <SvgLinearGradient id="commissionsField" x1="0" y1="0" x2="0" y2="1">
              <Stop offset="0" stopColor={colors.heroField} />
              <Stop offset="1" stopColor={colors.heroFieldDark} />
            </SvgLinearGradient>
          </Defs>
          <Rect width="100%" height="100%" fill="url(#commissionsField)" />
          <Circle cx="104%" cy="34%" r="90" stroke={colors.white} strokeWidth="22" strokeOpacity="0.10" fill="none" />
        </Svg>
        <View style={styles.heroInner}>
          <Text style={styles.heroEyebrow}>
            {selectedMonth ? `RECIBISTE EN ${monthName(selectedMonth).toUpperCase()}` : 'RECIBISTE EN TOTAL'}
          </Text>
          {summary ? (
            <Text style={styles.heroAmount}>
              {selectedMonth
                ? (shownMonthEntry ? usd(shownMonthEntry.amountUsd) : '—')
                : usd(summary.totalEarnedUsd)}
            </Text>
          ) : dashboard.loading ? (
            <ActivityIndicator color={colors.white} style={styles.heroLoading} />
          ) : (
            <Text style={styles.heroAmount}>—</Text>
          )}
          {monthly.some((m) => Number(m.amountUsd) > 0) ? (
            <>
              <MonthBars monthly={monthly} selected={selectedMonth} onSelect={selectMonth} />
              <Text style={styles.barsHint}>
                {selectedMonth ? 'Toca otra vez el mes para ver todo' : 'Toca un mes para ver sus comisiones'}
              </Text>
            </>
          ) : null}
        </View>
      </View>

      <View style={styles.body}>
        <View style={styles.endedNote}>
          <Icon name="info" size={16} color={colors.text.secondary} />
          <Text style={styles.endedNoteText}>
            Confío dejó de compartir la comisión de tus invitados en diciembre de 2026. Aquí ves lo que ya
            recibiste; no se suman comisiones nuevas.
          </Text>
        </View>

        {selectedMonth !== '' && (
          <TouchableOpacity
            style={styles.monthFilter}
            onPress={() => setSelectedMonth('')}
            accessibilityRole="button"
            accessibilityLabel="Ver todas las comisiones"
          >
            <Icon name="calendar" size={14} color={colors.text.primary} />
            <Text style={styles.monthFilterText}>
              Comisiones de {monthName(selectedMonth)} · {usd(shownMonthEntry?.amountUsd ?? 0)}
            </Text>
            <Icon name="x" size={14} color={colors.text.secondary} />
          </TouchableOpacity>
        )}
      </View>
    </View>
  );

  const empty = (
    <View style={styles.empty}>
      {payoutsQuery.loading ? (
        <ActivityIndicator color={colors.primaryDark} />
      ) : (
        <>
          <View style={styles.emptyIcon}><Icon name="dollar-sign" size={22} color={colors.primaryDark} /></View>
          <Text style={styles.emptyTitle}>
            {selectedMonth ? `Sin comisiones en ${monthName(selectedMonth)}` : 'No recibiste comisiones'}
          </Text>
          <Text style={styles.emptyText}>
            {selectedMonth ? 'Toca otro mes o vuelve a ver todas tus comisiones.' : 'No hay comisiones por invitar en tu historial.'}
          </Text>
        </>
      )}
    </View>
  );

  const footer = (
    <View style={styles.footer}>
      {payoutsQuery.loading && rows.length > 0 && (
        <ActivityIndicator color={colors.primaryDark} style={styles.footerSpinner} />
      )}
    </View>
  );

  const renderRow = ({ item }: { item: Row }) => {
    if (item.kind === 'day') {
      return (
        <View style={styles.dayHeader}>
          <Text style={styles.dayLabel}>{item.label}</Text>
          <Text style={styles.dayTotal}>+{usd(item.total)}</Text>
        </View>
      );
    }
    return (
      <View style={styles.payoutRow}>
        <View style={styles.payoutIcon}><Icon name="arrow-down-left" size={16} color={colors.successText} /></View>
        <View style={styles.flex}>
          <Text style={styles.rowTitle}>Comisión recibida</Text>
          <Text style={styles.rowSub}>{item.payout.localTime}</Text>
        </View>
        <Text style={styles.payoutAmount}>+{usd(item.payout.amountUsd)}</Text>
      </View>
    );
  };

  return (
    <View style={styles.safeArea}>
      <Header navigation={navigation as any} title="Mis comisiones" backgroundColor={colors.heroField} isLight showBackButton />
      <FlatList
        data={rows}
        keyExtractor={(row) => row.key}
        renderItem={renderRow}
        ListHeaderComponent={header}
        ListEmptyComponent={empty}
        ListFooterComponent={footer}
        onEndReached={loadMore}
        onEndReachedThreshold={0.4}
        initialNumToRender={20}
        maxToRenderPerBatch={10}
        windowSize={21}
        refreshing={dashboard.networkStatus === 4}
        onRefresh={refresh}
        contentContainerStyle={styles.content}
      />
    </View>
  );
};

const styles = StyleSheet.create({
  safeArea: { flex: 1, backgroundColor: colors.neutral },
  content: { paddingBottom: 40 },
  flex: { flex: 1 },
  hero: { overflow: 'hidden', paddingBottom: 60 },
  heroInner: { paddingHorizontal: 20, paddingTop: 16 },
  heroEyebrow: { color: colors.white, opacity: 0.9, fontSize: 12, fontWeight: '700', letterSpacing: 1 },
  heroAmount: { color: colors.white, fontSize: 40, fontWeight: '800', marginTop: 6 },
  heroLoading: { alignSelf: 'flex-start', marginVertical: 14 },
  bars: { flexDirection: 'row', alignItems: 'flex-end', marginTop: 18, gap: 10 },
  barColumn: { flex: 1, alignItems: 'center' },
  barTrack: { height: 44, justifyContent: 'flex-end', width: '100%', alignItems: 'center' },
  bar: { width: '70%', borderRadius: 4, backgroundColor: colors.white },
  barLabel: { color: colors.white, opacity: 0.7, fontSize: 11, marginTop: 6 },
  barLabelCurrent: { opacity: 1, fontWeight: '700' },
  barsHint: { color: colors.white, opacity: 0.8, fontSize: 11, marginTop: 8 },
  monthFilter: {
    flexDirection: 'row', alignItems: 'center', gap: 8, alignSelf: 'flex-start', backgroundColor: colors.white,
    borderRadius: 16, borderWidth: 1, borderColor: colors.border, paddingVertical: 7, paddingHorizontal: 12,
  },
  monthFilterText: { fontSize: 13, fontWeight: '600', color: colors.text.primary },
  body: { paddingHorizontal: 16, marginTop: -20, gap: 12 },
  dayHeader: {
    flexDirection: 'row', justifyContent: 'space-between', paddingHorizontal: 20, paddingTop: 18, paddingBottom: 6,
  },
  dayLabel: { fontSize: 13, fontWeight: '700', color: colors.text.secondary },
  dayTotal: { fontSize: 13, fontWeight: '700', color: colors.successText },
  payoutRow: {
    flexDirection: 'row', alignItems: 'center', gap: 12, backgroundColor: colors.white, marginHorizontal: 16,
    marginTop: 6, borderRadius: 12, paddingVertical: 12, paddingHorizontal: 14,
  },
  payoutIcon: {
    width: 34, height: 34, borderRadius: 17, backgroundColor: colors.primaryLight, alignItems: 'center', justifyContent: 'center',
  },
  payoutAmount: { fontSize: 15, fontWeight: '700', color: colors.successText },
  rowTitle: { fontSize: 15, color: colors.text.primary, fontWeight: '600' },
  rowSub: { fontSize: 12, color: colors.text.secondary, marginTop: 2 },
  empty: { alignItems: 'center', paddingHorizontal: 32, paddingVertical: 28, gap: 8 },
  emptyIcon: {
    width: 48, height: 48, borderRadius: 24, backgroundColor: colors.primaryLight, alignItems: 'center', justifyContent: 'center',
  },
  emptyTitle: { fontSize: 16, fontWeight: '700', color: colors.text.primary },
  emptyText: { fontSize: 13, lineHeight: 19, color: colors.text.secondary, textAlign: 'center' },
  footer: { paddingHorizontal: 16, marginTop: 20 },
  footerSpinner: { marginBottom: 12 },
  endedNote: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 8,
    padding: 14,
    borderRadius: 12,
    backgroundColor: colors.neutral,
    marginBottom: 12,
  },
  endedNoteText: { flex: 1, fontSize: 13, lineHeight: 18, color: colors.text.secondary },
});

export default FeeReferralCommissionsScreen;
