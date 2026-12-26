import React, { useState, useEffect, useCallback } from 'react';
import {
  View,
  TouchableOpacity,
  ScrollView,
  StyleSheet,
  Alert,
  Dimensions,
  Image,
  Platform,
  Linking,
  Modal,
  ActivityIndicator,
} from 'react-native';
import { Text, TextInput } from '../components/common/AppText';
import Icon from 'react-native-vector-icons/Feather';
import Svg, { Defs, Stop, LinearGradient as SvgLinearGradient, Rect, Circle } from 'react-native-svg';
import { useNavigation } from '@react-navigation/native';
import { BottomTabNavigationProp } from '@react-navigation/bottom-tabs';
import { BottomTabParamList } from '../types/navigation';
import { useAccount } from '../contexts/AccountContext';
import { useMutation, useQuery } from '@apollo/client';
import { CREATE_INVOICE, GET_INVOICES, GET_INVOICE } from '../apollo/queries';
import QRCode from 'react-native-qrcode-svg';
import Clipboard from '@react-native-clipboard/clipboard';
import { jwtDecode } from 'jwt-decode';
import authService from '../services/authService';
import Share from 'react-native-share';
import ViewShot from 'react-native-view-shot';
import { CameraRoll } from '@react-native-camera-roll/camera-roll';
import { useRef } from 'react';
import { colors } from '../config/theme';
import { CONVERSATION_HOME_ENABLED } from '../config/features';
import { Button } from '../components/common/Button';
import { InlineBanner } from '../components/common/InlineBanner';
import { formatTokenLabel, isDollarToken } from '../utils/tokenDisplay';
import { formatAmountString, normalizeAmountInput, parseAmountInput, sanitizeAmountInput } from '../utils/numberLocale';

// Import currency icons
const cUSDPlusIcon = require('../assets/png/cUSDPlus.png');
const CONFIOIcon = require('../assets/png/CONFIO.png');

// The charge menu, in WIRE values — what createInvoice stores as token_type
// and what the payer's rail keys on. Both settle on BNB Smart Chain
// (2026-08-01 migration): CUSD_PLUS is the generic dollar invoice wire value;
// settlement uses the payer's cUSD+ or cUSD representation according to the
// signed route. CONFIO is a token COUNT. Raw USDT is legacy migration only.
const CUSD_PLUS = 'CUSD_PLUS';
const CONFIO = 'CONFIO';

type ChargeScreenNavigationProp = BottomTabNavigationProp<BottomTabParamList, 'Charge'>;

const { width } = Dimensions.get('window');

// Color palette from the original design
const ChargeScreen = () => {
  const navigation = useNavigation<ChargeScreenNavigationProp>();
  const { activeAccount } = useAccount();
  const viewShotRef = useRef<ViewShot>(null);
  // A personal account charges too (same 0.9%), reaching this screen from
  // Recibir or the Home header as a stack screen. It already has the Pagar
  // tab, so it gets no Cobrar/Pagar toggle, and a back arrow instead.
  const isBusiness = activeAccount?.type?.toLowerCase() === 'business';
  const isStackScreen = (navigation as any).getState?.()?.type === 'stack';

  const [mode, setMode] = useState('cobrar');
  const [selectedCurrency, setSelectedCurrency] = useState(CUSD_PLUS);
  const [amount, setAmount] = useState('');
  const [description, setDescription] = useState('');
  const [copied, setCopied] = useState(false);
  const [banner, setBanner] = useState<{ message: string; variant: 'error' | 'success' } | null>(null);
  const dismissBanner = useCallback(() => setBanner(null), []);
  const [showQRCode, setShowQRCode] = useState(false);
  const [invoice, setInvoice] = useState<any>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [paymentStatus, setPaymentStatus] = useState<'pending' | 'submitted' | 'paid' | 'expired'>('pending');
  const [hasNavigatedToSuccess, setHasNavigatedToSuccess] = useState(false);
  const [isOptingIn, setIsOptingIn] = useState(false);
  const [optInMessage, setOptInMessage] = useState('Preparando cuenta empresarial...');

  // GraphQL mutations and queries
  const [createInvoice] = useMutation(CREATE_INVOICE);

  // Poll for invoice status updates when QR is shown
  const { data: invoiceData, refetch: refetchInvoice } = useQuery(GET_INVOICES, {
    skip: !showQRCode || !invoice,
    pollInterval: 3000, // Keep at 3 seconds to avoid server load
    fetchPolicy: 'cache-and-network',
  });

  // Check for payment status updates
  useEffect(() => {
    if (showQRCode && invoice && invoiceData?.invoices) {

      const currentInvoice = invoiceData.invoices.find((inv: any) => inv.internalId === invoice.internalId);
      if (currentInvoice) {

        // Optimistic: show submitted as soon as the invoice has a SUBMITTED/PENDING_BLOCKCHAIN payment txn
        const hasSubmittedTxn = Array.isArray(currentInvoice.paymentTransactions) && currentInvoice.paymentTransactions.some(
          (pt: any) => pt?.status === 'SUBMITTED' || pt?.status === 'PENDING_BLOCKCHAIN'
        );
        if (hasSubmittedTxn) {
          setPaymentStatus((prev) => {
            if (prev === 'submitted' || prev === 'paid') {
              return prev;
            }
            return 'submitted';
          });
        }

        if (currentInvoice.status === 'PAID' && !hasNavigatedToSuccess) {
          setPaymentStatus('paid');
          setHasNavigatedToSuccess(true);

          // Automatically navigate to business payment success screen
          (navigation as any).navigate('BusinessPaymentSuccess', {
            paymentData: {
              id: currentInvoice.internalId,
              paymentTransactionId: currentInvoice.paymentTransactions?.[0]?.internalId || currentInvoice.internalId,
              internalId: currentInvoice.paymentTransactions?.[0]?.internalId || currentInvoice.internalId,
              amount: currentInvoice.amount,
              tokenType: currentInvoice.tokenType,
              description: currentInvoice.description,
              payerUser: currentInvoice.paidByUser || {
                id: '',
                username: 'Cliente',
                firstName: undefined,
                lastName: undefined
              },
              payerAccount: currentInvoice.paymentTransactions?.[0]?.payerAccount,
              payerBusiness: currentInvoice.paymentTransactions?.[0]?.payerBusiness,
              payerDisplayName: currentInvoice.paymentTransactions?.[0]?.payerDisplayName,
              payerAddress: currentInvoice.paymentTransactions?.[0]?.payerAddress || '0x...',
              merchantUser: {
                id: activeAccount?.id || '',
                username: activeAccount?.name || (isBusiness ? 'Tu Negocio' : 'Tú'),
                firstName: undefined,
                lastName: undefined
              },
              merchantAccount: currentInvoice.merchantAccount,
              // The address that actually received it — a BSC payment lands
              // at the account's 0x address, not its Algorand one.
              merchantAddress: currentInvoice.paymentTransactions?.[0]?.merchantAddress
                || activeAccount?.algorandAddress || '',
              status: currentInvoice.status,
              transactionHash: currentInvoice.paymentTransactions?.[0]?.transactionHash || 'pending',
              createdAt: currentInvoice.paidAt || new Date().toISOString()
            }
          });
        } else if (currentInvoice.isExpired) {
          setPaymentStatus('expired');
        } else {
        }
      } else {
      }
    }
  }, [invoiceData, showQRCode, invoice, navigation, activeAccount]);

  // Currency configurations
  const currencies = {
    [CUSD_PLUS]: {
      name: 'Confío Dollar+',
      symbol: 'cUSD+',
      color: colors.primary,
      colorDark: colors.primaryDark,
      textColor: colors.primaryText,
      icon: cUSDPlusIcon
    },
    [CONFIO]: {
      name: 'Confío',
      symbol: 'CONFIO',
      color: colors.secondary,
      colorDark: colors.secondaryDark,
      textColor: colors.secondaryText,
      icon: CONFIOIcon
    }
  };

  const currentCurrency = currencies[selectedCurrency as keyof typeof currencies];

  const formatCurrency = formatTokenLabel;

  const handleGenerateQR = async () => {

    if (!amount || !(parseAmountInput(amount) > 0)) {
      setBanner({ variant: 'error', message: 'Ingresa un monto válido para generar el código QR.' });
      return;
    }

    if (!activeAccount) {
      setBanner({ variant: 'error', message: 'No se encontró la cuenta activa. Cambia de cuenta e intenta de nuevo.' });
      return;
    }
    setBanner(null);


    setIsLoading(true);

    try {
      // Both charge tokens settle on BSC (2026-08-01), so the account's
      // registered BSC address — not an Algorand asset opt-in — is what makes
      // a QR payable. For a business, registration is OWNER-only server-side
      // (an employee's client would derive an address the owner doesn't
      // control), so this is best-effort here and the server has the final
      // say at createInvoice.
      setIsOptingIn(true);
      setOptInMessage('Preparando cuenta para recibir pagos...');
      try {
        const { ensureBscAddressRegistered } = await import('../services/authService');
        await ensureBscAddressRegistered();
      } catch (_) {
        // Non-fatal: createInvoice reports merchant_not_ready if it mattered.
      }
      setIsOptingIn(false);

      const { data } = await createInvoice({
        variables: {
          input: {
            // Canonical "12.5", never what was typed ("12,5" in VE).
            amount: normalizeAmountInput(amount) ?? '',
            tokenType: selectedCurrency,
            // Name the rail explicitly. The server cannot infer it from
            // 'CONFIO' alone (same wire value before and after the
            // migration), and an invoice that doesn't say BSC is treated as
            // a legacy Algorand charge.
            settlementChain: 'BSC',
            description: description,
            expiresInHours: 24
          }
        }
      });

      if (data?.createInvoice?.success) {
        const newInvoice = data.createInvoice.invoice;
        setInvoice(newInvoice);
        setShowQRCode(true);
        setPaymentStatus('pending');
        setHasNavigatedToSuccess(false);
        // Trigger an immediate fetch so we don't wait for first poll tick
        try {
          await refetchInvoice();
        } catch (_) { }
      } else {
        const errors = data?.createInvoice?.errors || ['Error desconocido'];
        if (errors.includes('merchant_not_ready')) {
          // Only the owner's device can derive the business's BSC key, so a
          // cashier can't fix this — the owner has to open Confío once.
          const token = await authService.getToken();
          const decoded: any = token ? jwtDecode(token) : {};
          const isNonOwnerEmployee =
            decoded.business_employee_role && decoded.business_employee_role !== 'owner';
          Alert.alert(
            isNonOwnerEmployee ? 'Acción requerida del dueño' : 'Cuenta no preparada',
            isNonOwnerEmployee
              ? 'La cuenta del negocio aún no puede recibir pagos. Pide al dueño que abra Confío una vez para activarlos.'
              : `Tu cuenta${isBusiness ? ' empresarial' : ''} aún no puede recibir pagos. Cierra y vuelve a abrir Confío e inténtalo de nuevo.`,
            [{ text: 'Entendido' }]
          );
        } else {
          setBanner({ variant: 'error', message: `No se pudo crear la factura: ${errors.join(', ')}` });
        }
      }
    } catch (error) {
      setBanner({ variant: 'error', message: 'No se pudo crear la factura. Revisa tu conexión e inténtalo de nuevo.' });
    } finally {
      setIsLoading(false);
    }
  };

  const handleCopy = (text: string) => {
    Clipboard.setString(text);
    setBanner({ variant: 'success', message: 'Enlace copiado al portapapeles' });
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleModeSwitch = (newMode: string) => {
    setMode(newMode);
    setShowQRCode(false);
    setAmount('');
    setDescription('');
    setInvoice(null);
    setHasNavigatedToSuccess(false);
  };

  const handleShareLink = async () => {
    const id = invoice?.internalId;
    if (id) {
      try {
        await Share.open({
          message: Platform.OS === 'ios'
            ? `Paga mi factura de ${formatAmountString(invoice.amount)} ${formatTokenLabel(invoice.tokenType)} usando este enlace: https://confio.lat/pay/${id}`
            : `Paga mi factura de ${formatAmountString(invoice.amount)} ${formatTokenLabel(invoice.tokenType)} usando este enlace:`, // Android concatenates 'url' automatically
          url: `https://confio.lat/pay/${id}`,
          title: 'Pago'
        });
      } catch (error) {
      }
    } else {
      setBanner({ variant: 'error', message: 'No hay enlace disponible para compartir.' });
    }
  };

  const handleDownloadQR = async () => {
    try {
      if (!viewShotRef.current?.capture) return;
      const uri = await viewShotRef.current.capture();
      if (!uri) return;

      await CameraRoll.save(uri, { type: 'photo' });
      setBanner({ variant: 'success', message: 'Código QR guardado en la galería' });
    } catch (error) {
      setBanner({ variant: 'error', message: 'No se pudo guardar la imagen. Verifica los permisos de la galería.' });
    }
  };

  const handleShareQR = async () => {
    try {
      if (!viewShotRef.current?.capture) return;
      const uri = await viewShotRef.current.capture();
      if (!uri) return;

      await Share.open({
        title: 'Código QR de Pago',
        message: `Paga mi factura de ${invoice?.amount ? formatAmountString(invoice.amount) : amount} ${invoice?.tokenType || selectedCurrency}`,
        url: uri,
        type: 'image/jpeg',
      });
    } catch (error) {
    }
  };





  const quickAmounts = ['5.00', '10.00', '25.00', '50.00'];

  // Get status display info
  const getStatusInfo = () => {
    switch (paymentStatus) {
      case 'submitted':
        return {
          text: 'Pago enviado — esperando confirmación',
          color: colors.warning.icon,
          bgColor: colors.warning.background,
          icon: 'clock'
        };
      case 'paid':
        return {
          text: '¡Pago confirmado!',
          color: colors.primaryDark,
          bgColor: colors.primaryLight,
          icon: 'check-circle'
        };
      case 'expired':
        return {
          text: 'Factura expirada',
          color: colors.error.icon,
          bgColor: colors.error.background,
          icon: 'clock'
        };
      default:
        return {
          text: 'Esperando pago…',
          color: colors.warning.icon,
          bgColor: colors.warning.background,
          icon: 'clock'
        };
    }
  };

  const statusInfo = getStatusInfo();

  return (
    <>
      {/* Opt-in Loading Modal */}
      <Modal
        transparent={true}
        animationType="fade"
        visible={isOptingIn}
        onRequestClose={() => { }}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.modalContent}>
            <View style={styles.modalIconContainer}>
              <Icon name="file-text" size={48} color={colors.primary} />
            </View>
            <Text style={styles.modalTitle}>Generando Factura</Text>
            <Text style={styles.modalMessage}>{optInMessage}</Text>
            <ActivityIndicator size="large" color={colors.primary} style={styles.modalSpinner} />
            <Text style={styles.modalNote}>
              Por favor espera un momento...
            </Text>
          </View>
        </View>
      </Modal>

      <ScrollView style={styles.container} showsVerticalScrollIndicator={false}>
        {/* Header — brand field: per-instrument gradient + coin ring;
            padding on headerInner (Yoga insets absolute children). */}
        <View style={[
          styles.header,
          { backgroundColor: mode === 'cobrar' ? currentCurrency.color : colors.primary }
        ]}>
          <Svg style={StyleSheet.absoluteFill}>
            <Defs>
              <SvgLinearGradient id={`chargeField-${mode}-${selectedCurrency}`} x1="0" y1="0" x2="0" y2="1">
                <Stop offset="0" stopColor={mode === 'cobrar' ? currentCurrency.color : colors.primary} />
                <Stop offset="1" stopColor={mode === 'cobrar' ? currentCurrency.colorDark : colors.primaryDark} />
              </SvgLinearGradient>
            </Defs>
            <Rect width="100%" height="100%" fill={`url(#chargeField-${mode}-${selectedCurrency})`} />
            <Circle cx="105%" cy="30%" r="90" stroke={colors.white} strokeWidth="22" strokeOpacity="0.10" fill="none" />
          </Svg>
          <View style={styles.headerInner}>
          {/* Without a tab bar (conversation home) the tab needs the arrow
              too; goBack() on a tab returns to Inicio. */}
          {isStackScreen || CONVERSATION_HOME_ENABLED ? (
            <TouchableOpacity style={styles.backButton} onPress={() => navigation.goBack()} accessibilityRole="button" accessibilityLabel="Volver">
              <Icon name="arrow-left" size={22} color={colors.white} />
            </TouchableOpacity>
          ) : null}
          <View style={styles.headerContent}>
            <View style={styles.qrIconContainer}>
              <Icon name="maximize" size={32} color={mode === 'cobrar' ? currentCurrency.color : colors.primary} />
            </View>
            <Text style={styles.headerTitle}>
              {mode === 'cobrar' ? 'Cobrar' : 'Pagar'}
            </Text>
            <Text style={styles.headerSubtitle}>
              {mode === 'cobrar'
                ? 'Genera códigos QR para recibir pagos de tus clientes'
                : 'Escanea códigos QR para realizar pagos'
              }
            </Text>
          </View>
          </View>
        </View>

        {/* Mode Toggle (business only: a person pays from the Pagar tab) */}
        {isBusiness ? (
        <View style={styles.modeToggleContainer}>
          <View style={styles.modeToggle}>
            <TouchableOpacity
              style={[
                styles.modeButton,
                mode === 'cobrar' && { backgroundColor: currentCurrency.color }
              ]}
              onPress={() => handleModeSwitch('cobrar')}
            >
              <Text style={[
                styles.modeButtonText,
                mode === 'cobrar' && styles.modeButtonTextActive
              ]}>
                Cobrar
              </Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={[
                styles.modeButton,
                mode === 'pagar' && { backgroundColor: colors.primary }
              ]}
              onPress={() => handleModeSwitch('pagar')}
            >
              <Text style={[
                styles.modeButtonText,
                mode === 'pagar' && styles.modeButtonTextActive
              ]}>
                Pagar
              </Text>
            </TouchableOpacity>
          </View>
        </View>
        ) : null}

        {/* Content */}
        <View style={styles.content}>
          {banner && (
            <InlineBanner
              message={banner.message}
              variant={banner.variant}
              onDismiss={dismissBanner}
              autoHideMs={banner.variant === 'success' ? 2500 : undefined}
            />
          )}
          {mode === 'cobrar' ? (
            <View style={styles.cobrarContent}>
              {!showQRCode ? (
                <>
                  {/* People made a charge QR to put in their own money and
                      their bank rejected it (Bolivia, 2026-10-21): say what
                      this QR is, and where their own top-up lives. */}
                  {!isBusiness ? (
                    <View style={styles.confioOnlyNote}>
                      <Icon name="info" size={16} color={colors.primaryDark} style={{ marginTop: 2 }} />
                      <View style={{ flex: 1 }}>
                        <Text style={styles.confioOnlyText}>
                          Este QR solo se paga desde la app Confío: un banco no lo puede leer. Para poner tu
                          propio dinero desde tu banco, usa Recargar.
                        </Text>
                        <TouchableOpacity
                          onPress={() => (navigation as any).navigate('Receive')}
                          accessibilityRole="button"
                          accessibilityLabel="Ir a Recargar"
                          hitSlop={8}
                        >
                          <Text style={styles.confioOnlyLink}>Ir a Recargar</Text>
                        </TouchableOpacity>
                      </View>
                    </View>
                  ) : null}
                  {/* Currency Selector */}
                  <View style={styles.card}>
                    <Text style={styles.cardTitle}>Moneda para cobrar</Text>
                    <View style={styles.currencyGrid}>
                      {([CUSD_PLUS, CONFIO] as const).map((token) => {
                        const currency = currencies[token];
                        const selected = selectedCurrency === token;
                        return (
                          <TouchableOpacity
                            key={token}
                            style={[
                              styles.currencyButton,
                              selected && styles.currencyButtonSelected
                            ]}
                            onPress={() => setSelectedCurrency(token)}
                          >
                            <View style={styles.currencyContent}>
                              <View style={styles.currencyIcon}>
                                <Image source={currency.icon} style={styles.currencyIconImage} />
                              </View>
                              <View style={styles.currencyInfo}>
                                <Text style={[
                                  styles.currencyName,
                                  selected && styles.currencyNameSelected
                                ]}>
                                  {currency.name}
                                </Text>
                                <Text style={[
                                  styles.currencySymbol,
                                  selected && styles.currencySymbolSelected
                                ]}>
                                  {currency.symbol}
                                </Text>
                              </View>
                            </View>
                          </TouchableOpacity>
                        );
                      })}
                    </View>
                  </View>

                  {/* Payment Request Form */}
                  <View style={styles.card}>
                    <Text style={styles.cardTitle}>Solicitar Pago</Text>

                    <View style={styles.inputContainer}>
                      <Text style={styles.inputLabel}>Monto a cobrar</Text>
                      <View style={styles.amountInputContainer}>
                        {isDollarToken(selectedCurrency) && (
                          <Icon name="dollar-sign" size={20} color={colors.text.light} style={styles.amountInputIcon} />
                        )}
                        <TextInput
                          style={styles.amountInput}
                          value={amount}
                          onChangeText={(text) => setAmount((prev) => sanitizeAmountInput(text, 6, undefined, prev))}
                          placeholder="0.00"
                          keyboardType="numeric"
                          placeholderTextColor={colors.text.light}
                        />
                        <Text style={[styles.currencyLabel, { color: currentCurrency.color }]}>
                          {currentCurrency.symbol}
                        </Text>
                      </View>
                      <Text style={styles.characterCount}>
                        Confío descuenta 0,9% de cada pago que recibes.
                      </Text>
                    </View>

                    <View style={styles.inputContainer}>
                      <Text style={styles.inputLabel}>Descripción (opcional)</Text>
                      <TextInput
                        style={styles.descriptionInput}
                        value={description}
                        onChangeText={setDescription}
                        placeholder="Ej: Almuerzo, Corte de cabello, Mesa 5..."
                        maxLength={50}
                      />
                      <Text style={styles.characterCount}>
                        {description.length}/50 caracteres
                      </Text>
                    </View>

                    {/* Quick Amount Buttons */}
                    <View style={styles.quickAmountsContainer}>
                      <Text style={styles.quickAmountsLabel}>Montos rápidos:</Text>
                      <View style={styles.quickAmountsGrid}>
                        {quickAmounts.map((quickAmount) => (
                          <TouchableOpacity
                            key={quickAmount}
                            style={styles.quickAmountButton}
                            onPress={() => setAmount(quickAmount)}
                          >
                            <Text style={styles.quickAmountText}>
                              {isDollarToken(selectedCurrency) ? `$${quickAmount}` : quickAmount}
                            </Text>
                          </TouchableOpacity>
                        ))}
                      </View>
                    </View>

                    <Button
                      title="Generar Código QR"
                      onPress={handleGenerateQR}
                      loading={isLoading}
                      accessibilityLabel="Generar código QR de cobro"
                      style={{ backgroundColor: currentCurrency.color }}
                    />
                  </View>

                  {/* Info Card */}
                  <View style={[styles.card, styles.infoCard]}>
                    <View style={styles.infoContent}>
                      <Icon name="info" size={20} color={currentCurrency.color} style={styles.infoIcon} />
                      <View style={styles.infoText}>
                        <Text style={styles.infoTitle}>¿Cómo funciona?</Text>
                        <Text style={styles.infoDescription}>
                          Genera un código QR único para cada pago. Tu cliente escanea el código y confirma el pago. Recibirás una notificación inmediata cuando se complete la transacción.
                        </Text>
                      </View>
                    </View>
                  </View>
                </>
              ) : (
                <>
                  {/* QR Code Display with Real-time Status */}
                  <View style={styles.card}>
                    <ViewShot ref={viewShotRef} options={{ format: 'jpg', quality: 0.9 }} style={{ backgroundColor: colors.white }}>
                      <Text style={styles.qrTitle}>Código QR de Pago</Text>
                      <Text style={styles.qrSubtitle}>
                        Comparte este código con tu cliente para recibir el pago
                      </Text>

                      {/* Real-time Status Badge */}
                      <View style={[styles.statusBadge, { backgroundColor: statusInfo.bgColor }]}>
                        <Icon name={statusInfo.icon as any} size={16} color={statusInfo.color} style={styles.statusIcon} />
                        <Text style={[styles.statusText, { color: statusInfo.color }]}>
                          {statusInfo.text}
                        </Text>
                      </View>

                      <View style={styles.qrCodeContainer}>
                        <QRCode
                          value={invoice?.internalId ? `confio://pay/${invoice.internalId}` : (invoice?.qrCodeData || `confio://pay/${Date.now()}`)}
                          size={200}
                          color="#000000"
                          backgroundColor="#FFFFFF"
                        />
                      </View>

                      <Text style={styles.qrCodeText}>
                        ID: {invoice?.internalId?.substring(0, 8).toUpperCase() || 'Generando...'}
                      </Text>

                      <View style={[styles.paymentDetails, { backgroundColor: currentCurrency.color + '10' }]}>
                        <Text style={[styles.paymentAmount, { color: currentCurrency.color }]}>
                          {isDollarToken(invoice?.tokenType || selectedCurrency) ? '$' : ''}{invoice?.amount ? formatAmountString(invoice.amount) : amount} {formatCurrency(invoice?.tokenType || selectedCurrency)}
                        </Text>
                        <Text style={styles.paymentDescription}>
                          {invoice?.description || description || 'Sin descripción'}
                        </Text>
                        <Text style={styles.paymentId}>
                          Válido por 24 horas
                        </Text>
                      </View>
                    </ViewShot>

                    <View style={styles.actionButtons}>
                      <TouchableOpacity
                        style={styles.actionButton}
                        onPress={() => {
                          const id = invoice?.internalId;
                          if (id) {
                            handleCopy(`https://confio.lat/pay/${id}`);
                          } else {
                            handleCopy(invoice?.qrCodeData || `confio://pay/${Date.now()}`);
                          }
                        }}
                      >
                        <Icon name={copied ? "check-circle" : "copy"} size={16} color={colors.text.primary} />
                        <Text style={styles.actionButtonText}>
                          {copied ? 'Copiado' : 'Copiar enlace'}
                        </Text>
                      </TouchableOpacity>

                      <TouchableOpacity
                        style={styles.actionButton}
                        onPress={handleShareLink}
                      >
                        <Icon name="share-2" size={16} color={colors.text.primary} />
                        <Text style={styles.actionButtonText}>Enviar Enlace</Text>
                      </TouchableOpacity>

                      <TouchableOpacity style={styles.actionButton} onPress={handleShareQR}>
                        <Icon name="share" size={16} color={colors.text.primary} />
                        <Text style={styles.actionButtonText}>Enviar QR</Text>
                      </TouchableOpacity>

                      <TouchableOpacity style={styles.actionButton} onPress={handleDownloadQR}>
                        <Icon name="download" size={16} color={colors.text.primary} />
                        <Text style={styles.actionButtonText}>Guardar</Text>
                      </TouchableOpacity>
                    </View>
                  </View>

                  {/* New Payment Button */}
                  <TouchableOpacity
                    style={[styles.newPaymentButton, { backgroundColor: currentCurrency.color }]}
                    onPress={() => {
                      setShowQRCode(false);
                      setAmount('');
                      setDescription('');
                      setInvoice(null);
                      setPaymentStatus('pending');
                    }}
                  >
                    <Icon name="plus" size={16} color={colors.white} />
                    <Text style={styles.newPaymentButtonText}>Crear nuevo cobro</Text>
                  </TouchableOpacity>
                </>
              )}
            </View>
          ) : (
            <View style={styles.pagarContent}>
              {activeAccount?.isEmployee && !activeAccount?.employeePermissions?.sendFunds ? (
                <View style={styles.card}>
                  <Icon name="lock" size={48} color={colors.primaryText} style={{ alignSelf: 'center', marginBottom: 16 }} />
                  <Text style={[styles.cardTitle, { textAlign: 'center' }]}>Función No Disponible</Text>
                  <Text style={[styles.cardSubtitle, { textAlign: 'center' }]}>
                    No tienes permisos para realizar pagos desde esta cuenta empresarial.
                  </Text>
                </View>
              ) : (
                <View style={styles.card}>
                  <Text style={styles.cardTitle}>Escanear Código QR para Pagar</Text>
                  <Text style={styles.cardSubtitle}>
                    Escanea un QR de Confío o de una red de pagos disponible para tu cuenta.
                  </Text>

                  <TouchableOpacity
                    style={[styles.scanButton, { backgroundColor: colors.primary, marginTop: 24 }]}
                    onPress={() => navigation.navigate('Scan', { mode: 'pagar' })}
                  >
                    <Icon name="camera" size={20} color={colors.white} style={{ marginRight: 8 }} />
                    <Text style={styles.scanButtonText}>Abrir Escáner QR</Text>
                  </TouchableOpacity>
                </View>
              )}

              <View style={styles.card}>
                <Text style={styles.cardTitle}>¿Cómo funciona?</Text>
                <Text style={styles.cardSubtitle}>
                  • El negocio te mostrará un código QR{'\n'}
                  • Presiona "Abrir Escáner QR" arriba{'\n'}
                  • Apunta la cámara al código QR{'\n'}
                  • Confirma el pago en la siguiente pantalla
                </Text>
              </View>
            </View>
          )}
        </View>
      </ScrollView >
    </>
  );
};

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.neutral,
  },
  header: {
    overflow: 'hidden',
  },
  headerInner: {
    paddingTop: 60,
    paddingBottom: 24,
    paddingHorizontal: 16,
  },
  backButton: {
    position: 'absolute',
    top: 52,
    left: 16,
    width: 40,
    height: 40,
    borderRadius: 20,
    backgroundColor: 'rgba(0,0,0,0.2)',
    alignItems: 'center',
    justifyContent: 'center',
    zIndex: 1,
  },
  headerContent: {
    alignItems: 'center',
  },
  qrIconContainer: {
    width: 64,
    height: 64,
    backgroundColor: colors.white,
    borderRadius: 32,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 16,
  },
  headerTitle: {
    fontSize: 24,
    fontWeight: 'bold',
    color: colors.white,
    marginBottom: 8,
  },
  headerSubtitle: {
    fontSize: 14,
    color: colors.white,
    opacity: 0.8,
    textAlign: 'center',
  },
  modeToggleContainer: {
    paddingHorizontal: 16,
    marginTop: -8,
    marginBottom: 24,
  },
  modeToggle: {
    backgroundColor: colors.white,
    borderRadius: 16,
    padding: 4,
    flexDirection: 'row',
    borderWidth: 1,
    borderColor: colors.border,
  },
  modeButton: {
    flex: 1,
    paddingVertical: 12,
    paddingHorizontal: 16,
    borderRadius: 12,
  },
  modeButtonText: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.text.secondary,
    textAlign: 'center',
  },
  modeButtonTextActive: {
    color: colors.white,
  },
  content: {
    paddingHorizontal: 16,
    paddingBottom: 24,
  },
  cobrarContent: {
    gap: 24,
  },
  pagarContent: {
    gap: 24,
  },
  confioOnlyNote: {
    flexDirection: 'row',
    gap: 10,
    backgroundColor: colors.primaryLight,
    borderRadius: 12,
    padding: 12,
    // First under the header: its own space above; the 24 gap below.
    marginTop: 16,
  },
  confioOnlyText: { fontSize: 14, lineHeight: 20, color: colors.text.primary },
  confioOnlyLink: { fontSize: 14, fontWeight: '700', color: colors.primaryDark, marginTop: 6 },
  card: {
    backgroundColor: colors.white,
    borderRadius: 16,
    padding: 16,
    borderWidth: 1,
    borderColor: colors.border,
  },
  cardTitle: {
    fontSize: 16,
    fontWeight: 'bold',
    color: colors.text.primary,
    marginBottom: 16,
  },
  currencyGrid: {
    flexDirection: 'row',
    gap: 12,
  },
  currencyButton: {
    flex: 1,
    padding: 16,
    borderRadius: 12,
    borderWidth: 2,
    borderColor: colors.border,
    backgroundColor: colors.neutralDark,
  },
  currencyButtonSelected: {
    borderColor: colors.primary,
    backgroundColor: colors.primaryLight,
  },
  currencyContent: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
  },
  currencyIcon: {
    width: 40,
    height: 40,
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
    marginRight: 12,
    backgroundColor: 'transparent',
  },
  currencyIconImage: {
    width: 32,
    height: 32,
    resizeMode: 'contain',
  },
  currencyInfo: {
    alignItems: 'center',
    minWidth: 80,
  },
  currencyName: {
    fontSize: 14,
    fontWeight: 'bold',
    color: colors.text.primary,
    textAlign: 'center',
  },
  currencyNameSelected: {
    color: colors.primaryDark,
  },
  currencySymbol: {
    fontSize: 12,
    color: colors.text.secondary,
    textAlign: 'center',
  },
  currencySymbolSelected: {
    color: colors.primaryDark,
  },
  inputContainer: {
    marginBottom: 16,
  },
  inputLabel: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.text.primary,
    marginBottom: 8,
  },
  amountInputContainer: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.neutralDark,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 12,
    paddingHorizontal: 12,
  },
  amountInputIcon: {
    marginRight: 8,
  },
  amountInput: {
    flex: 1,
    fontSize: 24,
    fontWeight: 'bold',
    paddingVertical: 16,
    color: colors.text.primary,
  },
  currencyLabel: {
    fontSize: 16,
    fontWeight: '600',
  },
  descriptionInput: {
    backgroundColor: colors.neutralDark,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 12,
    padding: 12,
    fontSize: 16,
    color: colors.text.primary,
  },
  characterCount: {
    fontSize: 12,
    color: colors.text.secondary,
    marginTop: 4,
  },
  quickAmountsContainer: {
    marginTop: 16,
    marginBottom: 24,
  },
  quickAmountsLabel: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.text.primary,
    marginBottom: 8,
  },
  quickAmountsGrid: {
    flexDirection: 'row',
    gap: 12,
  },
  quickAmountButton: {
    flex: 1,
    paddingVertical: 8,
    paddingHorizontal: 12,
    backgroundColor: colors.neutralDark,
    borderRadius: 8,
    alignItems: 'center',
  },
  quickAmountText: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.text.primary,
  },
  infoCard: {
    padding: 16,
    borderRadius: 12,
  },
  infoContent: {
    flexDirection: 'row',
    alignItems: 'flex-start',
  },
  infoIcon: {
    marginRight: 12,
    marginTop: 2,
  },
  infoText: {
    flex: 1,
  },
  infoTitle: {
    fontSize: 14,
    fontWeight: '600',
    marginBottom: 4,
  },
  infoDescription: {
    fontSize: 12,
    lineHeight: 16,
  },
  qrTitle: {
    fontSize: 16,
    fontWeight: 'bold',
    color: colors.text.primary,
    textAlign: 'center',
    marginBottom: 8,
  },
  qrSubtitle: {
    fontSize: 14,
    color: colors.text.secondary,
    textAlign: 'center',
    marginBottom: 24,
  },
  qrCodeContainer: {
    width: 256,
    height: 256,
    backgroundColor: colors.neutralDark,
    borderRadius: 16,
    alignItems: 'center',
    justifyContent: 'center',
    alignSelf: 'center',
    marginBottom: 24,
  },
  qrCodeText: {
    fontSize: 12,
    color: colors.text.secondary,
    marginTop: 8,
  },
  paymentDetails: {
    padding: 16,
    borderRadius: 12,
    marginBottom: 24,
    alignItems: 'center',
  },
  paymentAmount: {
    fontSize: 24,
    fontWeight: 'bold',
    marginBottom: 8,
  },
  paymentDescription: {
    fontSize: 14,
    marginBottom: 8,
  },
  paymentId: {
    fontSize: 12,
  },
  actionButtons: {
    gap: 12,
  },
  actionButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 12,
    backgroundColor: colors.neutralDark,
    borderRadius: 12,
  },
  actionButtonText: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.text.primary,
    marginLeft: 8,
  },
  newPaymentButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 12,
    borderRadius: 12,
  },
  newPaymentButtonText: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.white,
    marginLeft: 8,
  },
  scanButton: {
    paddingVertical: 12,
    borderRadius: 12,
    alignItems: 'center',
  },
  scanButtonText: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.white,
  },

  cardSubtitle: {
    fontSize: 14,
    color: colors.text.secondary,
    lineHeight: 20,
  },

  statusBadge: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    paddingVertical: 8,
    paddingHorizontal: 12,
    borderRadius: 12,
    marginBottom: 16,
  },
  statusIcon: {
    marginRight: 8,
  },
  statusText: {
    fontSize: 14,
    fontWeight: '600',
  },

  // Opt-in Modal Styles
  modalOverlay: {
    flex: 1,
    backgroundColor: 'rgba(0, 0, 0, 0.7)',
    justifyContent: 'center',
    alignItems: 'center',
    padding: 20,
  },
  modalContent: {
    backgroundColor: colors.white,
    borderRadius: 20,
    padding: 32,
    alignItems: 'center',
    width: '100%',
    maxWidth: 320,
  },
  modalIconContainer: {
    width: 80,
    height: 80,
    borderRadius: 40,
    backgroundColor: colors.primaryLight,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 20,
  },
  modalTitle: {
    fontSize: 20,
    fontWeight: 'bold',
    color: colors.dark,
    marginBottom: 8,
    textAlign: 'center',
  },
  modalMessage: {
    fontSize: 14,
    color: colors.text.secondary,
    textAlign: 'center',
    marginBottom: 24,
    lineHeight: 20,
  },
  modalSpinner: {
    marginBottom: 20,
  },
  modalNote: {
    fontSize: 12,
    color: colors.text.light,
    textAlign: 'center',
    fontStyle: 'italic',
  },
});

export { ChargeScreen }; 
