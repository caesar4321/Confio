// «Correo de Confío IA»: her own address and the mail that came to it. The list (by day, with who wrote, what it is
// about and what the agent did with it) and one mail at a time, read as plain text: no remote image or script ever
// loads, and a link opens only after she sees where it goes. One full-screen modal.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AccessibilityInfo, ActivityIndicator, Alert, Animated, AppState, FlatList, Linking, Modal, Platform, Pressable, ScrollView,
  StyleSheet, View,
} from 'react-native';
import { useApolloClient } from '@apollo/client';
import Clipboard from '@react-native-clipboard/clipboard';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import Svg, { Circle, Defs, LinearGradient as SvgLinearGradient, Rect, Stop } from 'react-native-svg';
import Icon from 'react-native-vector-icons/Feather';

import { Text } from '../../components/common/AppText';
import { colors } from '../../config/theme';
import {
  DELETE_MAILBOX_MAIL, GET_MAILBOX, GET_MAILBOX_MAIL, MAILBOX_FILE_LINK,
  type Mailbox, type MailboxAttachment, type MailboxFilter, type MailboxMail,
} from './api';
import {
  ARRIVES, FILTERS, NEARLY_FULL, PAGE, arrivedAt, avatarTone, countWords, emptyWords, fileIcon, forwardedVia, fullDateWords, initial,
  linkHost, linkLooksOdd, linkParts, senderAddress, senderDomain, senderName, sizeWords, usageShare, usageWords,
  whenWords, withDays,
  type ListItem,
} from './rules';
import FirstMail from './FirstMail';
import ClaimAddress from './ClaimAddress';
import ForwardGuide, { ForwardCard } from './ForwardGuide';
import { mailboxSession } from './session';

const FAILED = 'No pude abrir tu correo de Confío IA. Revisa tu conexión e inténtalo de nuevo.';

type Props = { onDraft?: () => void; userId: string; onClose: () => void };

export default function MailboxSheet({ userId, onClose, onDraft }: Props) {
  const [justClaimed, setJustClaimed] = useState(false);
  const client = useApolloClient();
  const open = useRef(true);
  const asked = useRef(0);
  const session = mailboxSession(userId);
  const [box, setBox] = useState<Mailbox | null>(null);
  const [mails, setMails] = useState<MailboxMail[]>([]);
  const [filter, setFilterState] = useState<MailboxFilter>(session.filter);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [more, setMore] = useState(false);
  // A page that brought nothing new (mail arrived and shifted the pages): stop asking until the next reload.
  const [exhausted, setExhausted] = useState(false);
  const [failed, setFailed] = useState(false);
  const [copied, setCopied] = useState(false);
  const copiedTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [openId, setOpenId] = useState<string | null>(session.mailId);
  const [guide, setGuide] = useState(false);
  // Every mail she has, for the header: the list's own total changes with the filter.
  const [allTotal, setAllTotal] = useState<number | null>(null);
  // Opened before the list arrived (from the chat): read, whatever an answer asked earlier says.
  const readHere = useRef(new Set<string>());
  // Deleted here: an answer asked before the delete never brings them back.
  const goneHere = useRef(new Set<string>());

  useEffect(() => () => {
    open.current = false;
    if (copiedTimer.current) clearTimeout(copiedTimer.current);
  }, []);

  const loadingNow = useRef(loading);
  loadingNow.current = loading;
  const refreshingNow = useRef(refreshing);
  refreshingNow.current = refreshing;
  const moreNow = useRef(more);   // a next page asked before the delete: the reload supersedes it (its ticket)
  moreNow.current = more;
  const filterNow = useRef(filter);
  filterNow.current = filter;
  const openNow = useRef(openId);
  openNow.current = openId;
  const load = useCallback(async (offset: number, only: MailboxFilter, after?: MailboxMail) => {
    const { data } = await client.query<any>({
      query: GET_MAILBOX,
      variables: { offset, limit: PAGE, only, after: after?.id, afterAt: after?.receivedAt },
      fetchPolicy: 'no-cache',
    });
    const found = (data?.agentMailbox ?? null) as Mailbox | null;
    if (!found) return null;
    let fixed = 0;
    const mails = found.mails.map((mail) => {
      if (mail.read || !readHere.current.has(mail.id)) return mail;
      fixed += 1;
      return { ...mail, read: true };
    }).filter((mail) => !goneHere.current.has(mail.id)
      && (only !== 'unread' || !mail.read || openNow.current === mail.id));
    // An answer asked before she read one here: under «Sin leer» it stays out. `fetched` is the page the server sent.
    return { ...found, mails, unread: Math.max(0, found.unread - fixed), fetched: found.mails.length };
  }, [client]);

  const counted = useCallback((found: Mailbox, only: MailboxFilter) => {
    if (typeof found.allTotal === 'number') setAllTotal(found.allTotal);
    else if (only === 'all') setAllTotal(found.total);
  }, []);

  // Only the latest request lands: a slow answer for another filter never replaces the list she is looking at.
  const reload = useCallback(async (only: MailboxFilter, pulled = false) => {
    const ticket = ++asked.current;
    if (pulled) setRefreshing(true); else setLoading(true);
    try {
      const found = await load(0, only);
      if (open.current && ticket === asked.current) {
        if (found) {
          setBox(found);
          setMails(found.mails);
          counted(found, only);
          // A short page is the end; the server's total shrinks as she reads (unread) and cannot say it.
          setExhausted(found.fetched < PAGE);
        }
        setFailed(!found);
      }
    } catch {
      if (open.current && ticket === asked.current) setFailed(true);
    } finally {
      if (open.current && ticket === asked.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [load, counted]);

  useEffect(() => { void reload(filter); }, [reload, filter]);

  const setFilter = (next: MailboxFilter) => {
    if (next === filter) return;
    session.filter = next;
    setLoading(true);
    setMails([]);
    setFilterState(next);
  };

  // FlatList pagination: the next page when the end comes near, until all of them are here.
  const loadMore = async () => {
    if (more || loading || refreshing || exhausted || !box) return;
    const ticket = asked.current;
    setMore(true);
    try {
      // After the last one she has: a mail read or deleted meanwhile shifts nothing.
      const found = await load(mails.length, filter, mails[mails.length - 1]);
      if (open.current && found && ticket === asked.current) {
        const seen = new Set(mails.map((mail) => mail.id));
        const added = found.mails.filter((mail) => !seen.has(mail.id));
        // Nothing new (all read here meanwhile) stops it too: the same page would only come again. A pull reloads.
        if (!added.length || found.fetched < PAGE) setExhausted(true);
        setMails((current) => [...current, ...added.filter((mail) => !current.some((one) => one.id === mail.id))]);
        setBox(found);
        counted(found, filter);
      }
    } catch {
      // The list stays as it is; scrolling again retries.
    } finally {
      if (open.current) setMore(false);
    }
  };

  const show = (id: string | null) => {
    if (id === null && openId && filter === 'unread' && readHere.current.has(openId)) {
      // Back from a mail she just read under «Sin leer»: it leaves that list (the next page follows the last one left).
      const gone = openId;
      setMails((current) => current.filter((mail) => mail.id !== gone));
    }
    session.mailId = id;
    setOpenId(id);
  };

  // Opening a mail marks it read on the server; the list and the count follow without asking again.
  const mailsNow = useRef(mails);
  mailsNow.current = mails;

  // Counts only (one mail asked for): the list and where she scrolled stay as they are.
  // A count asked before a delete lands after it: stale (its totals still hold the deleted one), so dropped.
  const countsAsked = useRef(0);
  const refreshCounts = useCallback(async () => {
    const ticket = ++countsAsked.current;
    try {
      const found = await load(0, 'all');
      if (open.current && found && ticket === countsAsked.current) {
        setBox((current) => (current ? { ...current, unread: found.unread, usedBytes: found.usedBytes } : current));
        counted(found, 'all');
      }
    } catch {
      // The next reload brings them.
    }
  }, [load, counted]);

  const markRead = useCallback((id: string) => {
    if (!open.current) return;
    readHere.current.add(id);
    if (filterNow.current === 'unread' && openNow.current !== id) {
      // Read after she already went back (a slow answer): it leaves «Sin leer» now, as show(null) would have done.
      setMails((current) => current.filter((mail) => mail.id !== id));
    }
    const here = mailsNow.current.find((mail) => mail.id === id);
    if (!here) {
      // Not in the list she has (opened from the chat, or further down): the server's count is the truth.
      void refreshCounts();
      return;
    }
    if (here.read) {
      return;
    }
    setMails((current) => current.map((mail) => (mail.id === id ? { ...mail, read: true } : mail)));
    setBox((current) => (current ? { ...current, unread: Math.max(0, current.unread - 1) } : current));
  }, [refreshCounts]);

  // Gone from the list where she is (no reload to the top); 0 deleted means it was already gone.
  const removeOne = async (gone: MailboxMail): Promise<boolean> => {
    try {
      const { data } = await client.mutate<any>({ mutation: DELETE_MAILBOX_MAIL, variables: { ids: [gone.id] } });
      if (typeof data?.deleteAgentMail?.deleted !== 'number') throw new Error('none');
      goneHere.current.add(gone.id);
      countsAsked.current += 1;
      if (open.current && (loadingNow.current || refreshingNow.current || moreNow.current)) {
        // A list asked before the delete is still coming: ask again, so its totals and storage are today's too.
        void reload(filterNow.current, refreshingNow.current);
      }
      if (open.current) {
        const listed = mailsNow.current.find((mail) => mail.id === gone.id) ?? gone;
        const unreadGone = listed.read || readHere.current.has(gone.id) ? 0 : 1;
        setMails((current) => current.filter((mail) => mail.id !== gone.id));
        setBox((current) => (current ? {
          ...current,
          total: Math.max(0, current.total - 1),
          unread: Math.max(0, current.unread - unreadGone),
          usedBytes: Math.max(0, current.usedBytes - (listed.size || 0)),
        } : current));
        setAllTotal((current) => (current === null ? current : Math.max(0, current - 1)));
      }
      return true;
    } catch {
      Alert.alert('No pude borrarlo', 'Revisa tu conexión e inténtalo de nuevo.');
      return false;
    }
  };

  const askRemove = (mail: MailboxMail, after?: () => void) => {
    Alert.alert(
      '¿Borrar este correo?',
      `«${mail.subject || 'Sin asunto'}» se borra de tu correo de Confío IA y no se puede recuperar.`,
      [
        { text: 'Cancelar', style: 'cancel' },
        { text: 'Borrar', style: 'destructive', onPress: async () => { if (await removeOne(mail)) after?.(); } },
      ],
    );
  };

  const deleteAll = () => {
    Alert.alert(
      '¿Borrar todos tus correos?',
      'Se borran de tu correo de Confío IA y no se pueden recuperar. Tu dirección sigue igual.',
      [
        { text: 'Cancelar', style: 'cancel' },
        {
          text: 'Borrar todos', style: 'destructive', onPress: async () => {
            try {
              await client.mutate({ mutation: DELETE_MAILBOX_MAIL, variables: { all: true } });
              countsAsked.current += 1;   // a count asked before is stale now
            } catch {
              Alert.alert('No pude borrarlos', 'Revisa tu conexión e inténtalo de nuevo.');
            }
            if (open.current) void reload(filterNow.current);
          },
        },
      ],
    );
  };

  const copy = () => {
    if (!box?.address) return;
    Clipboard.setString(box.address);
    setCopied(true);
    AccessibilityInfo.announceForAccessibility?.('Dirección copiada');
    if (copiedTimer.current) clearTimeout(copiedTimer.current);
    copiedTimer.current = setTimeout(() => { if (open.current) setCopied(false); }, 2000);
  };

  // Back from the guide or from the browser: Google's confirmation mail may have just arrived.
  const sawGuide = useRef(false);
  const openGuide = () => {
    sawGuide.current = true;
    setGuide(true);
  };
  const closeGuide = () => {
    setGuide(false);
    void reload(filter);
  };
  useEffect(() => {
    const listener = AppState.addEventListener('change', (state) => {
      // Only after the guide sent her to Gmail or iCloud: otherwise coming back keeps her list as it was.
      if (state === 'active' && open.current && sawGuide.current) {
        sawGuide.current = false;   // once: later returns to the app keep her list and where she was
        void reload(filter);
      }
    });
    return () => listener.remove();
  }, [reload, filter]);

  const items = useMemo(() => withDays(mails), [mails]);
  const listed = openId ? mails.find((mail) => mail.id === openId) ?? null : null;
  const complete = !!box && exhausted;

  return (
    <Modal
      visible
      animationType="slide"
      onRequestClose={openId ? () => show(null) : guide ? closeGuide : onClose}
    >
      <SafeAreaProvider>
          {/* The list stays mounted under a mail or the guide: back lands where she was. */}
          <View
            style={styles.screen}
            importantForAccessibility={openId || guide ? 'no-hide-descendants' : 'auto'}
            accessibilityElementsHidden={!!(openId || guide)}
          >
            <Hero box={box} allTotal={allTotal} copied={copied} onCopy={copy} onClose={onClose} />
            <View style={styles.sheet}>
              {loading && !box ? (
                <Skeleton />
              ) : failed && !mails.length ? (
                <Problem text={FAILED} onRetry={() => void reload(filter)} />
              ) : box && !box.available && box.needsAddress && box.domain ? (
                <ClaimAddress
                  domain={box.domain}
                  suggestions={box.suggestions ?? []}
                  onClaimed={() => { setJustClaimed(true); void reload(filterNow.current); }}
                />
              ) : box && !box.available ? (
                <Problem text={box.business
                  ? 'Tu correo de Confío IA está en tu cuenta personal. Cambia a ella para abrirlo.'
                  : 'Tu correo de Confío IA todavía no está disponible. Vuelve a intentarlo más tarde.'} />
              ) : (
                <FlatList
                  data={items}
                  keyExtractor={(item) => item.key}
                  ListHeaderComponent={box ? (
                    <Top
                      box={box}
                      filter={filter}
                      onFilter={setFilter}
                      stale={failed}
                      onGuide={box.address && filter === 'all' && mails.length ? openGuide : undefined}
                      onDeleteAll={(allTotal ?? box.total) > 0 ? deleteAll : undefined}
                    />
                  ) : null}
                  ListEmptyComponent={loading ? <Skeleton rows={3} /> : justClaimed && box?.address && filter === 'all' ? (
                    <FirstMail copied={copied} copy={copy} guide={openGuide} draft={onDraft} />
                  ) : (
                    <Empty filter={filter} onGuide={box?.address && filter === 'all' ? openGuide : undefined} />
                  )}
                  ListFooterComponent={(
                    <View style={styles.footer}>
                      {more ? <ActivityIndicator color={colors.successText} /> : null}
                      {mails.length > 8 && complete ? <Text style={styles.endText}>No hay más correos</Text> : null}
                    </View>
                  )}
                  renderItem={({ item }) => (
                    <Item item={item} address={box?.address ?? null} onOpen={(mail) => show(mail.id)} onLongPress={(mail) => askRemove(mail)} />
                  )}
                  onEndReached={() => void loadMore()}
                  onEndReachedThreshold={0.5}
                  onRefresh={() => void reload(filter, true)}
                  refreshing={refreshing}
                  initialNumToRender={20}
                  maxToRenderPerBatch={10}
                  windowSize={21}
                  contentContainerStyle={styles.list}
                />
              )}
            </View>
          </View>
          {guide && box?.address && !openId ? (
            <View style={StyleSheet.absoluteFill} accessibilityViewIsModal>
              <ForwardGuide address={box.address} quotaBytes={box.quotaBytes} onBack={closeGuide} />
            </View>
          ) : null}
          {openId ? (
            <View style={StyleSheet.absoluteFill} accessibilityViewIsModal>
              <MailView
                key={openId}
                id={openId}
                listed={listed}
                business={!!box?.business}
                address={box?.address ?? null}
                onBack={() => show(null)}
                onRead={markRead}
                onDelete={(mail) => askRemove(mail, () => show(null))}
              />
            </View>
          ) : null}
      </SafeAreaProvider>
    </Modal>
  );
}

function Hero({ box, allTotal, copied, onCopy, onClose }: {
  box: Mailbox | null; allTotal: number | null; copied: boolean; onCopy: () => void; onClose: () => void;
}) {
  return (
    <View style={styles.hero}>
      <Svg style={StyleSheet.absoluteFill}>
        <Defs>
          <SvgLinearGradient id="mailboxField" x1="0" y1="0" x2="1" y2="1">
            <Stop offset="0" stopColor={colors.heroField} />
            <Stop offset="1" stopColor={colors.heroFieldDark} />
          </SvgLinearGradient>
        </Defs>
        <Rect width="100%" height="100%" fill="url(#mailboxField)" />
        <Circle cx="94%" cy="4%" r="110" stroke={colors.white} strokeWidth="26" strokeOpacity="0.10" fill="none" />
        <Circle cx="2%" cy="100%" r="64" stroke={colors.white} strokeWidth="16" strokeOpacity="0.08" fill="none" />
      </Svg>
      <SafeAreaView edges={['top']}>
        <View style={styles.heroTop}>
          <View style={styles.heroIcon}><Icon name="inbox" size={22} color={colors.primaryDeep} /></View>
          <View style={styles.flex}>
            <Text style={styles.heroTitle} accessibilityRole="header">Correo de Confío IA</Text>
            <Text style={styles.heroCount}>
              {box?.available && allTotal !== null ? countWords(allTotal, box.unread) : ' '}
            </Text>
          </View>
          <Pressable style={styles.heroClose} onPress={onClose} accessibilityRole="button" accessibilityLabel="Cerrar">
            <Icon name="x" size={22} color={colors.onHeroField} />
          </Pressable>
        </View>
        {box?.available && box.address ? (
          <Pressable
            style={({ pressed }) => [styles.address, pressed && styles.pressed]}
            onPress={onCopy}
            accessibilityRole="button"
            accessibilityLabel={`Tu dirección: ${box.address}. Toca para copiarla`}
          >
            <Icon name="at-sign" size={16} color={colors.primaryDeep} />
            <Text
              style={styles.addressText}
              numberOfLines={1}
              ellipsizeMode="middle"
              adjustsFontSizeToFit
              minimumFontScale={0.8}
            >
              {box.address}
            </Text>
            <View style={styles.copyPill}>
              <Icon name={copied ? 'check' : 'copy'} size={13} color={colors.white} />
              <Text style={styles.copyText} accessibilityLiveRegion="polite">{copied ? 'Copiada' : 'Copiar'}</Text>
            </View>
          </Pressable>
        ) : box ? <View style={styles.addressGap} /> : <View style={[styles.address, styles.addressWaiting]} />}
      </SafeAreaView>
    </View>
  );
}

function Top({ box, filter, onFilter, stale, onDeleteAll, onGuide }: {
  box: Mailbox;
  filter: MailboxFilter;
  onFilter: (next: MailboxFilter) => void;
  stale: boolean;
  onDeleteAll?: () => void;
  onGuide?: () => void;
}) {
  const share = usageShare(box.usedBytes, box.quotaBytes);
  const full = share >= NEARLY_FULL;
  const width = `${share > 0 ? Math.max(2, Math.round(share * 100)) : 0}%` as const;
  return (
    <View style={styles.top}>
      <View style={styles.usage}>
        <View style={styles.usageRow}>
          <Icon name="hard-drive" size={14} color={full ? colors.warning.icon : colors.textSecondary} />
          <Text style={[styles.usageText, styles.flex]}>{usageWords(box.usedBytes, box.quotaBytes)}</Text>
          {onDeleteAll ? (
            <Pressable
              style={styles.deleteAll}
              onPress={onDeleteAll}
              hitSlop={8}
              accessibilityRole="button"
              accessibilityLabel="Borrar todos los correos"
            >
              <Icon name="trash-2" size={14} color={colors.error.icon} />
              <Text style={styles.deleteAllText}>Borrar todos</Text>
            </Pressable>
          ) : null}
        </View>
        <View
          style={styles.bar}
          accessibilityRole="progressbar"
          accessibilityValue={{ min: 0, max: 100, now: Math.round(share * 100) }}
          accessibilityLabel={`Espacio usado: ${usageWords(box.usedBytes, box.quotaBytes)}`}
        >
          <View style={[styles.barFill, full && styles.barFull, { width }]} />
        </View>
        {full ? <Text style={styles.usageHint}>Si se llena, borro primero los correos más antiguos.</Text> : null}
      </View>
      {onGuide && (box.allTotal ?? box.total) < 5 ? <ForwardCard onOpen={onGuide} /> : null}
      {onGuide && (box.allTotal ?? box.total) >= 5 ? (
        <Pressable style={styles.guideLink} onPress={onGuide} accessibilityRole="button">
          <Icon name="corner-up-right" size={14} color={colors.successText} />
          <Text style={styles.guideLinkText}>Recibe aquí tu Gmail o iCloud</Text>
        </Pressable>
      ) : null}
      {stale ? (
        <View style={styles.stale} accessibilityLiveRegion="polite">
          <Icon name="wifi-off" size={14} color={colors.warning.icon} />
          <Text style={styles.staleText}>No pude actualizar. Desliza hacia abajo para reintentar.</Text>
        </View>
      ) : null}
      {/* One line that scrolls: four chips never wrap into two rows on a small phone. */}
      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={styles.filters}
        accessibilityRole="tablist"
      >
        {FILTERS.map((option) => {
          const on = option.key === filter;
          const count = option.key === 'unread' && box.unread ? ` ${box.unread}` : '';
          return (
            <Pressable
              key={option.key}
              style={[styles.filter, on && styles.filterOn]}
              onPress={() => onFilter(option.key)}
              accessibilityRole="tab"
              accessibilityState={{ selected: on }}
            >
              <Text style={[styles.filterText, on && styles.filterTextOn]}>{option.label}{count}</Text>
            </Pressable>
          );
        })}
      </ScrollView>
    </View>
  );
}

function Item({ item, address, onOpen, onLongPress }: {
  item: ListItem; address: string | null; onOpen: (mail: MailboxMail) => void; onLongPress: (mail: MailboxMail) => void;
}) {
  if (item.kind === 'day') {
    return <Text style={styles.day} accessibilityRole="header">{item.label}</Text>;
  }
  const { mail } = item;
  const via = forwardedVia(mail, address);
  const other = mail.sent && mail.recipient ? mail.recipient : mail.sender;
  const name = mail.sent ? `Para: ${senderName(other)}` : senderName(mail.sender);
  // A name nobody verified ("Confío", "Tu banco") is shown with the domain it really came from.
  const domain = !mail.sent && !mail.verifiedDomain && name !== senderAddress(mail.sender) ? senderDomain(mail.sender) : '';
  return (
    <Pressable
      style={({ pressed }) => [styles.row, pressed && styles.rowPressed]}
      onPress={() => onOpen(mail)}
      onLongPress={() => onLongPress(mail)}
      delayLongPress={400}
      accessibilityRole="button"
      accessibilityLabel={`${mail.read ? '' : 'Sin leer. '}${name}${domain ? `, de ${domain}` : ''}. ${mail.subject || 'Sin asunto'}. ${whenWords(mail.receivedAt)}${via ? `. Enviado a ${via}` : ''}`}
      accessibilityHint="Mantén presionado para borrarlo"
      accessibilityActions={[{ name: 'delete', label: 'Borrar' }]}
      onAccessibilityAction={(event) => { if (event.nativeEvent.actionName === 'delete') onLongPress(mail); }}
    >
      <Avatar sender={other} verified={!!mail.verifiedDomain} />
      <View style={styles.flex}>
        <View style={styles.rowTop}>
          <Text style={[styles.sender, !mail.read && styles.strong]} numberOfLines={1}>{name}</Text>
          {/* Its own text: a long name never pushes out the domain it really came from. */}
          {domain ? <Text style={styles.senderDomain} numberOfLines={1}>{domain}</Text> : null}
          <Text style={[styles.when, !mail.read && styles.whenUnread]}>{whenWords(mail.receivedAt)}</Text>
          {!mail.read ? <View style={styles.dot} /> : null}
        </View>
        <Text style={[styles.subject, !mail.read && styles.subjectUnread]} numberOfLines={1}>
          {mail.subject || 'Sin asunto'}
        </Text>
        {mail.preview ? <Text style={styles.preview} numberOfLines={2}>{mail.preview}</Text> : null}
        {mail.sent || mail.taskSite || mail.codeUsed || via || mail.attachments.length ? (
          <View style={styles.tags}>
            {mail.sent ? <Tag icon="send" text="Enviado por Confío IA" /> : null}
            {mail.taskSite ? <Tag icon="shopping-bag" text={mail.taskSite} /> : null}
            {mail.codeUsed ? <Tag icon="key" text="Código usado" /> : null}
            {/* Which of her addresses it was sent to, when it was not this one: several can forward here. */}
            {via ? <Tag icon="at-sign" text={via} muted /> : null}
            {mail.attachments.length ? (
              <Tag
                icon="paperclip"
                text={mail.attachments.length === 1 ? '1 archivo' : `${mail.attachments.length} archivos`}
                muted
              />
            ) : null}
          </View>
        ) : null}
      </View>
    </Pressable>
  );
}

function Avatar({ sender, verified, size = 42 }: { sender: string; verified: boolean; size?: number }) {
  const tone = avatarTone(sender);
  return (
    <View
      style={[styles.avatar, { width: size, height: size, borderRadius: size / 2, backgroundColor: tone.background }]}
      importantForAccessibility="no-hide-descendants"
    >
      <Text
        style={[styles.avatarText, { color: tone.text, fontSize: Math.round(size * 0.42) }]}
        maxFontSizeMultiplier={1}
      >
        {initial(sender)}
      </Text>
      {verified ? (
        <View style={styles.avatarBadge}><Icon name="check" size={9} color={colors.white} /></View>
      ) : null}
    </View>
  );
}

function Tag({ icon, text, muted = false }: { icon: string; text: string; muted?: boolean }) {
  return (
    <View style={[styles.tag, muted && styles.tagMuted]}>
      <Icon name={icon} size={11} color={muted ? colors.textSecondary : colors.successText} />
      <Text style={[styles.tagText, muted && styles.tagTextMuted]} numberOfLines={1}>{text}</Text>
    </View>
  );
}

function Empty({ filter, onGuide }: { filter: MailboxFilter; onGuide?: () => void }) {
  const words = emptyWords(filter);
  return (
    <View style={styles.empty}>
      <View style={styles.emptyIcon}>
        <Icon name={filter === 'unread' ? 'check-circle' : 'inbox'} size={30} color={colors.successText} />
      </View>
      <Text style={styles.emptyTitle}>{words.title}</Text>
      <Text style={styles.emptyText}>{words.text}</Text>
      {filter === 'all' ? (
        <View style={styles.arrives}>
          {ARRIVES.map((point, index) => (
            <View key={point.text} style={[styles.arrive, index > 0 && styles.arriveDivider]}>
              <View style={styles.arriveIcon}><Icon name={point.icon} size={16} color={colors.successText} /></View>
              <Text style={styles.arriveText}>{point.text}</Text>
            </View>
          ))}
        </View>
      ) : null}
      {onGuide ? <View style={styles.emptyGuide}><ForwardCard onOpen={onGuide} /></View> : null}
    </View>
  );
}

function Skeleton({ rows = 6 }: { rows?: number }) {
  const pulse = useRef(new Animated.Value(0.5)).current;
  useEffect(() => {
    const loop = Animated.loop(Animated.sequence([
      Animated.timing(pulse, { toValue: 1, duration: 650, useNativeDriver: true }),
      Animated.timing(pulse, { toValue: 0.5, duration: 650, useNativeDriver: true }),
    ]));
    loop.start();
    return () => loop.stop();
  }, [pulse]);
  return (
    <Animated.View style={[styles.skeleton, { opacity: pulse }]} accessible accessibilityLabel="Cargando tus correos">
      {Array.from({ length: rows }, (_, index) => (
        <View key={index} style={styles.skeletonRow}>
          <View style={styles.skeletonAvatar} />
          <View style={styles.flex}>
            <View style={[styles.skeletonLine, styles.skeletonShort]} />
            <View style={[styles.skeletonLine, styles.skeletonLong]} />
            <View style={[styles.skeletonLine, styles.skeletonMid]} />
          </View>
        </View>
      ))}
    </Animated.View>
  );
}

function Problem({ text, onRetry }: { text: string; onRetry?: () => void }) {
  return (
    <View style={styles.problem}>
      <View style={[styles.emptyIcon, styles.problemIcon]}><Icon name="cloud-off" size={28} color={colors.textSecondary} /></View>
      <Text style={styles.emptyText}>{text}</Text>
      {onRetry ? (
        <Pressable style={styles.retry} onPress={onRetry} accessibilityRole="button">
          <Icon name="refresh-cw" size={16} color={colors.white} />
          <Text style={styles.retryText}>Reintentar</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

function MailView({ id, listed, business, address, onBack, onRead, onDelete }: {
  id: string;
  listed: MailboxMail | null;
  business: boolean;
  address: string | null;
  onBack: () => void;
  onRead: (id: string) => void;
  onDelete: (mail: MailboxMail) => void;
}) {
  const client = useApolloClient();
  const open = useRef(true);
  const [mail, setMail] = useState<MailboxMail | null>(null);
  const [failed, setFailed] = useState(false);
  // The server answered that it is not there (deleted, or pushed out by the quota): retrying cannot help.
  const [gone, setGone] = useState(false);
  const [opening, setOpening] = useState<number | null>(null);
  const [copiedText, setCopiedText] = useState(false);

  const fetchMail = useCallback(async () => {
    setFailed(false);
    try {
      const { data } = await client.query<any>({ query: GET_MAILBOX_MAIL, variables: { id }, fetchPolicy: 'no-cache' });
      const found = (data?.agentMail ?? null) as MailboxMail | null;
      if (found) onRead(found.id);   // read on the server: the list hears it even if she already went back
      if (!open.current) return;
      setMail(found);
      setGone(!found);
      setFailed(!found);
    } catch {
      if (open.current) setFailed(true);
    }
  }, [client, id, onRead]);

  useEffect(() => {
    open.current = true;
    void fetchMail();
    return () => { open.current = false; };
  }, [fetchMail]);

  // A two-minute link opened by the phone's browser: a big file never passes through the app's memory.
  const openFile = async (file: MailboxAttachment) => {
    setOpening(file.index);
    try {
      const { data } = await client.mutate<any>({
        mutation: MAILBOX_FILE_LINK, variables: { mailId: id, index: file.index }, fetchPolicy: 'no-cache',
      });
      const url = data?.agentMailFileLink?.url;
      if (!url) throw new Error('none');
      await Linking.openURL(url);
    } catch {
      Alert.alert('No pude abrir el archivo', 'Puede que ya no esté guardado o que no haya conexión. Inténtalo de nuevo.');
    } finally {
      if (open.current) setOpening(null);
    }
  };

  const follow = (url: string) => {
    const check = linkLooksOdd(url) ? '\n\nRevisa bien el sitio: esta dirección no es lo que parece.' : '';
    const shownUrl = url.length > 120 ? `${url.slice(0, 117)}…` : url;
    Alert.alert('¿Abrir este enlace?', `Te lleva a ${linkHost(url)}${check}\n\n${shownUrl}`, [
      { text: 'Cancelar', style: 'cancel' },
      { text: 'Abrir', onPress: () => { Linking.openURL(url).catch(() => undefined); } },
    ]);
  };

  const shown = mail ?? listed;
  return (
    <View style={styles.readScreen}>
      <SafeAreaView edges={['top']} style={styles.readBar}>
        <View style={styles.readBarInner}>
          <Pressable style={styles.barButton} onPress={onBack} accessibilityRole="button" accessibilityLabel="Volver a tus correos">
            <Icon name="arrow-left" size={23} color={colors.textFlat} />
          </Pressable>
          <Text style={styles.readBarTitle} numberOfLines={1}>Correo de Confío IA</Text>
          {mail?.body ? (
            // The whole text to the clipboard: on Android, a body with links cannot be selected.
            <Pressable
              style={styles.barButton}
              onPress={() => {
                Clipboard.setString(mail.body || '');
                setCopiedText(true);
                AccessibilityInfo.announceForAccessibility?.('Texto copiado');
              }}
              accessibilityRole="button"
              accessibilityLabel={copiedText ? 'Texto copiado' : 'Copiar el texto del correo'}
            >
              <Icon name={copiedText ? 'check' : 'copy'} size={20} color={colors.textFlat} />
            </Pressable>
          ) : null}
          {shown ? (
            <Pressable style={styles.barButton} onPress={() => onDelete(shown)} accessibilityRole="button" accessibilityLabel="Borrar este correo">
              <Icon name="trash-2" size={21} color={colors.error.icon} />
            </Pressable>
          ) : <View style={styles.barButton} />}
        </View>
      </SafeAreaView>
      {gone ? (
        <Problem text={business
          ? 'Tu correo de Confío IA está en tu cuenta personal. Cambia a ella para abrirlo.'
          : 'Este correo ya no está: se borró o se reemplazó por correos más nuevos.'} />
      ) : failed && !mail ? (
        <Problem text="No pude abrir este correo. Revisa tu conexión e inténtalo de nuevo." onRetry={() => void fetchMail()} />
      ) : !shown ? (
        <ActivityIndicator style={styles.problem} color={colors.successText} />
      ) : (
        <ScrollView contentContainerStyle={styles.read}>
          <Text style={styles.readSubject} selectable accessibilityRole="header">{shown.subject || 'Sin asunto'}</Text>
          {shown.taskSite || shown.codeUsed ? (
            <View style={styles.tags}>
              {shown.taskSite ? <Tag icon="shopping-bag" text={`Sobre tu encargo en ${shown.taskSite}`} /> : null}
              {shown.codeUsed ? <Tag icon="key" text="Código enviado a tu encargo" /> : null}
            </View>
          ) : null}
          <View style={styles.from}>
            <Avatar sender={shown.sent && shown.recipient ? shown.recipient : shown.sender} verified={!!shown.verifiedDomain} size={46} />
            <View style={styles.flex}>
              <Text style={styles.fromName} numberOfLines={1}>
                {shown.sent ? `Para: ${senderName(shown.recipient || '')}` : senderName(shown.sender)}
              </Text>
              <Text style={styles.fromAddress} selectable numberOfLines={1}>
                {shown.sent ? senderAddress(shown.recipient || '') : senderAddress(shown.sender)}
              </Text>
              {arrivedAt(shown, address) ? (
                <Text style={styles.fromAddress} selectable numberOfLines={2}>{arrivedAt(shown, address)}</Text>
              ) : null}
              <Text style={styles.fromDate}>{fullDateWords(shown.receivedAt)}</Text>
            </View>
          </View>
          {shown.sent ? (
            <View style={styles.trust}>
              <Icon name="send" size={14} color={colors.successText} />
              <Text style={[styles.trustText, styles.trustOk]}>
                Lo envié yo desde tu dirección, en una tarea que aprobaste.
              </Text>
            </View>
          ) : (
          <View style={styles.trust}>
            <Icon
              name={shown.verifiedDomain ? 'shield' : 'help-circle'}
              size={14}
              color={shown.verifiedDomain ? colors.successText : colors.textSecondary}
            />
            <Text style={[styles.trustText, shown.verifiedDomain ? styles.trustOk : null]}>
              {shown.verifiedDomain ? `Verificado: lo envió ${shown.verifiedDomain}` : 'No se pudo verificar quién lo envió'}
            </Text>
          </View>
          )}
          {shown.attachments.length ? (
            <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.files}>
              {shown.attachments.map((file) => (
                <Pressable
                  key={file.index}
                  style={({ pressed }) => [styles.file, pressed && styles.pressed]}
                  onPress={() => void openFile(file)}
                  disabled={opening !== null}
                  accessibilityRole="button"
                  accessibilityLabel={`Abrir ${file.name}, ${sizeWords(file.size)}`}
                >
                  <View style={styles.fileIcon}>
                    {opening === file.index
                      ? <ActivityIndicator size="small" color={colors.successText} />
                      : <Icon name={fileIcon(file.mimeType, file.name)} size={18} color={colors.successText} />}
                  </View>
                  <View style={styles.fileWords}>
                    <Text style={styles.fileName} numberOfLines={1}>{file.name}</Text>
                    <Text style={styles.fileSize}>{sizeWords(file.size)}</Text>
                  </View>
                </Pressable>
              ))}
            </ScrollView>
          ) : null}
          <View style={styles.bodyCard}>
            {mail ? (
              // Android's selectable text swallows taps on its links: there, links win.
              <Text style={styles.body} selectable={Platform.OS !== 'android' || !linkParts(mail.body || '').some((part) => part.url)}>
                {mail.body
                  ? linkParts(mail.body).map((part, index) => (part.url ? (
                    <Text key={index} style={styles.link} onPress={() => follow(part.url!)} accessibilityRole="link">
                      {part.text}
                    </Text>
                  ) : part.text))
                  : 'Este correo no trae texto.'}
              </Text>
            ) : <ActivityIndicator color={colors.successText} />}
          </View>
          <Text style={styles.plainNote}>
            Te lo muestro como texto, sin imágenes ni contenido de internet: abrirlo no le avisa a quien lo envió.
          </Text>
        </ScrollView>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.heroFieldDark },
  flex: { flex: 1, minWidth: 0 },
  pressed: { opacity: 0.85 },
  hero: { paddingBottom: 26, overflow: 'hidden' },
  heroTop: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingLeft: 20, paddingTop: 8 },
  heroIcon: {
    width: 44, height: 44, borderRadius: 14, backgroundColor: colors.white, alignItems: 'center', justifyContent: 'center',
    shadowColor: '#064E3B', shadowOpacity: 0.15, shadowRadius: 8, shadowOffset: { width: 0, height: 3 }, elevation: 3,
  },
  heroTitle: { fontSize: 21, fontWeight: '800', color: colors.onHeroField },
  heroCount: { fontSize: 13, fontWeight: '700', color: colors.onHeroField, marginTop: 1 },
  heroClose: { width: 52, height: 52, alignItems: 'center', justifyContent: 'center' },
  address: {
    flexDirection: 'row', alignItems: 'center', gap: 8, marginHorizontal: 20, marginTop: 16, minHeight: 50,
    paddingLeft: 14, paddingRight: 6, borderRadius: 16, backgroundColor: 'rgba(255,255,255,0.92)',
  },
  addressText: { flex: 1, fontSize: 16, fontWeight: '700', color: colors.primaryDeep },
  addressGap: { height: 8 },
  addressWaiting: { backgroundColor: 'rgba(255,255,255,0.35)' },
  copyPill: {
    flexDirection: 'row', alignItems: 'center', gap: 5, minHeight: 38, paddingHorizontal: 12, borderRadius: 12,
    backgroundColor: colors.successText,
  },
  copyText: { fontSize: 13, fontWeight: '700', color: colors.white },
  sheet: {
    flex: 1, backgroundColor: colors.background, borderTopLeftRadius: 26, borderTopRightRadius: 26, marginTop: -14,
    overflow: 'hidden',
  },
  list: { paddingBottom: 40 },
  top: { paddingHorizontal: 20, paddingTop: 18, gap: 14 },
  usage: { gap: 7 },
  usageRow: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  usageText: { fontSize: 13, fontWeight: '600', color: colors.textSecondary },
  usageHint: { fontSize: 12, color: colors.warning.text },
  bar: { height: 6, borderRadius: 3, backgroundColor: colors.surfaceMuted, overflow: 'hidden' },
  barFill: { height: 6, borderRadius: 3, backgroundColor: colors.heroFieldDark },
  barFull: { backgroundColor: colors.warning.icon },
  filters: { flexDirection: 'row', gap: 8, paddingBottom: 4 },
  filter: {
    minHeight: 44, paddingHorizontal: 16, borderRadius: 22, borderWidth: 1, borderColor: colors.border,
    alignItems: 'center', justifyContent: 'center', backgroundColor: colors.white,
  },
  filterOn: { backgroundColor: colors.primaryDeep, borderColor: colors.primaryDeep },
  filterText: { fontSize: 13, fontWeight: '600', color: colors.gray600 },
  filterTextOn: { color: colors.white },
  day: {
    fontSize: 12, fontWeight: '800', letterSpacing: 0.6, textTransform: 'uppercase', color: colors.textSecondary,
    paddingHorizontal: 20, paddingTop: 18, paddingBottom: 6,
  },
  row: { flexDirection: 'row', gap: 12, paddingHorizontal: 20, paddingVertical: 12 },
  rowPressed: { backgroundColor: colors.surface },
  rowTop: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  sender: { flex: 1, fontSize: 15, color: colors.gray600 },
  senderDomain: { fontSize: 12, color: colors.textSecondary, flexShrink: 0, maxWidth: '45%' },
  strong: { fontWeight: '800', color: colors.textFlat },
  when: { fontSize: 12, color: colors.textSecondary },
  whenUnread: { color: colors.successText, fontWeight: '700' },
  dot: { width: 9, height: 9, borderRadius: 5, backgroundColor: colors.heroFieldDark },
  subject: { fontSize: 14, color: colors.gray600, marginTop: 2 },
  subjectUnread: { fontWeight: '700', color: colors.textFlat },
  preview: { fontSize: 13, lineHeight: 18, color: colors.textSecondary, marginTop: 2 },
  tags: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 8 },
  tag: {
    flexDirection: 'row', alignItems: 'center', gap: 4, maxWidth: '100%', paddingHorizontal: 8, paddingVertical: 4,
    borderRadius: 8, backgroundColor: colors.mint,
  },
  tagMuted: { backgroundColor: colors.surfaceMuted },
  tagText: { fontSize: 12, fontWeight: '600', color: colors.primaryDeep, flexShrink: 1 },
  tagTextMuted: { color: colors.gray600 },
  avatar: { alignItems: 'center', justifyContent: 'center' },
  avatarText: { fontWeight: '800' },
  avatarBadge: {
    position: 'absolute', right: -1, bottom: -1, width: 16, height: 16, borderRadius: 8, borderWidth: 2,
    borderColor: colors.white, backgroundColor: colors.successText, alignItems: 'center', justifyContent: 'center',
  },
  footer: { alignItems: 'center', paddingTop: 16, gap: 12 },
  deleteAll: { flexDirection: 'row', alignItems: 'center', gap: 5, minHeight: 32 },
  deleteAllText: { fontSize: 13, fontWeight: '600', color: colors.error.text },
  endText: { fontSize: 12, color: colors.textSecondary },
  guideLink: { flexDirection: 'row', alignItems: 'center', gap: 6, minHeight: 44, alignSelf: 'flex-start' },
  guideLinkText: { fontSize: 13, fontWeight: '600', color: colors.successText },
  emptyGuide: { alignSelf: 'stretch', marginTop: 4 },
  stale: {
    flexDirection: 'row', alignItems: 'center', gap: 8, padding: 10, borderRadius: 12, backgroundColor: colors.warning.background,
  },
  staleText: { flex: 1, fontSize: 13, color: colors.warning.text },
  empty: { alignItems: 'center', paddingHorizontal: 28, paddingTop: 36, gap: 10 },
  emptyIcon: {
    width: 68, height: 68, borderRadius: 34, backgroundColor: colors.mint, alignItems: 'center', justifyContent: 'center',
    marginBottom: 4,
  },
  problemIcon: { backgroundColor: colors.surfaceMuted },
  emptyTitle: { fontSize: 18, fontWeight: '800', color: colors.textFlat, textAlign: 'center' },
  emptyText: { fontSize: 14, lineHeight: 20, color: colors.gray600, textAlign: 'center' },
  arrives: { alignSelf: 'stretch', marginTop: 14, borderRadius: 18, backgroundColor: colors.surface, paddingHorizontal: 14 },
  arrive: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12 },
  arriveDivider: { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: colors.border },
  arriveIcon: { width: 34, height: 34, borderRadius: 11, backgroundColor: colors.mint, alignItems: 'center', justifyContent: 'center' },
  arriveText: { flex: 1, fontSize: 14, color: colors.textFlat },
  skeleton: { paddingTop: 12 },
  skeletonRow: { flexDirection: 'row', gap: 12, paddingHorizontal: 20, paddingVertical: 12 },
  skeletonAvatar: { width: 42, height: 42, borderRadius: 21, backgroundColor: colors.surfaceMuted },
  skeletonLine: { height: 11, borderRadius: 6, backgroundColor: colors.surfaceMuted, marginBottom: 8 },
  skeletonShort: { width: '45%' },
  skeletonLong: { width: '80%' },
  skeletonMid: { width: '65%' },
  problem: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 28, gap: 12 },
  retry: {
    flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 48, paddingHorizontal: 22, borderRadius: 14,
    backgroundColor: colors.successText,
  },
  retryText: { fontSize: 15, fontWeight: '700', color: colors.white },
  readScreen: { flex: 1, backgroundColor: colors.background },
  readBar: { backgroundColor: colors.background, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: colors.border },
  readBarInner: { flexDirection: 'row', alignItems: 'center', minHeight: 52 },
  readBarTitle: { flex: 1, fontSize: 15, fontWeight: '700', color: colors.textSecondary, textAlign: 'center' },
  barButton: { width: 52, height: 52, alignItems: 'center', justifyContent: 'center' },
  read: { padding: 20, paddingBottom: 48, gap: 14 },
  readSubject: { fontSize: 22, lineHeight: 28, fontWeight: '800', color: colors.textFlat },
  from: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  fromName: { fontSize: 16, fontWeight: '700', color: colors.textFlat },
  fromAddress: { fontSize: 13, color: colors.textSecondary },
  fromDate: { fontSize: 12, color: colors.textSecondary, marginTop: 2 },
  trust: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  trustText: { fontSize: 12, color: colors.textSecondary },
  trustOk: { color: colors.successText, fontWeight: '600' },
  files: { gap: 10 },
  file: {
    flexDirection: 'row', alignItems: 'center', gap: 10, width: 210, padding: 10, borderRadius: 14, borderWidth: 1,
    borderColor: colors.border, backgroundColor: colors.white,
  },
  fileIcon: { width: 38, height: 38, borderRadius: 10, backgroundColor: colors.mint, alignItems: 'center', justifyContent: 'center' },
  fileWords: { flex: 1, minWidth: 0 },
  fileName: { fontSize: 13, fontWeight: '600', color: colors.textFlat },
  fileSize: { fontSize: 12, color: colors.textSecondary },
  bodyCard: { borderRadius: 18, backgroundColor: colors.surface, padding: 16 },
  body: { fontSize: 15, lineHeight: 23, color: colors.textFlat },
  link: { color: colors.successText, textDecorationLine: 'underline' },
  plainNote: { fontSize: 12, lineHeight: 17, color: colors.textSecondary, textAlign: 'center', paddingHorizontal: 12 },
});
