import React, { useState } from 'react';
import { SafeAreaView, ScrollView, StatusBar, View } from 'react-native';
import { Text } from '../components/common/AppText';
import Icon from 'react-native-vector-icons/Feather';
import { RouteProp, useNavigation, useRoute } from '@react-navigation/native';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';

import { MainStackParamList } from '../types/navigation';
import { colors } from '../config/theme';
import { RampActionBar } from '../components/ramps/RampActionBar';
import { RampHero } from '../components/ramps/RampHero';
import { RampReveal } from '../components/ramps/RampReveal';
import { RampStepHeader } from '../components/ramps/RampStepHeader';
import { rampFlowStyles as styles } from '../components/ramps/rampFlowStyles';
import { getDiditErrorMessage, getDiditResultSessionId, openDiditSessionUrl, startDiditVerification } from '../services/diditService';
import {
  createAdditionalDocumentBrowserSession,
  createAdditionalDocumentSession,
  syncAdditionalDocument,
} from '../services/localMoney';
import { verificationReport } from '../services/verificationReport';
import { useStayedOnScreen } from '../hooks/useStayedOnScreen';

type Nav = NativeStackNavigationProp<MainStackParamList, 'AdditionalDocument'>;
type Route = RouteProp<MainStackParamList, 'AdditionalDocument'>;

// Another identity document of the same person, from any country. It adds to
// the ones already verified and replaces none: each document opens what its
// own country's rails accept (Recargar/Retirar take a document issued by the
// order's country; a passport only where the rail takes one), so a
// Venezuelan cédula and a Colombian one can both be useful.
function acceptedDocument(idCountry: string, types: string[]): string {
  if (idCountry === 'ARG') {
    return 'DNI o pasaporte argentino';
  }
  if (types.length === 1 && types[0] === 'P') {
    return 'Pasaporte vigente de cualquier país';
  }
  if (types.includes('DL')) {
    return 'Documento de identidad o pasaporte de cualquier país, o licencia de conducir de EE. UU. o Canadá';
  }
  return 'Documento de identidad o pasaporte, de cualquier país';
}

type Result = { variant: 'success' | 'info' | 'error'; message: string } | null;

export default function AdditionalDocumentScreen() {
  const navigation = useNavigation<Nav>();
  const params = useRoute<Route>().params || {};
  const idCountry = params.idCountry || '';
  const documentTypes = params.documentTypes?.length ? params.documentTypes : ['P'];
  const watchScreen = useStayedOnScreen(navigation);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result>(null);
  const [done, setDone] = useState(false);

  const title = idCountry === 'ARG'
    ? 'Verifica tu DNI argentino'
    : documentTypes.length === 1 && documentTypes[0] === 'P' ? 'Verifica tu pasaporte' : 'Verifica otro documento';

  const verify = async () => {
    const stayed = watchScreen();
    setBusy(true);
    setResult(null);
    const report = verificationReport();
    try {
      const session = await createAdditionalDocumentSession(idCountry, documentTypes);
      // Left while the session was being created (even if back by now): never
      // open Didit over another screen, nor unasked after a return.
      if (!stayed()) {
        report.end('failed');
        return;
      }
      const sdk = await startDiditVerification(session.sessionToken, report.launched);
      if (sdk?.type === 'cancelled') {
        report.end('cancelled');
        setResult({ variant: 'info', message: 'Cancelaste la verificación. Puedes retomarla cuando quieras.' });
        return;
      }
      if (sdk?.type === 'failed') {
        throw new Error(getDiditErrorMessage(sdk) || 'No se pudo completar la verificación.');
      }
      report.end('completed');
      const outcome = await syncAdditionalDocument(getDiditResultSessionId(sdk, session.sessionId) || session.sessionId);
      if (outcome.status === 'verified') {
        setDone(true);
        setResult({ variant: 'success', message: 'Listo: tu documento quedó verificado.' });
      } else if (outcome.status === 'rejected') {
        setResult({ variant: 'error', message: outcome.detail || 'No pudimos verificar este documento.' });
      } else {
        setResult({ variant: 'info', message: 'Estamos revisando tu documento. Te avisaremos apenas termine.' });
      }
    } catch (error: any) {
      report.end('failed');
      setResult({ variant: 'error', message: error?.message || 'No se pudo completar la verificación.' });
    } finally {
      setBusy(false);
    }
  };

  // For devices where the in-app camera stays black: the same document on
  // Didit's page. Didit's redirect back lands on Verificación, which syncs it.
  const verifyInBrowser = async () => {
    if (busy) return;
    const stayed = watchScreen();
    setBusy(true);
    setResult(null);
    try {
      const session = await createAdditionalDocumentBrowserSession(idCountry, documentTypes);
      if (!stayed()) return;
      await openDiditSessionUrl(session.sessionUrl, 'No se recibió un enlace seguro para verificarte en el navegador.');
      setResult({ variant: 'info', message: 'Termina la verificación en tu navegador. Al terminar, verás el resultado en Verificación.' });
    } catch (error: any) {
      // The server's own message, never a raw GraphQL or transport error
      // (a server without `inBrowser` answers HTTP 400).
      const own = error?.graphQLErrors?.length || error?.networkError ? null : error?.message;
      setResult({ variant: 'error', message: own || 'No se pudo abrir la verificación en el navegador.' });
    } finally {
      setBusy(false);
    }
  };

  const rows: [string, string, string][] = [
    ['file-text', 'Documento aceptado', acceptedDocument(idCountry, documentTypes)],
    ['user-check', 'Tus mismos datos', 'El nombre y la fecha de nacimiento deben coincidir con tu verificación actual.'],
    ['shield', 'Tus documentos verificados siguen igual', 'Este se suma: cada documento sirve en su propio país.'],
    ['clock', 'Unos 2 minutos', 'Una foto del documento y una selfie.'],
  ];

  return (
    <SafeAreaView style={styles.container}>
      <StatusBar barStyle="light-content" backgroundColor={colors.heroFieldDark} />
      <ScrollView contentContainerStyle={styles.content} showsVerticalScrollIndicator={false}>
        <RampReveal delay={0}>
          <RampHero
            eyebrow="Otro documento"
            title={title}
            subtitle={params.reason
              || 'Algunas transferencias locales aceptan un documento distinto al que ya verificaste.'}
            onBack={() => navigation.goBack()}
          />
        </RampReveal>
        <RampReveal delay={80}>
          <View style={styles.section}>
            <RampStepHeader number={1} title="Qué necesitas" accentColor={colors.primaryDark}
              accentBackground={colors.primaryLight} titleColor={colors.dark} />
            <View style={styles.inputCard}>
              {rows.map(([icon, heading, body]) => (
                <View key={heading} style={[styles.reviewRow, { alignItems: 'center' }]}>
                  <View style={styles.methodIcon}>
                    <Icon name={icon} size={18} color={colors.primary} />
                  </View>
                  <View style={styles.methodCopy}>
                    <Text style={styles.methodTitle}>{heading}</Text>
                    <Text style={styles.methodText}>{body}</Text>
                  </View>
                </View>
              ))}
            </View>
            {result ? (
              <View style={result.variant === 'error' ? styles.warningCard : [styles.disclaimerPill, { marginTop: 14 }]}>
                <Icon name={result.variant === 'success' ? 'check-circle' : result.variant === 'error' ? 'alert-triangle' : 'info'}
                  size={16} color={result.variant === 'error' ? colors.warning.icon : colors.primaryDark} />
                <Text style={result.variant === 'error' ? [styles.warningText, { flex: 1, marginTop: 0 }] : styles.quoteNote}>
                  {result.message}
                </Text>
              </View>
            ) : null}
          </View>
        </RampReveal>
        <RampActionBar
          primaryLabel={done ? 'Continuar' : 'Verificar con Didit'}
          onPrimaryPress={done ? () => navigation.goBack() : verify}
          primaryLoading={busy}
          primaryIconName={done ? 'chevron-right' : 'shield'}
          secondaryLabel={done ? undefined : '¿La cámara no se abre? Verifícate en el navegador'}
          onSecondaryPress={done ? undefined : verifyInBrowser}
        />
      </ScrollView>
    </SafeAreaView>
  );
}
