import React, {useEffect, useMemo, useRef, useState} from 'react';
import {
  AccessibilityInfo,
  Animated,
  AppState,
  Image,
  PanResponder,
  Pressable,
  StyleSheet,
  View,
} from 'react-native';
import Icon from 'react-native-vector-icons/Feather';
import FioScene, {type Scene} from '../assistant/FioScene';
import {Text} from '../components/common/AppText';
import {colors} from '../config/theme';

type Example = {scene: Scene; topic: string; ask: string; answer: string};
const es: Example[] = [
  {
    scene: 'negotiate',
    topic: 'Flores',
    ask: 'Fío, quiero enviarle flores a mamá mañana.',
    answer:
      'Hablé con 3 florerías por WhatsApp. El ramo de girasoles queda en $25 con envío gratis. ¿Autorizas el pago?',
  },
  {
    scene: 'brief',
    topic: 'WhatsApp',
    ask: '¿Me perdí algo en el grupo de la escuela?',
    answer:
      'De los 87 mensajes, dos son clave. Mañana salen a las 12 y hay que llevar una foto. ¿Te lo recuerdo a las 8?',
  },
  {
    scene: 'search',
    topic: 'Compras',
    ask: '¿Dónde me conviene comprar estos audífonos?',
    answer:
      'En Amazon cuestan menos, pero con el envío te ahorras $12 en Mercado Libre. ¿Te muestro las dos opciones?',
  },
  {
    scene: 'wait',
    topic: 'Envíos',
    ask: 'Mándale 20 dólares a @maria para la cena.',
    answer:
      'Preparé el envío de 20 USD a @maria. Revisa el destinatario y el monto. Solo envío el dinero si lo autorizas.',
  },
];
const pt: Example[] = [
  {
    scene: 'negotiate',
    topic: 'Flores',
    ask: 'Fío, quero mandar flores pra minha avó hoje. Até R$ 100.',
    answer:
      'Negociei com duas floriculturas pelo WhatsApp. Consegui orquídeas por R$ 89 com entrega grátis hoje. Posso preparar o Pix?',
  },
  {
    scene: 'brief',
    topic: 'WhatsApp',
    ask: 'O que ficou decidido no grupo do churrasco?',
    answer:
      'O pessoal mudou o churrasco pra domingo às 13h. Você ficou de levar o gelo. Quer que eu te lembre de manhã?',
  },
  {
    scene: 'search',
    topic: 'Compras',
    ask: 'Acha uma cafeteira por menos de R$ 200?',
    answer:
      'Comparei a Amazon e o Mercado Livre. A mais barata sai por R$ 169 com frete. Quer ver o modelo?',
  },
  {
    scene: 'wait',
    topic: 'Pix',
    ask: 'Fío, paga esse QR Code do almoço por Pix.',
    answer:
      'Confira os dados do Pix. São R$ 38,50 para o Café da Praça. Só faço o pagamento com a sua autorização.',
  },
];

export function LoginPreview({br, active, compact}: {br: boolean; active: boolean; compact: boolean}) {
  const items = br ? pt : es;
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);
  const [front, setFront] = useState(AppState.currentState === 'active');
  const [reduced, setReduced] = useState(true);
  const [reader, setReader] = useState(true);
  const fade = useRef(new Animated.Value(1)).current;
  const item = items[index];
  const playing = active && front && !paused && !reduced && !reader;
  useEffect(() => {
    let live = true;
    const app = AppState.addEventListener('change', (state) => setFront(state === 'active'));
    const motion = AccessibilityInfo.addEventListener('reduceMotionChanged', setReduced);
    const voice = AccessibilityInfo.addEventListener('screenReaderChanged', setReader);
    AccessibilityInfo.isReduceMotionEnabled()
      .then((value) => {
        if (live) setReduced(value);
      })
      .catch(() => {});
    AccessibilityInfo.isScreenReaderEnabled()
      .then((value) => {
        if (live) setReader(value);
      })
      .catch(() => {});
    return () => {
      live = false;
      app.remove();
      motion.remove();
      voice.remove();
    };
  }, []);
  useEffect(() => {
    if (!playing) return;
    const timer = setTimeout(() => setIndex((i) => (i + 1) % items.length), 8500);
    return () => clearTimeout(timer);
  }, [playing, index, items]);
  useEffect(() => {
    if (!playing) {
      fade.setValue(1);
      return;
    }
    fade.setValue(0);
    const anim = Animated.timing(fade, {toValue: 1, delay: 420, duration: 280, useNativeDriver: true});
    anim.start();
    return () => anim.stop();
  }, [playing, index, fade]);
  const swipe = useMemo(
    () =>
      PanResponder.create({
        onMoveShouldSetPanResponder: (_, g) =>
          Math.abs(g.dx) > 12 && Math.abs(g.dx) > 1.5 * Math.abs(g.dy),
        onPanResponderGrant: () => setPaused(true),
        onPanResponderRelease: (_, g) => {
          if (Math.abs(g.dx) > 36)
            setIndex((i) => (i + (g.dx < 0 ? 1 : -1) + items.length) % items.length);
        },
      }),
    [items],
  );
  return (
    <View style={s.wrap} {...swipe.panHandlers}>
      <View style={s.brand}>
        <Image source={require('../assets/png/CONFIO.png')} style={s.logo} accessible={false} />
        <Text style={s.name}>Confío</Text>
      </View>
      <View style={[s.hero, compact && s.tight]}>
        <FioScene
          key={item.scene}
          scene={item.scene}
          size={compact ? 92 : 132}
          active={playing}
          slideIn={false}
        />
        <View style={s.flex}>
          <Text accessibilityRole="header" style={[s.title, compact && s.small]}>
            {br ? 'Oi, sou o Fío!' : '¡Hola, soy Fío!'}
          </Text>
          <Text style={s.tag}>
            {br
              ? 'Seu assistente de IA. Você pede, eu resolvo.'
              : 'Tu asistente de IA. Tú me dices, yo me encargo.'}
          </Text>
        </View>
      </View>
      <View style={s.chat}>
        <View style={s.row}>
          <Text style={s.topic}>
            {br ? 'Exemplo' : 'Ejemplo'} · {item.topic}
          </Text>
          {!reduced && !reader && (
            <Pressable
              accessibilityRole="button"
              style={s.control}
              accessibilityLabel={paused ? (br ? 'Reproduzir' : 'Reanudar') : 'Pausar'}
              onPress={() => setPaused((p) => !p)}
            >
              <Icon name={paused ? 'play' : 'pause'} color={colors.onHeroField} size={17} />
            </Pressable>
          )}
        </View>
        <View style={s.ask}>
          <Text style={s.request}>{item.ask}</Text>
        </View>
        <Animated.View
          style={[
            s.answer,
            {
              opacity: fade,
              transform: [{translateY: fade.interpolate({inputRange: [0, 1], outputRange: [6, 0]})}],
            },
          ]}
        >
          <Text style={s.author}>Fío</Text>
          <Text style={s.response}>{item.answer}</Text>
        </Animated.View>
        <View style={s.dots}>
          {items.map((example, i) => (
            <Pressable
              key={example.scene}
              accessibilityRole="button"
              accessibilityLabel={example.topic}
              accessibilityState={{selected: i === index}}
              style={s.control}
              onPress={() => {
                setPaused(true);
                setIndex(i);
              }}
            >
              <View style={[s.dot, index === i && s.current]} />
            </Pressable>
          ))}
        </View>
      </View>
    </View>
  );
}

const s = StyleSheet.create({
  wrap: {width: '100%', maxWidth: 480, alignSelf: 'center', paddingHorizontal: 20},
  brand: {flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 7},
  logo: {width: 26, height: 26, borderRadius: 7},
  name: {fontWeight: '800', fontSize: 24, letterSpacing: -1, color: colors.onHeroField},
  hero: {flexDirection: 'row', alignItems: 'center', gap: 8, marginVertical: 14},
  tight: {marginVertical: 4},
  flex: {flex: 1},
  title: {fontWeight: '800', fontSize: 29, letterSpacing: -1, color: colors.onHeroField},
  small: {fontSize: 24},
  tag: {marginTop: 4, fontSize: 15, lineHeight: 20, color: colors.dark, fontWeight: '500'},
  chat: {backgroundColor: colors.primaryLight, borderRadius: 26, paddingHorizontal: 14},
  row: {flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', minHeight: 44},
  topic: {color: colors.onHeroField, fontWeight: '700', fontSize: 14, marginLeft: 4, flexShrink: 1},
  ask: {
    borderRadius: 19,
    borderBottomRightRadius: 5,
    backgroundColor: colors.onHeroField,
    alignSelf: 'flex-end',
    maxWidth: '90%',
    paddingHorizontal: 15,
    paddingVertical: 11,
  },
  request: {fontSize: 16, lineHeight: 21, color: colors.white},
  answer: {
    marginTop: 10,
    backgroundColor: colors.white,
    alignSelf: 'flex-start',
    maxWidth: '94%',
    borderRadius: 19,
    borderBottomLeftRadius: 5,
    paddingHorizontal: 15,
    paddingVertical: 12,
  },
  author: {color: colors.flowIn.textSmall, fontSize: 14, fontWeight: '700', marginBottom: 3},
  response: {color: colors.dark, fontSize: 16, lineHeight: 21},
  dots: {flexDirection: 'row', justifyContent: 'center'},
  control: {height: 44, width: 44, alignItems: 'center', justifyContent: 'center'},
  dot: {width: 9, height: 9, borderRadius: 5, backgroundColor: colors.onHeroField, opacity: 0.3},
  current: {opacity: 1, width: 30},
});
