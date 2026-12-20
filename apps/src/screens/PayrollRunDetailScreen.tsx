import { dateLocale } from '../i18n/dates';
import React, { useMemo, useRef, useState } from 'react';
import {
  View,
  StyleSheet,
  TouchableOpacity,
  SafeAreaView,
  ScrollView,
  Alert,
  Platform,
} from 'react-native';
import { Text } from '../components/common/AppText';
import Share from 'react-native-share';
import Icon from 'react-native-vector-icons/Feather';
import { colors } from '../config/theme';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { RouteProp, useNavigation, useRoute } from '@react-navigation/native';
import ViewShot from 'react-native-view-shot';
import { CameraRoll } from '@react-native-camera-roll/camera-roll';
import { MainStackParamList } from '../types/navigation';
import { TransactionReceiptView } from '../components/TransactionReceiptView';
import { PayrollRunReceiptView } from '../components/PayrollRunReceiptView';
import { Button } from '../components/common/Button';
import { InlineBanner } from '../components/common/InlineBanner';
import { formatDecimal } from '../utils/numberLocale';

type NavigationProp = NativeStackNavigationProp<MainStackParamList, 'PayrollRunDetail'>;
type RouteProps = RouteProp<MainStackParamList, 'PayrollRunDetail'>;

const formatDate = (iso?: string | null) => {
  if (!iso) return 'Sin fecha';
  const d = new Date(iso);
  return d.toLocaleDateString(dateLocale('es'), {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
};

const formatShortDate = (iso?: string | null) => {
  if (!iso) return 'Sin fecha';
  const d = new Date(iso);
  return d.toLocaleDateString(dateLocale('es'), { year: 'numeric', month: 'short', day: 'numeric' });
};

/** What the employee actually RECEIVED. settledAmount is decoded from the
 * contract's PaidOut event and can sit below the nominal wage when the payout
 * redeemed shares to USDT under a slippage floor; it is null until the
 * confirmer runs, and for an unsettled item the nominal figure is still the
 * honest expectation. Never show net where settled exists and differs. */
const deliveredAmount = (item: any): number =>
  Number(item?.settledAmount ?? item?.netAmount ?? 0);

/** Did this wage actually move? FAILED and CANCELLED items carry a
 * netAmount that was never paid, so anything summing them into a "total
 * pagado" is reporting money that never left. */
const isPaid = (item: any) =>
  ['confirmed', 'completed', 'submitted'].includes((item?.status || '').toLowerCase());

/** What the RUN COST THE BUSINESS: gross, fee included, for the wages that
 * actually went out. The employee-facing figure (deliveredAmount) is a
 * different number and belongs on the employee's receipt, not on this one. */
const businessCost = (items: any[]): number =>
  items.filter(isPaid).reduce(
    (acc, it) => acc + Number(it.grossAmount ?? it.netAmount ?? 0), 0);

const formatCurrency = (amount: number) => formatDecimal(amount);

const statusLabel = (status: string) => {
  const key = (status || '').toLowerCase();
  switch (key) {
    case 'completed':
    case 'confirmed':
      return { label: 'Completada', color: colors.primaryDark, bg: colors.primaryLight, icon: 'check-circle' };
    case 'prepared':
    case 'ready':
      return { label: 'Lista', color: '#4F46E5', bg: '#E0E7FF', icon: 'clock' };
    case 'submitted':
      return { label: 'Procesando', color: colors.accent, bg: '#DBEAFE', icon: 'loader' };
    case 'pending':
      return { label: 'Pendiente', color: colors.warning.icon, bg: colors.warningLight, icon: 'alert-circle' };
    case 'failed':
    case 'cancelled':
      return { label: 'Fallida', color: colors.error.icon, bg: '#FEE2E2', icon: 'x-circle' };
    default:
      return { label: status || '—', color: colors.text.secondary, bg: colors.neutralDark, icon: 'help-circle' };
  }
};

export const PayrollRunDetailScreen = () => {
  const navigation = useNavigation<NavigationProp>();
  const route = useRoute<RouteProps>();
  const run = route.params?.run as any;
  const [capturingIndex, setCapturingIndex] = useState<number | null>(null);
  const [banner, setBanner] = useState<{ message: string; variant: 'error' | 'success' } | null>(null);
  const dismissBanner = React.useCallback(() => setBanner(null), []);
  const [capturingFullRun, setCapturingFullRun] = useState(false);
  const receiptRefs = useRef<{ [key: number]: ViewShot | null }>({});
  const fullRunRef = useRef<ViewShot>(null);

  const items = useMemo(() => run?.items || [], [run?.items]);
  // Sum of what each employee actually received, so the run total agrees
  // with the per-employee lines beside it.
  const total = useMemo(
    () => items.reduce((acc: number, it: any) => acc + deliveredAmount(it), 0),
    [items]
  );
  const businessName = run?.business?.name || 'Negocio';
  const status = statusLabel(run?.status);

  const stats = useMemo(() => {
    const completed = items.filter((it: any) =>
      (it.status || '').toLowerCase() === 'completed' ||
      (it.status || '').toLowerCase() === 'confirmed'
    ).length;

    return {
      total: items.length,
      completed,
      pending: items.length - completed,
    };
  }, [items]);

  const handleSharePdf = async () => {
    try {
      // Trigger rendering of the full run receipt
      setCapturingFullRun(true);

      // Wait for the next render cycle
      await new Promise(resolve => setTimeout(resolve, 100));

      if (!fullRunRef.current) {
        setBanner({ variant: 'error', message: 'El comprobante no está listo para exportar.' });
        setCapturingFullRun(false);
        return;
      }

      // Utilities
      const uri = await fullRunRef.current?.capture?.();
      if (!uri) {
        throw new Error('No se pudo generar la imagen del comprobante.');
      }

      // Save directly to Camera Roll (complies with Google Play policy)
      const savedUri = await CameraRoll.save(uri, { type: 'photo' });

      Alert.alert(
        'Comprobante guardado',
        'El comprobante se guardó en tu galería de fotos.',
        [
          { text: 'Entendido', onPress: () => setCapturingFullRun(false) },
          {
            text: 'Compartir',
            onPress: async () => {
              try {
                const message = `Corrida #${run?.runId || run?.id?.slice(0, 6)} - ${businessName}`;

                await Share.open({
                  title: 'Comprobante de Corrida de Nómina',
                  message,
                  url: uri,
                  type: 'image/jpeg',
                  filename: `Comprobante_Corrida_Nomina_${run?.runId || 'N/A'}`,
                });
              } catch (error) {
              }
        setCapturingFullRun(false);
            },
          },
        ]
      );
    } catch (e: any) {
      setBanner({ variant: 'error', message: 'No se pudo guardar el comprobante. Verifica los permisos de galería.' });
      setCapturingFullRun(false);
    }
  };

  const handleShareItemPdf = async (it: any, idx: number) => {
    try {
      const acctUser = it.recipientAccount?.user;
      const name = `${it.recipientUser?.firstName || acctUser?.firstName || ''} ${it.recipientUser?.lastName || acctUser?.lastName || ''}`.trim()
        || it.recipientUser?.username || acctUser?.username || 'Empleado';

      // Trigger rendering of the receipt
      setCapturingIndex(idx);

      // Wait for the next render cycle
      await new Promise(resolve => setTimeout(resolve, 100));

      const ref = receiptRefs.current[idx];
      if (!ref) {
        setBanner({ variant: 'error', message: 'El comprobante no está listo para exportar.' });
        setCapturingIndex(null);
        return;
      }

      // Capture the view as an image
      const uri = await ref?.capture?.();
      if (!uri) {
        throw new Error('No se pudo generar la imagen del comprobante.');
      }

      // Save directly to Camera Roll (complies with Google Play policy)
      const savedUri = await CameraRoll.save(uri, { type: 'photo' });

      Alert.alert(
        'Comprobante guardado',
        'El comprobante se guardó en tu galería de fotos.',
        [
          { text: 'Entendido', onPress: () => setCapturingIndex(null) },
          {
            text: 'Compartir',
            onPress: async () => {
              try {
                const message = `Pago de nómina - ${name}`;

                await Share.open({
                  title: 'Comprobante de Nómina',
                  message,
                  url: uri,
                  type: 'image/jpeg',
                  filename: `Comprobante_Nomina_${it.internalId || 'pago'}`,
                });
              } catch (error) {
              }
        setCapturingIndex(null);
            },
          },
        ]
      );
    } catch (e: any) {
      setBanner({ variant: 'error', message: 'No se pudo guardar el comprobante. Verifica los permisos de galería.' });
      setCapturingIndex(null);
    }
  };

  return (
    <SafeAreaView style={styles.safeArea}>
      <ScrollView contentContainerStyle={styles.content}>
        {banner && (
          <InlineBanner
            message={banner.message}
            variant={banner.variant}
            onDismiss={dismissBanner}
            autoHideMs={banner.variant === 'success' ? 2500 : undefined}
          />
        )}
        {/* Header */}
        <View style={styles.header}>
          <TouchableOpacity onPress={() => navigation.goBack()} style={styles.backButton} accessibilityRole="button" accessibilityLabel="Volver">
            <Icon name="arrow-left" size={22} color={colors.text.primary} />
          </TouchableOpacity>
          <View style={{ flex: 1 }}>
            <Text style={styles.title}>Corrida #{run?.runId || run?.id?.slice(0, 6)}</Text>
            <Text style={styles.subtitle}>{businessName}</Text>
          </View>
          <View style={[styles.statusBadge, { backgroundColor: status.bg }]}>
            <Icon name={status.icon as any} size={14} color={status.color} />
            <Text style={[styles.statusText, { color: status.color }]}>{status.label}</Text>
          </View>
        </View>

        {/* Summary Card */}
        <View style={styles.summaryCard}>
          <View style={styles.summaryHeader}>
            <Icon name="info" size={20} color={colors.primaryDark} />
            <Text style={styles.summaryTitle}>Resumen de la corrida</Text>
          </View>

          <View style={styles.summaryGrid}>
            <View style={styles.summaryItem}>
              <Icon name="calendar" size={16} color={colors.text.secondary} />
              <Text style={styles.summaryLabel}>Fecha programada</Text>
              <Text style={styles.summaryValue}>{formatShortDate(run?.scheduledAt || run?.createdAt)}</Text>
            </View>

            <View style={styles.summaryDivider} />

            <View style={styles.summaryItem}>
              <Icon name="users" size={16} color={colors.text.secondary} />
              <Text style={styles.summaryLabel}>Empleados</Text>
              <Text style={styles.summaryValue}>{items.length}</Text>
            </View>
          </View>

          <View style={styles.totalAmountCard}>
            <Text style={styles.totalAmountLabel}>Total neto</Text>
            <Text style={styles.totalAmountValue}>${formatCurrency(total)}</Text>
            {stats.pending > 0 && (
              <Text style={styles.totalAmountSubtext}>
                {stats.completed} de {stats.total} pagos completados
              </Text>
            )}
          </View>
        </View>

        {/* Employee List Section */}
        <View style={styles.sectionHeader}>
          <View style={styles.sectionTitleRow}>
            <Icon name="briefcase" size={18} color={colors.text.primary} />
            <Text style={styles.sectionTitle}>Pagos individuales ({items.length})</Text>
          </View>
          <Text style={styles.sectionSubtitle}>Toca "Recibo" para descargar el comprobante individual</Text>
        </View>

        {items.map((it: any, idx: number) => {
          const acctUser = it.recipientAccount?.user;
          const name = `${it.recipientUser?.firstName || acctUser?.firstName || ''} ${it.recipientUser?.lastName || acctUser?.lastName || ''}`.trim()
            || it.recipientUser?.username || acctUser?.username || 'Empleado';
          const itemStatus = statusLabel(it.status);

          return (
            <View key={it.id || idx} style={styles.employeeCard}>
              <View style={styles.employeeHeader}>
                <View style={[styles.employeeIconBadge, { backgroundColor: itemStatus.bg }]}>
                  <Icon name={itemStatus.icon as any} size={18} color={itemStatus.color} />
                </View>
                <View style={{ flex: 1, marginLeft: 12 }}>
                  <Text style={styles.employeeName}>{name}</Text>
                  {it.recipientUser?.username && (
                    <Text style={styles.employeeUsername}>@{it.recipientUser.username}</Text>
                  )}
                </View>
                <View style={[styles.employeeStatusBadge, { backgroundColor: itemStatus.bg }]}>
                  <Text style={[styles.employeeStatusText, { color: itemStatus.color }]}>
                    {itemStatus.label}
                  </Text>
                </View>
              </View>

              <View style={styles.employeeDivider} />

              <View style={styles.employeeDetails}>
                <View style={styles.employeeDetailRow}>
                  <Icon name="dollar-sign" size={16} color={colors.text.secondary} />
                  <Text style={styles.employeeDetailLabel}>Monto</Text>
                  <Text style={styles.employeeDetailValue}>${formatCurrency(deliveredAmount(it))}</Text>
                </View>

                {it.recipientAccount && (
                  <View style={styles.employeeDetailRow}>
                    <Icon name="credit-card" size={16} color={colors.text.secondary} />
                    <Text style={styles.employeeDetailLabel}>Cuenta</Text>
                    <Text style={styles.employeeDetailValue} numberOfLines={1}>
                      {it.recipientAccount?.id?.slice(0, 12) || it.recipientAccount?.accountId?.slice(0, 12) || 'N/A'}...
                    </Text>
                  </View>
                )}
              </View>

              <TouchableOpacity
                style={styles.receiptButton}
                onPress={() => handleShareItemPdf(it, idx)}
                activeOpacity={0.7}
              >
                <Icon name="download" size={16} color={colors.primaryDark} />
                <Text style={styles.receiptButtonText}>Descargar recibo individual</Text>
              </TouchableOpacity>
            </View>
          );
        })}

        {/* Action Buttons */}
        <View style={styles.actionsContainer}>
          <Button
            title="Descargar comprobante completo"
            onPress={handleSharePdf}
            icon={<Icon name="file-text" size={20} color={colors.white} />}
            style={{
              shadowColor: colors.primaryDark,
              shadowOpacity: 0.3,
              shadowRadius: 12,
              shadowOffset: { width: 0, height: 4 },
              elevation: 4,
            }}
            textStyle={{ fontWeight: '700', fontSize: 15 }}
          />

          <Text style={styles.actionsHint}>
            El comprobante incluye todos los pagos de esta corrida
          </Text>
        </View>

        {/* Hidden receipt views for capture - only render the one being captured */}
        {capturingIndex !== null && items[capturingIndex] && (() => {
          const it = items[capturingIndex];
          const acctUser = it.recipientAccount?.user;
          const name = `${it.recipientUser?.firstName || acctUser?.firstName || ''} ${it.recipientUser?.lastName || acctUser?.lastName || ''}`.trim()
            || it.recipientUser?.username || acctUser?.username || 'Empleado';
          const username = it.recipientUser?.username || acctUser?.username || '';
          const phone = it.recipientUser?.phoneKey || acctUser?.phoneKey || '';

          return (
            <View style={styles.hiddenReceipt}>
              <ViewShot
                ref={(ref) => { receiptRefs.current[capturingIndex] = ref; }}
                options={{ format: 'jpg', quality: 0.9 }}
              >
                <TransactionReceiptView
                  type="payroll"
                  senderName={businessName}
                  senderLabel="Empresa"
                  recipientName={name}
                  recipientLabel="Empleado"
                  recipientDetail={username ? `@${username}` : phone}
                  // Both halves are the RECORD of what landed, not of what
                  // we intended: an Ondo-ineligible employee is paid by
                  // redeeming to USDT, which settles the token AND the amount
                  // away from the nominal wage. Printing net beside "USDT"
                  // made the receipt confidently wrong.
                  amount={formatCurrency(deliveredAmount(it))}
                  currency={it.tokenType || run?.tokenType || 'CUSD'}
                  date={run?.scheduledAt || run?.createdAt || new Date().toISOString()}
                  status={it.status || 'completed'}
                  transactionHash={it.transactionHash || ''}
                  referenceId={run?.runId || run?.id?.slice(0, 6) || ''}
                  referenceLabel="ID de corrida"
                  generatedDate={new Date().toISOString()}
                  verificationId={it.internalId || it.id}
                />
              </ViewShot>
            </View>
          );
        })()}

        {/* Hidden full run receipt for capture */}
        {capturingFullRun && (
          <View style={styles.hiddenReceipt}>
            <ViewShot ref={fullRunRef} options={{ format: 'jpg', quality: 0.9 }}>
              <PayrollRunReceiptView
                businessName={businessName}
                runId={run?.runId || run?.id?.slice(0, 6) || ''}
                status={run?.status || 'completed'}
                scheduledDate={run?.scheduledAt || run?.createdAt || new Date().toISOString()}
                // "Total pagado" on this receipt is the BUSINESS's number:
                // gross (fee included) for the wages that actually went out.
                // Summing every listed item's net reported cancelled and
                // failed wages as paid, and understated the real cost.
                totalAmount={formatCurrency(businessCost(items))}
                currency={run?.tokenType || 'CUSD'}
                employeeCount={items.length}
                completedCount={stats.completed}
                employees={items.map((it: any) => {
                  const acctUser = it.recipientAccount?.user;
                  const name = `${it.recipientUser?.firstName || acctUser?.firstName || ''} ${it.recipientUser?.lastName || acctUser?.lastName || ''}`.trim()
                    || it.recipientUser?.username || acctUser?.username || 'Empleado';
                  const username = it.recipientUser?.username || acctUser?.username || '';
                  return {
                    name,
                    username,
                    amount: formatCurrency(deliveredAmount(it)),
                    status: it.status || 'completed',
                  };
                })}
                generatedDate={new Date().toISOString()}
              />
            </ViewShot>
          </View>
        )}
      </ScrollView>
    </SafeAreaView>
  );
};

const styles = StyleSheet.create({
  safeArea: { flex: 1, backgroundColor: colors.neutral },
  content: { padding: 16, gap: 16, paddingBottom: 40 },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    marginBottom: 8,
    marginTop: Platform.OS === 'android' ? 40 : 0,
  },
  backButton: {
    padding: 8,
  },
  title: { fontSize: 20, fontWeight: '700', color: colors.text.primary },
  subtitle: { fontSize: 13, color: colors.text.secondary, marginTop: 2 },
  statusBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: 12,
  },
  statusText: { fontSize: 12, fontWeight: '700' },

  summaryCard: {
    backgroundColor: colors.white,
    borderRadius: 16,
    padding: 16,
    borderWidth: 1,
    borderColor: colors.border,
  },
  summaryHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginBottom: 16,
  },
  summaryTitle: { fontSize: 15, fontWeight: '700', color: colors.text.primary },
  summaryGrid: {
    flexDirection: 'row',
    gap: 16,
    marginBottom: 16,
  },
  summaryItem: {
    flex: 1,
    alignItems: 'center',
    gap: 6,
  },
  summaryDivider: {
    width: 1,
    backgroundColor: colors.border,
  },
  summaryLabel: { fontSize: 12, color: colors.text.secondary },
  summaryValue: { fontSize: 16, fontWeight: '700', color: colors.text.primary },

  totalAmountCard: {
    backgroundColor: colors.primarySoft,
    borderRadius: 12,
    padding: 16,
    alignItems: 'center',
  },
  totalAmountLabel: { fontSize: 13, color: colors.primaryDark, marginBottom: 4 },
  totalAmountValue: { fontSize: 32, fontWeight: '700', color: colors.primaryDark },
  totalAmountSubtext: { fontSize: 12, color: colors.primaryDark, marginTop: 4 },

  sectionHeader: {
    marginTop: 8,
    marginBottom: 12,
  },
  sectionTitleRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    marginBottom: 4,
  },
  sectionTitle: { fontSize: 16, fontWeight: '700', color: colors.text.primary },
  sectionSubtitle: { fontSize: 12, color: colors.text.secondary, marginTop: 4 },

  employeeCard: {
    backgroundColor: colors.white,
    borderRadius: 12,
    padding: 14,
    borderWidth: 1,
    borderColor: colors.border,
    marginBottom: 12,
  },
  employeeHeader: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  employeeIconBadge: {
    width: 40,
    height: 40,
    borderRadius: 10,
    alignItems: 'center',
    justifyContent: 'center',
  },
  employeeName: { fontSize: 15, fontWeight: '700', color: colors.text.primary },
  employeeUsername: { fontSize: 12, color: colors.text.secondary, marginTop: 2 },
  employeeStatusBadge: {
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 10,
  },
  employeeStatusText: { fontSize: 11, fontWeight: '700' },

  employeeDivider: {
    height: 1,
    backgroundColor: colors.neutralDark,
    marginVertical: 12,
  },

  employeeDetails: {
    gap: 8,
  },
  employeeDetailRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  employeeDetailLabel: { fontSize: 13, color: colors.text.secondary, flex: 1 },
  employeeDetailValue: { fontSize: 13, fontWeight: '600', color: colors.text.primary },

  receiptButton: {
    marginTop: 12,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    paddingVertical: 10,
    paddingHorizontal: 16,
    borderRadius: 10,
    borderWidth: 1.5,
    borderColor: colors.primaryLight,
    backgroundColor: colors.primarySoft,
  },
  receiptButtonText: { fontSize: 13, fontWeight: '600', color: colors.primaryDark },

  actionsContainer: {
    marginTop: 8,
    gap: 12,
  },
  actionsHint: {
    fontSize: 12,
    color: colors.text.light,
    textAlign: 'center',
    fontStyle: 'italic',
  },
  hiddenReceipt: {
    position: 'absolute',
    left: -10000,
    top: 0,
  },
});

export default PayrollRunDetailScreen;
