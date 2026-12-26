import React, { useState, useEffect, useMemo } from 'react';
import {
  View,
  StyleSheet,
  TouchableOpacity,
  ScrollView,
  Platform,
  Alert,
  Modal,
  FlatList,
  StatusBar,
} from 'react-native';
import { Text, TextInput } from '../components/common/AppText';
import { SafeAreaView } from 'react-native-safe-area-context';
import { useNavigation, useRoute, RouteProp } from '@react-navigation/native';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';
import Icon from 'react-native-vector-icons/Feather';
import { useMutation, useQuery } from '@apollo/client';
import { MainStackParamList } from '../types/navigation';
import { CREATE_P2P_OFFER, UPDATE_P2P_OFFER, GET_P2P_PAYMENT_METHODS, GET_USER_BANK_ACCOUNTS } from '../apollo/queries';
import { countries, Country } from '../utils/countries';
import { useCountrySelection } from '../hooks/useCountrySelection';
import { useCurrency } from '../hooks/useCurrency';
import { useAccount } from '../contexts/AccountContext';
import { getPaymentMethodIcon } from '../utils/paymentMethodIcons';
import { useNumberFormat } from '../utils/numberFormatting';
import { colors } from '../config/theme';
import { CountryFlag } from '../components/CountryFlag';
import { InlineBanner } from '../components/common/InlineBanner';
import { Header } from '../navigation/Header';
import { exitToDiscover } from '../navigation/exitToDiscover';
import { parseAmountInput, sanitizeAmountInput } from '../utils/numberLocale';

// Colors from the design
type PaymentMethod = {
  providerType?: string;
  id: string;
  name: string;
  displayName: string;
  icon: string;
  isActive: boolean;
};

export const CreateOfferScreen = () => {
  const navigation = useNavigation<NativeStackNavigationProp<MainStackParamList>>();
  const route = useRoute<RouteProp<MainStackParamList, 'CreateOffer'>>();
  
  // Check if we're in edit mode
  const editMode = route.params?.editMode || false;
  const offerId = route.params?.offerId;
  const offerData = route.params?.offerData;
  
  // Use centralized country selection hook
  const { selectedCountry, showCountryModal, selectCountry, openCountryModal, closeCountryModal } = useCountrySelection();
  const venezuelaCountry = useMemo<Country | null>(() => {
    const match = countries.find((c) => c[2] === 'VE');
    return match || null;
  }, []);
  const availableCountries = useMemo<Country[]>(() => (venezuelaCountry ? [venezuelaCountry] : []), [venezuelaCountry]);
  const selectedCountryIso = selectedCountry?.[2];
  useEffect(() => {
    if (venezuelaCountry && selectedCountryIso !== 'VE') {
      selectCountry(venezuelaCountry);
    }
  }, [venezuelaCountry, selectedCountryIso, selectCountry]);
  
  // Use currency system based on selected country
  const { currency, formatAmount, inputFormatting } = useCurrency();
  
  // Use number formatting based on user's locale
  const { formatNumber } = useNumberFormat();
  
  // Get current account context
  const { activeAccount } = useAccount();
  
  // GraphQL queries and mutations
  const { data: paymentMethodsData, loading: paymentMethodsLoading, error: paymentMethodsError } = useQuery(GET_P2P_PAYMENT_METHODS, {
    variables: { 
      countryCode: selectedCountry?.[2]
    },
    skip: !selectedCountry,
    fetchPolicy: 'cache-and-network', // Use cache but also fetch fresh data
    errorPolicy: 'all'
  });
  
  // Fetch user's registered payment methods
  const { data: userBankAccountsData, loading: userBankAccountsLoading } = useQuery(GET_USER_BANK_ACCOUNTS, {
    fetchPolicy: 'cache-and-network'
  });
  
  const [createOffer, { loading: createOfferLoading }] = useMutation(CREATE_P2P_OFFER);
  const [updateOffer, { loading: updateOfferLoading }] = useMutation(UPDATE_P2P_OFFER);
  
  // Apollo will automatically refetch when variables change, no manual refetch needed
  // Removed manual refetch to prevent conflicts with other screens

  // Initialize state with offer data if in edit mode
  const [exchangeType, setExchangeType] = useState<'BUY' | 'SELL'>(
    editMode && offerData ? offerData.exchangeType : 'SELL'
  );
  const [tokenType, setTokenType] = useState<'cUSD' | 'CONFIO'>(
    editMode && offerData ? (offerData.tokenType === 'CUSD' ? 'cUSD' : offerData.tokenType) : 'cUSD'
  );
  const [banner, setBanner] = useState<{ message: string; variant: 'error' | 'success' } | null>(null);
  const dismissBanner = React.useCallback(() => setBanner(null), []);
  const [rate, setRate] = useState(editMode && offerData ? offerData.rate.toString() : '');
  const [minAmount, setMinAmount] = useState(editMode && offerData ? offerData.minAmount.toString() : '');
  const [maxAmount, setMaxAmount] = useState(editMode && offerData ? offerData.maxAmount.toString() : '');
  const [terms, setTerms] = useState(editMode && offerData ? (offerData.terms || '') : '');
  const [selectedPaymentMethods, setSelectedPaymentMethods] = useState<string[]>([]);

  // Get user's registered payment method IDs
  const registeredPaymentMethodIds = new Set(
    userBankAccountsData?.userBankAccounts?.map((account: any) => account.paymentMethod?.id) || []
  );

  // Filter payment methods to only show registered ones
  const allPaymentMethods: PaymentMethod[] = paymentMethodsData?.p2pPaymentMethods || [];
  const registeredPaymentMethods = allPaymentMethods.filter(method => 
    registeredPaymentMethodIds.has(method.id)
  );
  const unregisteredPaymentMethods = allPaymentMethods.filter(method => 
    !registeredPaymentMethodIds.has(method.id)
  );
  
  // Debug payment methods
  React.useEffect(() => {
    const pmList = paymentMethodsData?.p2pPaymentMethods;
    if (pmList) {
    }
  }, [paymentMethodsData, selectedCountry]);
  
  // Set selected payment methods when in edit mode
  React.useEffect(() => {
    if (editMode && offerData?.paymentMethods && !selectedPaymentMethods.length) {
      const methodIds = offerData.paymentMethods.map((method: any) => method.id);
      setSelectedPaymentMethods(methodIds);
    }
  }, [editMode, offerData]);
  
  // Set country when in edit mode
  React.useEffect(() => {
    if (editMode && offerData?.countryCode === 'VE' && venezuelaCountry) {
      selectCountry(venezuelaCountry);
    }
  }, [editMode, offerData?.countryCode, selectCountry, venezuelaCountry]);
  


  const togglePaymentMethod = (methodId: string) => {
    setSelectedPaymentMethods(prev => 
      prev.includes(methodId) 
        ? prev.filter(id => id !== methodId)
        : [...prev, methodId]
    );
  };

  const validateForm = () => {
    if (!rate || parseAmountInput(rate) <= 0) {
      setBanner({ variant: 'error', message: 'Por favor ingresa una tasa válida' });
      return false;
    }
    if (!minAmount || parseAmountInput(minAmount) <= 0) {
      setBanner({ variant: 'error', message: 'Por favor ingresa un monto mínimo válido' });
      return false;
    }
    if (!maxAmount || parseAmountInput(maxAmount) <= 0) {
      setBanner({ variant: 'error', message: 'Por favor ingresa un monto máximo válido' });
      return false;
    }
    if (parseAmountInput(minAmount) > parseAmountInput(maxAmount)) {
      setBanner({ variant: 'error', message: 'El monto mínimo no puede ser mayor al máximo' });
      return false;
    }
    if (selectedPaymentMethods.length === 0) {
      setBanner({ variant: 'error', message: 'Por favor selecciona al menos una cuenta' });
      return false;
    }
    // Ensure only registered payment methods are selected
    const selectedRegisteredMethods = selectedPaymentMethods.filter(id => 
      registeredPaymentMethodIds.has(id)
    );
    if (selectedRegisteredMethods.length === 0) {
      setBanner({ variant: 'error', message: 'Debes seleccionar al menos una cuenta que tengas registrada' });
      return false;
    }
    if (selectedRegisteredMethods.length !== selectedPaymentMethods.length) {
      setBanner({ variant: 'error', message: 'Solo puedes incluir cuentas que tengas registradas' });
      return false;
    }
    if (!selectedCountry) {
      setBanner({ variant: 'error', message: 'Por favor selecciona un país de operación' });
      return false;
    }
    return true;
  };

  const handleCreateOffer = async () => {
    if (!validateForm()) return;

    try {
      if (editMode) {
        // Update existing offer
        const { data } = await updateOffer({
          variables: {
            offerId: offerId,
            rate: parseAmountInput(rate),
            minAmount: parseAmountInput(minAmount),
            maxAmount: parseAmountInput(maxAmount),
            paymentMethodIds: selectedPaymentMethods,
            terms: terms.trim(),
          },
        });
        
        if (data?.updateP2pOffer?.success) {
          Alert.alert(
            'Éxito',
            'Tu oferta ha sido actualizada exitosamente',
            [
              {
                text: 'Ver Mis Ofertas',
                onPress: () => {
                  exitToDiscover(navigation as any);
                },
              },
            ]
          );
        } else {
          const errorMessage = data?.updateP2pOffer?.errors?.join(', ') || 'Error desconocido';
          setBanner({ variant: 'error', message: errorMessage });
        }
      } else {
        // Create new offer
        const { data } = await createOffer({
          variables: {
            input: {
              exchangeType,
              tokenType,
              rate: parseAmountInput(rate),
              minAmount: parseAmountInput(minAmount),
              maxAmount: parseAmountInput(maxAmount),
              paymentMethodIds: selectedPaymentMethods,
              countryCode: selectedCountry?.[2], // Pass the country code
              terms: terms.trim(),
            },
          },
        });

        if (data?.createP2pOffer?.success) {
          Alert.alert(
            'Éxito',
            'Tu oferta ha sido creada exitosamente',
            [
              {
                text: 'Ver Mis Ofertas',
                onPress: () => {
                  exitToDiscover(navigation as any);
                },
              },
              {
                text: 'Continuar',
                onPress: () => {
                  exitToDiscover(navigation as any);
                },
                style: 'cancel'
              },
            ]
          );
        } else {
          const errorMessage = data?.createP2pOffer?.errors?.join(', ') || 'Error desconocido';
          setBanner({ variant: 'error', message: errorMessage });
        }
      }
    } catch (error) {
      setBanner({ variant: 'error', message: `Ocurrió un error al ${editMode ? 'actualizar' : 'crear'} la oferta. Por favor intenta de nuevo.` });
    }
  };
  
  const handleDeleteOffer = async () => {
    Alert.alert(
      'Eliminar Oferta',
      '¿Estás seguro de que deseas eliminar esta oferta? Esta acción no se puede deshacer.',
      [
        { text: 'Cancelar', style: 'cancel' },
        {
          text: 'Eliminar',
          style: 'destructive',
          onPress: async () => {
            try {
              const { data } = await updateOffer({
                variables: {
                  offerId: offerId,
                  status: 'CANCELLED',
                },
              });
              
              if (data?.updateP2pOffer?.success) {
                Alert.alert(
                  'Oferta Eliminada',
                  'Tu oferta ha sido eliminada exitosamente',
                  [
                    {
                      text: 'Entendido',
                      onPress: () => {
                        exitToDiscover(navigation as any);
                      },
                    },
                  ]
                );
              } else {
                setBanner({ variant: 'error', message: 'No se pudo eliminar la oferta' });
              }
            } catch (error) {
              setBanner({ variant: 'error', message: 'No se pudo eliminar la oferta' });
            }
          },
        },
      ]
    );
  };

  return (
    <View style={styles.container}>
      <StatusBar barStyle="dark-content" backgroundColor="#fff" />
      <Header
        navigation={navigation as any}
        title={editMode ? 'Editar Oferta' : 'Crear Oferta'}
        backgroundColor="#fff"
        showBackButton
      />

      <ScrollView style={styles.content} showsVerticalScrollIndicator={false}>
        {banner && (
          <InlineBanner
            message={banner.message}
            variant={banner.variant}
            onDismiss={dismissBanner}
            style={{ marginTop: 12 }}
          />
        )}
        {/* Exchange Type */}
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Tipo de operación</Text>
          <View style={[styles.toggleContainer, editMode && styles.disabledContainer]}>
            <TouchableOpacity
              style={[styles.toggleButton, exchangeType === 'BUY' && styles.toggleButtonActive]}
              onPress={() => !editMode && setExchangeType('BUY')}
              disabled={editMode}
            >
              <Text style={[styles.toggleButtonText, exchangeType === 'BUY' && styles.toggleButtonTextActive]}>
                Comprar
              </Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={[styles.toggleButton, exchangeType === 'SELL' && styles.toggleButtonActive]}
              onPress={() => !editMode && setExchangeType('SELL')}
              disabled={editMode}
            >
              <Text style={[styles.toggleButtonText, exchangeType === 'SELL' && styles.toggleButtonTextActive]}>
                Vender
              </Text>
            </TouchableOpacity>
          </View>
          <Text style={styles.helpText}>
            {editMode ? 'El tipo de operación no se puede cambiar' :
              (exchangeType === 'BUY' 
                ? 'Quieres comprar monedas digitales (pagarás con bolívares)'
                : 'Quieres vender monedas digitales (recibirás bolívares)')
            }
          </Text>
        </View>

        {/* Country Selection */}
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>País de operación</Text>
          <TouchableOpacity
            style={[styles.countrySelector, styles.disabledInput]}
            onPress={openCountryModal}
            disabled
          >
            <View style={styles.countryDisplay}>
              {selectedCountry ? (
                <CountryFlag iso={selectedCountry[2]} size={26} style={styles.countryFlag} />
              ) : (
                <Icon name="globe" size={24} color={colors.textSecondary} style={styles.countryFlag} />
              )}
              <Text style={styles.countryName}>
                {selectedCountry?.[0] || 'Seleccionar país'}
              </Text>
            </View>
            <Icon name="chevron-down" size={20} color={editMode ? "#D1D5DB" : "#6B7280"} />
          </TouchableOpacity>
          <Text style={styles.helpText}>
            Disponible solo en Venezuela en esta primera fase
          </Text>
        </View>

        {/* Token Type */}
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Moneda digital</Text>
          <View style={[styles.toggleContainer, editMode && styles.disabledContainer]}>
            <TouchableOpacity
              style={[styles.toggleButton, tokenType === 'cUSD' && styles.toggleButtonActive]}
              onPress={() => !editMode && setTokenType('cUSD')}
              disabled={editMode}
            >
              <Text style={[styles.toggleButtonText, tokenType === 'cUSD' && styles.toggleButtonTextActive]}>
                Confío Dollar ($cUSD)
              </Text>
            </TouchableOpacity>
            <TouchableOpacity
              style={[styles.toggleButton, tokenType === 'CONFIO' && styles.toggleButtonActive]}
              onPress={() => !editMode && setTokenType('CONFIO')}
              disabled={editMode}
            >
              <Text style={[styles.toggleButtonText, tokenType === 'CONFIO' && styles.toggleButtonTextActive]}>
                Confío ($CONFIO)
              </Text>
            </TouchableOpacity>
          </View>
          <Text style={styles.helpText}>
            {editMode && 'La moneda digital no se puede cambiar'}
          </Text>
        </View>

        {/* Rate */}
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Tasa de cambio ({currency.code} por {tokenType})</Text>
          <View style={styles.inputContainer}>
            <TextInput
              style={styles.textInput}
              value={rate}
              onChangeText={(text) => setRate((prev) => sanitizeAmountInput(text, 6, undefined, prev))}
              placeholder={inputFormatting.getPlaceholder(35.50)}
              keyboardType="decimal-pad"
            />
            <Text style={styles.inputSuffix}>{currency.code}</Text>
          </View>
        </View>

        {/* Amount Limits */}
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Límites por operación</Text>
          <View style={styles.row}>
            <View style={styles.halfInputContainer}>
              <Text style={styles.inputLabel}>Mínimo</Text>
              <View style={styles.inputContainer}>
                <TextInput
                  style={styles.textInput}
                  value={minAmount}
                  onChangeText={(text) => setMinAmount((prev) => sanitizeAmountInput(text, 2, undefined, prev))}
                  placeholder="100.00"
                  keyboardType="decimal-pad"
                />
                <Text style={styles.inputSuffix}>{tokenType}</Text>
              </View>
            </View>
            <View style={styles.halfInputContainer}>
              <Text style={styles.inputLabel}>Máximo</Text>
              <View style={styles.inputContainer}>
                <TextInput
                  style={styles.textInput}
                  value={maxAmount}
                  onChangeText={(text) => setMaxAmount((prev) => sanitizeAmountInput(text, 2, undefined, prev))}
                  placeholder="1,000.00"
                  keyboardType="decimal-pad"
                />
                <Text style={styles.inputSuffix}>{tokenType}</Text>
              </View>
            </View>
          </View>
        </View>

        {/* Removed 'Cantidad disponible' — availability checked at escrow enable time */}

        {/* Payment Methods */}
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Mis cuentas</Text>
          {paymentMethodsLoading || userBankAccountsLoading ? (
            <Text style={styles.helpText}>Cargando cuentas...</Text>
          ) : paymentMethodsError ? (
            <Text style={styles.helpText}>Error cargando cuentas: {paymentMethodsError.message}</Text>
          ) : allPaymentMethods.length === 0 ? (
            <Text style={styles.helpText}>No hay cuentas disponibles</Text>
          ) : (
            <>
              {/* Registered Payment Methods */}
              {registeredPaymentMethods.length > 0 && (
                <>
                  <Text style={styles.subsectionTitle}>Métodos de pago registrados</Text>
                  <View style={styles.paymentMethodsContainer}>
                    {registeredPaymentMethods.map((method) => (
                      <TouchableOpacity
                        key={method.id}
                        style={[
                          styles.paymentMethodItem,
                          selectedPaymentMethods.includes(method.id) && styles.paymentMethodItemSelected
                        ]}
                        onPress={() => togglePaymentMethod(method.id)}
                      >
                        <View style={styles.paymentMethodIcon}>
                          <Icon 
                            name={getPaymentMethodIcon(method.icon, method.providerType, method.displayName)} 
                            size={16} 
                            color="#fff" 
                          />
                        </View>
                        <Text style={styles.paymentMethodName}>{method.displayName}</Text>
                        {selectedPaymentMethods.includes(method.id) && (
                          <Icon name="check" size={20} color={colors.primary} />
                        )}
                      </TouchableOpacity>
                    ))}
                  </View>
                </>
              )}
              
              {/* Unregistered Payment Methods */}
              {unregisteredPaymentMethods.length > 0 && (
                <>
                  <Text style={[styles.subsectionTitle, { marginTop: registeredPaymentMethods.length > 0 ? 16 : 0 }]}>
                    Métodos no registrados
                  </Text>
                  <Text style={styles.helpText}>
                    Para incluir estos métodos en tu oferta, primero debes registrarlos en tu perfil.
                  </Text>
                  <View style={[styles.paymentMethodsContainer, { opacity: 0.5 }]}>
                    {unregisteredPaymentMethods.map((method) => (
                      <TouchableOpacity
                        key={method.id}
                        style={styles.paymentMethodItem}
                        onPress={() => {
                          Alert.alert(
                            'Método no registrado',
                            `Debes registrar ${method.displayName} en tu perfil antes de poder incluirlo en tu oferta.`,
                            [
                              { text: 'Cancelar', style: 'cancel' },
                              {
                                text: 'Ir a Mis cuentas',
                                onPress: () => navigation.navigate('PayoutMethods')
                              }
                            ]
                          );
                        }}
                      >
                        <View style={styles.paymentMethodIcon}>
                          <Icon 
                            name={getPaymentMethodIcon(method.icon, method.providerType, method.displayName)} 
                            size={16} 
                            color="#fff" 
                          />
                        </View>
                        <Text style={styles.paymentMethodName}>{method.displayName}</Text>
                        <Icon name="lock" size={16} color="#9CA3AF" />
                      </TouchableOpacity>
                    ))}
                  </View>
                </>
              )}
              
              {/* No registered methods message */}
              {registeredPaymentMethods.length === 0 && (
                <View style={styles.noMethodsContainer}>
                  <Icon name="alert-circle" size={48} color={colors.warning.icon} />
                  <Text style={styles.noMethodsTitle}>No tienes cuentas registradas</Text>
                  <Text style={styles.noMethodsText}>
                    Debes registrar al menos una cuenta antes de crear una oferta.
                  </Text>
                  <TouchableOpacity
                    style={styles.registerButton}
                    onPress={() => navigation.navigate('PayoutMethods')}
                  >
                    <Icon name="credit-card" size={20} color="#fff" />
                    <Text style={styles.registerButtonText}>Registrar cuentas</Text>
                  </TouchableOpacity>
                </View>
              )}
            </>
          )}
        </View>


        {/* Terms */}
        <View style={styles.section}>
          <Text style={styles.sectionTitle}>Términos y condiciones (opcional)</Text>
          <TextInput
            style={styles.textArea}
            value={terms}
            onChangeText={setTerms}
            placeholder="Describe cualquier requerimiento especial o instrucciones..."
            multiline
            numberOfLines={4}
            textAlignVertical="top"
          />
        </View>

        {/* Create/Update Button */}
        <TouchableOpacity
          style={[styles.createButton, (createOfferLoading || updateOfferLoading) && styles.createButtonDisabled]}
          onPress={handleCreateOffer}
          disabled={createOfferLoading || updateOfferLoading}
        >
          <Text style={styles.createButtonText}>
            {(createOfferLoading || updateOfferLoading) 
              ? (editMode ? 'Actualizando...' : 'Creando...')
              : (editMode ? 'Actualizar Oferta' : 'Crear Oferta')
            }
          </Text>
        </TouchableOpacity>
        
        {/* Delete Button (only in edit mode) */}
        {editMode && (
          <TouchableOpacity
            style={[styles.deleteButton, updateOfferLoading && styles.deleteButtonDisabled]}
            onPress={handleDeleteOffer}
            disabled={updateOfferLoading}
          >
            <Icon name="trash-2" size={20} color="#EF4444" />
            <Text style={styles.deleteButtonText}>Eliminar Oferta</Text>
          </TouchableOpacity>
        )}
      </ScrollView>

      {/* Country Selection Modal */}
      <Modal
        animationType="slide"
        transparent={false}
        visible={showCountryModal}
        onRequestClose={closeCountryModal}
      >
        <View style={styles.modalContainer}>
          <View style={styles.modalHeader}>
            <TouchableOpacity onPress={closeCountryModal} hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }} accessibilityRole="button" accessibilityLabel="Cerrar">
              <Icon name="x" size={24} color="#1F2937" />
            </TouchableOpacity>
            <Text style={styles.modalTitle}>Seleccionar País</Text>
            <View style={styles.placeholder} />
          </View>
          <FlatList
            data={availableCountries}
            keyExtractor={(item, index) => `${item[2]}-${index}`}
            renderItem={({ item }) => (
              <TouchableOpacity
                style={[
                  styles.countryItem,
                  selectedCountry?.[2] === item[2] && styles.countryItemSelected
                ]}
                onPress={() => selectCountry(item)}
              >
                <CountryFlag iso={item[2]} size={26} style={styles.countryFlag} />
                <Text style={styles.countryItemName}>{item[0]}</Text>
                <Text style={styles.countryCode}>{item[1]}</Text>
                {selectedCountry?.[2] === item[2] && (
                  <Icon name="check" size={20} color={colors.primary} />
                )}
              </TouchableOpacity>
            )}
            showsVerticalScrollIndicator={false}
          />
        </View>
      </Modal>
    </View>
  );
};

const styles = StyleSheet.create({
  subsectionTitle: {
    fontSize: 14,
    fontWeight: '600',
    color: '#6B7280',
    marginBottom: 8,
  },
  noMethodsContainer: {
    alignItems: 'center',
    paddingVertical: 32,
    paddingHorizontal: 16,
    backgroundColor: '#FEF3C7',
    borderRadius: 12,
  },
  noMethodsTitle: {
    fontSize: 16,
    fontWeight: 'bold',
    color: '#92400E',
    marginTop: 12,
    marginBottom: 8,
  },
  noMethodsText: {
    fontSize: 14,
    color: '#92400E',
    textAlign: 'center',
    marginBottom: 16,
  },
  registerButton: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.primary,
    paddingHorizontal: 20,
    paddingVertical: 12,
    borderRadius: 8,
    gap: 8,
  },
  registerButtonText: {
    color: '#fff',
    fontWeight: '600',
    fontSize: 14,
  },
  container: {
    flex: 1,
    backgroundColor: '#fff',
  },
  placeholder: {
    width: 40,
  },
  content: {
    flex: 1,
    padding: 16,
  },
  section: {
    marginBottom: 24,
  },
  sectionTitle: {
    fontSize: 16,
    fontWeight: '600',
    color: '#1F2937',
    marginBottom: 12,
  },
  toggleContainer: {
    flexDirection: 'row',
    backgroundColor: colors.neutralDark,
    borderRadius: 12,
    padding: 4,
  },
  toggleButton: {
    flex: 1,
    paddingVertical: 12,
    paddingHorizontal: 16,
    borderRadius: 8,
    alignItems: 'center',
  },
  toggleButtonActive: {
    backgroundColor: colors.primary,
  },
  toggleButtonText: {
    fontSize: 14,
    fontWeight: '500',
    color: '#6B7280',
  },
  toggleButtonTextActive: {
    color: '#fff',
  },
  helpText: {
    fontSize: 12,
    color: '#6B7280',
    marginTop: 8,
  },
  inputContainer: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#fff',
    borderRadius: 8,
    borderWidth: 1,
    borderColor: '#E5E7EB',
    paddingHorizontal: 12,
    minHeight: 48,
  },
  textInput: {
    flex: 1,
    fontSize: 16,
    color: '#1F2937',
    paddingVertical: 0,
  },
  inputSuffix: {
    fontSize: 14,
    fontWeight: '500',
    color: '#6B7280',
    marginLeft: 8,
  },
  row: {
    flexDirection: 'row',
    gap: 12,
  },
  halfInputContainer: {
    flex: 1,
  },
  inputLabel: {
    fontSize: 14,
    fontWeight: '500',
    color: '#6B7280',
    marginBottom: 8,
  },
  textArea: {
    backgroundColor: '#fff',
    borderRadius: 8,
    borderWidth: 1,
    borderColor: '#E5E7EB',
    padding: 12,
    fontSize: 16,
    color: '#1F2937',
    minHeight: 100,
    maxHeight: 150,
  },
  paymentMethodsContainer: {
    gap: 8,
  },
  paymentMethodItem: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.neutral,
    padding: 12,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: '#E5E7EB',
  },
  paymentMethodItemSelected: {
    borderColor: colors.primary,
    backgroundColor: colors.primaryLight,
  },
  paymentMethodIcon: {
    width: 32,
    height: 32,
    borderRadius: 8,
    backgroundColor: colors.accent,
    justifyContent: 'center',
    alignItems: 'center',
    marginRight: 12,
  },
  paymentMethodIconText: {
    color: '#fff',
    fontWeight: 'bold',
    fontSize: 14,
  },
  paymentMethodName: {
    flex: 1,
    fontSize: 14,
    fontWeight: '500',
    color: '#1F2937',
  },
  createButton: {
    backgroundColor: colors.primary,
    padding: 16,
    borderRadius: 12,
    alignItems: 'center',
    marginBottom: 32,
  },
  createButtonDisabled: {
    backgroundColor: '#9CA3AF',
  },
  createButtonText: {
    fontSize: 16,
    fontWeight: 'bold',
    color: '#fff',
  },
  deleteButton: {
    flexDirection: 'row',
    backgroundColor: '#FEE2E2',
    padding: 16,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 32,
    gap: 8,
  },
  deleteButtonDisabled: {
    backgroundColor: '#F3F4F6',
  },
  deleteButtonText: {
    fontSize: 16,
    fontWeight: 'bold',
    color: '#EF4444',
  },
  disabledContainer: {
    opacity: 0.6,
  },
  disabledInput: {
    backgroundColor: '#F9FAFB',
    opacity: 0.7,
  },
  countrySelector: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    backgroundColor: '#fff',
    borderRadius: 8,
    borderWidth: 1,
    borderColor: '#E5E7EB',
    paddingHorizontal: 12,
    minHeight: 48,
  },
  countryDisplay: {
    flexDirection: 'row',
    alignItems: 'center',
    flex: 1,
  },
  countryFlag: {
    marginRight: 12,
  },
  countryName: {
    fontSize: 16,
    color: '#1F2937',
    flex: 1,
  },
  modalContainer: {
    flex: 1,
    backgroundColor: '#fff',
  },
  modalHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingTop: Platform.OS === 'ios' ? 50 : 20,
    paddingBottom: 16,
    borderBottomWidth: 1,
    borderBottomColor: '#E5E7EB',
  },
  modalTitle: {
    fontSize: 18,
    fontWeight: 'bold',
    color: '#1F2937',
  },
  countryItem: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderBottomColor: '#F3F4F6',
  },
  countryItemSelected: {
    backgroundColor: colors.primaryLight,
  },
  countryItemName: {
    fontSize: 16,
    color: '#1F2937',
    flex: 1,
    marginLeft: 12,
  },
  countryCode: {
    fontSize: 14,
    color: '#6B7280',
    marginRight: 8,
  },
});
