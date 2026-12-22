// «Recibe aquí tu Gmail o iCloud»: how to have her own mail forwarded to her Confío IA address, step by step, with
// the address one tap away. Forwarding is set in the provider's web settings (Gmail's app cannot do it); Gmail first
// sends a confirmation link here, which she opens in this mailbox.
import React, { useEffect, useRef, useState } from 'react';
import { AccessibilityInfo, Alert, Linking, Pressable, ScrollView, StyleSheet, View } from 'react-native';
import Clipboard from '@react-native-clipboard/clipboard';
import { SafeAreaView } from 'react-native-safe-area-context';
import Icon from 'react-native-vector-icons/Feather';

import { Text } from '../../components/common/AppText';
import { colors } from '../../config/theme';
import { FORWARD_GUIDES, sizeWords, type ForwardProvider } from './rules';

export function ForwardCard({ onOpen }: { onOpen: () => void }) {
  return (
    <Pressable
      style={({ pressed }) => [styles.card, pressed && styles.pressed]}
      onPress={onOpen}
      accessibilityRole="button"
      accessibilityLabel="Recibe aquí tu Gmail o iCloud. Ver cómo"
    >
      <View style={styles.cardIcon}><Icon name="corner-up-right" size={18} color={colors.successText} /></View>
      <View style={styles.flex}>
        <Text style={styles.cardTitle}>Recibe aquí tu Gmail o iCloud</Text>
        <Text style={styles.cardText}>Reenvía tu correo y te cuento lo importante.</Text>
      </View>
      <Icon name="chevron-right" size={20} color={colors.textSecondary} />
    </Pressable>
  );
}


export default function ForwardGuide({ address, quotaBytes, onBack }: {
  address: string; quotaBytes: number; onBack: () => void;
}) {
  const [provider, setProvider] = useState<ForwardProvider>('gmail');
  const [copied, setCopied] = useState<'address' | 'link' | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const guide = FORWARD_GUIDES[provider];
  const quota = sizeWords(quotaBytes || 100 * 1024 ** 3);

  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  const copy = (what: 'address' | 'link', value: string, said: string) => {
    Clipboard.setString(value);
    setCopied(what);
    AccessibilityInfo.announceForAccessibility?.(said);
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setCopied(null), 2000);
  };

  const openSettings = () => {
    if (guide.copyLink) {
      copy('link', guide.url, 'Enlace copiado');
      return;
    }
    Linking.openURL(guide.url).catch(() => Alert.alert('No pude abrirlo', `Abre ${guide.urlWords} en tu navegador.`));
  };

  return (
    <View style={styles.screen}>
      <SafeAreaView edges={['top']} style={styles.bar}>
        <View style={styles.barInner}>
          <Pressable style={styles.barButton} onPress={onBack} accessibilityRole="button" accessibilityLabel="Volver a tus correos">
            <Icon name="arrow-left" size={23} color={colors.textFlat} />
          </Pressable>
          <Text style={styles.barTitle} numberOfLines={1}>Reenviar tu correo</Text>
          <View style={styles.barButton} />
        </View>
      </SafeAreaView>
      <ScrollView contentContainerStyle={styles.content}>
        <Text style={styles.title} accessibilityRole="header">Recibe aquí tu Gmail o iCloud</Text>
        <Text style={styles.lead}>
          Lo que te llegue a tu correo de siempre llega también aquí: te cuento lo importante y puedes preguntarme
          por cualquier correo en el chat.
        </Text>

        <View style={styles.tabs} accessibilityRole="tablist">
          {(Object.keys(FORWARD_GUIDES) as ForwardProvider[]).map((key) => {
            const on = key === provider;
            return (
              <Pressable
                key={key}
                style={[styles.tab, on && styles.tabOn]}
                onPress={() => setProvider(key)}
                accessibilityRole="tab"
                accessibilityState={{ selected: on }}
              >
                <Text style={[styles.tabText, on && styles.tabTextOn]}>{FORWARD_GUIDES[key].name}</Text>
              </Pressable>
            );
          })}
        </View>

        <View style={styles.addressBox}>
          <Text style={styles.addressLabel}>Tu dirección de Confío IA</Text>
          <View style={styles.addressRow}>
            <Text style={styles.address} selectable numberOfLines={1} ellipsizeMode="middle">{address}</Text>
            <Pressable
              style={styles.copy}
              onPress={() => copy('address', address, 'Dirección copiada')}
              accessibilityRole="button"
              accessibilityLabel={copied === 'address' ? 'Dirección copiada' : 'Copiar tu dirección'}
            >
              <Icon name={copied === 'address' ? 'check' : 'copy'} size={14} color={colors.white} />
              <Text style={styles.copyText}>{copied === 'address' ? 'Copiada' : 'Copiar'}</Text>
            </Pressable>
          </View>
        </View>

        <View style={styles.where}>
          <Icon name="monitor" size={15} color={colors.textSecondary} />
          <Text style={styles.whereText}>{guide.where}</Text>
        </View>

        <View style={styles.steps}>
          {guide.steps.map((step, index) => (
            <View key={step} style={styles.step}>
              <View style={styles.stepNumber}>
                <Text style={styles.stepNumberText} maxFontSizeMultiplier={1.2}>{index + 1}</Text>
              </View>
              <Text style={styles.stepText}>{step}</Text>
            </View>
          ))}
        </View>

        <Pressable
          style={({ pressed }) => [styles.open, pressed && styles.pressed]}
          onPress={openSettings}
          accessibilityRole="button"
        >
          <Text style={styles.openText}>{copied === 'link' ? 'Enlace copiado' : guide.button}</Text>
          <Icon name={guide.copyLink ? (copied === 'link' ? 'check' : 'link') : 'external-link'} size={17} color={colors.white} />
        </Pressable>

        <View style={styles.notes}>
          {guide.notes.map((note) => (
            <View key={note} style={styles.note}>
              <Icon name="info" size={14} color={colors.textSecondary} />
              <Text style={styles.noteText}>{note.replace('{quota}', quota)}</Text>
            </View>
          ))}
        </View>
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1, minWidth: 0 },
  pressed: { opacity: 0.85 },
  card: {
    flexDirection: 'row', alignItems: 'center', gap: 12, padding: 14, borderRadius: 16, backgroundColor: colors.surface,
    borderWidth: 1, borderColor: colors.primaryMuted, minHeight: 64,
  },
  cardIcon: { width: 38, height: 38, borderRadius: 12, backgroundColor: colors.mint, alignItems: 'center', justifyContent: 'center' },
  cardTitle: { fontSize: 15, fontWeight: '700', color: colors.textFlat },
  cardText: { fontSize: 13, color: colors.gray600, marginTop: 1 },
  screen: { flex: 1, backgroundColor: colors.background },
  bar: { borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.border },
  barInner: { flexDirection: 'row', alignItems: 'center', minHeight: 52 },
  barTitle: { flex: 1, fontSize: 15, fontWeight: '700', color: colors.textSecondary, textAlign: 'center' },
  barButton: { width: 52, height: 52, alignItems: 'center', justifyContent: 'center' },
  content: { padding: 20, paddingBottom: 48, gap: 16 },
  title: { fontSize: 22, lineHeight: 28, fontWeight: '800', color: colors.textFlat },
  lead: { fontSize: 15, lineHeight: 21, color: colors.gray600 },
  tabs: { flexDirection: 'row', padding: 4, borderRadius: 14, backgroundColor: colors.surfaceMuted },
  tab: { flex: 1, minHeight: 44, borderRadius: 11, alignItems: 'center', justifyContent: 'center' },
  tabOn: { backgroundColor: colors.white, shadowColor: '#000', shadowOpacity: 0.08, shadowRadius: 4, shadowOffset: { width: 0, height: 1 }, elevation: 1 },
  tabText: { fontSize: 14, fontWeight: '600', color: colors.gray600 },
  tabTextOn: { color: colors.textFlat, fontWeight: '800' },
  addressBox: { padding: 14, borderRadius: 16, backgroundColor: colors.mint, gap: 6 },
  addressLabel: { fontSize: 12, fontWeight: '700', color: colors.primaryDeep },
  addressRow: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  address: { flex: 1, fontSize: 16, fontWeight: '700', color: colors.primaryDeep },
  copy: {
    flexDirection: 'row', alignItems: 'center', gap: 5, minHeight: 44, paddingHorizontal: 14, borderRadius: 12,
    backgroundColor: colors.successText,
  },
  copyText: { fontSize: 13, fontWeight: '700', color: colors.white },
  where: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  whereText: { flex: 1, fontSize: 13, color: colors.textSecondary },
  steps: { gap: 14 },
  step: { flexDirection: 'row', gap: 12, alignItems: 'flex-start' },
  stepNumber: {
    width: 28, height: 28, borderRadius: 14, backgroundColor: colors.primaryDeep, alignItems: 'center', justifyContent: 'center',
  },
  stepNumberText: { fontSize: 13, fontWeight: '800', color: colors.white },
  stepText: { flex: 1, fontSize: 15, lineHeight: 22, color: colors.textFlat, paddingTop: 3 },
  open: {
    flexDirection: 'row', gap: 8, minHeight: 52, borderRadius: 16, backgroundColor: colors.successText,
    alignItems: 'center', justifyContent: 'center', padding: 12,
  },
  openText: { color: colors.white, fontSize: 15, fontWeight: '700' },
  notes: { gap: 10, padding: 14, borderRadius: 16, backgroundColor: colors.surface },
  note: { flexDirection: 'row', gap: 8, alignItems: 'flex-start' },
  noteText: { flex: 1, fontSize: 13, lineHeight: 19, color: colors.gray600 },
});
