import React, { useState } from 'react';
import { Alert, Image, Linking, Pressable, ScrollView, StyleSheet, View } from 'react-native';
import { useNavigation } from '@react-navigation/native';
import Icon from 'react-native-vector-icons/Feather';
import FioFace from '../assistant/FioFace';
import { Text } from '../components/common/AppText';
import { colors } from '../config/theme';
import { useAppLanguage } from '../i18n/useAppLanguage';
import { Header } from '../navigation/Header';
import { logHomeNav } from '../services/homeNavAnalytics';

export default function OfficialChannelsScreen() {
  const navigation = useNavigation();
  const pt = useAppLanguage() === 'pt';
  const [choice, choose] = useState<boolean>();
  const brasil = choice ?? pt;
  const handle = brasil ? 'confio4brasil' : 'confio4world';
  const channel = brasil ? 'UCX1uLqWxvP4u1mR3UAtwS6A' : 'UCNiWc8tG8ZRpMjXNlpBXRYg';
  const page = brasil ? '1496253223571435' : '105522788079123';
  const links = [
    { name: 'TikTok', icon: require('../assets/png/TikTok.png'), url: 'https://www.tiktok.com/@' + handle },
    { name: 'Instagram', icon: require('../assets/png/Instagram.png'), url: 'https://www.instagram.com/' + handle + '/' },
    { name: 'YouTube', icon: require('../assets/png/YouTube.png'), url: 'https://www.youtube.com/channel/' + channel },
    { name: 'Facebook', icon: require('../assets/png/Facebook.png'), url: 'https://www.facebook.com/' + page },
  ];
  return (
    <View style={{ flex: 1, backgroundColor: '#F6FAF9' }}>
      <Header navigation={navigation as any} title={pt ? 'Confío nas redes' : 'Confío en redes'} backgroundColor={colors.heroField} isLight showBackButton />
      <ScrollView contentContainerStyle={s.content}>
        <View style={s.face}><FioFace size={88} mood="idle" /></View>
        <Text style={s.title} accessibilityLiveRegion="polite">@{handle}</Text>
        <Text style={s.subtitle}>{pt ? 'Veja o que você pode pedir ao Fío no dia a dia.' : 'Descubre qué puedes pedirle a Fío en tu día a día.'}</Text>
        <View style={s.switcher}>
          {[false, true].map(br => (
            <Pressable key={String(br)} accessibilityRole="button" accessibilityState={{ selected: br === brasil }}
              style={[s.option, br === brasil && s.active]} onPress={() => choose(br)}>
              <Text style={s.label}>{br ? 'Português' : 'Español'}</Text>
            </Pressable>
          ))}
        </View>
        {links.map(({ name, icon, url }) => (
          <Pressable key={name} accessibilityRole="link" accessibilityLabel={name + (brasil ? ' · Confío Brasil' : ' · Confío')}
            style={({ pressed }) => [s.row, pressed && s.active]} onPress={() => {
              logHomeNav('drawer', 'official_' + (brasil ? 'br_' : 'es_') + name.toLowerCase());
              Linking.openURL(url).catch(() => Alert.alert(pt ? 'Não foi possível abrir o link' : 'No se pudo abrir el enlace', url));
            }}>
            <Image source={icon} style={s.icon} resizeMode="contain" />
            <Text style={[s.label, { flex: 1 }]}>{name}</Text>
            <Icon name="external-link" size={18} color="#47665D" />
          </Pressable>
        ))}
      </ScrollView>
    </View>
  );
}

const s = StyleSheet.create({
  content: { padding: 24, paddingBottom: 48, alignItems: 'center' },
  face: { backgroundColor: colors.primaryLight, borderRadius: 50, padding: 6 },
  title: { fontSize: 23, color: '#14352D', fontWeight: '700', marginTop: 12 },
  subtitle: { color: '#47665D', textAlign: 'center', marginTop: 6, lineHeight: 21 },
  switcher: { flexDirection: 'row', backgroundColor: colors.neutralDark, borderRadius: 28, padding: 4, marginVertical: 20 },
  option: { flex: 1, minHeight: 46, alignItems: 'center', justifyContent: 'center', borderRadius: 24 },
  active: { backgroundColor: colors.primary },
  label: { color: colors.dark, fontWeight: '600', fontSize: 16 },
  row: { flexDirection: 'row', alignItems: 'center', width: '100%', backgroundColor: 'white', padding: 18, marginBottom: 10, borderRadius: 18 },
  icon: { width: 26, height: 26, marginRight: 16 },
});
