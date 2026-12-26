// Sharing the person's own invitation and @usuario, from wherever it is
// offered (Invitar, a card in the chat).
import { getLanguage } from '../i18n/language';
import { Linking, Share } from 'react-native';
import { buildInviteLink, buildReferralShareMessage, normalizeInviteUsername } from '../utils/inviteLinks';
import { AnalyticsService } from './analyticsService';

/** True while the person has Cuenta inteligente invitations to give (the
 * gift block is then true). Unknown (slow, failed, older server) = false:
 * the message never promises what may not be there. */
export async function canGiftSmartAccount(timeoutMs = 2000): Promise<boolean> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const { fetchSmartAccountInvitations } = await import('./smartAccount');
    const read = await Promise.race([
      fetchSmartAccountInvitations(),
      new Promise<null>((resolve) => { timer = setTimeout(() => resolve(null), timeoutMs); }),
    ]);
    const inv = read && read.ok ? read.data : null;
    return !!inv && !!inv.isFree && !!inv.canInvite && inv.left > 0;
  } catch {
    return false;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

/** Opens WhatsApp with the person's invitation (their link and code), the
 * same message from every invite button; the phone's share sheet where
 * WhatsApp is not there to open. `surface`: where the tap happened, for the
 * share-tap count. A screen may suppress the gift, but a positive hint
 * can go stale and must be checked again before sharing. */
export async function shareReferralOnWhatsApp(
  username: string | null | undefined, surface: string, gift?: boolean,
): Promise<void> {
  try {
    AnalyticsService.logFunnelEvent('referral_whatsapp_share_tapped', {
      surface,
      referral_code: normalizeInviteUsername(username),
    }, {
      sourceType: 'referral_link',
      channel: 'whatsapp',
    });
  } catch (_e) {
    // never block sharing
  }
  const includeGift = gift !== false && !!username && await canGiftSmartAccount();
  const language = getLanguage();
  const message = buildReferralShareMessage(username, { gift: includeGift, language });
  const encoded = encodeURIComponent(message);
  const scheme = `whatsapp://send?text=${encoded}`;
  try {
    await Linking.openURL((await Linking.canOpenURL(scheme)) ? scheme : `https://wa.me/?text=${encoded}`);
  } catch (_error) {
    try {
      await Share.share({ message, title: language === 'pt' ? 'Convite do Confío' : 'Invitación Confío' });
    } catch (_shareError) {
      // closed without sharing
    }
  }
}

/** What someone needs to send this person money: their @usuario, and a link
 * that works for someone who does not have Confío yet. */
export function ownUsernameMessage(username: string): string {
  const clean = username.replace('@', '');
  return `Mi usuario en Confío es @${clean}. Búscame ahí para enviarme dinero.\n${buildInviteLink({ username: clean, source: 'share' })}`;
}

/** The phone's share sheet with that message. False when there is no @usuario to share. */
export async function shareOwnUsername(username: string | null | undefined): Promise<boolean> {
  if (!username) {
    return false;
  }
  try {
    await Share.share({ message: ownUsernameMessage(username) });
  } catch (_e) {
    // closed without sharing
  }
  return true;
}

