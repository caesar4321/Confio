import { getAnalytics, logEvent, logScreenView, setUserProperty } from '@react-native-firebase/analytics';
import { Platform } from 'react-native';
import { apolloClient } from '../apollo/client';
import { TRACK_FUNNEL_EVENT } from '../apollo/mutations';
import { describeTypes, logBreadcrumb, recordCrashError } from './crashLog';

/**
 * Analytics Service Wrapper
 * Centralizes all telemetry calls to ensure consistency and type safety.
 * Dual-emits to Firebase Analytics (client-side funnels) AND Confío's own
 * FunnelEvent table (server-joinable analysis across web, server, chain).
 */

// Events that are safe to emit from the client. Must match the server
// whitelist in users/funnel_schema.py (CLIENT_EMITTABLE_EVENTS).
export type ClientFunnelEvent =
    | 'whatsapp_share_tapped'
    | 'referral_whatsapp_share_tapped'
    | 'invite_share_dismissed'
    | 'claim_entry_viewed'
    | 'signup_completed'
    | 'financiera_whatsapp_tapped'
    | 'receive_rail_interest'
    // Local fiat rails (Bre-B, CLABE, alias/CVU, Pix, QR). Which corridor
    // people ask for decides which one we build and which virtual accounts
    // are worth paying to open.
    | 'local_rail_interest'
    // A rail the person's own identity blocks (today: a Venezuelan document,
    // refused by the provider's eligibility policy). How many ask to be told
    // when it opens is the demand estimate for that corridor; the server adds
    // the country of their IP, so "Venezuelans in Colombia" is countable.
    | 'local_rail_blocked_interest'
    // "Tu mes" (design R15): chips shown is the denominator for the answer and
    // skip rates; dismissed = left without answering (counts toward its own limit).
    | 'tu_mes_opened'
    | 'hero_cashflow_tapped'
    | 'category_chip_shown'
    | 'category_chip_answered'
    | 'category_chip_skipped'
    | 'category_chip_dismissed'
    // Where a verification attempt ended inside Didit's SDK.
    | 'verification_sdk_result'
    // Paid-offer probes (Confío IA+, Cuenta inteligente): one event, the step
    // in `stage` (door_shown, detail_opened, solo_miraba).
    | 'paid_offer_interest'
    // Paid Cuenta inteligente funnel (spec 7.9). The client may only emit
    // `subscribe_opened` and `subscribe_signed`; every chain-proven stage is
    // written by the server (users/funnel_schema.py SMART_ACCOUNT_CLIENT_STAGES).
    | 'smart_account_funnel'
    // Which doors of Inicio people use (services/homeNavAnalytics.ts): the
    // server keeps only `surface`, `target` and `home`, as short slugs.
    | 'home_nav_tapped'
    | 'fio_community'
    // Linking WhatsApp: what the screen saw, in `stage` (sheet_opened, code_copied,
    // whatsapp_opened). The server writes the steps that matter itself.
    | 'whatsapp_link_funnel';

export const AnalyticsService = {
    /**
     * Log a custom event.
     * @param name Event name (e.g. 'backup_success')
     * @param params Optional parameters (e.g. { provider: 'google' })
     */
    logEvent: async (name: string, params?: { [key: string]: any }) => {
        const safeName = typeof name === 'string' ? name : String(name ?? '');
        logBreadcrumb(
            `analytics.logEvent | ${describeTypes({
                name: safeName,
                rawNameType: typeof name,
                hasParams: params != null,
            })}`
        );
        try {
            if (__DEV__) {            }
            await logEvent(getAnalytics(), safeName, params);
        } catch (error) {
            recordCrashError(error);
        }
    },

    /**
     * Set a user property for segmentation.
     * @param name Property name (e.g. 'has_cloud_backup')
     * @param value Property value (e.g. 'true')
     */
    setUserProperty: async (name: string, value: string) => {
        const safeName = typeof name === 'string' ? name : String(name ?? '');
        const safeValue = typeof value === 'string' ? value : String(value ?? '');
        logBreadcrumb(
            `analytics.setUserProperty | ${describeTypes({
                name: safeName,
                value: safeValue,
                rawNameType: typeof name,
                rawValueType: typeof value,
            })}`
        );
        try {
            if (__DEV__) {            }
            await setUserProperty(getAnalytics(), safeName, safeValue);
        } catch (error) {
            recordCrashError(error);
        }
    },

    /**
     * Screen tracking (optional utility)
     */
    logScreenView: async (screenName: string, screenClass: string) => {
        try {
            await logScreenView(getAnalytics(), {
                screen_name: screenName,
                screen_class: screenClass,
            });
        } catch (error) {
        }
    },

    // --- Backup Events ---

    logBackupAttempt: async (provider: 'google_drive' | 'icloud') => {
        try {
            await logEvent(getAnalytics(), 'backup_attempt', {
                provider,
                timestamp: new Date().toISOString(),
            });
        } catch (e) {
        }
    },

    logBackupSuccess: async (provider: 'google_drive' | 'icloud', deviceName?: string) => {
        try {
            await logEvent(getAnalytics(), 'backup_success', {
                provider,
                device_name: deviceName || 'unknown',
                timestamp: new Date().toISOString(),
            });

            // Update User User Property
            await setUserProperty(getAnalytics(), 'has_cloud_backup', 'true');

        } catch (e) {
        }
    },

    logBackupFailed: async (provider: 'google_drive' | 'icloud', error: string) => {
        try {
            await logEvent(getAnalytics(), 'backup_failed', {
                provider,
                error_message: error.substring(0, 100), // Truncate for safety
                timestamp: new Date().toISOString(),
            });
        } catch (e) {
        }
    },

    // --- Funnel Events (Invitar y Enviar + referral loop) ---
    //
    // Dual-emits to Firebase (for client-side funnel exploration) and to
    // Confío's own FunnelEvent table via GraphQL (for server-joinable,
    // LATAM-sovereign analysis in Postgres).
    //
    // Fire-and-forget. Both emits are independently try/catch'd; one failing
    // doesn't block the other. NEVER await this from a financial path —
    // treat it as void.
    logFunnelEvent: async (
        eventName: ClientFunnelEvent,
        params?: { [key: string]: any },
        options?: { sourceType?: string; channel?: string },
    ) => {
        const platformParams = {
            ...(params || {}),
            platform: Platform.OS,
        };

        // Firebase side
        const safeEventName = typeof eventName === 'string' ? eventName : String(eventName ?? '');
        const rawItemId = params?.invitation_id || params?.referral_code || params?.surface || eventName;
        const safeItemId = typeof rawItemId === 'string' ? rawItemId : String(rawItemId ?? '');
        logBreadcrumb(
            `analytics.logFunnelEvent | ${describeTypes({
                eventName: safeEventName,
                channel: options?.channel,
                rawItemIdType: typeof rawItemId,
            })}`
        );
        try {
            await logEvent(getAnalytics(), safeEventName, platformParams);
            if (safeEventName === 'referral_whatsapp_share_tapped' || safeEventName === 'whatsapp_share_tapped') {
                await logEvent(getAnalytics(), 'share', {
                    method: options?.channel || params?.channel || 'whatsapp',
                    content_type: safeEventName === 'whatsapp_share_tapped' ? 'send_invite' : 'referral_link',
                    item_id: safeItemId,
                    ...platformParams,
                });
            }
        } catch (error) {
            recordCrashError(error);
        }

        // Confío DB side
        try {
            await apolloClient.mutate({
                mutation: TRACK_FUNNEL_EVENT,
                variables: {
                    eventName,
                    platform: Platform.OS,
                    sourceType: options?.sourceType,
                    channel: options?.channel,
                    properties: params ? JSON.stringify(params) : undefined,
                },
                // We don't care about the result and we don't want this to
                // retry or block the UI thread.
                fetchPolicy: 'no-cache',
            });
        } catch (_e) {
            // swallow
        }
    },
};
