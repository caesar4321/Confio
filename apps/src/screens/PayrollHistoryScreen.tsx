import { dateLocale } from '../i18n/dates';
import React, { useMemo, useCallback } from 'react';
import { View, StyleSheet, TouchableOpacity, FlatList, RefreshControl } from 'react-native';
import { Text } from '../components/common/AppText';
import Icon from 'react-native-vector-icons/Feather';
import { colors } from '../config/theme';
import { useNavigation, useRoute } from '@react-navigation/native';
import { RouteProp } from '@react-navigation/native';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { useQuery } from '@apollo/client';
import { GET_PAYROLL_RUNS } from '../apollo/queries';
import { MainStackParamList } from '../types/navigation';
import { Header } from '../navigation/Header';
import { formatAmountString } from '../utils/numberLocale';
import { useNumberLocale } from '../contexts/NumberLocaleProvider';

type RouteProps = RouteProp<MainStackParamList, 'PayrollHistory'>;
type NavigationProps = NativeStackNavigationProp<MainStackParamList, 'PayrollHistory'>;

const statusLabel = (s: string) => {
  const key = (s || '').toLowerCase();
  switch (key) {
    case 'pending': return 'Pendiente';
    case 'prepared': return 'Preparado';
    case 'submitted': return 'Enviado';
    case 'confirmed': return 'Confirmado';
    case 'failed': return 'Fallido';
    case 'cancelled': return 'Cancelado';
    case 'ready': return 'Listo';
    case 'partial': return 'Parcial';
    case 'completed': return 'Completado';
    default: return s || '—';
  }
};

const PayrollHistoryScreen = () => {
  const { separators } = useNumberLocale();
  const navigation = useNavigation<NavigationProps>();
  const route = useRoute<RouteProps>();
  const { accountId, displayName, username } = route.params;

  const { data, loading, refetch } = useQuery(GET_PAYROLL_RUNS, {
    fetchPolicy: 'cache-and-network',
  });

  const history = useMemo(() => {
    if (!data?.payrollRuns || !accountId) return [];
    return data.payrollRuns
      .flatMap((run: any) => {
        const matchItems = (run.items || []).filter((it: any) => it.recipientAccount?.id === accountId);
        return matchItems.map((it: any) => ({
          id: it.internalId,
          amount: it.netAmount,
          status: it.status,
          runStatus: run.status,
          when: run.scheduledAt || run.createdAt,
        }));
      })
      .sort((a: any, b: any) => (new Date(b.when || '').getTime() - new Date(a.when || '').getTime()));
  }, [data, accountId]);

  const renderItem = useCallback(({ item }: any) => {
    return (
      <View style={styles.row}>
        <View style={{ flex: 1 }}>
          <Text style={styles.amount}>${formatAmountString(item.amount)}</Text>
          <Text style={styles.date}>{new Date(item.when).toLocaleDateString(dateLocale('es-ES'))}</Text>
        </View>
        <View style={styles.badges}>
          <View style={[styles.badge, styles.badgeSecondary]}>
            <Text style={styles.badgeText}>{statusLabel(item.runStatus)}</Text>
          </View>
          <View style={[styles.badge, styles.badgeMuted]}>
            <Text style={styles.badgeText}>{statusLabel(item.status)}</Text>
          </View>
        </View>
      </View>
    );
  }, [separators]);

  return (
    <View style={styles.safeArea}>
      <View style={styles.container}>
        <Header
          navigation={navigation as any}
          title="Historial de nómina"
          subtitle={displayName || username ? `${displayName || ''} @${username || ''}` : undefined}
          backgroundColor={colors.white}
          showBackButton
        />

        <FlatList
          data={history}
          keyExtractor={(item) => item.id}
          renderItem={renderItem}
          contentContainerStyle={styles.listContent}
          ItemSeparatorComponent={() => <View style={{ height: 10 }} />}
          ListEmptyComponent={
            <View style={styles.empty}>
              <Icon name="clipboard" size={32} color={colors.text.light} />
              <Text style={styles.emptyText}>Sin pagos para este destinatario.</Text>
            </View>
          }
          refreshControl={
            <RefreshControl refreshing={loading} onRefresh={() => refetch()} />
          }
        />
      </View>
    </View>
  );
};

const styles = StyleSheet.create({
  safeArea: { flex: 1, backgroundColor: colors.neutral },
  container: { flex: 1, backgroundColor: colors.neutral },
  listContent: { padding: 16, gap: 12 },
  row: {
    backgroundColor: colors.white,
    borderRadius: 14,
    padding: 14,
    borderWidth: 1,
    borderColor: '#e0e7ff',
    borderLeftWidth: 4,
    borderLeftColor: colors.primaryDark,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    shadowColor: colors.text.primary,
    shadowOpacity: 0.05,
    shadowRadius: 6,
    shadowOffset: { width: 0, height: 3 },
  },
  amount: { fontSize: 15, fontWeight: '700', color: colors.text.primary },
  date: { fontSize: 12, color: colors.text.secondary, marginTop: 2 },
  badges: { flexDirection: 'row', gap: 6 },
  badge: {
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 10,
  },
  badgeText: { fontSize: 11, fontWeight: '700', color: colors.text.primary },
  badgeSecondary: { backgroundColor: '#e0f2fe' },
  badgeMuted: { backgroundColor: colors.neutral },
  empty: { alignItems: 'center', padding: 32, gap: 8 },
  emptyText: { fontSize: 14, color: colors.text.secondary },
});

export default PayrollHistoryScreen;
