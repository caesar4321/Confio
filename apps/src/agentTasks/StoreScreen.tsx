// The store's own page, live, while it asks to prove that a person is there (a CAPTCHA): the person does it
// here and the assistant goes on from that page. Opened only from the purchase's card, on the person's turn.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Modal, Pressable, StyleSheet, View } from 'react-native';
import { useApolloClient } from '@apollo/client';
import Icon from 'react-native-vector-icons/Feather';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import WebView from 'react-native-webview';

import { Text } from '../components/common/AppText';
import { Button } from '../components/common/Button';
import { colors } from '../config/theme';
import { LiveView, OPEN_AGENT_LIVE_VIEW } from './api';
import { allowedInLiveView, allowedSubframe } from './helpers';
import { FINGER_AS_MOUSE } from './liveTouch';

// Mutations have no timeout of their own.
const OPEN_DEADLINE_MS = 25_000;
const FAILED = 'No pude abrir la pantalla. Inténtalo de nuevo.';

export function StoreScreen({ taskId, site, message, sending, error, onDone, onClose }: {
  taskId: string; site: string; message: string; sending: boolean; error?: string | null;
  // The signed name of the tab that was on screen: the server reads that one.
  onDone: (view: string | null) => void; onClose: () => void;
}) {
  const client = useApolloClient();
  const insets = useSafeAreaInsets();
  // The address controls the store's browser: it lives only in this state, never cached nor logged.
  const [view, setView] = useState<LiveView | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const asked = useRef(0);

  const open = useCallback(async () => {
    const mine = ++asked.current;
    const current = () => asked.current === mine;
    setView(null);
    setFailed(null);
    const deadline = setTimeout(() => {
      if (current()) {
        asked.current += 1;   // its answer, if it ever comes, no longer counts
        setFailed(FAILED);
      }
    }, OPEN_DEADLINE_MS);
    try {
      const result = await client.mutate({ mutation: OPEN_AGENT_LIVE_VIEW, variables: { id: taskId },
        fetchPolicy: 'no-cache' });
      const answer: LiveView | undefined = result.data?.openAgentLiveView;
      if (!current()) {
        return;
      }
      if (answer?.success && answer.url && allowedInLiveView(answer.url, answer.host)) {
        setView(answer);
      } else {
        setFailed(answer?.errors?.[0] || FAILED);
      }
    } catch {
      if (current()) {
        setFailed(FAILED);
      }
    } finally {
      clearTimeout(deadline);
    }
  }, [client, taskId]);
  useEffect(() => {
    open();
    return () => { asked.current += 1; };
  }, [open]);

  const lost = () => {
    setView(null);
    setFailed('La pantalla se cerró.');
  };
  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <View style={[styles.screen, { paddingTop: insets.top, paddingBottom: insets.bottom }]}>
        <View style={styles.head}>
          {/* The host that was really showing when it opened (the store, or its payment house). */}
          <Text style={styles.host} numberOfLines={1}>{view?.pageHost || site}</Text>
          <Pressable onPress={onClose} accessibilityRole="button" accessibilityLabel="Cerrar" hitSlop={8}
            style={styles.close}>
            <Icon name="x" size={22} color={colors.text.primary} />
          </Pressable>
        </View>
        <Text style={styles.message}>{message}</Text>
        <View style={styles.page}>
          {view?.url ? (
            <WebView
              source={{ uri: view.url }}
              // Every address reaches the check below: one refused here would be handed to the phone.
              originWhitelist={['*']}
              onShouldStartLoadWithRequest={(request) => (request.isTopFrame === false
                ? allowedSubframe(request.url) : allowedInLiveView(request.url, view.host))}
              injectedJavaScript={FINGER_AS_MOUSE}
              // iOS installs that script only in a page that may post messages; none is read.
              onMessage={() => undefined}
              scrollEnabled={false}
              setSupportMultipleWindows={false}
              javaScriptCanOpenWindowsAutomatically={false}
              cacheEnabled={false}
              incognito
              allowsLinkPreview={false}
              allowFileAccess={false}
              allowsBackForwardNavigationGestures={false}
              setBuiltInZoomControls={false}
              keyboardDisplayRequiresUserAction={false}
              onFileDownload={() => undefined}
              onError={lost}
              onHttpError={lost}
              // The page's process was killed (in the background, or out of memory): a blank screen.
              onContentProcessDidTerminate={lost}
              onRenderProcessGone={lost}
              style={styles.web}
            />
          ) : (
            <View style={styles.center}>
              {failed ? (
                <>
                  <Text style={styles.message}>{failed}</Text>
                  <Button title="Abrir de nuevo" variant="secondary" onPress={open} />
                </>
              ) : <ActivityIndicator color={colors.primaryDark} />}
            </View>
          )}
        </View>
        <View style={styles.actions}>
          {error ? <Text style={styles.error}>{error}</Text> : null}
          <Button title="Ya está" loading={sending} disabled={!view} onPress={() => onDone(view?.view ?? null)} />
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.background },
  head: { flexDirection: 'row', alignItems: 'center', paddingLeft: 16, paddingRight: 8, minHeight: 48 },
  host: { flex: 1, fontSize: 15, fontWeight: '600', color: colors.text.primary },
  close: { width: 40, height: 40, alignItems: 'center', justifyContent: 'center' },
  message: { fontSize: 15, lineHeight: 21, color: colors.text.primary, paddingHorizontal: 16, paddingBottom: 12 },
  page: { flex: 1, borderTopWidth: StyleSheet.hairlineWidth, borderBottomWidth: StyleSheet.hairlineWidth,
    borderColor: '#E5E7EB' },
  web: { flex: 1 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 8 },
  actions: { paddingHorizontal: 16, paddingVertical: 12, gap: 8 },
  error: { fontSize: 14, color: colors.error.text },
});
