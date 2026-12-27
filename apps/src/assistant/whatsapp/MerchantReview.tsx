import React, {useState, useRef} from 'react';
import {Alert, Linking, Pressable, StyleSheet, View, ActivityIndicator} from 'react-native';
import {gql, useApolloClient} from '@apollo/client';
import {Text, TextInput} from '../../components/common/AppText';
import {colors} from '../../config/theme';

const REVIEW = gql`
  query WhatsAppMerchantReview($token: String!) {
    whatsAppMerchantReview(token: $token) {
      merchant
      summary
      cash
      card
      provider
      url
      request
      clabe
    }
  }
`;
const PREPARE = gql`
  mutation PrepareWhatsAppMerchant($token: String!, $mode: String!, $body: String!) {
    prepareWhatsAppMerchant(token: $token, mode: $mode, body: $body) {
      success
      error
    }
  }
`;

type Review = {
  merchant: string;
  summary: string;
  cash: boolean;
  card: boolean;
  provider: string;
  url: string;
  request?: string;
  clabe: string;
};
type Mode = 'details' | 'order' | 'reserve';

export function checkoutHost(url: string, provider: string) {
  const clip =
    /^https:\/\/(?:pago\.clip\.mx|pago\.payclip\.com|qr\.payclip\.com)\/[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}$/;
  const mercado =
    /^https:\/\/(?:mpago\.la\/[A-Za-z0-9_-]{4,100}|(?:www\.)?mercadopago\.com\.mx\/(?:checkout\/v1\/redirect\?pref_id=[\w-]+|link\/[\w-]+)|link\.mercadopago\.com\.mx\/[\w-]+)$/;
  return (provider === 'Clip' && clip.test(url)) || (provider === 'Mercado Pago' && mercado.test(url))
    ? url.split('/')[2]
    : '';
}

export function CheckoutLink({
  text,
  br,
  merchant = '',
  provider,
  verify,
}: {
  text: string;
  br: boolean;
  merchant?: string;
  provider?: string;
  verify?: () => Promise<boolean>;
}) {
  const links = text.match(/https?:\/\/[^\s<>"]+/gi);
  if (links?.length !== 1) return null;
  const url = links[0].replace(/[.,!;)]+$/, '');
  const source = provider || (checkoutHost(url, 'Clip') ? 'Clip' : 'Mercado Pago');
  const host = checkoutHost(url, source);
  if (!host) return null;
  const reviewLink = () =>
    Alert.alert(
      source + ' · ' + host,
      (merchant ? merchant + '\n\n' : '') +
        (br
          ? 'Você vai sair do Confío. Confira a loja, o destino final e o total antes de pagar. Abrir o link não confirma o pagamento.'
          : 'Vas a salir de Confío. Verifica el comercio, el destino final y el total antes de pagar. Abrir el enlace no confirma el pago.'),
      [
        {text: 'Cancelar', style: 'cancel'},
        {
          text: br ? 'Abrir link' : 'Abrir enlace',
          onPress: async () => {
            try {
              if (verify && !(await verify())) return;
              await Linking.openURL(url);
            } catch {
              Alert.alert('Fío', br ? 'Não consegui abrir o link.' : 'No pude abrir el enlace.');
            }
          },
        },
      ],
    );
  return (
    <Pressable accessibilityRole="button" style={s.button} onPress={reviewLink}>
      <Text style={s.buttonLabel}>
        {(br ? 'Revisar pagamento externo' : 'Revisar pago externo') + ' · ' + host}
      </Text>
    </Pressable>
  );
}

export function MerchantReview({
  token,
  label,
  br,
  onPrepared,
}: {
  token: string;
  label: string;
  br: boolean;
  onPrepared?: () => void;
}) {
  const client = useApolloClient();
  const [data, setData] = useState<Review | null>(null);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const [mode, setMode] = useState<Mode>('order');
  const [detail, setDetail] = useState('');
  const [done, setDone] = useState(false);
  const [error, setError] = useState('');
  const l = (es: string, pt: string) => (br ? pt : es);
  const stale = l(
    'Revisa el mensaje más reciente en WhatsApp. Esta opción puede haber vencido.',
    'Veja a mensagem mais recente no WhatsApp. Esta opção pode ter expirado.',
  );
  const open = async () => {
    if (lock.current) return;
    if (data) {
      setData(null);
      setDetail('');
      setError('');
      return;
    }
    setBusy(true);
    lock.current = true;
    setError('');
    try {
      const res = await client.query<{whatsAppMerchantReview: Review | null}>({
        query: REVIEW,
        fetchPolicy: 'no-cache',
        variables: {token},
      });
      if (res.data?.whatsAppMerchantReview) setData(res.data.whatsAppMerchantReview);
      else setError(stale);
    } catch {
      setError(stale);
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };
  const prepare = async (kind: Mode) => {
    if (lock.current || done) return;
    setBusy(true);
    lock.current = true;
    setError('');
    try {
      const res = await client.mutate<{prepareWhatsAppMerchant: {success: boolean; error?: string}}>({
        mutation: PREPARE,
        variables: {token, mode: kind, body: kind === 'details' ? '' : detail.trim()},
        fetchPolicy: 'no-cache',
      });
      if (res.data?.prepareWhatsAppMerchant.success) {
        setDone(true);
        setDetail('');
        onPrepared?.();
      } else setError(res.data?.prepareWhatsAppMerchant.error || stale);
    } catch {
      setError(stale);
    } finally {
      lock.current = false;
      setBusy(false);
    }
  };
  const action = (title: string, press: () => void, disabled = false) => (
    <Pressable
      accessibilityRole="button"
      onPress={press}
      disabled={busy || disabled}
      style={[s.button, (busy || disabled) && {opacity: 0.5}]}
    >
      <Text style={s.buttonLabel}>{title}</Text>
    </Pressable>
  );
  return (
    <View style={s.card}>
      {action(
        (data ? l('Cerrar', 'Fechar') : l('Revisar opciones', 'Ver opções')) + ' · ' + label,
        open,
      )}
      {busy && <ActivityIndicator />}
      {!!error && (
        <Text accessibilityRole="alert" style={s.note}>
          {error}
        </Text>
      )}
      {data && (
        <>
          <Text style={s.title}>{data.merchant}</Text>
          {!!data.summary && <Text style={s.note}>{data.summary}</Text>}
          {!!data.request && !data.clabe && !data.cash && <Text style={s.note}>{data.request}</Text>}
          {!!data.clabe && (
            <>
              <Text style={s.title} selectable>
                SPEI · {data.clabe}
              </Text>
              <Text style={s.note}>
                {l(
                  'Verifica el titular con la tienda. Confío no ha validado su identidad.',
                  'Confira o titular com a loja. O Confío não validou a identidade.',
                )}
              </Text>
            </>
          )}
          {!!data.url && (
            <CheckoutLink
              text={data.url}
              provider={data.provider}
              merchant={data.merchant}
              br={br}
              verify={async () => {
                const result = await client.query<{whatsAppMerchantReview: Review | null}>({
                  query: REVIEW,
                  variables: {token},
                  fetchPolicy: 'no-cache',
                  context: {queryDeduplication: false},
                });
                if (result.data?.whatsAppMerchantReview?.url === data.url) return true;
                setData(null);
                setError(stale);
                return false;
              }}
            />
          )}
          {!data.clabe && data.card && (
            <Text style={s.note}>
              {l(
                'La tarjeta de 16 dígitos no sirve para este envío. Pide la CLABE de 18.',
                'Para este envio é preciso uma CLABE de 18 dígitos, não o cartão de 16.',
              )}
            </Text>
          )}
          {done ? (
            <Text style={s.title}>
              {l(
                'Borrador listo. Revisa la tarjeta en el chat y toca Enviar.',
                'Rascunho pronto. Revise o cartão no chat e toque em Enviar.',
              )}
            </Text>
          ) : (
            <>
              {!!data.request &&
                !data.clabe &&
                (!data.cash || data.card) &&
                action(l('Pedir datos de pago', 'Pedir dados de pagamento'), () => prepare('details'))}
              {data.cash && (
                <>
                  <Text style={s.title}>
                    {l('Coordinar pago en efectivo', 'Combinar pagamento em dinheiro')}
                  </Text>
                  <View style={s.tabs}>
                    {(['order', 'reserve'] as const).map((k) => (
                      <Pressable
                        key={k}
                        accessibilityRole="button"
                        accessibilityState={{selected: mode === k}}
                        style={[s.tab, mode === k && s.selected]}
                        onPress={() => setMode(k)}
                      >
                        <Text style={s.title}>{k === 'order' ? l('Pedido', 'Pedido') : 'Reserva'}</Text>
                      </Pressable>
                    ))}
                  </View>
                  <TextInput
                    style={s.input}
                    maxLength={360}
                    multiline
                    value={detail}
                    onChangeText={setDetail}
                    placeholder={
                      mode === 'order'
                        ? l('Producto, cantidad y hora de recogida', 'Produto, quantidade e retirada')
                        : l('Fecha, hora y personas', 'Data, horário e pessoas')
                    }
                  />
                  {action(
                    l('Preparar mensaje', 'Preparar mensagem'),
                    () => prepare(mode),
                    !detail.trim(),
                  )}
                </>
              )}
              <Text style={s.note}>
                {l(
                  'Revisa el borrador antes de enviarlo. El comercio debe confirmar.',
                  'Revise antes de enviar. A loja precisa confirmar.',
                )}
              </Text>
            </>
          )}
        </>
      )}
    </View>
  );
}
const s = StyleSheet.create({
  card: {borderRadius: 18, backgroundColor: colors.surface, padding: 12, gap: 10, marginVertical: 6},
  title: {fontSize: 15, fontWeight: '700', color: colors.onHeroField},
  note: {fontSize: 14, lineHeight: 20, color: colors.gray700},
  button: {
    backgroundColor: colors.onHeroField,
    borderRadius: 14,
    minHeight: 44,
    justifyContent: 'center',
    padding: 12,
  },
  buttonLabel: {fontWeight: '700', color: colors.white, textAlign: 'center'},
  tabs: {flexDirection: 'row', gap: 8},
  tab: {flex: 1, alignItems: 'center', padding: 12, borderRadius: 14, backgroundColor: colors.white},
  selected: {backgroundColor: colors.primaryLight},
  input: {
    minHeight: 64,
    borderWidth: 1,
    borderColor: colors.primary,
    borderRadius: 12,
    padding: 12,
    color: colors.dark,
    backgroundColor: colors.white,
  },
});
