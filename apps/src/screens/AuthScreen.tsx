import {useAppLanguage} from '../i18n/useAppLanguage';
import React, {useEffect, useState} from 'react';
import {
  View,
  StyleSheet,
  TouchableOpacity,
  useWindowDimensions,
  Alert,
  ScrollView,
  StatusBar,
} from 'react-native';
import {Text} from '../components/common/AppText';
import LoadingOverlay from '../components/LoadingOverlay';
import {BackupConsentModal} from '../components/BackupConsentModal';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {useIsFocused} from '@react-navigation/native';
import {LoginPreview} from './LoginPreview';
import {appleAuth} from '@invertase/react-native-apple-authentication';
import authService, {AccountDeactivatedError} from '../services/authService';
import GoogleLogo from '../assets/svg/GoogleLogo.svg';
import AppleLogo from '../assets/svg/AppleLogo.svg';
import {useNavigation} from '@react-navigation/native';
import {NativeStackNavigationProp} from '@react-navigation/native-stack';
import {AuthStackParamList} from '../types/navigation';
import {useAuth} from '../contexts/AuthContext';

import Svg, {Defs, Stop, LinearGradient as SvgLinearGradient, Rect, Circle} from 'react-native-svg';
import {colors} from '../config/theme';

type NavigationProp = NativeStackNavigationProp<AuthStackParamList, 'Login'>;

export const AuthScreen = () => {
  const navigation = useNavigation<NavigationProp>();
  const {handleSuccessfulLogin} = useAuth();
  const [isLoading, setIsLoading] = useState(false);
  const [loadingMessage, setLoadingMessage] = useState('');
  const [showBackupModal, setShowBackupModal] = useState(false);
  const br = useAppLanguage() === 'pt';
  const insets = useSafeAreaInsets();
  const focused = useIsFocused();
  const {height, width, fontScale} = useWindowDimensions();
  const room = height - insets.top - insets.bottom;
  const compact = room < 735 || width < 375 || fontScale > 1.1;
  const scrollAll = room < 460 || fontScale > 1.4;

  // Initialize auth service when component mounts
  useEffect(() => {
    const initializeAuthService = async () => {
      try {
        await authService.initialize();
      } catch (error) {}
    };

    initializeAuthService();
  }, []);

  // Google Sign-In Flow
  // 1. Triggered by button
  const handleGoogleSignInPress = () => {
    // Show Backup Modal for ALL platforms (iOS & Android)
    // allowing users to opt-in to Drive Roaming across ecosystems.
    setShowBackupModal(true);
  };

  // 2. Confirmed or Cancelled from Modal (or called directly on iOS)
  const proceedWithGoogleSignIn = async (enableDrive: boolean) => {
    setShowBackupModal(false);
    try {
      // Don't show loading during Google modal
      const result = await authService.signInWithGoogle((message) => {
        // Only show loading AFTER Google sign-in completes
        if (!isLoading && message) {
          setIsLoading(true);
        }
        setLoadingMessage(message);
      }, enableDrive); // Pass preference to service

      // Ensure loading is shown if not already
      if (!isLoading) {
        setIsLoading(true);
        setLoadingMessage('¡Casi listo! Finalizando configuración...');
      }

      await handleSuccessfulLogin(
        result.walletData?.isPhoneVerified || false,
        result.requiresBackupCompletion || false,
      );
    } catch (error) {
      if (error instanceof AccountDeactivatedError) {
        Alert.alert('Cuenta desactivada', error.message);
      } else {
        const fallbackMessage =
          (error as Error)?.message || 'No pudimos iniciar sesión. Intenta nuevamente en unos minutos.';
        Alert.alert('Error al iniciar sesión', fallbackMessage);
      }
      setIsLoading(false);
    }
  };

  const handleAppleSignIn = async () => {
    try {
      // Don't show loading during Apple modal
      const result = await authService.signInWithApple((message) => {
        // Only show loading AFTER Apple sign-in completes
        if (!isLoading && message) {
          setIsLoading(true);
        }
        setLoadingMessage(message);
      });

      // Ensure loading is shown if not already
      if (!isLoading) {
        setIsLoading(true);
        setLoadingMessage('¡Casi listo! Finalizando configuración...');
      }

      await handleSuccessfulLogin(result.walletData?.isPhoneVerified || false);
    } catch (error) {
      if (error instanceof AccountDeactivatedError) {
        Alert.alert('Cuenta desactivada', error.message);
      } else {
        const fallbackMessage =
          (error as Error)?.message || 'No pudimos iniciar sesión. Intenta nuevamente en unos minutos.';
        Alert.alert('Error al iniciar sesión', fallbackMessage);
      }
      setIsLoading(false);
    }
  };

  const handleLegalDocumentPress = (docType: 'terms' | 'privacy') => {
    try {
      navigation.navigate('LegalDocument', {docType});
    } catch (e) {}
  };

  const actions = (
    <View style={[styles.sheet, {paddingBottom: Math.max(12, insets.bottom)}]}>
      <View style={styles.buttonGroup}>
        <TouchableOpacity
          style={styles.googleButton}
          onPress={handleGoogleSignInPress}
          accessibilityRole="button"
          accessibilityLabel={br ? 'Continuar com Google' : 'Continuar con Google'}
        >
          <GoogleLogo width={24} height={24} style={{marginRight: 8}} />
          <Text style={styles.googleButtonText}>
            {br ? 'Continuar com Google' : 'Continuar con Google'}
          </Text>
        </TouchableOpacity>
        {appleAuth.isSupported && (
          <TouchableOpacity
            style={styles.appleButton}
            onPress={handleAppleSignIn}
            accessibilityRole="button"
            accessibilityLabel={br ? 'Continuar com Apple' : 'Continuar con Apple'}
          >
            <AppleLogo width={24} height={24} style={{marginRight: 8}} fill="#fff" />
            <Text style={styles.appleButtonText}>
              {br ? 'Continuar com Apple' : 'Continuar con Apple'}
            </Text>
          </TouchableOpacity>
        )}
      </View>
      <View style={styles.termsWrapper}>
        <Text style={styles.termsText}>
          {br ? 'Ao continuar, você aceita' : 'Al continuar, aceptas'}
        </Text>
        <Text style={styles.termsLinks}>
          <Text style={styles.termsLink} onPress={() => handleLegalDocumentPress('terms')}>
            {br ? 'Termos de Serviço' : 'Términos de Servicio'}
          </Text>
          <Text style={{color: colors.text.secondary, fontWeight: 'normal'}}>{br ? ' e ' : ' y '}</Text>
          <Text style={styles.termsLink} onPress={() => handleLegalDocumentPress('privacy')}>
            {br ? 'Política de Privacidade' : 'Política de Privacidad'}
          </Text>
        </Text>
      </View>
    </View>
  );
  return (
    <View style={[styles.container, {paddingLeft: insets.left, paddingRight: insets.right}]}>
      <StatusBar barStyle="dark-content" backgroundColor={colors.heroField} />
      <Svg style={StyleSheet.absoluteFill} width="100%" height="100%">
        <Defs>
          <SvgLinearGradient id="field" x1="0" y1="0" x2="1" y2="1">
            <Stop offset="0" stopColor={colors.heroField} />
            <Stop offset="1" stopColor={colors.heroFieldDark} />
          </SvgLinearGradient>
        </Defs>
        <Rect width="100%" height="100%" fill="url(#field)" />
        {/* Coin ring: money made geometric. Cropped top-right. */}
        <Circle
          cx="92%"
          cy="6%"
          r="150"
          stroke={colors.white}
          strokeWidth="34"
          strokeOpacity="0.10"
          fill="none"
        />
        <Circle
          cx="-4%"
          cy="102%"
          r="110"
          stroke={colors.white}
          strokeWidth="26"
          strokeOpacity="0.07"
          fill="none"
        />
      </Svg>
      <ScrollView
        style={{flex: 1}}
        contentContainerStyle={{flexGrow: 1}}
        showsVerticalScrollIndicator={false}
      >
        <View style={[styles.brandField, {paddingTop: insets.top + 10}]}>
          <LoginPreview br={br} compact={compact} active={focused && !isLoading && !showBackupModal} />
        </View>
        {scrollAll && actions}
      </ScrollView>
      {!scrollAll && actions}
      <LoadingOverlay visible={isLoading} message={loadingMessage} />

      <BackupConsentModal
        visible={showBackupModal}
        onContinue={() => proceedWithGoogleSignIn(true)} // Drive Enabled
        onCancel={() => proceedWithGoogleSignIn(false)} // Drive Disabled (Local Only)
      />
    </View>
  );
};

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.primaryDark,
  },
  brandField: {flexGrow: 1, justifyContent: 'center', paddingBottom: 16},
  sheet: {
    backgroundColor: colors.background,
    borderTopLeftRadius: 28,
    borderTopRightRadius: 28,
    paddingHorizontal: 20,
    paddingTop: 18,
    alignItems: 'center',
  },
  buttonGroup: {
    width: '100%',
    maxWidth: 440,
  },
  googleButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: colors.background,
    borderWidth: 1,
    borderColor: colors.primaryLight,
    borderRadius: 16,
    paddingVertical: 15,
    paddingHorizontal: 16,
    marginBottom: appleAuth.isSupported ? 10 : 0,
    shadowColor: colors.primaryDark,
    shadowOffset: {width: 0, height: 4},
    shadowOpacity: 0.08,
    shadowRadius: 12,
    elevation: 2,
  },
  googleButtonText: {
    flexShrink: 1,
    color: colors.dark,
    fontWeight: '500',
    fontSize: 16,
    marginLeft: 8,
  },
  // Apple HIG: standard black style on light surfaces.
  appleButton: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: '#000000',
    borderRadius: 16,
    paddingVertical: 15,
    paddingHorizontal: 16,
    marginBottom: 0,
    shadowColor: colors.dark,
    shadowOffset: {width: 0, height: 4},
    shadowOpacity: 0.12,
    shadowRadius: 12,
    elevation: 2,
  },
  appleButtonText: {
    flexShrink: 1,
    color: '#FFFFFF',
    fontWeight: '500',
    fontSize: 16,
    marginLeft: 8,
  },
  termsWrapper: {
    marginTop: 14,
    alignItems: 'center',
  },
  termsText: {
    color: colors.text.secondary,
    fontSize: 14,
    marginBottom: 4,
  },
  termsLinks: {
    fontSize: 14,
    textAlign: 'center',
  },
  termsLink: {
    color: colors.flowIn.textSmall,
    fontWeight: '500',
  },
});
