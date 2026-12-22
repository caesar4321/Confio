// A bank withdrawal in the conversation: how it is going, right where its
// form was. Read from the provider every few seconds, for a while.
import React, { useEffect, useRef, useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { useQuery } from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';
import { GET_RAMP_ORDER_STATUS } from '../apollo/queries';
import { Text } from '../components/common/AppText';
import { USD_UNIT, formatRampMoney } from '../utils/rampFormat';

const EMERALD = '#047857';
const INK = '#111827';
const MUTED = '#4B5563';
const WATCH_MS = 30 * 60 * 1000;

export type WithdrawOrder = {
  orderId: string;
  countryCode?: string;
  paymentMethodCode?: string;
  paymentMethodDisplay?: string;
  amountIn?: string;
  amountOut?: string;
  fiatCurrency?: string;
  destination?: string;
  paymentDetails?: unknown;
  /** The dollars did not plainly go out (services/placeWithdrawal.fundingWarning). */
  warning?: string | null;
  /** This phone just sent the dollars for it. */
  sent?: boolean;
};

// The provider's own words for an order, as the server sorts them (ramps/koywe_sync.py).
const DONE = new Set(['DELIVERED', 'CRYPTO_DELIVERED', 'FIAT_DELIVERED']);
const PAID = new Set(['PAYMENT_RECEIVED', 'PENDING', 'EXECUTING', 'IN_PROGRESS', 'CRYPTO_TX_SENT', 'FIAT_SENT']);
const REFUNDS = new Set(['REFUNDED', 'REFUND_DELIVERED']);
const ENDED = new Set(['REJECTED', 'FAILED', 'CANCELLED', 'REFUND_STARTED', 'REFUND_IN_PROGRESS',
  'INVALID_WITHDRAWALS_DETAILS', 'EXPIRED']);

export function withdrawOrderStatus(code: string, sent = false): { label: string; tone: 'wait' | 'good' | 'bad' } {
  if (DONE.has(code)) return { label: 'Retiro completado', tone: 'good' };
  if (REFUNDS.has(code)) return { label: 'Este retiro no se completó: tu dinero fue devuelto', tone: 'bad' };
  if (ENDED.has(code)) return { label: 'Este retiro no se completó', tone: 'bad' };
  // On its way only when this phone sent the dollars or the provider has them.
  if (sent || PAID.has(code)) return { label: 'Tu retiro va en camino', tone: 'wait' };
  if (code === 'WAITING') return { label: 'Retiro creado: todavía no se ve el envío de tus dólares', tone: 'wait' };
  return { label: 'Revisando tu retiro', tone: 'wait' };
}

export function WithdrawOrderCard({ order, onOpen }: { order: WithdrawOrder; onOpen: () => void }) {
  // What the server last said for certain: a read that fails changes nothing.
  const known = useRef('');
  const [watching, setWatching] = useState(true);
  useEffect(() => {
    const timer = setTimeout(() => setWatching(false), WATCH_MS);
    return () => clearTimeout(timer);
  }, []);
  const settled = withdrawOrderStatus(known.current, order.sent).tone !== 'wait';
  const { data } = useQuery(GET_RAMP_ORDER_STATUS, {
    variables: { orderId: order.orderId, countryCode: order.countryCode },
    fetchPolicy: 'cache-and-network',
    pollInterval: settled || !watching ? 0 : 10000,
  });
  if (data?.rampOrderStatus?.success) known.current = String(data.rampOrderStatus.status || '').toUpperCase();
  const status = withdrawOrderStatus(known.current, order.sent);
  // The funding's own warning stands until the provider says more than "waiting".
  const warning = order.warning && (!known.current || known.current === 'WAITING') ? order.warning : null;
  const amounts = [
    order.amountIn ? `Retiras ${formatRampMoney(order.amountIn, USD_UNIT)}` : '',
    order.amountOut && order.fiatCurrency ? `Recibes aprox. ${formatRampMoney(order.amountOut, order.fiatCurrency)}` : '',
  ].filter(Boolean);
  const bad = status.tone === 'bad' || !!warning;
  const label = warning ? 'Retiro creado' : status.label;
  return (
    <View style={styles.card}>
      <View style={styles.status} accessible accessibilityLabel={label}>
        <Icon name={bad ? 'alert-circle' : status.tone === 'good' ? 'check-circle' : 'clock'} size={16} color={bad ? '#B91C1C' : EMERALD} />
        <Text style={[styles.statusText, bad && styles.bad]}>{label}</Text>
      </View>
      {warning ? <Text style={styles.warning}>{warning}</Text> : null}
      {amounts.map((text) => <Text key={text} style={styles.amounts}>{text}</Text>)}
      {order.destination ? <Text style={styles.note}>{order.destination}</Text> : null}
      {status.tone === 'wait' && !warning && (order.sent || PAID.has(known.current))
        ? <Text style={styles.note}>El acreditado puede tardar hasta 1 hora según el medio de pago.</Text> : null}
      {known.current === 'WAITING' && !order.sent && !warning
        ? <Text style={styles.note}>Si tu saldo no cambió, no se envió nada. Escríbeme antes de crear otro.</Text> : null}
      <Pressable onPress={onOpen} style={styles.second} accessibilityRole="button" accessibilityLabel="Ver el retiro">
        <Text style={styles.secondText}>Ver el retiro</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    marginTop: 4, marginBottom: 4, maxWidth: 340, padding: 14, borderRadius: 16,
    borderWidth: 1, borderColor: '#A7F3D0', backgroundColor: '#FFFFFF',
  },
  status: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  statusText: { flexShrink: 1, fontSize: 14, fontWeight: '700', color: EMERALD },
  bad: { color: '#B91C1C' },
  warning: { fontSize: 14, lineHeight: 20, color: INK, marginTop: 8 },
  amounts: { fontSize: 14, fontWeight: '600', color: INK, marginTop: 8 },
  note: { fontSize: 13, lineHeight: 18, color: MUTED, marginTop: 6 },
  second: { marginTop: 6, minHeight: 44, alignItems: 'center', justifyContent: 'center' },
  secondText: { fontSize: 15, fontWeight: '600', color: MUTED },
});
