import React from 'react';
import { StyleSheet, TouchableOpacity, View } from 'react-native';
import Icon from 'react-native-vector-icons/Feather';
import { Text } from './common/AppText';
import { colors } from '../config/theme';
import { formatSmallAmount } from '../utils/savingsFormat';
import { FeeReferralSummary } from '../hooks/useFeeReferralSummary';

/** The way into "Mis comisiones", now history only: the fee share stopped
 *  on 2026-12-06 (cusd_plus/fee_referral.py). Shown only to people who
 *  received at least one commission, with their all-time total. */
export const CommissionsEntryRow: React.FC<{
  summary: FeeReferralSummary | null;
  onPress: () => void;
}> = ({ summary, onPress }) => {
  const total = Number(summary?.totalEarnedUsd) || 0;
  if (!summary || total <= 0) return null;
  return (
    <TouchableOpacity
      style={styles.row}
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel="Mis comisiones"
    >
      <View style={styles.icon}>
        <Icon name="dollar-sign" size={18} color={colors.primaryDark} />
      </View>
      <View style={styles.text}>
        <Text style={styles.title}>Mis comisiones</Text>
        <Text style={styles.subtitle} numberOfLines={1}>Historial de lo que recibiste</Text>
      </View>
      <View style={styles.amountBlock}>
        <Text style={styles.amount}>US${formatSmallAmount(total)}</Text>
        <Text style={styles.subtitle}>en total</Text>
      </View>
      <Icon name="chevron-right" size={18} color={colors.primaryDark} />
    </TouchableOpacity>
  );
};

const styles = StyleSheet.create({
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.white,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: colors.border,
    paddingVertical: 12,
    paddingHorizontal: 14,
    gap: 10,
  },
  icon: {
    width: 34,
    height: 34,
    borderRadius: 17,
    backgroundColor: colors.primarySoft,
    alignItems: 'center',
    justifyContent: 'center',
  },
  text: { flex: 1 },
  title: { fontSize: 15, fontWeight: '700', color: colors.text.primary },
  subtitle: { fontSize: 12, color: colors.text.secondary, marginTop: 1 },
  amountBlock: { alignItems: 'flex-end' },
  amount: { fontSize: 16, fontWeight: '700', color: colors.text.primary },
});
