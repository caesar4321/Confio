/**
 * "Descargar mi historial": one button per product this build offers. Each
 * fetches that product's CSV and opens the share sheet.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Alert, Pressable, StyleSheet, View } from 'react-native';
import Icon from 'react-native-vector-icons/Feather';
import { useIsFocused } from '@react-navigation/native';
import { Text } from './common/AppText';
import { colors } from '../config/theme';
import { useNumberFormat } from '../utils/numberFormatting';
import {
  cappedNotice,
  downloadTradeHistory,
  PRODUCT_LABELS,
  TradeHistoryProduct,
} from '../services/tradeHistoryExport';

export const TradeHistoryDownload = ({
  products,
  title = 'Descargar mi historial',
  subtitle = 'Tu historial en un archivo CSV, para guardarlo o compartirlo.',
  shown = true,
}: {
  products: TradeHistoryProduct[];
  title?: string | null;
  subtitle?: string | null;
  // False while a parent hides this pane without a navigation blur (Invertir / Comunidad segments).
  shown?: boolean;
}) => {
  const { formatNumber } = useNumberFormat();
  // Read when the result arrives: the person's number format can change during a long export.
  const format = useRef(formatNumber);
  format.current = formatNumber;
  const [busy, setBusy] = useState<TradeHistoryProduct | null>(null);
  // A ref, not state: two quick taps land before the re-render that disables the buttons.
  // (Two buttons on different screens are kept apart by downloadTradeHistory itself.)
  const inFlight = useRef(false);
  // No share sheet over another screen: only while this button is still mounted and on screen.
  const isFocused = useIsFocused();
  const wanted = useRef(true);
  useEffect(() => { wanted.current = isFocused && shown; }, [isFocused, shown]);
  useEffect(() => () => { wanted.current = false; }, []);

  const download = useCallback(async (product: TradeHistoryProduct) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(product);
    try {
      const outcome = await downloadTradeHistory(product, () => wanted.current);
      if (outcome.kind === 'error') Alert.alert('Historial', outcome.message);
      else if (outcome.kind === 'busy') Alert.alert('Historial', 'Ya estamos preparando otro historial. Espera un momento.');
      else if (outcome.kind === 'shared' && outcome.capped) Alert.alert('Historial', cappedNotice(outcome.rowCount, product,
        (n) => format.current(n, { maximumFractionDigits: 0 })));
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }, []);

  if (products.length === 0) return null;
  return (
    <View style={styles.wrap} testID="trade-history-download">
      {!!title && <Text style={styles.title}>{title}</Text>}
      {!!subtitle && <Text style={styles.subtitle}>{subtitle}</Text>}
      <View style={styles.row}>
        {products.map(product => (
          <Pressable
            key={product}
            accessibilityRole="button"
            accessibilityLabel={busy === product
              ? `Preparando historial de ${PRODUCT_LABELS[product]}`
              : `Descargar historial de ${PRODUCT_LABELS[product]}`}
            accessibilityState={{ busy: busy === product, disabled: !!busy }}
            disabled={!!busy}
            onPress={() => { download(product).catch(() => undefined); }}
            style={({ pressed }) => [styles.pill, pressed && styles.pressed, !!busy && busy !== product && styles.dim]}
            testID={`trade-history-${product}`}
          >
            {/* One fixed slot for icon and spinner: the pill keeps its width while a file is prepared. */}
            <View style={styles.iconSlot}>
              {busy === product
                ? <ActivityIndicator size="small" color={colors.primaryDeep} />
                : <Icon name="download" size={15} color={colors.primaryDeep} />}
            </View>
            <Text style={styles.pillText}>
              {products.length === 1 && !title ? 'Descargar historial' : PRODUCT_LABELS[product]}
            </Text>
          </Pressable>
        ))}
      </View>
    </View>
  );
};

// primaryDeep on primaryLight: ~9:1 (primaryDark there is ~2.2:1, too faint for a label).
const styles = StyleSheet.create({
  wrap: { gap: 6 },
  title: { fontSize: 15, fontWeight: '700', color: colors.text.primary },
  subtitle: { fontSize: 13, lineHeight: 18, color: colors.text.secondary },
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 6 },
  pill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    minHeight: 48, // the platform's smallest touch target (Android 48 dp, iOS 44 pt)
    paddingHorizontal: 14,
    borderRadius: 999,
    backgroundColor: colors.primaryLight,
  },
  pillText: { fontSize: 14, fontWeight: '700', color: colors.primaryDeep },
  iconSlot: { width: 20, height: 20, alignItems: 'center', justifyContent: 'center' },
  pressed: { opacity: 0.8 },
  dim: { opacity: 0.5 },
});
