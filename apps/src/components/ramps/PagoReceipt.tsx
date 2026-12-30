import React from 'react';
import {StyleSheet, TouchableOpacity, View} from 'react-native';
import Icon from 'react-native-vector-icons/Feather';
import {Text} from '../common/AppText';
import AssistantMascot from '../../assistant/AssistantMascot';
import {useOptionalAssistant} from '../../assistant/AssistantContext';
import {colors} from '../../config/theme';

type Props = {paid: string; estimated?: string | null; delivered: string; usd: (value: string) => string};

export function PagoReceipt({paid, estimated, delivered, usd}: Props) {
  const assistant = useOptionalAssistant();
  const cents = (value: string) => Math.round((Number(value) + Number.EPSILON) * 100);
  const delta = estimated ? cents(delivered) - cents(estimated) : NaN;
  const changed = Number.isFinite(delta) && delta !== 0;
  const canAsk = assistant?.aiEnabled && !assistant.inCall;
  const ask = () => assistant?.open({channel: 'ia', prompt:
    'Muéstrame el desglose de mi última recarga de Pago Móvil. Compara la estimación con lo acreditado y explica el cambio y los costos.'});
  return (
    <View style={s.ticket}>
      <View style={s.banner}>
        <View pointerEvents="none" style={s.orbit} />
        <View pointerEvents="none" style={[s.orbit, s.inner]} />
        <View style={s.line}>
          <Icon name="check-circle" size={18} color="#87F7C9" />
          <Text style={s.kicker}>ABONO CONFIRMADO</Text>
        </View>
        <Text style={s.total} accessibilityRole="header" numberOfLines={1} adjustsFontSizeToFit>{usd(delivered)}</Text>
        <Text style={s.caption}>Ya en tu saldo de Confío</Text>
      </View>
      <View style={s.body}>
        <View style={s.row}><Text style={s.label}>Pagaste</Text><Text style={s.value}>{paid}</Text></View>
        {estimated && Number.isFinite(delta) ? (
          <View style={s.row}><Text style={s.label}>Estimación inicial</Text><Text style={s.value}>{usd(estimated)}</Text></View>
        ) : null}
        {changed && <View style={[s.row, s.diff, delta < 0 && s.lower]}>
          <Icon name={delta < 0 ? 'arrow-down-right' : 'arrow-up-right'} color={delta < 0 ? '#864511' : colors.primaryDeep} size={18} />
          <Text style={[s.value, delta < 0 && s.lowerInk]}>
            {usd((Math.abs(delta) / 100).toFixed(2))} {delta < 0 ? 'menos' : 'más'} de lo estimado
          </Text>
        </View>}
        {canAsk && <>
          <View style={s.tear} />
          <TouchableOpacity accessibilityRole="button" onPress={ask} style={s.ask}
            accessibilityHint="Envía una pregunta a Fío sobre tu última recarga de Pago Móvil">
            <View style={s.face}><AssistantMascot size={50} mood={changed ? 'review' : 'happy'} /></View>
            <View style={s.copy}>
              <Text style={s.cta}>Preguntar a Fío</Text>
              <Text style={s.sub}>{changed ? '¿Por qué cambió el monto?' : '¿Qué costos se aplicaron?'}</Text>
            </View>
            <Icon name="arrow-up-right" size={22} color={colors.primaryDeep} />
          </TouchableOpacity>
        </>}
      </View>
    </View>
  );
}

const s = StyleSheet.create({
  ticket: {marginHorizontal: 20, backgroundColor: '#FFFFFF', borderRadius: 24, overflow: 'hidden', borderColor: '#CFE6DC', borderWidth: 1},
  banner: {backgroundColor: '#064C40', padding: 22, overflow: 'hidden', gap: 6},
  orbit: {position: 'absolute', width: 238, height: 238, borderRadius: 119, borderWidth: 34, borderColor: '#105B4C', right: -115, top: -55},
  inner: {width: 144, height: 144, borderRadius: 72, right: -68, top: -8, borderColor: '#176A55', borderWidth: 18},
  line: {flexDirection: 'row', alignItems: 'center', gap: 8},
  kicker: {color: '#B6FFDF', fontWeight: '800', letterSpacing: 1.3, fontSize: 12, flexShrink: 1},
  total: {fontSize: 42, fontWeight: '900', fontVariant: ['tabular-nums'], color: '#FFFFFF'},
  caption: {fontSize: 15, color: '#D3F8E9'},
  body: {padding: 18, gap: 14},
  row: {flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 6},
  label: {fontSize: 15, color: colors.textSecondary},
  value: {fontSize: 16, fontWeight: '700', color: colors.primaryDeep, flexShrink: 1, fontVariant: ['tabular-nums']},
  diff: {justifyContent: 'flex-start', padding: 12, borderRadius: 14, backgroundColor: colors.mint},
  lower: {backgroundColor: '#FFF2DF'},
  lowerInk: {color: '#864511'},
  tear: {borderTopWidth: 1, borderStyle: 'dashed', borderColor: '#B7D6C9'},
  ask: {backgroundColor: '#E3FAF0', flexDirection: 'row', alignItems: 'center', gap: 10, padding: 12, borderRadius: 18},
  face: {backgroundColor: '#FFFFFF', borderRadius: 25},
  copy: {flex: 1, gap: 3},
  cta: {color: colors.primaryDeep, fontWeight: '800', fontSize: 16},
  sub: {color: '#326557', fontSize: 14, lineHeight: 19},
});
