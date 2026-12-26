import React, {useEffect, useState} from 'react';
import {ActivityIndicator, Pressable, StyleSheet, View} from 'react-native';
import {gql, useQuery} from '@apollo/client';
import {useNavigation} from '@react-navigation/native';
import Icon from 'react-native-vector-icons/Feather';
import {Text} from './common/AppText';
import {colors as c} from '../config/theme';
import {useAppLanguage} from '../i18n/useAppLanguage';
import {useAccount} from '../contexts/AccountContext';
import {communityEvent} from '../services/fioCommunity';
import FioScene from '../assistant/FioScene';
import FioWorkPanel from '../assistant/FioWorkPanel';

const STORIES = gql`
  query FioStories($offset: Int!) {
    discoverFeed(section: "fio_stories", limit: 3, offset: $offset) {
      items {
        id
        sourceName
        body
      }
      hasMore
    }
  }
`;

function Stories({pt}: {pt: boolean}) {
  const navigation = useNavigation<any>();
  const [offset, setOffset] = useState(0);
  const {data, loading, error, refetch} = useQuery(STORIES, {
    variables: {offset},
    fetchPolicy: 'no-cache',
    notifyOnNetworkStatusChange: true,
  });
  const feed = data?.discoverFeed;
  return (
    <>
      <Text style={s.caption}>{pt ? 'Relatos da comunidade' : 'Historias de la comunidad'}</Text>
      {loading ? (
        <ActivityIndicator color={c.primaryDeep} />
      ) : error || !feed ? (
        <Pressable accessibilityRole="button" style={s.row} onPress={() => void refetch().catch(() => {})}>
          <Text style={s.link}>{pt ? 'Tentar novamente' : 'Volver a cargar historias'}</Text>
        </Pressable>
      ) : !feed.items.length ? (
        <Text style={s.body}>
          {pt
            ? 'Ainda não há relatos aqui. O que o Fío resolveu para você?'
            : 'Aún no hay historias aquí. ¿Qué te ayudó a resolver Fío?'}
        </Text>
      ) : (
        feed.items.map((item: {id: string; sourceName: string; body: string}) => (
          <Pressable
            key={item.id}
            accessibilityRole="button"
            style={s.story}
            onPress={() => {
              communityEvent('story_open');
              navigation.navigate('DiscoverPostDetail', {contentItemId: Number(item.id)});
            }}>
            <Text style={s.link}>{item.sourceName}</Text>
            <Text numberOfLines={3} style={s.body}>
              {item.body.replace(/^#ConFio /, '')}
            </Text>
          </Pressable>
        ))
      )}
      <View style={s.line}>
        {offset > 0 && (
          <Pressable style={s.row} accessibilityRole="button" onPress={() => setOffset(offset - 3)}>
            <Text style={s.link}>{pt ? 'Voltar' : 'Anterior'}</Text>
          </Pressable>
        )}
        {feed?.hasMore && !loading && (
          <Pressable style={s.row} accessibilityRole="button" onPress={() => setOffset(offset + 3)}>
            <Text style={s.link}>{pt ? 'Ver mais' : 'Ver más'} →</Text>
          </Pressable>
        )}
      </View>
    </>
  );
}

type Example = 'split' | 'reply' | 'trip';
export function FioCommunity({
  visible,
  stats,
  refresh,
}: {
  visible: boolean;
  stats?: React.ReactNode;
  refresh: number;
}) {
  const pt = useAppLanguage() === 'pt';
  const {activeAccount} = useAccount();
  const navigation = useNavigation<any>();
  const [stories, setStories] = useState(false);
  const [figures, setFigures] = useState(false);
  const [idea, setIdea] = useState<Example>();
  const [trial, setTrial] = useState<Example>();
  useEffect(() => {
    if (visible) communityEvent('visit');
    else {
      setTrial(undefined);
      setFigures(false);
    }
  }, [visible, activeAccount?.id]);
  const examples = {
    split: pt
      ? ['Dividir a conta', 'Uma pizza de 90 para três. Confira quanto cada um paga e compartilhe a divisão.']
      : [
          'Dividir la cuenta',
          'Una pizza de 90 entre tres. Revisa cuánto le toca a cada uno y comparte el reparto.',
        ],
    reply: pt
      ? [
          'Responder com jeito',
          'Chegou um “Você pode cobrir meu turno amanhã?”. Experimente um rascunho antes de responder.',
        ]
      : [
          'Responder con tacto',
          'Te llega un “¿Puedes cubrir mi turno mañana?”. Prueba un borrador antes de contestar.',
        ],
    trip: pt
      ? ['Organizar um passeio', 'Mercado, museu e café. Ajuste o horário de saída e o tempo em cada parada.']
      : ['Organizar un paseo', 'Mercado, museo y café. Ajusta la hora de salida y el tiempo en cada parada.'],
  };
  const personal = activeAccount?.type?.toLowerCase() === 'personal' && !activeAccount.isEmployee;
  return (
    <View style={s.wrap}>
      <View style={s.hero}>
        <FioScene scene={stories ? 'deal' : 'welcome'} size={68} active={visible} slideIn={false} />
        <View style={s.flex}>
          <Text style={s.title}>{pt ? 'O que o Fío pode fazer?' : '¿Qué puede hacer Fío?'}</Text>
          <Text style={s.body}>
            {pt ? 'Experimente uma ideia ou conte como foi.' : 'Prueba una idea o cuenta cómo te fue.'}
          </Text>
        </View>
      </View>
      <View style={s.line}>
        {[false, true].map(isStory => (
          <Pressable
            key={String(isStory)}
            accessibilityRole="tab"
            accessibilityState={{selected: stories === isStory}}
            style={[s.tab, stories === isStory && s.selected]}
            onPress={() => {
              setStories(isStory);
              communityEvent(isStory ? 'stories' : 'ideas');
            }}>
            <Text style={s.link}>
              {isStory ? (pt ? 'Experiências' : 'Experiencias') : pt ? 'Ideias com Fío' : 'Ideas con Fío'}
            </Text>
          </Pressable>
        ))}
      </View>
      {visible && stories ? (
        <Stories key={refresh} pt={pt} />
      ) : (
        (Object.keys(examples) as Example[]).map(key => (
          <View key={key}>
            <Pressable
              accessibilityRole="button"
              accessibilityState={{expanded: idea === key}}
              style={s.row}
              onPress={() => {
                if (idea !== key) communityEvent('ideas');
                setIdea(idea === key ? undefined : key);
              }}>
              <Icon
                name={{split: 'users', reply: 'message-circle', trip: 'map-pin'}[key]}
                size={18}
                color={c.primaryDeep}
              />
              <Text style={[s.flex, s.label]}>{examples[key][0]}</Text>
              <Icon name={idea === key ? 'minus' : 'plus'} size={16} color={c.primaryDeep} />
            </Pressable>
            {idea === key && (
              <>
                <Text style={s.body}>{examples[key][1]}</Text>
                {personal ? (
                  <Pressable
                    accessibilityRole="button"
                    style={s.row}
                    onPress={() => {
                      communityEvent(`try_${key}`);
                      setTrial(key);
                    }}>
                    <Text style={s.link}>{pt ? 'Testar com o Fío' : 'Probar con Fío'} →</Text>
                  </Pressable>
                ) : (
                  <Text style={s.caption}>
                    {pt ? 'Use sua conta pessoal para testar.' : 'Usa tu cuenta personal para probarlo.'}
                  </Text>
                )}
              </>
            )}
          </View>
        ))
      )}
      {visible && personal && trial && (
        <FioWorkPanel
          key={String(activeAccount?.id)}
          br={pt}
          inline={false}
          openSeq={0}
          onDraft={() => {}}
          example={trial}
          dismiss={() => setTrial(undefined)}
          onComplete={() => communityEvent(`done_${trial}`)}
        />
      )}
      <Pressable
        accessibilityRole="button"
        style={s.write}
        onPress={() => {
          communityEvent('compose');
          navigation.navigate('CommunityCompose', {fioStory: true});
        }}>
        <Icon name="edit-3" color={c.white} size={16} />
        <Text style={s.white}>{pt ? 'Contar minha experiência' : 'Contar mi experiencia'}</Text>
      </Pressable>
      {stats && (
        <Pressable
          accessibilityRole="button"
          accessibilityState={{expanded: figures}}
          style={s.row}
          onPress={() => {
            if (!figures) communityEvent('stats');
            setFigures(!figures);
          }}>
          <Icon name="bar-chart-2" size={16} color={c.primaryDeep} />
          <Text style={[s.caption, s.flex]}>{pt ? 'Confío em números' : 'Confío en cifras'}</Text>
          <Icon name={figures ? 'chevron-up' : 'chevron-down'} size={16} color={c.primaryDeep} />
        </Pressable>
      )}
      {visible && figures && stats}
    </View>
  );
}
const s = StyleSheet.create({
  wrap: {paddingHorizontal: 16, paddingTop: 12, gap: 5, backgroundColor: c.white},
  hero: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    backgroundColor: c.primarySoft,
    borderRadius: 20,
    padding: 12,
  },
  line: {flexDirection: 'row', gap: 10, justifyContent: 'space-between'},
  flex: {flex: 1},
  title: {fontSize: 19, fontWeight: '700', color: c.primaryDeep},
  body: {fontSize: 15, lineHeight: 21, color: c.textFlat},
  label: {fontSize: 15, fontWeight: '600', color: c.textFlat},
  tab: {
    flex: 1,
    minHeight: 46,
    justifyContent: 'center',
    alignItems: 'center',
    borderBottomWidth: 2,
    borderColor: c.borderLight,
  },
  selected: {borderColor: c.primaryDark},
  link: {color: c.primaryDeep, fontWeight: '700', fontSize: 15},
  row: {flexDirection: 'row', minHeight: 44, alignItems: 'center', gap: 10},
  story: {paddingVertical: 10, gap: 3, borderBottomWidth: 1, borderColor: c.borderLight},
  caption: {fontSize: 14, color: c.textSecondary},
  write: {
    flexDirection: 'row',
    gap: 8,
    justifyContent: 'center',
    alignItems: 'center',
    backgroundColor: c.primaryDeep,
    borderRadius: 14,
    minHeight: 46,
  },
  white: {color: c.white, fontWeight: '700', fontSize: 15},
});
