// The person's own WhatsApp: consent, the pairing code, what matters, and replies they approve one by one.
// Every message leaves only from "Enviar" on a card that shows the exact text and where it goes.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ActivityIndicator, Alert, Animated, AppState, KeyboardAvoidingView, Modal, Platform, Pressable, ScrollView, StyleSheet, View,
} from 'react-native';
import { useApolloClient, type DocumentNode } from '@apollo/client';
import Clipboard from '@react-native-clipboard/clipboard';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import Svg, { Circle, Defs, LinearGradient as SvgLinearGradient, Rect, Stop } from 'react-native-svg';
import Icon from 'react-native-vector-icons/Feather';

import AssistantMascot from '../AssistantMascot';
import WhatsAppLogo from '../../assets/svg/WhatsApp.svg';

import { Text, TextInput } from '../../components/common/AppText';
import { getLanguage, subscribeLanguage } from '../../i18n/language';
import { colors } from '../../config/theme';
import { AnalyticsService } from '../../services/analyticsService';
import { openWhatsApp } from './openWhatsApp';
import { PairingSteps } from './PairingSteps';
import { ACCEPT_WHATSAPP_CONSENT, REFRESH_WHATSAPP, START_WHATSAPP_LINK, UNLINK_WHATSAPP, WHATSAPP_CONSENT_VERSION } from './api';
import {
  CONSENT_DATA, CONSENT_POINTS, checkedAgo, codeForCopy, consentText, validPhone,
} from './rules';
import { forgetWhatsAppSession, whatsAppSession } from './session';
import { useWhatsApp } from './useWhatsApp';
import { CountryFlag } from '../../components/CountryFlag';
import { RampCountryPicker } from '../../components/ramps/RampCountryPicker';
import { internationalPhone, splitPhone } from '../../components/ramps/RampPhoneField';
import type { Country } from '../../utils/countries';


const FAILED = 'No pude completar eso con tu WhatsApp. Inténtalo de nuevo.';
const NOT_OPENED = 'No pude abrir WhatsApp desde aquí. Ábrelo tú y sigue los pasos de abajo.';

type Props = { userId: string; onClose: () => void };

export default function WhatsAppSheet({ userId, onClose }: Props) {
  const client = useApolloClient();
  const { link, refetch } = useWhatsApp(userId, 'network-only', true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  // Kept outside: the app lock remounts this while they look for WhatsApp's code screen.
  const [copied, setCopied] = useState<string | null>(() => whatsAppSession(userId).copiedCode);
  const [details, setDetails] = useState(false);
  // Typed by the person (sign-up proves no phone): a country, then the number. The last linked number (or the
  // account's) only fills it in to start with.
  const suggested = link?.suggestedPhone ?? '';
  const start = useMemo(() => (suggested ? splitPhone(suggested) : { country: undefined, number: '' }), [suggested]);
  const [typed, setTyped] = useState<{ country?: Country; number: string } | null>(null);
  const [picking, setPicking] = useState(false);
  const country = (typed ?? start).country;
  const number = (typed ?? start).number;
  const shownPhone = internationalPhone(country, number);
  const typeNumber = (value: string) => {
    // A pasted or autofilled "+58 414…" carries its own country: the chip follows it.
    setTyped(value.trim().startsWith('+') && value.replace(/\D/g, '').length > 6
      ? splitPhone(`+${value.replace(/\D/g, '')}`, country ? String(country[2]) : null)
      : { country, number: value });
  };
  const open = useRef(true);
  useEffect(() => () => {
    open.current = false;
  }, []);
  // Where people stop on the way to a link: the screen opened, the code copied, WhatsApp opened from here.
  // Only the step is sent; the server records the rest (code asked, linked, cancelled, expired).
  const track = useCallback((stage: 'start_tapped' | 'returned' | 'code_visible' | 'sheet_opened' | 'code_copied' | 'whatsapp_opened' | 'open_failed' | 'code_rotated' | 'retry_timeout') => {
    AnalyticsService.logFunnelEvent('whatsapp_link_funnel', { stage }).catch(() => undefined);
  }, []);
  // Once per opening, and only on the way to a link: someone already linked opened it to manage theirs.
  const counted = useRef(false);
  const linkState = link?.state;
  useEffect(() => {
    if (!linkState || counted.current) {
      return;
    }
    counted.current = true;  // decided on the first state seen: unlinking in here is not a new opening
    if (linkState !== 'linked') {
      track('sheet_opened');
    }
  }, [linkState, track]);

  const run = useCallback(async (mutation: DocumentNode, field: string, variables?: Record<string, unknown>,
    onRefused?: (code: string) => void, timeoutMs?: number) => {
    setBusy(true);
    setMessage(null);
    // A mutation has no timeout of its own on the phone: one that must settle is given up on after timeoutMs.
    const abort = timeoutMs ? new AbortController() : null;
    const timer = abort ? setTimeout(() => abort.abort(), timeoutMs) : null;
    try {
      const { data } = await client.mutate<any>({
        mutation, variables, fetchPolicy: 'no-cache', context: abort ? { fetchOptions: { signal: abort.signal } } : undefined,
      });
      const result = data?.[field];
      if (result && !result.success && result.errorCode !== 'busy') {
        onRefused?.(String(result.errorCode || ''));  // a real answer, not "already on its way"
      }
      if (!result?.success && open.current) {
        setMessage(result?.error || FAILED);
      }
      return result?.success ? result : null;
    } catch {
      if (open.current) {
        setMessage(FAILED);
      }
      return null;
    } finally {
      if (timer) {
        clearTimeout(timer);
      }
      if (open.current) {
        setBusy(false);
      }
      refetch().catch(() => undefined);
    }
  }, [client, refetch]);

  const [returned, setReturned] = useState(false);
  const [openFailed, setOpenFailed] = useState(false);
  // Back from WhatsApp: the code may have changed meanwhile, and the poll slept with the app.
  const pairing = link?.state === 'pairing';
  useEffect(() => {
    if (!pairing) {
      setReturned(false);
      setOpenFailed(false);
      return undefined;
    }
    const back = AppState.addEventListener('change', (next) => {
      if (next === 'active') {
        setTick(Date.now());
        setReturned(true);
        track('returned');
        refetch().catch(() => undefined);
      }
    });
    return () => back.remove();
  }, [pairing, refetch, track]);
  const [tick, setTick] = useState(Date.now());
  const deadline = link?.pairingUntil ? Date.parse(link.pairingUntil) : NaN;
  const remaining = Number.isFinite(deadline) ? Math.max(0, Math.ceil((deadline - tick) / 1000)) : null;
  const shown = useRef<string | null>(null);
  useEffect(() => {
    if (!pairing) { shown.current = null; return; }
    if (link?.code && !(deadline <= Date.now()) && shown.current !== link.code) {
      shown.current = link.code;
      track('code_visible');
    }
    setTick(Date.now());
    const timer = setInterval(() => setTick(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [pairing, link?.code, deadline, track]);

  // Opening asks for a fresh read of the chat list (the server decides if it is due).
  const changed = useRef<string | null>(null);
  useEffect(() => {
    if (pairing && copied && link?.code && link.code !== copied && changed.current !== link.code) {
      changed.current = link.code;
      track('code_rotated');
    }
  }, [pairing, copied, link?.code, track]);
  const linked = link?.state === 'linked';
  useEffect(() => {
    if (linked) {
      client.mutate({ mutation: REFRESH_WHATSAPP, fetchPolicy: 'no-cache' }).catch(() => undefined);
    }
  }, [linked, client]);

  const unlinkNow = async () => {
    if (await run(UNLINK_WHATSAPP, 'unlinkWhatsApp')) {
      forgetWhatsAppSession(userId);  // nothing of this WhatsApp is carried into a next one
    }
  };
  const startLink = () => void run(START_WHATSAPP_LINK, 'startWhatsAppLink', {
    phone: shownPhone, consentVersion: WHATSAPP_CONSENT_VERSION,
    // The picked country tells +1 countries apart: the server routes the link through that country.
    country: country ? String(country[2]) : null,
  });
  const unlink = () => {
    Alert.alert(
      '¿Desvincular tu WhatsApp?',
      'Cerramos la sesión de Confío en tu WhatsApp y borramos lo que guardamos de él.',
      [
        { text: 'Cancelar', style: 'cancel' },
        { text: 'Desvincular', style: 'destructive', onPress: () => void unlinkNow() },
      ],
    );
  };
  const outdatedApp = !!link && link.consentVersion > WHATSAPP_CONSENT_VERSION;
  // The number is asked only to link (not while reviewing a change of what we do).
  const linking = !!link && link.state !== 'pairing' && link.state !== 'linked';
  const phoneReady = validPhone(shownPhone);

  // What anyone reads before linking: three points and what is read, then the number.
  const consent = () => (outdatedApp ? (
    <Text style={styles.text}>Actualiza la app para ver lo que cambió y seguir usando WhatsApp en Confío.</Text>
  ) : (
    <>
      <View style={styles.list}>
        {CONSENT_POINTS.map((point, index) => (
          <View key={point.text} style={[styles.listRow, index > 0 && styles.listDivider]}>
            <View style={styles.tile}>
              <Icon name={point.icon} size={18} color={colors.successText} />
            </View>
            <Text style={styles.listText}>{point.text}</Text>
          </View>
        ))}
      </View>
      {linking ? (
        <View style={styles.field}>
          <Text style={styles.fieldLabel}>Tu número de WhatsApp</Text>
          <View style={styles.phoneRow}>
            <Pressable
              style={[styles.countryChip, !country && styles.countryChipEmpty]}
              onPress={() => setPicking(true)}
              accessibilityRole="button"
              accessibilityLabel={country ? `País ${country[0]}, código ${country[1]}. Cambiar` : 'Elegir país'}
            >
              {country ? <CountryFlag iso={String(country[2])} size={22} /> : <Icon name="globe" size={18} color={colors.successText} />}
              <Text style={styles.countryCode}>{country ? String(country[1]) : 'País'}</Text>
              <Icon name="chevron-down" size={14} color={colors.successText} />
            </Pressable>
            <View style={[styles.phoneBox, phoneReady && styles.phoneBoxReady]}>
              <TextInput
                style={styles.phone}
                value={number}
                onChangeText={typeNumber}
                placeholder="Número"
                placeholderTextColor={colors.muted}
                keyboardType="phone-pad"
                autoComplete="tel"
                textContentType="telephoneNumber"
                maxLength={18}
                accessibilityLabel="Tu número de WhatsApp, con el código de país"
              />
              {phoneReady ? <Icon name="check-circle" size={20} color={colors.successText} /> : null}
            </View>
          </View>
          <Text style={styles.hint}>
            {!country ? 'Elige el país de tu número de WhatsApp.' : phoneReady ? `Vincularemos ${shownPhone}` : 'El número sin el código de país.'}
          </Text>
          <RampCountryPicker
            visible={picking}
            selected={country ? String(country[2]) : null}
            title="País de tu WhatsApp"
            showCallingCode
            onPick={(picked) => setTyped({ country: picked, number })}
            onClose={() => setPicking(false)}
          />
        </View>
      ) : null}
      <View style={styles.notes}>
        <View style={styles.note}>
          <Icon name="lock" size={15} color={colors.gray600} />
          <Text style={styles.noteText}>{CONSENT_DATA}</Text>
        </View>
      </View>
      <Pressable
        style={styles.more}
        onPress={() => setDetails(!details)}
        accessibilityRole="button"
        accessibilityState={{ expanded: details }}
      >
        <Text style={styles.moreText}>{details ? 'Ocultar detalles' : 'Cómo funciona'}</Text>
        <Icon name={details ? 'chevron-up' : 'chevron-down'} size={16} color={colors.successText} />
      </Pressable>
      {details ? (
        <View style={styles.details}>
          {consentText().map((line, index) => (
            <View key={line} style={styles.detailRow}>
              <Text style={styles.detailNumber}>{index + 1}</Text>
              <Text style={styles.detail}>{line}</Text>
            </View>
          ))}
        </View>
      ) : null}
    </>
  ));

  let hero: Hero = { title: 'WhatsApp', chip: null };
  let content: React.ReactNode = <ActivityIndicator color={colors.successText} style={styles.loading} />;
  let footer: React.ReactNode = null;
  if (link) {
    if (link.state === 'pairing') {
      const code = remaining === 0 ? null : link.code;
      const copy = () => {
        if (deadline <= Date.now()) {
          setTick(Date.now());
          void refetch().catch(() => undefined);
          return false;
        }
        if (code) {
          Clipboard.setString(codeForCopy(code));
          whatsAppSession(userId).copiedCode = code;
          setCopied(code);  // a new code shows "Copiar" again
          track('code_copied');
          return true;
        }
        return false;
      };
      const copyAndOpen = async (business: boolean) => {
        if (!copy()) return;
        const opened = await openWhatsApp(business);
        track(opened ? 'whatsapp_opened' : 'open_failed');
        if (open.current) {
          setOpenFailed(!opened);
          setMessage(opened ? null : business
            ? 'Código copiado. Abre WhatsApp Business manualmente y sigue los pasos de abajo.'
            : NOT_OPENED);
        }
      };
      hero = { title: code ? 'Escribe el código en WhatsApp' : 'Pidiendo tu código', chip: 'Paso 2 de 2' };
      if (remaining === 0) hero = {title: 'Sesión vencida', chip: 'Paso 2 de 2'};
      content = remaining === 0 ? (
        <>
          <Text style={styles.text}>La sesión terminó. Verificando la conexión… Si no se vinculó, pide otro código.</Text>
          <Pill label="Comprobar conexión" icon="refresh-cw" onPress={() => void refetch().catch(() => setMessage('Sin conexión. Intenta de nuevo.'))} />
        </>
      ) : code ? (
        <>
          {(returned || openFailed) && (
            <View style={styles.changed} accessibilityLiveRegion="polite">
              <Icon name="smartphone" size={18} color={colors.primaryDeep} />
              <Text style={styles.changedText}>{openFailed ? 'Abre WhatsApp manualmente.' : '¿Volviste sin vincular?'}
                {'\n'}{Platform.OS === 'ios' ? 'Configuración' : 'Menú ⋮'} → Dispositivos vinculados → Vincular un dispositivo.
                {'\n'}Debajo del QR, toca «Vincular con el número de teléfono». Ingresa el código actual allí. Nunca lo pegues en un chat.
              </Text>
            </View>
          )}
          <View style={styles.codeCard}>
            <Text style={styles.codeLabel}>Tu código</Text>
            <View
              style={styles.cells}
              accessible
              accessibilityLabel={`Código ${codeForCopy(code).split('').join(' ')}`}
            >
              {codeForCopy(code).split('').map((char, index) => (
                <React.Fragment key={`${index}-${char}`}>
                  {index === 4 ? <Text style={styles.dash} maxFontSizeMultiplier={1.1}>-</Text> : null}
                  <View style={styles.cell}><Text style={styles.cellText} numberOfLines={1} adjustsFontSizeToFit maxFontSizeMultiplier={1.3}>{char}</Text></View>
                </React.Fragment>
              ))}
            </View>
            {copied && copied !== code ? (
              <View style={styles.changed} accessibilityLiveRegion="polite">
                <Icon name="refresh-cw" size={16} color={colors.primaryDeep} />
                <Text style={styles.changedText}>El código cambió. El que copiaste ya no sirve: usa este.</Text>
              </View>
            ) : returned || openFailed ? null : copied === code ? (
              <View style={styles.changed} accessibilityLiveRegion="polite">
                <Icon name="check-circle" size={16} color={colors.primaryDeep} />
                <Text style={styles.changedText}>Código copiado. En WhatsApp toca «Ingresa el código». Si ves la cámara, busca «Vincular con el número de teléfono» debajo. Nunca lo pegues en un chat.</Text>
              </View>
            ) : <Text style={styles.codeNote}>Cambia cada dos o tres minutos. Usa siempre el que ves aquí.</Text>}
            {/* One under the other: side by side the first label does not fit a small phone. */}
            <View style={styles.row}>
              <Pill
                label="Copiar y abrir WhatsApp"
                icon="external-link"
                filled
                onPress={() => void copyAndOpen(false)}
              />
            </View>
            {Platform.OS === 'android' ? (
              <View style={styles.row}>
                <Pill label="Copiar y abrir Business" icon="external-link" onPress={() => void copyAndOpen(true)} />
              </View>
            ) : (
              <Text style={styles.hint}>¿Usas WhatsApp Business? Copia el código y abre WhatsApp Business manualmente.</Text>
            )}
            <View style={styles.row}>
              <Pill
                label={copied === code ? 'Copiado' : 'Solo copiar'}
                icon={copied === code ? 'check' : 'copy'}
                onPress={copy}
              />
            </View>
          </View>
          {!returned && !openFailed && <PairingSteps />}
          <View style={styles.waiting}>
            <Pulse />
            <Text style={styles.waitingText}>Esperando que lo escribas en WhatsApp.</Text>
          </View>
        </>
      ) : (
        <View style={styles.preparing}>
          <ActivityIndicator size="large" color={colors.successText} />
          <Text style={styles.emptyTitle}>Abriendo WhatsApp para ti</Text>
          <Text style={styles.text}>Tarda unos 30 segundos.</Text>
        </View>
      );
      footer = <Secondary label="Cancelar" onPress={() => void unlinkNow()} disabled={busy} />;
    } else if (link.state === 'linked' && link.consentOutdated) {
      hero = { title: 'Revisa lo que cambió', chip: 'En pausa' };
      content = consent();
      footer = outdatedApp ? null : (
        <Action label="Aceptar y seguir" onPress={() => void run(ACCEPT_WHATSAPP_CONSENT, 'acceptWhatsAppConsent', {
          consentVersion: WHATSAPP_CONSENT_VERSION,
        })} disabled={busy} />
      );
    } else if (link.state === 'linked') {
      const checked = checkedAgo(link.lastSyncAt, Date.now());
      hero = { title: 'WhatsApp vinculado', chip: link.phoneHint ? `Activo · terminado en ${link.phoneHint}` : 'Activo', live: true };
      // What arrives is told in the Confío IA conversation, and answered there (whatsapp_link/chat.py): this screen
      // only manages the link.
      content = (
        <>
          <View style={styles.list}>
            {LINKED_POINTS.map((point, index) => (
              <View key={point.text} style={[styles.listRow, index > 0 && styles.listDivider]}>
                <View style={styles.tile}>
                  <Icon name={point.icon} size={18} color={colors.successText} />
                </View>
                <Text style={styles.listText}>{point.text}</Text>
              </View>
            ))}
          </View>
          {checked ? <Text style={styles.checked}>{checked}</Text> : null}
          <Pressable style={styles.unlink} onPress={unlink} disabled={busy} accessibilityRole="button" accessibilityLabel="Desvincular WhatsApp">
            <Icon name="link-2" size={15} color={colors.error.icon} />
            <Text style={styles.unlinkText}>Desvincular WhatsApp</Text>
          </Pressable>
        </>
      );
      footer = <Action label="Ir a mi conversación" onPress={onClose} />;
    } else {
      const again = link.state !== 'none';
      hero = {
        title: link.reason === 'timeout' ? 'Retoma la conexión' : link.state === 'gone' ? 'Vincúlalo otra vez' : 'Tu WhatsApp, en Confío',
        chip: 'Paso 1 de 2',
      };
      content = (
        <>
          {link.reason === 'timeout' ? (
            <View style={styles.recovery}>
              <Text style={styles.retryTitle}>{copied ? 'El código que copiaste ya venció.' : 'El código venció.'}</Text>
              <Text style={styles.retryIntro}>Prepara WhatsApp antes de pedir otro código.</Text>
              {[
                (Platform.OS === 'ios' ? 'Configuración' : 'Menú ⋮') + ' → Dispositivos vinculados',
                'Toca «Vincular un dispositivo».',
                'Debajo del QR, elige «Vincular con el número de teléfono».',
              ].map((step, index) => (
                <View style={styles.routeRow} key={step}>
                  <View style={styles.number}><Text style={styles.numberInk}>{index + 1}</Text></View>
                  <Text style={styles.changedText}>{step}</Text>
                </View>
              ))}
              <View style={styles.routeRow}>
                <Icon name="shield" size={18} color={colors.primaryDeep} />
                <Text style={styles.changedText}>Usa solo el código nuevo. Nunca lo envíes por chat.</Text>
              </View>
            </View>
          ) : link.reasonMessage ? (
            <View style={styles.alert}>
              <Icon name="alert-circle" size={16} color={colors.error.icon} />
              <Text style={styles.alertText}>{link.reasonMessage}</Text>
            </View>
          ) : null}
          {consent()}
        </>
      );
      footer = outdatedApp ? null : (
        <>
          <Action
            label={link.reason === 'timeout' ? 'Pedir un código nuevo' : again ? 'Vincular otra vez' : 'Vincular WhatsApp'}
            onPress={() => { track('start_tapped'); if (link.reason === 'timeout') track('retry_timeout'); startLink(); }}
            disabled={busy || !phoneReady}
          />
          <Text style={styles.fine}>Al vincular aceptas cómo funciona. Lo desvinculas cuando quieras.</Text>
        </>
      );
    }
  }

  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <SafeAreaProvider>
        <View style={styles.screen}>
          <BrandField hero={hero} compact={pairing} onClose={onClose}
            mood={hero.live ? 'happy' : link?.reason === 'timeout' || remaining === 0 ? 'concerned'
              : pairing ? (link?.code ? 'listening' : 'working') : 'idle'} />
          <KeyboardAvoidingView style={styles.sheet} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
            {pairing && remaining !== null && (
              <PairingClock key={deadline} seconds={remaining} />
            )}
            {/* flex: 1 so it shrinks to what the pinned footer leaves, and scrolls: without it, it grew to its
                content and pushed the footer and the rest off the bottom (seen on device). */}
            <ScrollView
              key={pairing ? (remaining === 0 ? 'expired' : 'pair') : link?.state || 'start'}
              style={styles.flex}
              contentContainerStyle={styles.content}
              keyboardShouldPersistTaps="handled"
              showsVerticalScrollIndicator
            >
              {content}
              {message ? (
                <View style={styles.alert} accessibilityLiveRegion="polite">
                  <Icon name="alert-circle" size={16} color={colors.error.icon} />
                  <Text style={styles.alertText}>{message}</Text>
                </View>
              ) : null}
            </ScrollView>
            {footer ? (
              <SafeAreaView edges={['bottom']} style={styles.footer}>{footer}</SafeAreaView>
            ) : null}
          </KeyboardAvoidingView>
        </View>
      </SafeAreaProvider>
    </Modal>
  );
}

type Hero = { title: string; chip: string | null; live?: boolean };

/** The brand field every Confío setup screen opens with: Confío and WhatsApp, linked. */
// The session deadline is distinct from an individual code's rotation time.
function PairingClock({ seconds }: { seconds: number }) {
  const pt = React.useSyncExternalStore(subscribeLanguage, getLanguage) === 'pt';
  const urgent = seconds <= 15;
  const soon = seconds <= 60;
  const ink = urgent ? colors.error.text : soon ? colors.warning.text : colors.primaryDeep;
  const bg = urgent ? colors.error.background : soon ? colors.warning.background : colors.successLight;
  const label = !seconds ? (pt ? 'Tempo esgotado' : 'Tiempo agotado')
    : urgent ? (pt ? 'Últimos segundos' : 'Últimos segundos')
    : soon ? (pt ? 'Último minuto' : 'Último minuto')
    : (pt ? 'Tempo para vincular' : 'Tiempo para vincular');
  const time = [Math.floor(seconds / 60), seconds % 60].map(v => String(v).padStart(2, '0')).join(':');
  // Keep the elapsed fraction stable across code refreshes, even on a late return.
  const duration = useRef(Math.max(600, seconds)).current;
  return (
    <View style={[styles.clock, { backgroundColor: bg }]}>
      <View style={styles.clockRow}>
        <Icon name={urgent ? 'alert-circle' : 'clock'} size={21} color={ink} />
        <Text style={[styles.clockLabel, { color: ink }]} accessibilityLiveRegion="polite">{label}</Text>
        <Text style={[styles.clockDigits, { color: ink }]} maxFontSizeMultiplier={1.25}
          accessibilityRole="timer">{time}</Text>
      </View>
      <View style={styles.clockTrack} accessible={false}>
        <View style={[styles.clockFill, { backgroundColor: ink, width: (Math.min(1, seconds / duration) * 100 + '%') as `${number}%` }]} />
      </View>
      {seconds > 0 && <Text style={[styles.clockNote, { color: ink }]}>
        {pt ? 'O código pode mudar antes. Use o mais recente.' : 'El código puede cambiar antes. Usa el más reciente.'}
      </Text>}
    </View>
  );
}

function BrandField({ hero, onClose, mood, compact }: {
  hero: Hero; compact: boolean; onClose: () => void; mood: 'happy' | 'concerned' | 'listening' | 'working' | 'idle';
}) {
  return (
    <View style={styles.brandField}>
      <Svg style={StyleSheet.absoluteFill}>
        <Defs>
          <SvgLinearGradient id="waField" x1="0" y1="0" x2="1" y2="1">
            <Stop offset="0" stopColor={colors.heroField} />
            <Stop offset="1" stopColor={colors.heroFieldDark} />
          </SvgLinearGradient>
        </Defs>
        <Rect width="100%" height="100%" fill="url(#waField)" />
        <Circle cx="92%" cy="6%" r="120" stroke={colors.white} strokeWidth="28" strokeOpacity="0.10" fill="none" />
        <Circle cx="4%" cy="96%" r="70" stroke={colors.white} strokeWidth="18" strokeOpacity="0.08" fill="none" />
      </Svg>
      <SafeAreaView edges={['top']}>
        {/* Absolute children sit against the padding box: inside this plain view, below the notch. */}
        <View style={styles.fieldInner}>
          <View style={styles.fieldTop}>
            <Pressable style={styles.close} onPress={onClose} accessibilityRole="button" accessibilityLabel="Cerrar">
              <Icon name="x" size={22} color={colors.onHeroField} />
            </Pressable>
          </View>
          <View style={[styles.fieldContent, compact && styles.tightField]}>
            {compact ? (
              <View style={styles.compactBrand}>
                <AssistantMascot size={42} mood={mood} />
                <Text style={styles.compactTitle} accessibilityRole="header">{hero.title}</Text>
              </View>
            ) : <>
              <View style={styles.logos}>
                <View style={styles.logoTile}>
                  <AssistantMascot size={56} mood={mood} />
                </View>
                <View style={styles.linkDots}>
                  <View style={styles.linkDot} />
                  <View style={styles.linkBadge}><Icon name="link-2" size={14} color={colors.primaryDeep} /></View>
                  <View style={styles.linkDot} />
                </View>
                <View style={styles.logoTile}>
                  <WhatsAppLogo width={36} height={36} />
                </View>
              </View>
              <Text style={styles.fieldTitle} accessibilityRole="header">{hero.title}</Text>
              {hero.chip ? (
                <View style={styles.chip}>
                  {hero.live ? <View style={styles.liveDot} /> : null}
                  <Text style={styles.chipText}>{hero.chip}</Text>
                </View>
              ) : null}
            </>}
          </View>
        </View>
      </SafeAreaView>
    </View>
  );
}

/** A soft beat next to "esperando": the screen is alive while the person is in WhatsApp. */
function Pulse() {
  const scale = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const loop = Animated.loop(Animated.timing(scale, { toValue: 1, duration: 1400, useNativeDriver: true }));
    loop.start();
    return () => loop.stop();
  }, [scale]);
  return (
    <View style={styles.pulse}>
      <Animated.View
        style={[styles.pulseRing, {
          opacity: scale.interpolate({ inputRange: [0, 1], outputRange: [0.5, 0] }),
          transform: [{ scale: scale.interpolate({ inputRange: [0, 1], outputRange: [1, 2.4] }) }],
        }]}
      />
      <View style={styles.pulseDot} />
    </View>
  );
}

function Action({ label, onPress, disabled = false }: { label: string; onPress: () => void; disabled?: boolean }) {
  return (
    <Pressable
      style={({ pressed }) => [styles.button, pressed && styles.pressed, disabled && styles.disabled]}
      disabled={disabled}
      onPress={onPress}
      accessibilityRole="button"
      accessibilityState={{ disabled }}
    >
      <Text style={styles.buttonText}>{label}</Text>
    </Pressable>
  );
}

function Pill({ label, icon, logo = false, filled = false, onPress, disabled = false, a11y }: {
  label: string; icon?: string; logo?: boolean; filled?: boolean; onPress: () => void; disabled?: boolean; a11y?: string;
}) {
  return (
    <Pressable
      style={({ pressed }) => [styles.pill, filled && styles.pillFilled, pressed && styles.pressed, disabled && styles.disabled]}
      disabled={disabled}
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={a11y ?? label}
      accessibilityState={{ disabled }}
    >
      {logo ? <WhatsAppLogo width={18} height={18} /> : null}
      {icon ? <Icon name={icon} size={16} color={filled ? colors.white : colors.primaryDeep} /> : null}
      <Text style={[styles.pillText, filled && styles.pillTextFilled]}>{label}</Text>
    </Pressable>
  );
}

function Secondary({ label, onPress, disabled = false, a11y }: {
  label: string; onPress: () => void; disabled?: boolean; a11y?: string;
}) {
  return (
    <Pressable
      style={styles.secondary}
      disabled={disabled}
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={a11y ?? label}
      accessibilityState={{ disabled }}
    >
      <Text style={styles.secondaryText}>{label}</Text>
    </Pressable>
  );
}

const LINKED_POINTS = [
  { icon: 'message-circle', text: 'Te aviso de lo importante en nuestra conversación.' },
  { icon: 'corner-up-left', text: 'Ahí mismo respondes: nada sale sin tu OK.' },
  { icon: 'eye-off', text: 'No marco nada como leído ni apareces «en línea».' },
];

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.heroFieldDark },
  flex: { flex: 1 },
  loading: { marginTop: 40 },

  // No padding on the field itself: Yoga sizes the absolute gradient against the padding box, and any padding
  // here leaves a hard strip of flat colour under it (seen on device). The room under the chip lives inside.
  brandField: { overflow: 'hidden' },
  fieldInner: { paddingBottom: 44 },
  // Over the field, not above it: the field stays short on small phones (iPhone SE).
  fieldTop: { position: 'absolute', top: 0, right: 8, zIndex: 1 },
  close: {
    width: 44, height: 44, borderRadius: 22, alignItems: 'center', justifyContent: 'center',
    backgroundColor: 'rgba(255, 255, 255, 0.22)', margin: 4,
  },
  fieldContent: { alignItems: 'center', paddingHorizontal: 56, paddingTop: 20, gap: 10 },
  tightField: { paddingLeft: 16, paddingRight: 58, paddingTop: 6 },
  compactBrand: { flexDirection: 'row', gap: 10, alignItems: 'center', alignSelf: 'stretch' },
  compactTitle: { flex: 1, fontSize: 18, fontWeight: '800', color: colors.onHeroField },
  logos: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  logoTile: {
    width: 58, height: 58, borderRadius: 18, backgroundColor: colors.white, alignItems: 'center', justifyContent: 'center',
    shadowColor: '#064E3B', shadowOpacity: 0.18, shadowRadius: 10, shadowOffset: { width: 0, height: 4 }, elevation: 4,
  },

  linkDots: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  linkDot: { width: 6, height: 6, borderRadius: 3, backgroundColor: 'rgba(255, 255, 255, 0.7)' },
  linkBadge: { width: 30, height: 30, borderRadius: 15, backgroundColor: colors.primaryLight, alignItems: 'center', justifyContent: 'center' },
  // Text on the field is deep emerald, >= 19 bold (theme.ts: white is 1.9:1 there).
  fieldTitle: { fontSize: 22, fontWeight: '800', color: colors.onHeroField, textAlign: 'center' },
  chip: {
    flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: colors.white, borderRadius: 999,
    paddingHorizontal: 12, paddingVertical: 5,
  },
  chipText: { fontSize: 13, fontWeight: '700', color: colors.primaryDeep },
  liveDot: { width: 8, height: 8, borderRadius: 4, backgroundColor: colors.successText },

  sheet: {
    flex: 1, backgroundColor: colors.background, borderTopLeftRadius: 28, borderTopRightRadius: 28, marginTop: -28,
    overflow: 'hidden',
  },
  content: { padding: 20, paddingTop: 24, paddingBottom: 32, gap: 16 },
  footer: {
    paddingHorizontal: 20, paddingTop: 12, paddingBottom: 12, gap: 8, borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: colors.border, backgroundColor: colors.background,
  },

  list: { borderRadius: 18, backgroundColor: colors.surface, paddingHorizontal: 14 },
  listRow: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12 },
  listDivider: { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colors.border },
  tile: { width: 38, height: 38, borderRadius: 12, backgroundColor: colors.mint, alignItems: 'center', justifyContent: 'center' },
  listText: { flex: 1, fontSize: 15, fontWeight: '600', color: colors.textFlat, lineHeight: 20 },

  field: { gap: 6 },
  fieldLabel: { fontSize: 14, fontWeight: '700', color: colors.textFlat },
  phoneRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  countryChip: {
    flexDirection: 'row', alignItems: 'center', gap: 6, minHeight: 56, paddingHorizontal: 12, borderRadius: 16,
    backgroundColor: colors.mint, borderWidth: 1.5, borderColor: colors.primaryMuted,
  },
  countryChipEmpty: { borderColor: colors.successText },
  countryCode: { fontSize: 17, fontWeight: '700', color: colors.primaryDeep },
  phoneBox: {
    flex: 1, flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 56, borderRadius: 16, borderWidth: 1.5,
    borderColor: colors.border, backgroundColor: colors.background, paddingHorizontal: 14,
  },
  phoneBoxReady: { borderColor: colors.successText },
  phone: { flex: 1, fontSize: 20, fontWeight: '600', color: colors.textFlat, letterSpacing: 0.5, paddingVertical: 10 },
  hint: { fontSize: 12, color: colors.textSecondary },

  notes: { borderRadius: 16, borderWidth: 1, borderColor: colors.border, paddingHorizontal: 14 },
  note: { flexDirection: 'row', gap: 10, alignItems: 'flex-start', paddingVertical: 12 },
  noteDivider: { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colors.border },
  noteText: { flex: 1, fontSize: 13, color: colors.gray600, lineHeight: 18 },
  more: { flexDirection: 'row', alignItems: 'center', gap: 4, alignSelf: 'center', minHeight: 44 },
  moreText: { color: colors.successText, fontSize: 14, fontWeight: '700' },
  details: { gap: 12, borderRadius: 16, backgroundColor: colors.surface, padding: 14 },
  detailRow: { flexDirection: 'row', gap: 10 },
  detailNumber: { width: 18, fontSize: 13, fontWeight: '800', color: colors.successText },
  detail: { flex: 1, fontSize: 13, color: colors.textSecondary, lineHeight: 18 },
  fine: { fontSize: 12, color: colors.textSecondary, textAlign: 'center' },

  recovery: { backgroundColor: '#EAFAF3', borderColor: '#B9E8D4', borderWidth: 1, borderRadius: 22, padding: 16, gap: 12 },
  retryTitle: { color: colors.primaryDeep, fontSize: 19, fontWeight: '800' },
  retryIntro: { color: '#326557', fontSize: 15, lineHeight: 21 },
  routeRow: { flexDirection: 'row', gap: 10, alignItems: 'center' },
  number: { backgroundColor: colors.primaryDeep, width: 27, height: 27, borderRadius: 14, alignItems: 'center', justifyContent: 'center' },
  numberInk: { fontSize: 14, color: '#FFFFFF', fontWeight: '800' },
  clock: { paddingHorizontal: 16, paddingTop: 10, paddingBottom: 12, gap: 7, marginHorizontal: 14, marginTop: 8, borderRadius: 20 },
  clockRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  clockLabel: { flex: 1, fontSize: 16, fontWeight: '800' },
  clockDigits: { fontSize: 30, fontWeight: '900', fontVariant: ['tabular-nums'] },
  clockTrack: { height: 9, backgroundColor: colors.background, borderRadius: 6, overflow: 'hidden' },
  clockFill: { height: 9, borderRadius: 6 },
  clockNote: { fontSize: 13, fontWeight: '500' },
  codeCard: {
    borderRadius: 20, backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.border, padding: 16, gap: 14,
  },
  codeLabel: { fontSize: 13, fontWeight: '700', color: colors.textSecondary, textAlign: 'center', textTransform: 'uppercase', letterSpacing: 1 },
  cells: { flexDirection: 'row', justifyContent: 'center', alignItems: 'center', gap: 3, marginHorizontal: -6 },
  // Allow eight digits plus the separator to fit a 320 dp phone.
  cell: {
    flexShrink: 1, flexBasis: 36, minWidth: 22, maxWidth: 36, height: 50, borderRadius: 10, borderWidth: 1.5,
    borderColor: colors.primaryMuted, backgroundColor: colors.background, alignItems: 'center', justifyContent: 'center',
  },
  cellText: { fontSize: 24, fontWeight: '800', color: colors.primaryDeep },
  dash: { fontSize: 22, fontWeight: '700', color: colors.textSecondary },
  codeNote: { fontSize: 13, color: colors.textSecondary, textAlign: 'center' },
  changed: { flexDirection: 'row', alignItems: 'center', gap: 8, borderRadius: 12, backgroundColor: colors.mint, padding: 12 },
  changedText: { flex: 1, fontSize: 14, fontWeight: '600', color: colors.primaryDeep, lineHeight: 19 },
  waiting: {
    flexDirection: 'row', alignItems: 'center', gap: 12, borderRadius: 14, backgroundColor: colors.mint, padding: 14,
  },
  waitingText: { flex: 1, fontSize: 14, fontWeight: '600', color: colors.primaryDeep },
  pulse: { width: 14, height: 14, alignItems: 'center', justifyContent: 'center' },
  pulseRing: { position: 'absolute', width: 14, height: 14, borderRadius: 7, backgroundColor: colors.successText },
  pulseDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: colors.successText },
  preparing: { alignItems: 'center', gap: 10, paddingVertical: 32 },

  sectionHead: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  section: { fontSize: 18, fontWeight: '800', color: colors.textFlat },
  count: { minWidth: 22, height: 22, borderRadius: 11, backgroundColor: colors.successText, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 6 },
  countText: { color: colors.white, fontSize: 12, fontWeight: '800' },
  checked: { fontSize: 12, color: colors.textSecondary },
  card: {
    borderRadius: 20, backgroundColor: colors.background, borderWidth: 1, borderColor: colors.border, padding: 14, gap: 10,
    shadowColor: '#111827', shadowOpacity: 0.05, shadowRadius: 8, shadowOffset: { width: 0, height: 2 }, elevation: 1,
  },
  cardHead: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  avatar: { width: 42, height: 42, borderRadius: 21, alignItems: 'center', justifyContent: 'center' },
  avatarText: { color: colors.white, fontSize: 17, fontWeight: '800' },
  chat: { fontSize: 16, fontWeight: '700', color: colors.textFlat },
  kindRow: { flexDirection: 'row', alignItems: 'center', gap: 4, marginTop: 2 },
  kind: { fontSize: 12, fontWeight: '600', color: colors.primaryDeep },
  time: { fontSize: 12, color: colors.textSecondary },
  bubble: { alignSelf: 'flex-start', maxWidth: '92%', backgroundColor: colors.neutralDark, borderRadius: 14, borderTopLeftRadius: 4, paddingHorizontal: 12, paddingVertical: 8 },
  bubbleText: { fontSize: 15, color: colors.textFlat, lineHeight: 20 },
  summary: { fontSize: 13, color: colors.textSecondary },
  row: { flexDirection: 'row', gap: 10 },
  empty: { alignItems: 'center', gap: 8, paddingVertical: 28 },
  emptyIcon: { width: 64, height: 64, borderRadius: 32, backgroundColor: colors.mint, alignItems: 'center', justifyContent: 'center', marginBottom: 4 },
  emptyTitle: { fontSize: 18, fontWeight: '800', color: colors.textFlat },
  unlink: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 6, minHeight: 48, marginTop: 8 },
  unlinkText: { color: colors.error.icon, fontSize: 14, fontWeight: '700' },

  compose: { gap: 8 },
  input: {
    minHeight: 96, borderRadius: 16, borderWidth: 1.5, borderColor: colors.border, paddingHorizontal: 14, paddingVertical: 12,
    fontSize: 15, color: colors.textFlat, textAlignVertical: 'top',
  },
  approval: { borderRadius: 18, backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.primaryMuted, padding: 14, gap: 10 },
  approvalHead: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  approvalHeading: { flex: 1, fontSize: 13, fontWeight: '700', color: colors.textSecondary },
  outgoing: {
    alignSelf: 'flex-end', maxWidth: '92%', backgroundColor: '#D9FDD3', borderRadius: 14, borderTopRightRadius: 4,
    paddingHorizontal: 12, paddingVertical: 8, flexDirection: 'row', alignItems: 'flex-end', gap: 6,
  },
  sent: { flexShrink: 1, fontSize: 15, color: colors.textFlat, lineHeight: 20 },
  tick: { marginBottom: 2 },

  text: { fontSize: 14, color: colors.gray600, textAlign: 'center' },
  alert: { flexDirection: 'row', gap: 8, alignItems: 'flex-start', backgroundColor: colors.error.background, borderRadius: 14, padding: 12 },
  alertText: { flex: 1, fontSize: 14, color: colors.error.text },
  button: { minHeight: 52, borderRadius: 16, backgroundColor: colors.successText, alignItems: 'center', justifyContent: 'center', padding: 12 },
  pressed: { opacity: 0.85 },
  disabled: { opacity: 0.45 },
  buttonText: { color: colors.white, fontSize: 16, fontWeight: '800' },
  pill: {
    flex: 1, flexDirection: 'row', gap: 6, minHeight: 44, borderRadius: 999, borderWidth: 1.5, borderColor: colors.primaryMuted,
    backgroundColor: colors.background, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 12,
  },
  pillFilled: { backgroundColor: colors.successText, borderColor: colors.successText },
  pillText: { color: colors.primaryDeep, fontSize: 14, fontWeight: '700' },
  pillTextFilled: { color: colors.white },
  secondary: { minHeight: 44, alignItems: 'center', justifyContent: 'center' },
  secondaryText: { color: colors.successText, fontSize: 15, fontWeight: '700' },
});
