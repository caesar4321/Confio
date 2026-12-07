import { transactionReceiptRoute, transactionDetailRoute, transactionTimestamp } from '../utils/transactionRoutes';
import React, { useState, useCallback, useEffect, useMemo } from 'react';
import { View, StyleSheet, TouchableOpacity, ScrollView, Alert, Platform, StatusBar, Image, FlatList, ActivityIndicator, RefreshControl } from 'react-native';
import { Text } from '../components/common/AppText';
import Icon from 'react-native-vector-icons/Feather';
import {localTransferRoute} from '../services/localTransferNavigation';
import { colors } from '../config/theme';
import { useNavigation } from '@react-navigation/native';
import { NativeStackNavigationProp } from '@react-navigation/native-stack';
import { MainStackParamList } from '../types/navigation';
import { PendingInvitationBanner } from '../components/PendingInvitationBanner';
import CONFIOLogo from '../assets/png/CONFIO.png';
import { useQuery, useMutation } from '@apollo/client';
import { GET_PRESALE_STATUS, GET_NOTIFICATIONS, GET_UNREAD_NOTIFICATION_COUNT } from '../apollo/queries';
import { MARK_NOTIFICATION_READ, MARK_ALL_NOTIFICATIONS_READ } from '../apollo/mutations';
import moment from 'moment';
import 'moment/locale/es';
import { contactService } from '../services/contactService';
import { formatPhoneForDisplay } from '../hooks/useContactName';
import { useAuth } from '../contexts/AuthContext';
import { APP_LAYOUT } from '../config/layout';
import { TransactionItemSkeleton } from '../components/SkeletonLoader';
import { InlineBanner } from '../components/common/InlineBanner';
import { IconChip } from '../components/icons/IconChip';
import { notificationVisual } from '../components/icons/vocabulary';
import { Header } from '../navigation/Header';
import { smartNotificationRoute, smartNotificationSwitchTarget } from '../utils/smartAccountNotificationRoute';
import { agentTaskNotificationRoute } from '../agentTasks/helpers';

const REFERRAL_EVENT_TYPE_MAP: Record<string, string> = {
  REFERRAL_EVENT_TOP_UP: 'top_up',
  REFERRAL_EVENT_CONVERSION: 'conversion_usdc_to_cusd',
  REFERRAL_EVENT_SEND: 'send',
  REFERRAL_EVENT_PAYMENT: 'payment',
  REFERRAL_EVENT_P2P_TRADE: 'p2p_trade',
};

const deriveStatusFromNotificationType = (notificationType: string): string | undefined => {
  switch ((notificationType || '').toUpperCase()) {
    case 'SEND_RECEIVED':
    case 'SEND_SENT':
    case 'SEND_FROM_EXTERNAL':
    case 'INVITE_RECEIVED':
    case 'SEND_INVITATION_SENT':
    case 'SEND_INVITATION_CLAIMED':
    case 'SEND_INVITATION_EXPIRED':
    case 'PAYMENT_RECEIVED':
    case 'PAYMENT_SENT':
    case 'INVOICE_PAID':
    case 'PAYROLL_RECEIVED':
    case 'PAYROLL_SENT':
      return 'completed';
    case 'RAMP_FAILED':
      return 'failed';
    case 'RAMP_PENDING':
      return 'pending';
    case 'RAMP_PROCESSING':
      return 'pending';
    case 'RAMP_COMPLETED':
      return 'completed';
    case 'USDC_DEPOSIT_PENDING':
      return 'pending';
    case 'USDC_DEPOSIT_COMPLETED':
    case 'USDC_WITHDRAWAL_COMPLETED':
    case 'CONVERSION_COMPLETED':
      return 'completed';
    case 'CONVERSION_FAILED':
    case 'USDC_DEPOSIT_FAILED':
    case 'USDC_WITHDRAWAL_FAILED':
      return 'failed';
    default:
      return undefined;
  }
};

const normalizeRampNotificationPayload = (data: any, notifType: string, createdAt: string, id: string) => {
  const direction = (data?.direction || data?.ramp_direction || data?.rampDirection || '').toString().toLowerCase();
  const fiatAmount = data?.ramp_fiat_amount ?? data?.rampFiatAmount;
  const fiatCurrency = data?.ramp_fiat_currency ?? data?.rampFiatCurrency;
  const walletAmount = data?.wallet_amount ?? data?.walletAmount ?? data?.amount;
  const walletCurrency = data?.wallet_currency ?? data?.walletCurrency ?? 'cUSD';

  return {
    ...data,
    id,
    createdAt,
    notification_type: notifType,
    transaction_type: 'ramp',
    ramp_direction: direction,
    rampDirection: direction,
    internal_id: data?.internal_id ?? data?.internalId ?? id,
    internalId: data?.internalId ?? data?.internal_id ?? id,
    amount: direction === 'on_ramp'
      ? (fiatAmount ?? data?.amount)
      : walletAmount,
    currency: direction === 'on_ramp'
      ? (fiatCurrency ?? data?.currency ?? data?.token_type ?? data?.tokenType)
      : 'cUSD',
    token_type: direction === 'on_ramp'
      ? (fiatCurrency ?? data?.currency ?? data?.token_type ?? data?.tokenType)
      : 'cUSD',
    ramp_fiat_amount: fiatAmount,
    ramp_fiat_currency: fiatCurrency,
    wallet_amount: walletAmount,
    wallet_currency: walletCurrency,
    status: data?.status || deriveStatusFromNotificationType(notifType),
    rampStatus: notifType === 'RAMP_PROCESSING' ? 'PROCESSING'
      : notifType === 'RAMP_COMPLETED' ? 'COMPLETED'
      : notifType === 'RAMP_FAILED' ? 'FAILED'
      : data?.status || 'PENDING',
  };
};

type NotificationScreenNavigationProp = NativeStackNavigationProp<MainStackParamList>;

// The data blob arrives either parsed or as a JSON string depending on the
// server version, and a malformed one must not take the row down with it.
const parseNotificationData = (data: any): any => {
  let parsed = data;
  if (typeof parsed === 'string') {
    try { parsed = JSON.parse(parsed); } catch { parsed = {}; }
  }
  return parsed && typeof parsed === 'object' ? parsed : {};
};

interface Notification {
  id: string;
  notificationType: string;
  title: string;
  message: string;
  isRead: boolean;
  createdAt: string;
  data: any;
  relatedObjectType?: string;
  relatedObjectId?: string;
  actionUrl?: string;
  isBroadcast: boolean;
  broadcastTarget?: string;
}

export const NotificationScreen = () => {
  const navigation = useNavigation<NotificationScreenNavigationProp>();
  const [refreshing, setRefreshing] = useState(false);
  const [banner, setBanner] = useState<{ message: string; variant: 'error' | 'success' } | null>(null);
  const dismissBanner = useCallback(() => setBanner(null), []);
  const { isAuthenticated, isLoading: authLoading, accountContextTick, userProfile, profileData } = useAuth();
  const canQueryNotifications = isAuthenticated && !authLoading;

  // Check if presale is globally active
  const { data: presaleStatusData } = useQuery(GET_PRESALE_STATUS, {
    fetchPolicy: 'cache-and-network',
  });
  const isPresaleActive = presaleStatusData?.isPresaleActive === true;
  const isPresaleClaimsUnlocked = presaleStatusData?.isPresaleClaimsUnlocked === true;

  // Query notifications
  const { data, loading, error, refetch, fetchMore } = useQuery(GET_NOTIFICATIONS, {
    variables: { first: 20 },
    fetchPolicy: 'network-only',
    nextFetchPolicy: 'cache-first',
    notifyOnNetworkStatusChange: true,
    skip: !canQueryNotifications,
  });

  // Mutations
  const [markNotificationRead] = useMutation(MARK_NOTIFICATION_READ, {
    refetchQueries: [{ query: GET_UNREAD_NOTIFICATION_COUNT }],
  });

  const [markAllRead] = useMutation(MARK_ALL_NOTIFICATIONS_READ, {
    refetchQueries: [
      { query: GET_NOTIFICATIONS, variables: { first: 20 } },
      { query: GET_UNREAD_NOTIFICATION_COUNT }
    ],
  });

  useEffect(() => {
    if (!canQueryNotifications) return;
    refetch();
  }, [canQueryNotifications, accountContextTick, refetch]);

  const notifications = data?.notifications?.edges?.map((edge: any) => edge.node) || [];

  if (notifications.length > 0) {
    const payrollNotifs = notifications.filter((n: any) => n.notificationType === 'PAYROLL_RECEIVED');
  }

  const currentUserName = profileData?.currentAccountType === 'business'
    ? profileData.businessProfile?.name
    : (userProfile
      ? (userProfile.firstName && userProfile.lastName
        ? `${userProfile.firstName} ${userProfile.lastName}`
        : (userProfile.firstName || userProfile.lastName || userProfile.username || ''))
      : '');

  const unreadCount = data?.notifications?.unreadCount || 0;
  const hasNextPage = data?.notifications?.pageInfo?.hasNextPage || false;

  const handleRefresh = useCallback(async () => {
    if (!canQueryNotifications) return;
    setRefreshing(true);
    await refetch();
    setRefreshing(false);
  }, [refetch, canQueryNotifications]);

  const parseParams = (url: string) => {
    const query = url.split('?')[1];
    const params: Record<string, string> = {};
    if (!query) return params;
    query.split('&').forEach(pair => {
      const [key, value] = pair.split('=');
      if (key) params[key] = decodeURIComponent(value || '');
    });
    return params;
  };

  // ISO country code to dial code mapping
  const countryDialingCodes: Record<string, string> = {
    'DO': '+1809', 'US': '+1', 'CA': '+1', 'VE': '+58', 'CO': '+57',
    'MX': '+52', 'AR': '+54', 'BR': '+55', 'CL': '+56', 'PE': '+51', 'EC': '+593',
  };

  /**
   * Shared helper to navigate to PayrollReceipt screen.
   * Consolidates all payroll navigation logic to avoid duplication.
   */
  const navigateToPayrollReceipt = (params: {
    notifType: string;
    data: any;
    id: string;
    notificationCreatedAt: string;
  }) => {
    const { notifType, data, id, notificationCreatedAt } = params;
    const isReceived = notifType === 'PAYROLL_RECEIVED';

    // Employee name/username resolution
    let employeeNameResolved: string | undefined;
    let employeeUsernameResolved: string | undefined;

    if (isReceived) {
      // Current user is the employee receiving the payroll - use userProfile
      const firstName = userProfile?.firstName || '';
      const lastName = userProfile?.lastName || '';
      const fullName = `${firstName} ${lastName}`.trim();
      employeeNameResolved = fullName || currentUserName || userProfile?.username || '';
      employeeUsernameResolved = userProfile?.username?.replace(/^@+/, '') || '';
    } else {
      // PAYROLL_SENT: get recipient info from notification data
      employeeNameResolved = data.employee_name || data.employeeName || data.recipient_name || data.recipientName || data.recipient_display_name || data.to_name || data.toName;
      employeeUsernameResolved = (data.employee_username || data.employeeUsername || data.recipient_username || data.recipientUsername || data.to_username || data.toUsername)?.replace(/^@+/, '') || '';
    }

    // Build phone number with dial code
    let employeePhoneResolved: string | undefined;
    const rawPhone = data.employee_phone || data.employeePhone || data.recipient_phone || data.recipientPhone;
    const phoneCountry = data.employee_phone_country || data.employeePhoneCountry || data.recipient_phone_country || data.recipientPhoneCountry;

    if (rawPhone) {
      // If rawPhone already starts with +, it's already formatted
      if (rawPhone.startsWith('+')) {
        employeePhoneResolved = rawPhone;
      } else if (phoneCountry) {
        // Use dial code from notification data
        const dialCode = countryDialingCodes[phoneCountry] || '';
        employeePhoneResolved = dialCode ? `${dialCode} ${rawPhone}` : rawPhone;
      } else {
        employeePhoneResolved = rawPhone;
      }
    }
    // PAYROLL_RECEIVED: the employee is the viewer; their own number is not shown.


    navigation.navigate('TransactionReceipt', transactionReceiptRoute({
      transaction: {
        id,
        // type: 'payroll', // Redundant if passing explicit type below, but good for self-contained object
        direction: isReceived ? 'received' : 'sent',
        employeeName: employeeNameResolved,
        employeeUsername: employeeUsernameResolved,
        employeePhone: employeePhoneResolved || '',
        businessName: isReceived
          ? (data.business_name || data.businessName || data.sender_name || data.senderName || data.sender_display_name || data.senderDisplayName || data.from || 'Empresa')
          : (data.business_name || data.businessName || currentUserName || profileData?.businessProfile?.name || 'Tu Empresa'),
        amount: data.amount || '0.00',
        currency: data.currency || data.tokenType || data.token_type,
        date: data.date || data.executed_at || data.executedAt || data.created_at || data.createdAt || notificationCreatedAt,
        status: data.status || 'completed',
        transactionHash: data.transaction_hash || data.transactionHash || '',
        payrollRunId: data.payroll_run_id || data.payrollRunId || '',
      },
      type: 'payroll'
    }));
  };

  /**
   * Shared helper to navigate to TransactionDetail screen.
   * Standardizes the navigation call with common data merging.
   */
  const navigateToTransactionDetail = (params: {
    id: string;
    notifType: string;
    txnType: 'send' | 'sent' | 'received' | 'payment' | 'payroll' | string;
    baseData: any;
    enrichedData?: any;
  }) => {
    const { id, notifType, txnType, baseData, enrichedData = {} } = params;


    const transactionPayload = {
      ...baseData,
      ...enrichedData,
      id,
      notification_type: notifType,
      status:
        enrichedData?.status ||
        baseData?.status ||
        deriveStatusFromNotificationType(notifType),
    };

    navigation.navigate('TransactionDetail', transactionDetailRoute({
      transactionType: txnType,
      transactionData: transactionPayload
    }));
  };

  const handleNotificationPress = useCallback(async (notification: Notification) => {
    // Mark as read if not already
    if (!notification.isRead) {
      try {
        await markNotificationRead({
          variables: { notificationId: notification.id }
        });
      } catch (error) {
      }
    }

    // A purchase the assistant is making: its card is in the conversation, on Inicio.
    if (agentTaskNotificationRoute(notification.data)) {
      let current: { type?: string } | null = null;
      try {
        const { AuthService } = await import('../services/authService');
        current = await AuthService.getInstance().getActiveAccountContext();
      } catch {
        current = null;
      }
      const RootNavigation = await import('../navigation/RootNavigation');
      const open = () => (RootNavigation.navigationRef as any).navigate('Main', { screen: 'BottomTabs', params: { screen: 'Home' } });
      if (current && current.type !== 'personal') {
        const { PushNotificationService } = await import('../services/pushNotificationService');
        PushNotificationService.deferSwitchThenNavigate('personal_0', open);
        return;
      }
      open();
      return;
    }

    // Cuenta inteligente notifications name their screen in the data. First:
    // some are security alerts, which would otherwise open Verification.
    const smartTarget = smartNotificationRoute(notification.data);
    if (smartTarget) {
      // From a business context (owner or employee) the person's Cuenta
      // inteligente is not reachable: switch first, the same deferred switch
      // a push uses (HomeScreen performs it), then open the screen.
      let switchTo: string | null = null;
      try {
        const { AuthService } = await import('../services/authService');
        const current = await AuthService.getInstance().getActiveAccountContext();
        switchTo = smartNotificationSwitchTarget(notification.data, current);
      } catch {
        switchTo = null;
      }
      if (switchTo) {
        const { PushNotificationService } = await import('../services/pushNotificationService');
        const RootNavigation = await import('../navigation/RootNavigation');
        PushNotificationService.deferSwitchThenNavigate(switchTo, () => {
          (RootNavigation.navigationRef as any).navigate('Main', {
            screen: smartTarget.screen,
            params: smartTarget.params,
          });
        });
        return;
      }
      (navigation as any).navigate(smartTarget.screen, smartTarget.params);
      return;
    }

    // Handle navigation based on notification type/actionUrl/related object
    const notifType = notification.notificationType;
    // Verification notifications should go to Verification screen
    if (notifType === 'ACCOUNT_VERIFIED' || notifType === 'SECURITY_ALERT') {
      navigation.navigate('Verification');
      return;
    }
    let baseTxnType: any = 'send';
    if (notifType === 'INVITE_RECEIVED' || notifType === 'SEND_RECEIVED' || notifType === 'SEND_FROM_EXTERNAL') baseTxnType = 'received';
    if (notifType === 'PAYMENT_RECEIVED' || notifType === 'PAYMENT_SENT' || notifType === 'INVOICE_PAID') baseTxnType = 'payment';
    if (notifType === 'PAYROLL_RECEIVED' || notifType === 'PAYROLL_SENT') baseTxnType = 'payroll';
    if (notifType === 'SEND_SENT') baseTxnType = 'sent';
    if (notifType === 'CONVERSION_COMPLETED') baseTxnType = 'conversion';
    if (notifType === 'USDC_DEPOSIT_COMPLETED' || notifType === 'USDC_DEPOSIT_PENDING') baseTxnType = 'deposit';
    if (notifType === 'USDC_WITHDRAWAL_COMPLETED') baseTxnType = 'withdrawal';
    if (notifType === 'RAMP_PENDING' || notifType === 'RAMP_PROCESSING' || notifType === 'RAMP_COMPLETED' || notifType === 'RAMP_FAILED') baseTxnType = 'ramp';

    // Parse data blob once
    const parsedData: any = parseNotificationData(notification.data);
    const localRoute = notifType === 'LOCAL_TRANSFER_UPDATED'
      ? (localTransferRoute(parsedData.local_transfer_id) ?? localTransferRoute(notification.actionUrl))
      : null;
    if (localRoute) {
      if (localRoute.screen === 'PendingIncoming') navigation.navigate('PendingIncoming');
      else navigation.navigate('LocalTransferStatus', localRoute.params);
      return;
    }

    if (notification.actionUrl) {
      // Parse deep link and navigate accordingly
      const url = notification.actionUrl;
      if (/^(confio:\/\/|\/)memberships\/?$/.test(url)) {
        navigation.navigate('Memberships', {
          obligationId: typeof parsedData.obligation === 'string' ? parsedData.obligation : undefined,
        });
        return;
      }
      if (url.includes('verification')) {
        navigation.navigate('Verification');
        return;
      }
      const normalizedUrl = url.toLowerCase();

      if (normalizedUrl.includes('referrals/friend-joined')) {
        // Old notifications: the bonus screen is gone (see below).
        navigation.navigate('Invite' as never);
        return;
      }
      if (normalizedUrl.includes('referrals/action')) {
        const params = parseParams(url);
        navigation.navigate('ReferralActionPrompt', {
          event: params.event || undefined,
        });
        return;
      }
      if (normalizedUrl.includes('referrals/event-detail')) {
        const params = parseParams(url);
        navigation.navigate('ReferralEventDetail', {
          event: params.event || undefined,
          referralId: params.referral_id || undefined,
          role: (params.role as 'referrer' | 'referee') || undefined,
          friendName: params.friend_name || undefined,
        });
        return;
      }
      // Comunidad: a post (comments, mentions, approvals) or the author's list.
      const discoverPost = normalizedUrl.match(/discover\/post\/(\d+)/);
      if (discoverPost) {
        navigation.navigate('DiscoverPostDetail', { contentItemId: Number(discoverPost[1]) });
        return;
      }
      const communityMember = normalizedUrl.match(/community\/member\/(\d+)/);
      if (communityMember) {
        navigation.navigate('CommunityMemberProfile', { userId: communityMember[1] });
        return;
      }
      // Comprar: an order's buyer or merchant view (same link the push opens).
      const comprarOrder = normalizedUrl.match(/comprar\/order\/([0-9a-f-]+)/);
      if (comprarOrder) {
        navigation.navigate('MarketOrder', { orderId: comprarOrder[1] });
        return;
      }
      if (normalizedUrl.includes('comprar')) {
        navigation.navigate('BottomTabs', { screen: 'Comprar' });
        return;
      }
      if (normalizedUrl.includes('community/my-posts')) {
        navigation.navigate('MyCommunityPosts');
        return;
      }
      if (normalizedUrl.endsWith('achievements')) {
        // Fee referral commission: the referral program with its card.
        navigation.navigate('Achievements');
        return;
      }
      if (normalizedUrl.includes('referrals/reward-claim')) {
        navigation.navigate('ReferralRewardClaim');
        return;
      }
      if (normalizedUrl.includes('referrals')) {
        navigation.navigate('MiProgresoViral');
        return;
      }
      if (url.endsWith('send') || url.includes('send?')) {
        // Enviar is a MainStack screen (it used to be the Transferir tab).
        navigation.navigate('Send' as any);
        return;
      }
      if (url.includes('wallet')) {
        navigation.navigate('ConfioAddress');
        return;
      }
      if (url.includes('p2p/trade/')) {
        const tradeId = url.split('p2p/trade/')[1];
        const internalId = parsedData.internal_id || parsedData.internalId;
        navigation.navigate('ActiveTrade', {
          trade: {
            id: tradeId,
            ...(internalId ? { internalId } : {})
          }
        });
      } else if (url.includes('p2p/offer/')) {
        const offerId = url.split('p2p/offer/')[1];
        // Navigate to offer details or trade confirmation
      } else if (url.includes('send/')) {
        // Deep link for SendTransaction: confio://send/{id}
        const sendId = url.split('send/')[1];
        const txnType: any = baseTxnType; // 'sent' or 'received'

        // Derive names from translated message as fallback
        const msg = (notification.message || '').trim();
        let recipientNameFromMsg: string | undefined;
        let senderNameFromMsg: string | undefined;
        if (notifType === 'SEND_SENT') {
          // e.g., "Enviaste 10 cUSD a Carlos"
          const parts = msg.split(' a ');
          recipientNameFromMsg = parts.length > 1 ? parts[parts.length - 1] : undefined;
        } else if (notifType === 'SEND_RECEIVED') {
          // e.g., "Recibiste 10 cUSD de María"
          const parts = msg.split(' de ');
          senderNameFromMsg = parts.length > 1 ? parts[parts.length - 1] : undefined;
        }

        const fullData: any = parsedData;
        // Attempt to enrich with phones via contact name where possible for better display priority
        const contactFromName = senderNameFromMsg
          ? (contactService.getContactByNameFuzzy
            ? contactService.getContactByNameFuzzy(String(senderNameFromMsg))
            : contactService.getContactByNameSync(String(senderNameFromMsg)))
          : null;
        const contactToName = recipientNameFromMsg
          ? (contactService.getContactByNameFuzzy
            ? contactService.getContactByNameFuzzy(String(recipientNameFromMsg))
            : contactService.getContactByNameSync(String(recipientNameFromMsg)))
          : null;
        const derivedFromPhone = contactFromName?.normalizedPhones?.[0] || contactFromName?.phoneNumbers?.[0];
        const derivedToPhone = contactToName?.normalizedPhones?.[0] || contactToName?.phoneNumbers?.[0];

        const isSent = txnType === 'sent' || txnType === 'send';
        const isReceived = txnType === 'received';
        // Normalize phones to the contact's normalizedPhones (phoneKey/E.164) when possible
        const candidateTo = fullData.recipient_phone ?? fullData.recipientPhone ?? derivedToPhone;
        const candidateFrom = fullData.sender_phone ?? fullData.senderPhone ?? derivedFromPhone;
        const contactTo = candidateTo ? contactService.getContactByPhoneSync(String(candidateTo)) : (contactToName || null);
        const contactFrom = candidateFrom ? contactService.getContactByPhoneSync(String(candidateFrom)) : (contactFromName || null);
        const normalizedTo = contactTo?.normalizedPhones?.[0] || contactTo?.phoneNumbers?.[0] || candidateTo;
        const normalizedFrom = contactFrom?.normalizedPhones?.[0] || contactFrom?.phoneNumbers?.[0] || candidateFrom;

        // Build contact-prioritized display names similar to AccountDetailScreen
        let displayFrom: string | undefined;
        let displayTo: string | undefined;
        if (isSent) {
          const toContact = normalizedTo ? contactService.getContactByPhoneSync(String(normalizedTo)) : null;
          displayTo = toContact?.name || recipientNameFromMsg || fullData.recipient_name || fullData.recipient_display_name;
        } else if (isReceived) {
          const fromContact = normalizedFrom ? contactService.getContactByPhoneSync(String(normalizedFrom)) : null;
          displayFrom = fromContact?.name || senderNameFromMsg || fullData.sender_name || fullData.sender_display_name;
        }

        const fallbackTx = {
          id: sendId,
          notification_type: notifType,
          transaction_type: txnType,
          // internal_id for proper operation ID display
          internal_id: fullData.internal_id ?? fullData.internalId ?? fullData.transaction_internal_id,
          internalId: fullData.internalId ?? fullData.internal_id ?? fullData.transaction_internal_id,
          // names
          recipient_name: fullData.recipient_name ?? fullData.recipientName ?? recipientNameFromMsg,
          sender_name: fullData.sender_name ?? fullData.senderName ?? senderNameFromMsg,
          // Imitate AccountDetail: pass from/to already resolved to contact names
          ...(isSent ? { to: displayTo } : {}),
          ...(isReceived ? { from: displayFrom } : {}),
          // propagate available phones and addresses when present
          recipient_phone: normalizedTo,
          sender_phone: normalizedFrom,
          // Common aliases used in other screens (match AccountDetail behavior)
          ...(isSent ? { toPhone: normalizedTo } : {}),
          ...(isReceived ? { fromPhone: normalizedFrom } : {}),
          recipient_address: fullData.recipient_address ?? fullData.toAddress,
          sender_address: fullData.sender_address ?? fullData.fromAddress,
          // currency & amount if present
          currency: ((): any => {
            const currency = (fullData.currency ?? fullData.token_type ?? fullData.tokenType);
            return (typeof currency === 'string' && currency.toUpperCase() === 'CUSD') ? 'cUSD' : currency;
          })(),
          token_type: fullData.token_type ?? fullData.tokenType ?? fullData.currency,
          amount: fullData.amount,
          createdAt: transactionTimestamp(fullData.createdAt, fullData.created_at, fullData.timestamp),
        };

        navigateToTransactionDetail({
          id: sendId,
          notifType,
          txnType,
          baseData: fullData,
          enrichedData: fallbackTx,
        });
      } else if (url.includes('transaction/')) {
        const transactionId = url.split('transaction/')[1];
        if (parsedData?.pending_auto_swap === true || parsedData?.pending_auto_swap === 'true') {
          navigation.navigate('BottomTabs', { screen: 'Home' });
          return;
        }
        // Prefer server fetch for full fidelity; pass minimal payload with id and type hint
        const txnType: any = baseTxnType;

        // Parse notification.data if it's a JSON string to avoid spreading characters
        const fullData: any = parsedData;

        if (txnType === 'ramp' || notifType.startsWith('RAMP_')) {
          navigateToTransactionDetail({
            id: transactionId,
            notifType,
            txnType: 'ramp',
            baseData: fullData,
            enrichedData: normalizeRampNotificationPayload(fullData, notifType, notification.createdAt, transactionId),
          });
          return;
        }

        // Handle payroll notifications - navigate to PayrollReceipt screen
        if (notifType === 'PAYROLL_RECEIVED' || notifType === 'PAYROLL_SENT') {
          navigateToPayrollReceipt({
            notifType,
            data: fullData,
            id: transactionId,
            notificationCreatedAt: notification.createdAt,
          });
          return;
        }

        // Derive invitation flags and normalize common fields for a better fallback
        const invitationClaimed = fullData.invitation_claimed ?? fullData.invitationClaimed ?? (notifType === 'SEND_INVITATION_CLAIMED');
        const invitationReverted = fullData.invitation_reverted ?? fullData.invitationReverted ?? (notifType === 'SEND_INVITATION_EXPIRED');
        const isInvitedFriend = fullData.is_invited_friend ?? fullData.isInvitedFriend ?? (
          notifType === 'INVITE_RECEIVED' ||
          notifType === 'SEND_INVITATION_SENT' ||
          notifType === 'SEND_INVITATION_CLAIMED' ||
          notifType === 'SEND_INVITATION_EXPIRED'
        );

        // Normalize phones and names
        const recipientPhone = fullData.recipient_phone ?? fullData.recipientPhone;
        const senderPhone = fullData.sender_phone ?? fullData.senderPhone;
        // Try deriving names from the localized message for payments/sends
        const msg = (notification.message || '').trim();
        let derivedRecipientFromMsg: string | undefined;
        let derivedSenderFromMsg: string | undefined;
        if (notifType === 'PAYMENT_SENT' || notifType === 'SEND_SENT') {
          const parts = msg.split(' a ');
          derivedRecipientFromMsg = parts.length > 1 ? parts[parts.length - 1] : undefined;
        } else if (notifType === 'PAYMENT_RECEIVED' || notifType === 'SEND_RECEIVED') {
          const parts = msg.split(' de ');
          derivedSenderFromMsg = parts.length > 1 ? parts[parts.length - 1] : undefined;
        }
        const recipientName = fullData.recipient_name ?? fullData.recipientName ?? fullData.recipient_display_name ?? derivedRecipientFromMsg;
        const senderName = fullData.sender_name ?? fullData.senderName ?? fullData.sender_display_name ?? derivedSenderFromMsg;

        // Try to enrich with phone numbers using contact name lookup when phones are missing
        const contactFromByName = senderName ? contactService.getContactByNameSync(String(senderName)) : null;
        const contactToByName = recipientName ? contactService.getContactByNameSync(String(recipientName)) : null;
        const derivedFromPhone = contactFromByName?.normalizedPhones?.[0] || contactFromByName?.phoneNumbers?.[0];
        const derivedToPhone = contactToByName?.normalizedPhones?.[0] || contactToByName?.phoneNumbers?.[0];

        // Normalize addresses
        // A delivered notification keeps whatever key its producer used at the
        // time and a stored data blob is never rewritten, so read the address
        // under every UNAMBIGUOUS spelling. The Algorand indexer's legacy
        // `sender`/`receiver` are deliberately NOT among them: that producer
        // emits the same keys for serverless INTERNAL transfers, and the old
        // payloads have no flag to tell the two apart — reading them would
        // put a real Confío user's wallet address on screen (and on every
        // employee's business notification) for the sake of back-filling an
        // address on deposits that predate the fix.
        const toAddress = fullData.toAddress ?? fullData.recipient_address
          ?? fullData.to_address;
        const fromAddress = fullData.fromAddress ?? fullData.sender_address
          ?? fullData.from_address ?? fullData.source_address;

        // Normalize currency for UI (cUSD)
        const currency = (fullData.currency ?? fullData.token_type ?? fullData.tokenType);
        const uiCurrency = (typeof currency === 'string' && currency.toUpperCase() === 'CUSD') ? 'cUSD' : currency;

        // Include notification timestamp as createdAt fallback if transaction lacks it
        const createdAt = transactionTimestamp(fullData.createdAt, fullData.created_at, fullData.timestamp);

        // For payments: ensure signed amount to reflect buyer/seller perspective
        let signedAmount = fullData.amount;
        if (notifType === 'PAYMENT_SENT' && typeof fullData.amount === 'string' && !fullData.amount.startsWith('-')) {
          signedAmount = `-${fullData.amount}`;
        } else if (notifType === 'PAYMENT_RECEIVED' && typeof fullData.amount === 'string' && !fullData.amount.startsWith('+')) {
          signedAmount = `+${fullData.amount}`;
        }

        // Related payment transaction details (for extra context like location)
        const rpt: any = (notification as any)?.relatedPaymentTransaction;
        const locationFromRpt = fullData.location || rpt?.merchantBusiness?.address || undefined;
        const merchantIdFromRpt = fullData.merchant_id || fullData.merchantId || (rpt?.merchantAddress ? `#${String(rpt.merchantAddress).slice(-8).toUpperCase()}` : undefined);

        // Build a richer fallback payload
        const isPayment = txnType === 'payment';
        const fallbackTx = {
          id: transactionId,
          notification_type: notifType,
          transaction_type: txnType,
          // internal_id for proper operation ID display
          internal_id: fullData.internal_id ?? fullData.internalId ?? fullData.transaction_internal_id,
          internalId: fullData.internalId ?? fullData.internal_id ?? fullData.transaction_internal_id,
          // names and phones
          recipient_name: recipientName,
          recipientPhone: recipientPhone || derivedToPhone,
          recipient_phone: recipientPhone || derivedToPhone,
          sender_name: senderName,
          senderPhone: senderPhone || derivedFromPhone,
          sender_phone: senderPhone || derivedFromPhone,
          // Also map common alias keys used by AccountDetailScreen/TransactionDetailScreen
          ...(isPayment
            ? (notifType === 'PAYMENT_SENT'
              ? { toPhone: recipientPhone || derivedToPhone }
              : { fromPhone: senderPhone || derivedFromPhone })
            : { toPhone: recipientPhone || derivedToPhone, fromPhone: senderPhone || derivedFromPhone }
          ),
          // addresses
          toAddress,
          recipient_address: toAddress,
          fromAddress,
          sender_address: fromAddress,
          // currency
          currency: uiCurrency,
          token_type: currency,
          amount: signedAmount,
          // payment extras for buyer UI
          location: locationFromRpt,
          merchantId: merchantIdFromRpt,
          // invitation flags
          is_invited_friend: isInvitedFriend,
          isInvitedFriend: isInvitedFriend,
          invitation_claimed: invitationClaimed,
          invitationClaimed,
          invitation_reverted: invitationReverted,
          invitationReverted,
          invitation_expires_at: fullData.invitation_expires_at ?? fullData.invitationExpiresAt,
          invitationExpiresAt: fullData.invitation_expires_at ?? fullData.invitationExpiresAt,
          // timestamp fallback
          createdAt,
        };


        navigateToTransactionDetail({
          id: transactionId,
          notifType,
          txnType,
          baseData: fullData,
          enrichedData: fallbackTx,
        });
      } else if (url.includes('business/')) {
        const businessId = url.split('business/')[1];
        // Navigate to business details
      } else if (url.includes('achievements/')) {
        // Navigate to achievements screen
        navigation.navigate('Achievements');
      } else {
        // Unknown actionUrl: fall back to notifications list (no-op navigation)
      }
    } else if (REFERRAL_EVENT_TYPE_MAP[notifType]) {
      navigation.navigate('ReferralEventDetail', {
        event: parsedData.event || REFERRAL_EVENT_TYPE_MAP[notifType],
        referralId: parsedData.referral_id || parsedData.referralId,
        role: parsedData.role,
        friendName: parsedData.friend_name || parsedData.friendName,
      });
      return;
    } else if (notification.relatedObjectType && notification.relatedObjectId) {
      // Fallback: navigate using related object info when no actionUrl is provided
      const type = notification.relatedObjectType;
      const id = notification.relatedObjectId;
      const txnType: any = baseTxnType;

      // Parse data blob if available
      const fullData: any = parsedData;
      if (txnType === 'ramp' || type === 'RampTransaction' || notifType.startsWith('RAMP_')) {
        navigateToTransactionDetail({
          id,
          notifType,
          txnType: 'ramp',
          baseData: fullData,
          enrichedData: normalizeRampNotificationPayload(fullData, notifType, notification.createdAt, id),
        });
        return;
      }

      // Identity verification related notifications -> Verification screen
      if (type === 'IdentityVerification') {
        navigation.navigate('Verification');
        return;
      }

      // Handle payroll notifications - navigate to PayrollReceipt screen
      if (notifType === 'PAYROLL_RECEIVED' || notifType === 'PAYROLL_SENT') {
        navigateToPayrollReceipt({
          notifType,
          data: fullData,
          id,
          notificationCreatedAt: notification.createdAt,
        });
        return;
      }

      // Handle USDC Deposits
      if (type === 'USDCDeposit' || notifType.startsWith('USDC_DEPOSIT')) {
        const fromAddress = fullData.sender_address || fullData.from_address || fullData.source_address;
        const toAddress = fullData.recipient_address || fullData.to_address;

        const txPayload: any = {
          id,
          notification_type: notifType,
          transaction_type: 'deposit',
          internal_id: fullData.internal_id ?? fullData.internalId,
          internalId: fullData.internalId ?? fullData.internal_id,
          currency: fullData.currency || 'cUSD', // Deposits are usually displayed as cUSD equivalent or USDC
          token_type: 'USDC',
          amount: fullData.amount ? `+${fullData.amount}` : undefined,
          // Recipient is the current user
          recipient_name: fullData.recipient_name || userProfile?.firstName || 'Usuario',
          to: fullData.recipient_name || userProfile?.firstName || 'Usuario',
          // Sender is external
          sender_name: 'Billetera Externa',
          from: 'Billetera Externa',
          sender_address: fromAddress,
          fromAddress,
          recipient_address: toAddress,
          toAddress,
          status: 'completed',
          createdAt: transactionTimestamp(fullData.createdAt, fullData.created_at, fullData.timestamp),
        };

        navigateToTransactionDetail({
          id,
          notifType,
          txnType: 'deposit',
          baseData: fullData,
          enrichedData: txPayload
        });
        return;
      }

      // If this is a SendTransaction fallback, construct AccountDetail-like payload
      if (type === 'SendTransaction' || notifType.startsWith('SEND_')) {
        // Direction
        const isSent = txnType === 'sent' || txnType === 'send';
        const isReceived = txnType === 'received';
        // A delivered notification keeps whatever key its producer used at the
        // time and a stored data blob is never rewritten, so read the address
        // under every UNAMBIGUOUS spelling. The Algorand indexer's legacy
        // `sender`/`receiver` are deliberately NOT among them: that producer
        // emits the same keys for serverless INTERNAL transfers, and the old
        // payloads have no flag to tell the two apart — reading them would
        // put a real Confío user's wallet address on screen (and on every
        // employee's business notification) for the sake of back-filling an
        // address on deposits that predate the fix.
        const toAddress = fullData.toAddress ?? fullData.recipient_address
          ?? fullData.to_address;
        const fromAddress = fullData.fromAddress ?? fullData.sender_address
          ?? fullData.from_address ?? fullData.source_address;
        // Names from message if available
        const msg = (notification.message || '').trim();
        let recipientNameFromMsg: string | undefined;
        let senderNameFromMsg: string | undefined;
        if (notifType === 'SEND_SENT') {
          const parts = msg.split(' a ');
          recipientNameFromMsg = parts.length > 1 ? parts[parts.length - 1] : undefined;
        } else if (notifType === 'SEND_RECEIVED') {
          const parts = msg.split(' de ');
          senderNameFromMsg = parts.length > 1 ? parts[parts.length - 1] : undefined;
        }
        // Candidate phones
        const candidateTo = fullData.recipient_phone ?? fullData.recipientPhone;
        const candidateFrom = fullData.sender_phone ?? fullData.senderPhone;
        // Normalize to contact phoneKey-like values
        // Try resolve contact by address when phones are missing
        const contactTo = candidateTo
          ? contactService.getContactByPhoneSync(String(candidateTo))
          : (toAddress
            ? (contactService.getContactByAlgorandAddressSync
              ? contactService.getContactByAlgorandAddressSync(String(toAddress))
              : null)
            : (recipientNameFromMsg
              ? (contactService.getContactByNameFuzzy
                ? contactService.getContactByNameFuzzy(recipientNameFromMsg)
                : contactService.getContactByNameSync(recipientNameFromMsg))
              : null));
        const contactFrom = candidateFrom
          ? contactService.getContactByPhoneSync(String(candidateFrom))
          : (senderNameFromMsg
            ? (contactService.getContactByNameFuzzy
              ? contactService.getContactByNameFuzzy(senderNameFromMsg)
              : contactService.getContactByNameSync(senderNameFromMsg))
            : null);
        const normalizedTo = contactTo?.normalizedPhones?.[0] || contactTo?.phoneNumbers?.[0] || candidateTo;
        const normalizedFrom = contactFrom?.normalizedPhones?.[0] || contactFrom?.phoneNumbers?.[0] || candidateFrom;
        // Resolve names like AccountDetail
        let displayFrom: string | undefined;
        let displayTo: string | undefined;
        if (isSent) {
          displayTo = (contactTo && contactTo.name) || recipientNameFromMsg || fullData.recipient_name || fullData.recipient_display_name;
        } else if (isReceived) {
          displayFrom = (contactFrom && contactFrom.name) || senderNameFromMsg || fullData.sender_name || fullData.sender_display_name;
        }
        const currency = (fullData.currency ?? fullData.token_type ?? fullData.tokenType);
        const uiCurrency = (typeof currency === 'string' && currency.toUpperCase() === 'CUSD') ? 'cUSD' : currency;

        const txPayload: any = {
          id,
          notification_type: notifType,
          transaction_type: txnType,
          // internal_id for proper operation ID display
          internal_id: fullData.internal_id ?? fullData.internalId ?? fullData.transaction_internal_id,
          internalId: fullData.internalId ?? fullData.internal_id ?? fullData.transaction_internal_id,
          currency: uiCurrency,
          // prefer contact-resolved names
          ...(isSent ? { to: displayTo } : {}),
          ...(isReceived ? { from: displayFrom } : {}),
          // phones
          recipient_phone: normalizedTo,
          sender_phone: normalizedFrom,
          ...(isSent ? { toPhone: normalizedTo } : {}),
          ...(isReceived ? { fromPhone: normalizedFrom } : {}),
          // addresses — resolved above for the contact lookup, but the detail
          // screen needs them too: for an external counterparty the address is
          // the whole identity, and dropping it here left the line blank.
          ...(toAddress ? { toAddress, recipient_address: toAddress } : {}),
          ...(fromAddress ? { fromAddress, sender_address: fromAddress } : {}),
        };
        navigateToTransactionDetail({
          id,
          notifType,
          txnType,
          baseData: fullData,
          enrichedData: txPayload,
        });
      } else {
        // Use relatedPaymentTransaction as richer fallback for payments
        const rpt: any = (notification as any)?.relatedPaymentTransaction;
        const fallbackPayment = rpt ? {
          transaction_id: rpt.paymentTransactionId || rpt.id,
          // internal_id for proper operation ID display
          internal_id: rpt.internal_id ?? rpt.internalId ?? fullData.internal_id ?? fullData.internalId,
          internalId: rpt.internalId ?? rpt.internal_id ?? fullData.internalId ?? fullData.internal_id,
          amount: rpt.amount,
          token_type: rpt.tokenType,
          status: rpt.status,
          transactionHash: rpt.transactionHash,
          createdAt: rpt.createdAt,
          payerAddress: rpt.payerAddress,
          merchantAddress: rpt.merchantAddress,
          description: rpt.description,
        } : {};

        navigateToTransactionDetail({
          id,
          notifType,
          txnType,
          baseData: fullData,
          enrichedData: fallbackPayment,
        });
      }
    } else {
      if (notifType.startsWith('RAMP_')) {
        const derivedId = parsedData.transaction_id || parsedData.transactionId || parsedData.internal_id || parsedData.internalId || parsedData.id || '';
        navigateToTransactionDetail({
          id: derivedId,
          notifType,
          txnType: 'ramp',
          baseData: parsedData,
          enrichedData: normalizeRampNotificationPayload(parsedData, notifType, notification.createdAt, derivedId),
        });
        return;
      }
      // Fallback: for transaction-like notifications without actionUrl/relatedObject, navigate using data
      if (notifType === 'PAYROLL_RECEIVED' || notifType === 'PAYROLL_SENT') {
        // Navigate to PayrollReceipt screen for payroll notifications
        const derivedId = parsedData.transaction_id || parsedData.transactionId || parsedData.payment_transaction_id || parsedData.paymentTransactionId || parsedData.id || '';
        navigateToPayrollReceipt({
          notifType,
          data: parsedData,
          id: derivedId,
          notificationCreatedAt: notification.createdAt,
        });
      } else if (
        notifType.startsWith('SEND_') ||
        notifType.startsWith('PAYMENT_') ||
        notifType === 'INVITE_RECEIVED' ||
        notifType === 'CONVERSION_COMPLETED' ||
        notifType.startsWith('USDC_')
      ) {
        // Attempt to derive an id from data for consistency; may be undefined
        const derivedId = parsedData.transaction_id || parsedData.transactionId || parsedData.payment_transaction_id || parsedData.paymentTransactionId || parsedData.id;
        navigateToTransactionDetail({
          id: derivedId || '',
          notifType,
          txnType: baseTxnType,
          baseData: parsedData,
        });
      }
    }

    if (notification.notificationType === 'REFERRAL_FRIEND_JOINED') {
      // No reward for inviting any more: the old screen's US$5 copy would
      // flash before it redirects. Open Invitar directly.
      navigation.navigate('Invite' as never);
      return;
    }

    if (
      notification.notificationType === 'REFERRAL_ACTION_REMINDER' ||
      notification.notificationType === 'REFERRAL_FIRST_TRANSACTION'
    ) {
      navigation.navigate('ReferralActionPrompt', {
        event: notification.data?.event || undefined,
      });
      return;
    }
  }, [markNotificationRead, navigation]);

  const handleMarkAllAsRead = useCallback(async () => {
    try {
      await markAllRead();
      setBanner({ variant: 'success', message: 'Todas las notificaciones han sido marcadas como leídas' });
    } catch (error) {
      setBanner({ variant: 'error', message: 'No se pudieron marcar las notificaciones como leídas' });
    }
  }, [markAllRead]);

  const loadMore = useCallback(() => {
    if (!canQueryNotifications) {
      return;
    }

    if (hasNextPage && !loading) {
      fetchMore({
        variables: {
          first: 20,
          after: data?.notifications?.pageInfo?.endCursor,
        },
        updateQuery: (prev, { fetchMoreResult }) => {
          if (!fetchMoreResult) return prev;
          return {
            notifications: {
              ...fetchMoreResult.notifications,
              edges: [
                ...prev.notifications.edges,
                ...fetchMoreResult.notifications.edges,
              ],
            },
          };
        },
      });
    }
  }, [hasNextPage, loading, fetchMore, data, canQueryNotifications]);


  const formatTime = (dateString: string) => {
    moment.locale('es');
    const date = moment.utc(dateString).local();
    const now = moment();
    const diffInHours = now.diff(date, 'hours');

    if (diffInHours < 24) {
      return date.fromNow();
    } else {
      return date.format('DD MMM YYYY');
    }
  };

  // Helper function to replace names in notification text with contact names
  const replaceWithContactNames = useCallback((text: string, data: any): string => {
    let processedText = text;

    // Parse data if it's a string
    let parsedData = data;
    if (typeof data === 'string') {
      try {
        parsedData = JSON.parse(data);
      } catch (e) {
        return text;
      }
    }

    // Try to extract phone numbers and names from notification data
    if (parsedData) {
      try {
        // For send notifications - received
        if (parsedData.sender_phone && parsedData.sender_name) {
          const senderContact = contactService.getContactByPhoneSync(parsedData.sender_phone);
          if (senderContact) {
            processedText = processedText.replace(parsedData.sender_name, senderContact.name);
          }
        }

        // For send notifications - sent
        if (parsedData.recipient_phone && parsedData.recipient_name) {
          const recipientContact = contactService.getContactByPhoneSync(parsedData.recipient_phone);
          if (recipientContact) {
            processedText = processedText.replace(parsedData.recipient_name, recipientContact.name);
          }
        }

        // For invitation notifications - replace phone number in message
        if (parsedData.recipient_phone) {
          const recipientContact = contactService.getContactByPhoneSync(parsedData.recipient_phone);
          if (recipientContact) {
            // Replace phone number with contact name in the message
            processedText = processedText.replace(parsedData.recipient_phone, recipientContact.name);
          } else if (parsedData.recipient_name && parsedData.recipient_name !== parsedData.recipient_phone) {
            // If we have a recipient_name that's different from the phone, use it
            processedText = processedText.replace(parsedData.recipient_phone, parsedData.recipient_name);
          }
        }

        // For P2P notifications
        if (parsedData.trader_phone && parsedData.trader_name) {
          const traderContact = contactService.getContactByPhoneSync(parsedData.trader_phone);
          if (traderContact) {
            processedText = processedText.replace(parsedData.trader_name, traderContact.name);
          }
        }

        if (parsedData.counterparty_phone && parsedData.counterparty_name) {
          const counterpartyContact = contactService.getContactByPhoneSync(parsedData.counterparty_phone);
          if (counterpartyContact) {
            processedText = processedText.replace(parsedData.counterparty_name, counterpartyContact.name);
          }
        }

        // No contact matched, so a raw number is still sitting in the text.
        // The server sends it as full E.164 ("+573132587634") because that is
        // what identifies a person; make it readable without losing the
        // country code.
        [
          parsedData.sender_phone,
          parsedData.recipient_phone,
          parsedData.trader_phone,
          parsedData.counterparty_phone,
        ].forEach((phone: unknown) => {
          const raw = typeof phone === 'string' ? phone.trim() : '';
          if (!raw || !processedText.includes(raw)) return;
          const pretty = formatPhoneForDisplay(raw);
          if (pretty && pretty !== raw) {
            processedText = processedText.split(raw).join(pretty);
          }
        });
      } catch (error) {
      }
    }

    return processedText;
  }, []);

  const renderNotification = ({ item }: { item: Notification }) => {
    try {
      if (item.notificationType === 'PAYROLL_RECEIVED') {
      }

      const localData = item.notificationType === 'LOCAL_TRANSFER_UPDATED'
        ? parseNotificationData(item.data)
        : null;
      // Comprar notices carry the order's new state and the reader's side.
      const orderData = item.notificationType === 'MARKETPLACE_ORDER_UPDATED'
        ? parseNotificationData(item.data)
        : null;
      // Cuenta inteligente notices say their event in the data (each its own icon, not the SYSTEM default).
      const smartEvent = localData || orderData ? undefined : parseNotificationData(item.data)?.smart_account_event;
      const visual = notificationVisual(item.notificationType, smartEvent ? { smartEvent } : localData ? {
        stage: localData.stage,
        // Notices stored before the payload carried a direction still have the
        // title the server built from that same direction.
        incoming: localData.direction
          ? localData.direction === 'to_wallet'
          : item.title === 'Ingreso por cuenta local',
      } : orderData ? { status: orderData.status, role: orderData.role } : undefined);

      // Process title and message to replace with contact names
      const processedTitle = replaceWithContactNames(item.title, item.data);
      const processedMessage = replaceWithContactNames(item.message, item.data);

      return (
        <TouchableOpacity
          style={[
            styles.notificationItem,
            !item.isRead && styles.unreadNotification
          ]}
          onPress={() => handleNotificationPress(item)}
        >
          <IconChip
            visual={visual}
            ringColor={item.isRead ? colors.background : colors.primarySoft}
            style={styles.notificationIcon}
          />
          <View style={styles.notificationContent}>
            <View style={styles.notificationHeader}>
              <Text style={[
                styles.notificationTitle,
                !item.isRead && styles.unreadTitle
              ]}>
                {processedTitle}
              </Text>
              {!item.isRead && (
                <View style={styles.unreadDot} />
              )}
            </View>
            <Text style={styles.notificationMessage}>
              {processedMessage}
            </Text>
            <Text style={styles.notificationTime}>
              {formatTime(item.createdAt)}
            </Text>
          </View>
        </TouchableOpacity>
      );
    } catch (error) {
      return null;
    }
  };

  const ListHeader = () => (
    <>
      {/* Pending Employee Invitations */}
      <PendingInvitationBanner />

      {/* CONFIO Presale Banner - Show either active presale or claims unlocked */}
      {isPresaleClaimsUnlocked ? (
        <View style={styles.presaleBanner}>
          <TouchableOpacity
            style={styles.presaleBannerContent}
            onPress={() => navigation.navigate('ConfioPresale')}
            activeOpacity={0.9}
          >
            <View style={styles.presaleBannerLeft}>
              <View style={[styles.presaleBadge, { backgroundColor: colors.primaryDark }]}>
                <Text style={styles.presaleBadgeText}>🔓 RECLAMO</Text>
              </View>
              <Text style={styles.presaleBannerTitle}>¡Reclama tus $CONFIO!</Text>
              <Text style={styles.presaleBannerSubtitle}>
                Tus monedas ya están disponibles. Reclámalas en segundos.
              </Text>
            </View>
            <View style={styles.presaleBannerRight}>
              <Image source={CONFIOLogo} style={styles.presaleBannerLogo} />
              <Icon name="chevron-right" size={20} color={colors.primaryDark} />
            </View>
          </TouchableOpacity>
        </View>
      ) : (isPresaleActive && (
        <View style={styles.presaleBanner}>
          <TouchableOpacity
            style={styles.presaleBannerContent}
            onPress={() => navigation.navigate('ConfioPresale')}
            activeOpacity={0.9}
          >
            <View style={styles.presaleBannerLeft}>
              <View style={styles.presaleBadge}>
                <Text style={styles.presaleBadgeText}>📢 NOVEDADES</Text>
              </View>
              <Text style={styles.presaleBannerTitle}>Actualizaciones de la Moneda $CONFIO</Text>
              <Text style={styles.presaleBannerSubtitle}>
                Información disponible cuando lo necesites
              </Text>
            </View>
            <View style={styles.presaleBannerRight}>
              <Image source={CONFIOLogo} style={styles.presaleBannerLogo} />
              <Icon name="chevron-right" size={20} color={colors.secondary} />
            </View>
          </TouchableOpacity>
        </View>
      ))}
    </>
  );

  const EmptyState = () => (
    <View style={styles.emptyState}>
      <View style={styles.emptyIconWrapper}>
        <Icon name="bell" size={40} color={colors.text.light} />
      </View>
      <Text style={styles.emptyTitle}>No tienes notificaciones</Text>
      <Text style={styles.emptySubtitle}>
        Te avisaremos cuando haya novedades para que puedas actuar de inmediato.
      </Text>
    </View>
  );

  const ListFooter = () => {
    if (loading && notifications.length > 0) {
      return (
        <View style={styles.loadingFooter}>
          <ActivityIndicator size="small" color={colors.primary} />
        </View>
      );
    }
    return null;
  };

  if ((loading || authLoading || !canQueryNotifications) && notifications.length === 0) {
    return (
      <View style={styles.container}>
        <Header
          navigation={navigation as any}
          title="Notificaciones"
          backgroundColor={colors.heroField}
          isLight
          showBackButton
        />
        <View style={{ paddingTop: 8 }}>
          {Array.from({ length: 7 }).map((_, i) => (
            <TransactionItemSkeleton key={i} />
          ))}
        </View>
      </View>
    );
  }

  if (error) {
    return (
      <View style={styles.container}>
        <Header
          navigation={navigation as any}
          title="Notificaciones"
          backgroundColor={colors.heroField}
          isLight
          showBackButton
        />
        <View style={styles.errorContainer}>
          <Icon name="alert-circle" size={48} color={colors.danger} />
          <Text style={styles.errorText}>Error al cargar notificaciones</Text>
          <TouchableOpacity style={styles.retryButton} onPress={() => refetch()}>
            <Text style={styles.retryText}>Reintentar</Text>
          </TouchableOpacity>
        </View>
      </View>
    );
  }

  return (
    <View style={styles.container}>
      <Header
        navigation={navigation as any}
        title="Notificaciones"
        backgroundColor={colors.heroField}
        isLight
        showBackButton
      />

      {banner && (
        <InlineBanner
          message={banner.message}
          variant={banner.variant}
          onDismiss={dismissBanner}
          autoHideMs={banner.variant === 'success' ? 2500 : undefined}
          style={{ marginHorizontal: 16, marginTop: 8, marginBottom: 0 }}
        />
      )}

      {/* Notifications List */}
      <FlatList
        data={notifications}
        renderItem={renderNotification}
        keyExtractor={(item) => item.id}
        ListHeaderComponent={ListHeader}
        ListEmptyComponent={EmptyState}
        ListFooterComponent={ListFooter}
        onEndReached={loadMore}
        onEndReachedThreshold={0.5}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={handleRefresh}
            tintColor={colors.primary}
          />
        }
        contentContainerStyle={notifications.length === 0 ? styles.emptyContainer : undefined}
      />

      {/* Mark all as read button */}
      {unreadCount > 0 && (
        <View style={styles.markAllContainer}>
          <TouchableOpacity
            style={styles.markAllButton}
            onPress={handleMarkAllAsRead}
          >
            <Text style={styles.markAllText}>
              Marcar todas como leídas ({unreadCount})
            </Text>
          </TouchableOpacity>
        </View>
      )}
    </View>
  );
};

const styles = StyleSheet.create({
  container: {
    flex: 1,
    backgroundColor: colors.white,
  },
  errorContainer: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    paddingHorizontal: 40,
  },
  errorText: {
    fontSize: 16,
    color: colors.text.secondary,
    marginTop: 16,
    marginBottom: 24,
  },
  retryButton: {
    backgroundColor: colors.primary,
    paddingHorizontal: 24,
    paddingVertical: 12,
    borderRadius: 8,
  },
  retryText: {
    color: colors.white,
    fontSize: 14,
    fontWeight: '600',
  },
  emptyContainer: {
    flexGrow: 1,
  },
  emptyState: {
    flex: 1,
    justifyContent: 'center',
    alignItems: 'center',
    paddingHorizontal: 40,
    paddingTop: 100,
  },
  emptyIconWrapper: {
    width: 96,
    height: 96,
    borderRadius: 48,
    backgroundColor: colors.neutralDark,
    justifyContent: 'center',
    alignItems: 'center',
  },
  emptyTitle: {
    fontSize: 18,
    fontWeight: '600',
    color: colors.text.secondary,
    marginTop: 16,
    marginBottom: 8,
  },
  emptySubtitle: {
    fontSize: 14,
    color: colors.text.light,
    textAlign: 'center',
    lineHeight: 20,
  },
  notificationItem: {
    flexDirection: 'row',
    paddingVertical: 16,
    paddingHorizontal: 20,
    borderBottomWidth: 1,
    borderBottomColor: colors.neutralDark,
  },
  unreadNotification: {
    backgroundColor: colors.primarySoft,
  },
  notificationIcon: {
    marginRight: 12,
  },
  notificationContent: {
    flex: 1,
  },
  notificationHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    marginBottom: 4,
  },
  notificationTitle: {
    fontSize: 14,
    fontWeight: '600',
    color: colors.text.secondary,
    flex: 1,
  },
  unreadTitle: {
    color: colors.text.primary,
  },
  unreadDot: {
    width: 8,
    height: 8,
    borderRadius: 4,
    backgroundColor: colors.primary,
    marginLeft: 8,
    marginTop: 2,
  },
  notificationMessage: {
    fontSize: 13,
    color: colors.text.secondary,
    lineHeight: 18,
    marginBottom: 4,
  },
  notificationTime: {
    fontSize: 12,
    color: colors.text.light,
  },
  markAllContainer: {
    paddingHorizontal: 20,
    paddingVertical: 16,
    borderTopWidth: 1,
    borderTopColor: colors.border,
    backgroundColor: colors.neutral,
  },
  markAllButton: {
    backgroundColor: colors.primary,
    paddingVertical: 12,
    borderRadius: 12,
    alignItems: 'center',
  },
  markAllText: {
    color: colors.white,
    fontSize: 14,
    fontWeight: '600',
  },
  loadingFooter: {
    paddingVertical: 20,
    alignItems: 'center',
  },
  // CONFIO Presale Banner styles
  presaleBanner: {
    marginHorizontal: 16,
    marginVertical: 12,
  },
  presaleBannerContent: {
    backgroundColor: colors.white,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.violetLight,
    padding: 16,
    flexDirection: 'row',
    alignItems: 'center',
  },
  presaleBannerLeft: {
    flex: 1,
    marginRight: 12,
  },
  presaleBadge: {
    backgroundColor: colors.secondary,
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 12,
    alignSelf: 'flex-start',
    marginBottom: 8,
  },
  presaleBadgeText: {
    color: colors.white,
    fontSize: 12,
    fontWeight: 'bold',
  },
  presaleBannerTitle: {
    fontSize: 16,
    fontWeight: 'bold',
    color: colors.text.primary,
    marginBottom: 4,
  },
  presaleBannerSubtitle: {
    fontSize: 13,
    color: colors.text.secondary,
    lineHeight: 18,
  },
  presaleBannerRight: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
  },
  presaleBannerLogo: {
    width: 32,
    height: 32,
    borderRadius: 16,
  },
});
