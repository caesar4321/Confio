import React, {useRef, useState} from 'react';
import {ActivityIndicator, Alert, Pressable, StyleSheet, Switch, Text, View} from 'react-native';
import Icon from 'react-native-vector-icons/Feather';
import {gql, useMutation, useQuery} from '@apollo/client';
import {useSmartRead} from '../components/smartAccount/useSmartRead';
import {fetchSmartAccountInvitations} from '../services/smartAccount';

type Pref = {terse:boolean; rates:boolean; pnl:boolean; transfers:boolean; hour:number; zone:string};
function deviceZone() {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'; }
  catch { return 'UTC'; }
}

const GET = gql`query FioControls($money: Boolean!) {
  fioPreferences { terse rates pnl transfers hour zone }
  fioRecentPayout @include(if: $money)
}`;
const SAVE = gql`mutation SaveFioSettings($terse:Boolean!, $rates:Boolean!, $pnl:Boolean!, $transfers:Boolean!, $pt:Boolean!, $hour:Int!, $zone:String!) {
  fioSavePreferences(terse:$terse,rates:$rates,pnl:$pnl,transfers:$transfers,pt:$pt,hour:$hour,zone:$zone) {
    terse rates pnl transfers hour zone
  }
}`;

export default function FioControls({br,money,draft,open}:{
  br:boolean; money:boolean; draft:(text:string)=>void; open:(key:string)=>void;
}) {
  const l = (es:string,pt:string) => br ? pt : es;
  const [expanded,setExpanded] = useState(false);
  const [saved,setSaved] = useState<Pref>();
  const {data,error,refetch,loading} = useQuery<{fioPreferences?:Pref;fioRecentPayout?:string}>(GET,{fetchPolicy:'no-cache',skip:!expanded,variables:{money}});
  const [save, state] = useMutation(SAVE);
  const inv = useSmartRead(fetchSmartAccountInvitations,{skip:!expanded || !money}).data;
  const left = inv?.isFree && inv.canInvite && inv.username ? inv.left : 0;
  const pref = saved || data?.fioPreferences;
  const payout = data?.fioRecentPayout;
  const zone = pref?.zone || deviceZone();
  const saving = useRef(false);
  const change = async (patch:Partial<Pref>) => {
    if (!pref || state.loading || saving.current) return;
    saving.current = true;
    try {
      const {terse,rates,pnl,transfers,hour} = pref;
      const result = await save({variables:{terse,rates,pnl,transfers,hour,pt:br,zone,...patch}});
      setSaved(result.data.fioSavePreferences);
    } catch {
      Alert.alert('Fío',l('No se guardó. Inténtalo otra vez.','Não foi salvo. Tente de novo.'));
    } finally { saving.current = false; }
  };
  const action = (icon:string,title:string,run:()=>void) => (
    <Pressable accessibilityRole="button" onPress={run} style={s.row}>
      <Icon name={icon} size={18} color="#08765B"/><Text style={s.label}>{title}</Text>
      <Icon name="arrow-up-right" size={16} color="#08765B"/>
    </Pressable>
  );
  const toggle = (key:'terse'|'rates'|'pnl'|'transfers',title:string) => (
    <View style={s.row}><Text style={s.label}>{title}</Text>
      <Switch accessibilityLabel={title} disabled={state.loading} value={!!pref?.[key]}
        trackColor={{true:'#08765B'}} onValueChange={v=>change({[key]:v})}/>
    </View>
  );
  return <View style={s.box}>
    <Pressable accessibilityRole="button" accessibilityState={{expanded}} style={s.row} onPress={()=>{ if (!saving.current) { setSaved(undefined); setExpanded(!expanded); } }}>
      <Icon name="sliders" size={18} color="#08765B"/>
      <Text style={s.label}>{l('Mi Fío · avisos y atajos','Meu Fío · avisos e atalhos')}</Text>
      <Icon name={expanded?'chevron-up':'chevron-down'} size={20} color="#08765B"/>
    </Pressable>
    {expanded && <>
      {loading && <ActivityIndicator/>}
      {error && action('refresh-cw',l('Reintentar','Tentar de novo'),()=>void refetch().catch(()=>{}))}
      {!loading && !error && pref && <>
        {toggle('terse',l('Menos preguntas al final','Menos perguntas no final'))}
        {money && <>
          {toggle('transfers',l('Nuevas transferencias y demoras','Novas transferências e atrasos'))}
          {toggle('rates',l('Cambio diario del dólar','Câmbio diário do dólar'))}
          {toggle('pnl',l('Acciones y futuros · resumen diario','Ações e futuros · resumo diário'))}
          {(pref.rates || pref.pnl) && <View style={s.row}>
            <Text style={s.label}>{zone}</Text>
            {[-1,1].map(d=><React.Fragment key={d}>
              {d===1 && <Text style={s.hour}>{pref.hour}:00</Text>}
              <Pressable accessibilityRole="button" accessibilityLabel={d===1?'+1 h':'−1 h'} style={s.adjust}
                disabled={state.loading} onPress={()=>change({hour:(pref.hour+d+24)%24})}>
                <Icon name={d===1?'plus':'minus'} size={18} color="#08765B"/>
              </Pressable>
            </React.Fragment>)}
          </View>}
          <Text style={s.note}>{l('Los datos se quedan en el chat. Los avisos no muestran importes.',
            'Os dados ficam no chat. Os avisos não mostram valores.')}</Text>
        </>}
      </>}
      {money && <>
        {!loading && !error && payout && action('repeat',l('Preparar otro envío','Preparar novo envio')+' · '+payout,()=>draft(l(
          'Quiero volver a enviar '+payout+'. Pregúntame el destino y el destinatario. Muéstrame el cambio y el costo antes de confirmar.',
          'Quero enviar '+payout+' de novo. Pergunte o destino e o destinatário. Mostre o câmbio e o custo antes de confirmar.')))}
        {action('globe',l('Cobrar a un cliente del exterior','Cobrar de um cliente no exterior'),()=>draft(l(
          'Quiero cobrar a un cliente de otro país. Pregúntame los países, el importe y la moneda. Verifica qué métodos están disponibles y prepara el mensaje sin enviarlo.',
          'Quero cobrar de um cliente de outro país. Pergunte os países, o valor e a moeda. Verifique os métodos disponíveis e prepare a mensagem sem enviar.')))}
        {action('link',l('Crear enlace de cobro en Confío','Criar link de cobrança no Confío'),()=>open('charge'))}
        {action('gift',left>0 ? l('Regalar Cuenta inteligente','Presentear Conta inteligente')+' · '+left :
          l('Recomendar Confío','Recomendar Confío'),()=>open('invite'))}
      </>}
    </>}
  </View>;
}
const s = StyleSheet.create({
  box:{backgroundColor:'#F3FAF7',borderRadius:20,borderColor:'#C8E7DA',borderWidth:1,paddingHorizontal:16,marginVertical:10},
  row:{flexDirection:'row',alignItems:'center',gap:10,minHeight:50,paddingVertical:5},
  label:{flex:1,color:'#09473D',fontWeight:'600',fontSize:15},
  hour:{color:'#09473D',fontWeight:'700',fontSize:17},
  adjust:{padding:12,borderRadius:24,backgroundColor:'white'},
  note:{color:'#41615C',fontSize:13,lineHeight:18,paddingBottom:10},
});
