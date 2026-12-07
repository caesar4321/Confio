// "Invitar": the invite link and code on a screen of its own, opened
// from the last row of the menu and from Perfil. Someone who may invite to
// Cuenta inteligente sees their invitations first (decision D6), whether or
// not they opened the account themselves.
import React from 'react';
import { ScrollView, StyleSheet, View } from 'react-native';
import { useNavigation } from '@react-navigation/native';
import { ReferralProgramCard } from '../components/ReferralProgramCard';
import { InviteCard } from '../components/smartAccount/Invitations';
import { useSmartRead } from '../components/smartAccount/useSmartRead';
import { colors } from '../config/theme';
import { Header } from '../navigation/Header';
import { fetchSmartAccountInvitations, fetchSmartAccountInvitees } from '../services/smartAccount';

export default function InviteScreen() {
  const navigation = useNavigation();
  // Null on a server without invitations: the screen is as before.
  const invitations = useSmartRead(fetchSmartAccountInvitations);
  const inv = invitations.data;
  const showInvites = !!inv?.isFree && !!inv.canInvite;
  const settled = inv !== undefined || invitations.failed;
  const invitees = useSmartRead(fetchSmartAccountInvitees, { skip: !showInvites });
  return (
    <View style={styles.screen}>
      <Header navigation={navigation as any} title="Invitar" backgroundColor={colors.heroField} isLight showBackButton />
      <ScrollView contentContainerStyle={styles.content} showsVerticalScrollIndicator={false}>
        {showInvites && inv ? (
          <View style={styles.invites}>
            <InviteCard invitations={inv} invitees={invitees.data} surface="invite_screen" />
          </View>
        ) : null}
        {/* One WhatsApp button: with the invitations card on top, this keeps only the person's own rows.
            Until the first answer it stays compact too, so the old button never shows and then jumps away;
            a failed read or an older server (null) gets the full card. */}
        <ReferralProgramCard
          surface="invite"
          compact={!settled || (showInvites && !!inv && inv.left > 0 && !!inv.username)}
          gift={inv === undefined ? undefined : showInvites && !!inv && inv.left > 0}
        />
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.neutral },
  content: { paddingTop: 16, paddingBottom: 24 },
  invites: { paddingHorizontal: 16, marginBottom: 16 },
});
