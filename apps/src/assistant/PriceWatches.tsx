import React, {useState} from 'react';
import {ActivityIndicator, Pressable, StyleSheet, Text, View} from 'react-native';
import {gql, useMutation, useQuery} from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';
import {colors} from '../config/theme';

const LIST = gql`query FioPriceWatches {
  fioPriceWatches { id title store price checked expires }
}`;
const STOP = gql`mutation FioStopPrice($id: ID!) {
  fioStopPrice(id: $id) { ok }
}`;
type Watch = {id:string; title:string; store:string; price:string; checked?:string; expires:string};

export default function PriceWatches({br, shop}: {br:boolean; shop:()=>void}) {
  const {data, loading, error, refetch} = useQuery<{fioPriceWatches: Watch[]}>(LIST, {fetchPolicy:'no-cache'});
  const [stop, {loading: saving}] = useMutation(STOP);
  const [failed, setFailed] = useState(false);
  const cancel = async (id:string) => {
    setFailed(false);
    try {
      await stop({variables:{id}});
      await refetch();
    } catch { setFailed(true); }
  };
  const date = (value:string) => new Date(value).toLocaleDateString(br?'pt-BR':'es-MX');
  return <View style={{gap:12}}>
    <View style={s.hero}>
      <Icon name="bell" size={25} color="#96E5C9"/>
      <Text style={s.heading}>{br?'Eu aviso se o preço baixar':'Te aviso si baja el precio'}</Text>
      <Text style={s.info}>{br
        ? 'Compare preços no chat e toque em “Seguir preço” no produto. Até 3 alertas por 30 dias. Verifico uma vez por dia, sem comprar.'
        : 'Compara precios en el chat y toca “Seguir precio” en el producto. Hasta 3 alertas por 30 días. Reviso una vez al día, sin comprar.'}</Text>
    </View>
    {loading && <ActivityIndicator/>}
    {(error || failed) && <Pressable accessibilityRole="button" onPress={() => {setFailed(false);void refetch().catch(()=>setFailed(true));}}>
      <Text style={s.link}>{br?'Não consegui atualizar. Tentar de novo':'No pude actualizar. Reintentar'}</Text>
    </Pressable>}
    {data?.fioPriceWatches.map(w => <View key={w.id} style={s.card}>
      <Text style={s.name}>{w.title}</Text>
      <Text style={s.link}>{w.store} · {w.price}</Text>
      <Text style={s.detail}>{w.checked ? (br?'Última oferta encontrada em ':'Última oferta encontrada el ')+date(w.checked)
        : (br?'Preço inicial':'Precio inicial')} · {br?'Até ':'Hasta '}{date(w.expires)}</Text>
      <Pressable accessibilityRole="button" disabled={saving} onPress={() => void cancel(w.id)}>
        <Text style={s.stop}>{br?'Parar de acompanhar':'Dejar de seguir'}</Text>
      </Pressable>
    </View>)}
    <Pressable accessibilityRole="button" style={s.button} onPress={shop}>
      <Text style={s.cta}>{br?'Comparar com o Fío no chat':'Comparar con Fío en el chat'}</Text>
    </Pressable>
  </View>;
}
const s=StyleSheet.create({
  hero:{backgroundColor:'#10564B',padding:18,borderRadius:22,gap:10},
  heading:{color:'white',fontWeight:'700',fontSize:20},
  info:{color:'#DEFFF5',lineHeight:21},
  card:{backgroundColor:colors.background,padding:16,borderRadius:18,gap:5},
  name:{fontWeight:'700',fontSize:16,color:colors.text.primary},
  detail:{color:colors.text.secondary,lineHeight:20},
  link:{color:colors.primaryDark,fontWeight:'700',fontSize:15},
  stop:{color:'#8C3426',fontWeight:'600',paddingVertical:13},
  button:{backgroundColor:'#CFF5E6',padding:16,borderRadius:22},
  cta:{textAlign:'center',fontWeight:'700',color:'#10564B',fontSize:16},
});
