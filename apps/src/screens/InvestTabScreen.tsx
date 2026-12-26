import React, { useCallback, useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { useFocusEffect, useIsFocused, useNavigation } from '@react-navigation/native';
import { Text } from '../components/common/AppText';
import { colors } from '../config/theme';
import { InvestScreen } from './InvestScreen';
import { DiscoverScreen } from './DiscoverScreen';
import { CommunityPreviewCard } from '../components/CommunityPreviewCard';
import { markCommunitySeen, refreshCommunityPeek, type ShownPost, useCommunityPeek } from '../services/communityPeek';
import { CONVERSATION_HOME_ENABLED } from '../config/features';
import { DrawerHeader } from '../home/DrawerHeader';
import { FioCommunity } from '../components/FioCommunity';
import { HomeStatsSection } from '../components/HomeStatsSection';
import { useSavingsPortfolio } from '../hooks/useSavingsPortfolio';
import { useFloatingPrimaryInset } from '../home/useFloatingPrimaryInset';

export type InvestSegment = 'invest' | 'community';

const SEGMENTS: { key: InvestSegment; label: string }[] = [
  { key: 'invest', label: 'Invertir' },
  { key: 'community', label: 'Comunidad' },
];

/**
 * The second tab: Invertir and Comunidad side by side. Comunidad — what
 * members share about Recargar, Retirar, acciones, crypto, Bitcoin, oro — sits
 * next to the products it talks about. Confío News and Julian's posts are not
 * here: they live in the assistant bubble's channels.
 *
 * Both panes stay mounted so switching keeps each one's scroll position.
 *
 * Comunidad must not sit dormant one tap away: a preview card at the top of
 * Invertir shows the latest member posts, the segment carries a "Nuevo" /
 * count pill, and the Invertir tab icon a badge (BottomTabNavigator).
 */
export const InvestTabScreen = ({ route }: { route?: { params?: { segment?: InvestSegment; at?: number } } }) => {
  return CONVERSATION_HOME_ENABLED ? <InvestDrawerScreen route={route} /> : <InvestSegmentsScreen route={route} />;
};

/**
 * The conversation home: Invertir and Comunidad are two entries in the
 * menu, so this screen shows one of them under its own title, with no
 * segment bar and no preview of one inside the other. Fío leads the community. Network figures are opt-in.
 */
const InvestDrawerScreen = ({ route }: { route?: { params?: { segment?: InvestSegment; at?: number } } }) => {
  const [segment, setSegment] = useState<InvestSegment>(route?.params?.segment ?? 'invest');
  const requested = route?.params?.segment;
  const requestedAt = route?.params?.at;
  const isFocused = useIsFocused();
  const { stocks } = useSavingsPortfolio();
  const floatingInset = useFloatingPrimaryInset();
  const [communityRefresh, setCommunityRefresh] = useState(0);
  React.useEffect(() => {
    if (segment === 'community') setCommunityRefresh((n) => n + 1);
  }, [segment]);
  React.useEffect(() => {
    if (requested) setSegment(requested);
  }, [requested, requestedAt]);
  useFocusEffect(useCallback(() => { void refreshCommunityPeek(); }, []));
  // Same rule as the segments: only posts actually on screen clear the badge.
  const [shown, setShown] = useState<ShownPost[]>([]);
  const visible = isFocused && segment === 'community';
  React.useEffect(() => {
    if (visible && shown.length) void markCommunitySeen(shown);
  }, [visible, shown]);

  return (
    <View style={styles.screen}>
      <DrawerHeader
        title={segment === 'community' ? 'Comunidad' : 'Invertir'}
        backgroundColor={colors.heroField}
        isLight
      />
      {/* No Comunidad preview on top of Invertir here: Comunidad is its own
          entry in the menu, with its own badge. */}
      <View style={[styles.pane, segment !== 'invest' && styles.hidden]}>
        <InvestScreen shown={segment === 'invest'} />
      </View>
      <View style={[styles.pane, segment !== 'community' && styles.hidden]}>
        <DiscoverScreen
          sections={['community']}
          refreshSignal={communityRefresh}
          onShown={setShown}
          topAccessory={<FioCommunity visible={visible} refresh={communityRefresh}
            stats={<HomeStatsSection variant="strip" refreshNonce={communityRefresh} stocksEnabled={stocks.enabled} />} />}
          bottomInset={floatingInset}
        />
      </View>
    </View>
  );
};

const InvestSegmentsScreen = ({ route }: { route?: { params?: { segment?: InvestSegment; at?: number } } }) => {
  const navigation = useNavigation<any>();
  const [segment, setSegment] = useState<InvestSegment>(route?.params?.segment ?? 'invest');
  const requested = route?.params?.segment;
  // A link may ask again for the segment it asked for before (the user left it meanwhile): `at` tells them apart.
  const requestedAt = route?.params?.at;
  const peek = useCommunityPeek();
  const isFocused = useIsFocused();
  // Switching segments is no navigation focus: tell the Comunidad pane to
  // re-read its top, so the posts the badge counted are there to see.
  const [communityRefresh, setCommunityRefresh] = useState(0);
  React.useEffect(() => {
    if (segment === 'community') setCommunityRefresh((n) => n + 1);
  }, [segment]);
  // A deep link (or the assistant) can ask for a segment while mounted.
  React.useEffect(() => {
    if (requested) setSegment(requested);
  }, [requested, requestedAt]);
  useFocusEffect(useCallback(() => { void refreshCommunityPeek(); }, []));
  // Looking at Comunidad is what clears the badges — only while it is
  // actually on screen (this tab focused AND the segment selected), and only
  // for the posts the feed shows: one the peek found but the feed hasn't
  // loaded (scrolled deep, a failed re-read) keeps its badge.
  const [shown, setShown] = useState<ShownPost[]>([]);
  const visible = isFocused && segment === 'community';
  React.useEffect(() => {
    if (visible && shown.length) void markCommunitySeen(shown);
  }, [visible, shown]);
  const pill = peek.unread > 0 ? (peek.unread >= 10 ? '9+' : String(peek.unread))
    : peek.neverOpened ? 'Nuevo' : null;

  return (
    <View style={styles.screen}>
      <View style={styles.segmentBar}>
        <View style={styles.segmentTrack} accessibilityRole="tablist">
          {SEGMENTS.map(({ key, label }) => {
            const selected = key === segment;
            return (
              <Pressable
                key={key}
                onPress={() => setSegment(key)}
                style={[styles.segment, selected && styles.segmentSelected]}
                accessibilityRole="tab"
                accessibilityState={{ selected }}
              >
                <View style={styles.segmentLabel}>
                  <Text style={[styles.segmentText, selected && styles.segmentTextSelected]}>{label}</Text>
                  {key === 'community' && pill && !selected ? (
                    <View style={styles.pill}><Text style={styles.pillText}>{pill}</Text></View>
                  ) : null}
                </View>
              </Pressable>
            );
          })}
        </View>
      </View>
      <View style={[styles.pane, segment !== 'invest' && styles.hidden]}>
        <InvestScreen
          shown={segment === 'invest'}
          topAccessory={(
            <CommunityPreviewCard
              onOpen={() => setSegment('community')}
              onCompose={() => navigation.navigate('CommunityCompose')}
            />
          )}
        />
      </View>
      <View style={[styles.pane, segment !== 'community' && styles.hidden]}>
        <DiscoverScreen sections={['community']} refreshSignal={communityRefresh} onShown={setShown}
          topAccessory={<FioCommunity visible={visible} refresh={communityRefresh} />} />
      </View>

    </View>
  );
};

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.neutral },
  segmentBar: {
    backgroundColor: colors.heroField,
    paddingHorizontal: 16,
    paddingBottom: 10,
  },
  segmentTrack: {
    flexDirection: 'row',
    backgroundColor: 'rgba(6, 78, 59, 0.14)',
    borderRadius: 999,
    padding: 3,
  },
  segment: {
    flex: 1,
    alignItems: 'center',
    paddingVertical: 8,
    borderRadius: 999,
  },
  segmentSelected: { backgroundColor: colors.white },
  segmentLabel: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  pill: { backgroundColor: colors.secondary, borderRadius: 999, paddingHorizontal: 6, paddingVertical: 1 },
  pillText: { fontSize: 11, fontWeight: '700', color: colors.white },
  segmentText: { fontSize: 14, fontWeight: '600', color: colors.onHeroField },
  segmentTextSelected: { color: colors.textFlat },
  pane: { flex: 1 },
  hidden: { display: 'none' },
});

export default InvestTabScreen;
