import React from 'react';
import {Pressable, StyleSheet, View} from 'react-native';
import Icon from 'react-native-vector-icons/Feather';
import {Text} from '../../components/common/AppText';
import {colors} from '../../config/theme';
import {useAppLanguage} from '../../i18n/useAppLanguage';
import AssistantMascot from '../AssistantMascot';

type Props = {copied: boolean; copy: () => void; guide: () => void; draft?: () => void};

export default function FirstMail({copied, copy, guide, draft}: Props) {
  const br = useAppLanguage() === 'pt';
  return (
    <View style={styles.card}>
      <View style={styles.row}>
        <AssistantMascot size={50} mood="happy" />
        <Text style={styles.title}>{br ? 'Seu e-mail está pronto!' : '¡Tu correo está listo!'}</Text>
      </View>
      <Text style={styles.body}>{br
        ? 'Encaminhe uma reserva para seu novo endereço e me pergunte “Fío, que horas é o check-in?”'
        : 'Reenvía una reserva a tu nueva dirección y pregúntame “Fío, ¿a qué hora es el check-in?”'}</Text>
      <Pressable accessibilityRole="button" style={[styles.row, styles.primary]} onPress={copy}>
        <Icon name={copied ? 'check' : 'copy'} color={colors.white} size={18} />
        <Text style={styles.white}>{copied ? (br ? 'Endereço copiado' : 'Dirección copiada')
          : (br ? 'Copiar meu endereço' : 'Copiar mi dirección')}</Text>
      </Pressable>
      <Pressable accessibilityRole="button" style={styles.row} onPress={guide}>
        <Icon name="corner-up-right" color={colors.successText} size={18} />
        <Text style={styles.link}>{br ? 'Como encaminhar do Gmail ou iCloud' : 'Cómo reenviar desde Gmail o iCloud'}</Text>
      </Pressable>
      {draft ? <View style={styles.divider}>
        <Pressable accessibilityRole="button" style={styles.row} onPress={draft}>
          <Icon name="edit-3" color={colors.successText} size={18} />
          <Text style={styles.link}>{br ? 'Escrever com o Fío' : 'Redactar con Fío'}</Text>
          <Icon name="chevron-right" color={colors.successText} size={18} />
        </Pressable>
        <Text style={styles.hint}>{br ? 'Para enviar, você precisa da Conta inteligente e de aprovar a mensagem.'
          : 'Para enviar necesitas Cuenta inteligente y aprobar el mensaje.'}</Text>
      </View> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  card: {margin: 16, marginTop: 8, padding: 16, borderRadius: 22, backgroundColor: colors.primarySoft, gap: 10},
  row: {minHeight: 46, flexDirection: 'row', gap: 10, alignItems: 'center'},
  title: {fontSize: 20, flex: 1, fontWeight: '800', color: colors.textFlat},
  body: {fontSize: 16, lineHeight: 23, color: colors.textFlat},
  primary: {borderRadius: 14, padding: 12, justifyContent: 'center', backgroundColor: colors.successText},
  white: {fontSize: 16, fontWeight: '700', color: colors.white, flexShrink: 1},
  link: {flex: 1, fontSize: 15, fontWeight: '700', color: colors.successText},
  divider: {borderTopWidth: 1, borderTopColor: colors.border},
  hint: {fontSize: 13, lineHeight: 18, color: colors.gray600},
});
