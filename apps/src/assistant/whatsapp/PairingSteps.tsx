// The way to WhatsApp's code screen. People opened WhatsApp and never found it (2026-12: 10 of 14 pairings ended
// with no code typed), so the way WhatsApp itself recommends goes first: its own notice, then the menus.
import React from 'react';
import { Platform, StyleSheet, View } from 'react-native';
import Icon from 'react-native-vector-icons/Feather';

import WhatsAppLogo from '../../assets/svg/WhatsApp.svg';

import { Text } from '../../components/common/AppText';
import { colors } from '../../config/theme';
import { NOTICE_STEPS, menuSteps } from './rules';

export function PairingSteps() {
  return (
    <>
      <View style={styles.block}>
        <Text style={styles.title}>Toca el aviso de WhatsApp</Text>
        {/* What WhatsApp's notice looks like, so it is recognised when it arrives. */}
        <View style={styles.notice} accessible accessibilityLabel="El aviso de WhatsApp dice «Ingresa el código»">
          <WhatsAppLogo width={28} height={28} />
          <View style={styles.flex}>
            <Text style={styles.noticeApp}>WhatsApp</Text>
            <Text style={styles.noticeText}>Ingresa el código</Text>
          </View>
        </View>
        <Steps steps={NOTICE_STEPS} />
      </View>
      <View style={styles.block}>
        <Text style={styles.title}>¿No te llegó el aviso?</Text>
        <Steps steps={menuSteps(Platform.OS)} />
        {/* The step people miss: a small link under the camera that asks for a QR. */}
        <View style={styles.camera} accessible accessibilityLabel="El enlace «Vincular con el número de teléfono» está debajo de la cámara">
          <View style={styles.viewfinder}><Icon name="camera" size={22} color={colors.gray600} /></View>
          <View style={styles.link}>
            <Text style={styles.linkText}>Vincular con el número de teléfono</Text>
          </View>
          <Text style={styles.caption}>Está debajo de la cámara. No necesitas escanear nada.</Text>
        </View>
      </View>
    </>
  );
}

function Steps({ steps }: { steps: string[] }) {
  return (
    <View>
      {steps.map((step, index) => (
        <View key={step} style={styles.row}>
          <View style={styles.rail}>
            <View style={styles.number}><Text style={styles.numberText}>{index + 1}</Text></View>
            {index < steps.length - 1 ? <View style={styles.line} /> : null}
          </View>
          <Text style={styles.step}>{step}</Text>
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  block: { gap: 12 },
  title: { fontSize: 17, fontWeight: '800', color: colors.textFlat },
  notice: {
    flexDirection: 'row', alignItems: 'center', gap: 12, borderRadius: 16, borderWidth: 1, borderColor: colors.border,
    backgroundColor: colors.surface, padding: 12,
  },
  noticeApp: { fontSize: 12, fontWeight: '600', color: colors.textSecondary },
  noticeText: { fontSize: 15, fontWeight: '700', color: colors.textFlat },
  row: { flexDirection: 'row', gap: 12 },
  rail: { alignItems: 'center', width: 26 },
  line: { flex: 1, width: 2, minHeight: 14, backgroundColor: colors.primaryMuted, marginVertical: 2 },
  number: { width: 26, height: 26, borderRadius: 13, backgroundColor: colors.successText, alignItems: 'center', justifyContent: 'center' },
  numberText: { color: colors.white, fontSize: 13, fontWeight: '800' },
  step: { flex: 1, fontSize: 15, color: colors.textFlat, paddingTop: 3, paddingBottom: 14, lineHeight: 20 },
  camera: {
    alignItems: 'center', gap: 12, borderRadius: 16, borderWidth: 1, borderColor: colors.border,
    backgroundColor: colors.surface, padding: 14,
  },
  viewfinder: {
    width: 84, height: 64, borderRadius: 12, borderWidth: 2, borderColor: colors.border, alignItems: 'center', justifyContent: 'center',
  },
  link: { borderRadius: 10, borderWidth: 2, borderColor: colors.successText, paddingHorizontal: 12, paddingVertical: 6 },
  linkText: { fontSize: 14, fontWeight: '700', color: colors.primaryDeep, textAlign: 'center' },
  caption: { fontSize: 13, color: colors.gray600, textAlign: 'center' },
});
