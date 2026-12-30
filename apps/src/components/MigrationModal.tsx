import React, { useEffect, useRef, useState } from 'react';
import { View, ActivityIndicator, StyleSheet, Modal, Alert, AppState, Platform, TouchableOpacity } from 'react-native';
import { Text } from './common/AppText';
import { migrationService, DriveAuthorizationRequiredError } from '../services/migrationService';
import { GoogleDriveUnansweredError } from '../services/googleDriveAuthPolicy';
import { oauthStorage } from '../services/oauthStorageService';
import { GOOGLE_CLIENT_IDS } from '../config/env';
import { AccountManager } from '../utils/accountManager';
import { apolloClient } from '../apollo/client';
import { useAuth } from '../contexts/AuthContext';
import { isAppLocked } from '../setup/appLockGuard';
import { isAutomaticModalOpen, noteWalletRestored, setDriveRecoveryOpen, walletRestoreCount } from '../setup/modalTurns';
import { walletRecoveryMessage, WalletRecoveryError } from '../services/walletRecoveryErrors';

const COVER_CLOSE_MS = 500;
const FRONT_CHECK_MS = 100;
// Longer than every deadline a check has of its own: what is left is a phone
// or a server that never answers.
const CHECK_GIVEN_UP_MS = 60000;
// Google's own screens open above the lock, which holds back only the app's.
const inFront = () => !['background', 'inactive'].includes(AppState.currentState) && !isAppLocked();
// Neither the connection nor the permission is wrong: retrying alone won't do.
const NO_CONNECTION = 'No pudimos conectarnos. Revisa tu conexión e inténtalo de nuevo.';
const DRIVE_BUSY = 'Google Drive no está disponible temporalmente para Confío. Intenta nuevamente más tarde.';
const DRIVE_REFUSALS: Record<string, string> = {
    network_error: NO_CONNECTION,
    request_timeout: NO_CONNECTION,
    rateLimitExceeded: DRIVE_BUSY,
    userRateLimitExceeded: DRIVE_BUSY,
    dailyLimitExceeded: DRIVE_BUSY,
    accessNotConfigured: DRIVE_BUSY,
    storageQuotaExceeded: 'Tu cuenta de Google no tiene espacio disponible. Libera un poco y vuelve a intentarlo.',
    domainPolicy: 'La configuración de esta cuenta de Google no permite que Confío use Drive.',
};

export const MigrationModal = () => {
    const [visible, setVisible] = useState(false);
    const [loading, setLoading] = useState(false);
    const [status, setStatus] = useState('Verificando estado de la billetera...');
    const [title, setTitle] = useState('Actualizando Billetera');
    // The context's signOut, not authService's: only it flips isAuthenticated,
    // which is what takes this full-screen modal down.
    const { isAuthenticated, accountContextTick, signOut } = useAuth();
    const isAuthenticatedRef = useRef(isAuthenticated);
    isAuthenticatedRef.current = isAuthenticated;
    // The check others wait for, and the last one started: an earlier one given
    // up on may still answer, but no longer decides once another began.
    const isCheckingRef = useRef<object | null>(null);
    const lastCheckRef = useRef<object | null>(null);
    const checkTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
    const isMigratingRef = useRef(false);
    const failurePromptRef = useRef(false);
    // Bumped on every auth/account change and on unmount. Work started under
    // an older epoch belongs to an identity that is gone: it must not open
    // prompts, start migrations, or act on anyone's behalf.
    const authEpochRef = useRef(0);
    // The epoch whose BSC address the server is known to hold.
    const bscRegisteredEpochRef = useRef(-1);
    const bscAttemptsRef = useRef({ epoch: -1, count: 0, restores: 0 });
    // Whose phone was already found with its key, or asked to reconnect Drive.
    const driveCheckedForRef = useRef<string | null>(null);
    // The Drive prompt that counts as open.
    const drivePromptRef = useRef<object | null>(null);
    // The last one raised: an earlier one still on screen no longer decides.
    const lastDrivePromptRef = useRef<object | null>(null);
    // Answers given: one still waiting for the unlock is then not raised.
    const driveAnswersRef = useRef(0);
    const refreshAfterRestoreRef = useRef(false);
    // A check this one was too busy for, owed when it ends.
    const checkAgainRef = useRef(false);
    const restoreCoverRef = useRef(false);
    // The restore this modal is waiting for. One the person stopped is no longer
    // it: it ends by itself, and must not touch what came after.
    const restoreRef = useRef<{ release: () => void; epoch: number } | null>(null);
    // Ends the wait for a restore: Drive's history can take minutes to search.
    const [skipRestore, setSkipRestore] = useState<{ run: () => void } | null>(null);
    const mountedRef = useRef(true);
    // Set while the restore's cover, just hidden, is still closing.
    const coverClosingRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
    // Other modals stay away while any of them is there.
    const tellRecoveryOpen = () => {
        // A prompt that outlived its session no longer speaks for this one.
        if (!mountedRef.current) return;
        setDriveRecoveryOpen(!!drivePromptRef.current || !!restoreRef.current || !!coverClosingRef.current);
    };
    const holdDrivePrompt = (prompt: object | null) => {
        drivePromptRef.current = prompt;
        tellRecoveryOpen();
    };
    const holdRestore = (attempt: { release: () => void; epoch: number } | null) => {
        restoreRef.current = attempt;
        if (!attempt && restoreCoverRef.current) {
            // iOS presents nothing from a cover that is still closing.
            clearTimeout(coverClosingRef.current);
            coverClosingRef.current = setTimeout(() => {
                coverClosingRef.current = undefined;
                tellRecoveryOpen();
            }, COVER_CLOSE_MS);
        }
        tellRecoveryOpen();
    };

    useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
            authEpochRef.current += 1;
            clearTimeout(checkTimerRef.current);
            // The session ended, not always through a sign-out: read no more of their Drive.
            restoreRef.current?.release();
            clearTimeout(coverClosingRef.current);
            coverClosingRef.current = undefined;
            setDriveRecoveryOpen(false);
        };
    }, []);

    useEffect(() => {
        // Any auth or account change orphans prompts opened for the previous
        // identity: their buttons become no-ops, and the new identity gets its
        // own migration check.
        authEpochRef.current += 1;
        failurePromptRef.current = false;
        refreshAfterRestoreRef.current = false;
        // A restore still running for whoever was here must not cover this one.
        // It is given up, or its wait would hold this one's checks unseen.
        // Behind Google's sheet one is kept through an account change, but not
        // past its session: Google may never answer it.
        if (restoreCoverRef.current || !isAuthenticated) restoreRef.current?.release();
        // Nor may the cover of a failed migration outlive its prompt.
        if (!isMigratingRef.current) setVisible(false);
        if (!isAuthenticated) {
            setVisible(false);
            setLoading(false);
            setStatus('Verificando estado de la billetera...');
            return;
        }

        void checkMigration();
    }, [isAuthenticated, accountContextTick]);

    useEffect(() => {
        const subscription = AppState.addEventListener('change', (nextState) => {
            if (nextState === 'active' && isAuthenticated) {
                // Back from Google's sheet under another account: Google may
                // never answer the one it was opened for.
                if (restoreRef.current && restoreRef.current.epoch !== authEpochRef.current) restoreRef.current.release();
                void checkMigration();
            } else if (nextState === 'background' && Platform.OS === 'android' && drivePromptRef.current) {
                // One raised as the app was leaving is lost: it would run
                // neither button and count as open for good.
                // Shown after all, the new one simply takes its place.
                holdDrivePrompt(null);
                failurePromptRef.current = false;
                driveCheckedForRef.current = null;
            }
        });

        return () => subscription.remove();
    }, [isAuthenticated, accountContextTick]);

    const checkMigration = async () => {
        if (!mountedRef.current || !isAuthenticatedRef.current) {
            return;
        }
        if (isCheckingRef.current || isMigratingRef.current || failurePromptRef.current) {
            return;
        }

        const epoch = authEpochRef.current;
        const check = {};
        isCheckingRef.current = check;
        lastCheckRef.current = check;
        const outdated = () => epoch !== authEpochRef.current || lastCheckRef.current !== check;
        const release = () => {
            if (isCheckingRef.current !== check) return;
            clearTimeout(checkTimerRef.current);
            isCheckingRef.current = null;
            // An identity change while this check ran was turned away by the
            // busy flag; run the check it was denied.
            if (epoch !== authEpochRef.current || checkAgainRef.current) {
                checkAgainRef.current = false;
                void checkMigration();
            }
        };
        checkTimerRef.current = setTimeout(release, CHECK_GIVEN_UP_MS);
        try {
            // 1. (Removed) Preliminary Backend Status Check
            // We removed the UI-level backend check because it was preventing the "Zombie Type 2" fix.
            // migrationService.checkNeedsMigration() now handles both backend status AND 
            // the "Trust But Verify" on-chain validation internally.


            // 2. Get OAuth context
            const oauthData = await oauthStorage.getOAuthSubject();
            // A restore started meanwhile, from a prompt this check had taken
            // for lost: its cover stays, and it checks again when it ends.
            if (outdated() || isMigratingRef.current) return;

            // SYSTEMIC FIX:
            // If we are NOT migrated (per backend or unknown), but we lack OAuth Subject,
            // we are in a broken state (App Update from V1 -> V2).
            // We MUST force re-login to get the 'sub' claim for V1 derivation.
            if (!oauthData || !oauthData.subject) {
                // Same lifecycle as the failure prompts: it owns the modal
                // until answered, and only its own identity may act on it.
                failurePromptRef.current = true;
                setVisible(false);
                Alert.alert(
                    'Actualización de Seguridad',
                    'Para completar la actualización de tu billetera y asegurar tus fondos, necesitas iniciar sesión nuevamente.',
                    [
                        {
                            text: 'Iniciar Sesión',
                            onPress: async () => {
                                if (epoch !== authEpochRef.current) return;
                                failurePromptRef.current = false;
                                try {
                                    await signOut(); // Flips isAuthenticated; the auth flow takes over
                                } catch (e) {
                                }
                            }
                        }
                    ],
                    { cancelable: false }
                );
                return;
            }

            const provider = oauthData.provider;
            const sub = oauthData.subject;

            // ... (rest of logic)
            const GOOGLE_WEB_CLIENT_ID = GOOGLE_CLIENT_IDS.production.web;
            const iss = provider === 'google' ? 'https://accounts.google.com' : 'https://appleid.apple.com';
            const aud = provider === 'google' ? GOOGLE_WEB_CLIENT_ID : 'com.confio.app';

            // Check personal account (index 0)
            const migrationState = await migrationService.checkNeedsMigration(
                iss, sub, aud, provider, 0
            );
            if (outdated() || isMigratingRef.current) return;

            if (migrationState.statusUnknown) {
                // The check could not complete, so we do not know whether this
                // user has V1 funds. Do NOT start a migration on an unverified
                // picture, and do not claim there is nothing to do either —
                // leave the modal closed and re-check on the next trigger.
                console.warn('[MigrationModal] Migration status unknown; skipping this check.');
                setVisible(false);
                // The wallet in Drive does not wait for Algorand.
                // Show what there is after a restore, but file no BSC address:
                // another phone's wallet may be the registered one by now. The
                // next check that can tell does it.
                if (refreshAfterRestoreRef.current) {
                    if (migrationState.walletMismatch) refreshAfterRestoreRef.current = false;
                    void apolloClient.reFetchObservableQueries().catch(() => { });
                }
                await offerDriveReconnect(provider, sub, epoch, outdated);
            } else if (migrationState.needsMigration) {
                setTitle('Actualizando Billetera');
                setVisible(true);
                void performMigration(iss, sub, aud, provider, epoch);
            } else {
                setVisible(false);
                registerBscAddress(epoch);
                await offerDriveReconnect(provider, sub, epoch, outdated);
            }
        } catch (error) {
            // Never leave the cover up without a button.
            if (!outdated() && !isMigratingRef.current) setVisible(false);
        } finally {
            release();
        }
    };

    // The server refuses a BSC address until the account is marked migrated,
    // and the app start's only attempt runs beside the check that marks it: it
    // lost that race and waited for the next cold start. Try again now that
    // the check is over, until the server has it.
    const registerBscAddress = (epoch: number) => {
        // Also without a registration: a Cuenta inteligente has none, and one
        // from before the restore may already have been made.
        const refreshIfRestored = async () => {
            if (!refreshAfterRestoreRef.current) return;
            refreshAfterRestoreRef.current = false;
            await apolloClient.reFetchObservableQueries();
        };
        if (bscRegisteredEpochRef.current === epoch) {
            void refreshIfRestored().catch(() => { });
            return;
        }
        // Every attempt reads the keystore, which takes seconds on some
        // phones, and this runs each time the app comes back: a phone without
        // the key stops after a few until the next start.
        // Until the key is back, that is: those before had nothing to register.
        const attempts = bscAttemptsRef.current;
        const restores = walletRestoreCount();
        if (attempts.epoch !== epoch || attempts.restores !== restores) {
            bscAttemptsRef.current = { epoch, count: 0, restores };
        }
        if (bscAttemptsRef.current.count >= 3) return;
        bscAttemptsRef.current.count += 1;
        void import('../services/authService')
            .then(({ ensureBscAddressRegistered }) => ensureBscAddressRegistered())
            .then(registered => {
                if (epoch !== authEpochRef.current) return;
                if (registered) bscRegisteredEpochRef.current = epoch;
                return refreshIfRestored();
            })
            .catch(() => { });
    };

    // The phone's copy of the key can be gone while Drive still has the wallet.
    // Asked at most once per app start, and only on a confirmed absence.
    const offerDriveReconnect = async (
        provider: string, sub: string, epoch: number, outdated: () => boolean,
    ) => {
        if (provider !== 'google' || driveCheckedForRef.current === sub) return;
        const { default: authService } = await import('../services/authService');
        // Unknown throws: checkMigration ignores it and the next check asks again.
        const restores = walletRestoreCount();
        const needed = await authService.needsDriveReconnect();
        if (outdated()) return;
        // Answered meanwhile on a prompt this check had taken for lost.
        if (driveCheckedForRef.current === sub || isMigratingRef.current) return;
        driveCheckedForRef.current = sub;
        if (needed) promptDriveReconnect(
            'Recupera tu billetera',
            'Hay un respaldo de tu billetera registrado en Google Drive. Reconéctalo con la cuenta de Google que usas en Confío para volver a usarla en este teléfono.',
            'Reconectar', epoch, restores);
    };

    const promptDriveReconnect = (
        heading: string, message: string, action: string, epoch: number, restores = walletRestoreCount(),
    ) => {
        // Another check found the key on this phone while this one waited.
        if (restores !== walletRestoreCount()) return;
        // Android loses an alert raised in the background, and the prompt would
        // count as open for good. Ask when the app comes back.
        if (Platform.OS === 'android' && AppState.currentState === 'background') {
            driveCheckedForRef.current = null;
            return;
        }
        const askedFor = driveCheckedForRef.current;
        failurePromptRef.current = true;
        // The lock would hold it back, out of our sight, and the restore's cover
        // cannot open over another modal. Raise it after.
        const mustWait = () => isAppLocked() || isAutomaticModalOpen();
        if (mustWait()) {
            const answers = driveAnswersRef.current;
            const waiting = setInterval(() => {
                // Answered on the one before, which had stayed on screen.
                if (answers !== driveAnswersRef.current) return clearInterval(waiting);
                if (mustWait() && mountedRef.current && epoch === authEpochRef.current) return;
                clearInterval(waiting);
                if (epoch !== authEpochRef.current) {
                    if (driveCheckedForRef.current === askedFor) askDriveAgain();
                    return;
                }
                failurePromptRef.current = false;
                promptDriveReconnect(heading, message, action, epoch, restores);
            }, COVER_CLOSE_MS);
            return;
        }
        const prompt = {};
        holdDrivePrompt(prompt);
        lastDrivePromptRef.current = prompt;
        Alert.alert(heading, message, [
            {
                text: 'Ahora no',
                style: 'cancel',
                onPress: () => {
                    if (lastDrivePromptRef.current !== prompt) return;
                    holdDrivePrompt(null);
                    // Not an answer for whoever is here now: theirs may be waiting.
                    if (epoch !== authEpochRef.current) return;
                    driveAnswersRef.current += 1;
                    failurePromptRef.current = false;
                    driveCheckedForRef.current = askedFor;
                },
            },
            {
                text: action,
                onPress: () => {
                    if (lastDrivePromptRef.current !== prompt) return;
                    holdDrivePrompt(null);
                    if (epoch !== authEpochRef.current) {
                        // The app start itself can change the account behind this
                        // prompt. Ask again, unless the next person already was.
                        if (driveCheckedForRef.current === askedFor) askDriveAgain();
                        return;
                    }
                    driveAnswersRef.current += 1;
                    failurePromptRef.current = false;
                    driveCheckedForRef.current = askedFor;
                    if (restores !== walletRestoreCount()) return loadRestoredWallet();
                    void reconnectDrive(epoch);
                },
            },
        ], {
            cancelable: false,
            // Android closes an open alert to show another one, and neither
            // button runs. Ask again when the app comes back, not over that one.
            onDismiss: () => {
                // It may be a newer prompt of ours that closed this one.
                if (drivePromptRef.current !== prompt) return;
                holdDrivePrompt(null);
                if (driveCheckedForRef.current === askedFor) driveCheckedForRef.current = null;
                if (epoch === authEpochRef.current) failurePromptRef.current = false;
            },
        });
    };

    const askDriveAgain = () => {
        driveCheckedForRef.current = null;
        void checkMigration();
    };

    const reconnectDrive = async (epoch: number) => {
        if (isMigratingRef.current) return;
        isMigratingRef.current = true; // Google's sheet returns through AppState
        let restored = false;
        let sameSession = () => true;
        let skipped = false;
        const attempt = {
            epoch,
            release: () => {
                if (restoreRef.current !== attempt) return;
                skipped = true;
                holdRestore(null);
                isMigratingRef.current = false;
                restoreCoverRef.current = false;
                setSkipRestore(null);
                setVisible(false);
                // Nobody said no: whoever is here now is asked again.
                if (epoch !== authEpochRef.current) driveCheckedForRef.current = null;
            },
        };
        holdRestore(attempt);
        const orphaned = () => {
            if (epoch === authEpochRef.current) return false;
            // The account changed behind Google's sheet, or a closed cover.
            attempt.release();
            void checkMigration();
            return true;
        };
        // Twice in front, since the lock comes just after a return.
        const untilInFront = async (ms: number) => {
            let before: boolean;
            let now = inFront();
            do {
                before = now;
                await new Promise(resolve => setTimeout(resolve, ms));
                now = inFront();
            } while (!(before && now) && !skipped && epoch === authEpochRef.current);
            if (!skipped) orphaned();
        };
        let message = 'No se completó el acceso a Google Drive. Inténtalo de nuevo con la misma cuenta de Google.';
        try {
            const { default: authService } = await import('../services/authService');
            const mark = authService.sessionMark;
            sameSession = () => mark === authService.sessionMark;
            // The cover opens after Google's sheet closes, never over it.
            restored = await authService.reconnectDriveWallet(async reading => {
                if (skipped) return;
                if (orphaned()) return;
                if (!reading) {
                    setSkipRestore(null);
                    restoreCoverRef.current = false;
                    setVisible(false);
                    // iOS presents nothing from a cover that is still closing.
                    await untilInFront(COVER_CLOSE_MS);
                    return;
                }
                setTitle('Recuperando billetera');
                setStatus('Buscando tu respaldo en Google Drive...');
                restoreCoverRef.current = true;
                setSkipRestore({
                    run: () => {
                        if (restoreRef.current !== attempt) return;
                        attempt.release();
                        void checkMigration(); // any turned away meanwhile
                    },
                });
                setVisible(true);
            }, () => !skipped, () => untilInFront(FRONT_CHECK_MS));
        } catch (error: any) {
            const isDrive = error?.name === 'GoogleDriveStorageError';
            const refusal = isDrive ? DRIVE_REFUSALS[error.reason]
                || (error.status === 0 || error.status === 429 || error.status >= 500 ? DRIVE_BUSY : undefined) : undefined;
            message = refusal ? refusal : error?.networkError
                ? NO_CONNECTION
                : error instanceof WalletRecoveryError || !String(error?.supportCode || '').startsWith('DRIVE-')
                || error?.name === 'GoogleDriveStorageError'
                ? walletRecoveryMessage(error) : error.message;
        }
        // Not to the next person: theirs may still be missing.
        if (restored && sameSession()) noteWalletRestored();
        const current = epoch === authEpochRef.current;
        if (skipped) {
            // The key may have been saved just before they stopped it.
            if (current || restored) loadRestoredWallet();
            return;
        }
        holdRestore(null);
        isMigratingRef.current = false;
        restoreCoverRef.current = false;
        setSkipRestore(null);
        setVisible(false);
        // Whoever is here now may be someone else: they get their own check.
        if (!current) driveCheckedForRef.current = null;
        if (!restored) {
            if (!current) askDriveAgain();
            else promptDriveReconnect('No pudimos recuperar tu billetera', message, 'Reintentar', epoch);
            return;
        }
        loadRestoredWallet();
    };

    // The key is back: mark the account and register its address as a phone
    // that never lost it would, then load the balance.
    const loadRestoredWallet = () => {
        bscAttemptsRef.current = { epoch: -1, count: 0, restores: 0 };
        refreshAfterRestoreRef.current = true;
        checkAgainRef.current = !!isCheckingRef.current;
        void checkMigration();
    };

    const performMigration = async (iss: string, sub: string, aud: string, provider: 'google' | 'apple', epoch: number) => {
        if (isMigratingRef.current || epoch !== authEpochRef.current) {
            return;
        }

        isMigratingRef.current = true;
        setLoading(true);
        setStatus('Actualizando la seguridad de tu billetera...\nPor favor no cierres la aplicación.');

        let succeeded = false;
        let failure: unknown = null;
        try {
            succeeded = await migrationService.performMigration(
                iss, sub, aud, provider, 0
            );
            // A false return is a refusal (server rejected the group or the
            // address, or V1 still holds value). Retrying it on a timer never
            // converges — it used to loop every 3s behind a modal the user
            // could not leave.
        } catch (error) {
            failure = error;
        } finally {
            isMigratingRef.current = false;
            setLoading(false);
        }

        if (epoch !== authEpochRef.current) {
            // The identity changed mid-migration: this result is not theirs.
            // Hide the modal and run the check the busy flag turned away.
            setVisible(false);
            void checkMigration();
            return;
        }

        if (succeeded) {
            setStatus('¡Actualización completada!');
            registerBscAddress(epoch);

            // Trigger global refresh
            try {
                await apolloClient.reFetchObservableQueries();
                // Also clear any cached heavy data if needed
            } catch (e) {
            }

            // Hide only if this identity still owns the modal: a later one may
            // be mid-migration behind it by now.
            setTimeout(() => {
                if (epoch === authEpochRef.current) {
                    setVisible(false);
                }
            }, 1500);
            return;
        }
        showMigrationFailure(failure, epoch);
    };

    const showMigrationFailure = (
        error: unknown,
        epoch: number,
    ) => {
        // A prompt belongs to the identity that opened it. After a logout or
        // account switch its buttons must not act, least of all sign out or
        // retry on behalf of whoever is signed in now.
        const isCurrent = () => epoch === authEpochRef.current;
        if (!isCurrent()) return;

        // An open prompt owns the migration until the user answers it.
        // Otherwise returning to the app fires AppState's re-check, which
        // stacks a second prompt over the first.
        failurePromptRef.current = true;
        const retry = () => {
            if (!isCurrent()) return;
            failurePromptRef.current = false;
            // Check again first: once the sweep is in and the new address is
            // registered, the server refuses to prepare another one for good,
            // and only the check can finish the job.
            // Without the cover, which has no button and would wait with it.
            setVisible(false);
            setStatus('Verificando estado de la billetera...');
            void checkMigration();
        };
        // This modal covers the whole app, so every failure needs a way out.
        const signOutButton = {
            text: 'Cerrar sesión',
            style: 'destructive' as const,
            onPress: () => {
                if (!isCurrent()) return;
                failurePromptRef.current = false;
                signOut().catch(() => {});
            },
        };

        if (error instanceof DriveAuthorizationRequiredError) {
            // The migration never prompts for Drive itself: a consent sheet can
            // outlive the session that opened it and leave its token cached for
            // whoever signs in next. Signing in again obtains a token bound to
            // this identity.
            Alert.alert(
                'Inicia sesión de nuevo',
                'Para actualizar tu billetera primero guardamos un respaldo en tu Google Drive. Cierra sesión y vuelve a entrar; cuando la app lo pida, acepta Google Drive. No movimos tus fondos.',
                [signOutButton],
                { cancelable: false },
            );
            return;
        }

        Alert.alert(
            'Actualización Fallida',
            error instanceof GoogleDriveUnansweredError ? error.message : 'No pudimos completar la actualización de tu billetera. Inténtalo de nuevo. Si continúa, cierra sesión y vuelve a entrar, o contáctanos.',
            [signOutButton, { text: 'Reintentar', onPress: retry }],
            { cancelable: false },
        );
    };

    return (
        <Modal visible={visible} transparent={false} animationType="fade">
            <View style={styles.container}>
                <View style={styles.content}>
                    <ActivityIndicator size="large" color="#2563EB" />
                    <Text style={styles.title}>{title}</Text>
                    <Text style={styles.message}>{status}</Text>
                    {skipRestore && (
                        <TouchableOpacity onPress={skipRestore.run} accessibilityRole="button" style={styles.skip}>
                            <Text style={styles.skipText}>Ahora no</Text>
                        </TouchableOpacity>
                    )}
                </View>
            </View>
        </Modal>
    );
};

const styles = StyleSheet.create({
    container: {
        flex: 1,
        backgroundColor: '#fff',
        justifyContent: 'center',
        alignItems: 'center',
        padding: 20
    },
    content: {
        alignItems: 'center',
        gap: 20
    },
    title: {
        fontSize: 24,
        fontWeight: 'bold',
        marginTop: 20,
        color: '#1F2937'
    },
    message: {
        fontSize: 16,
        color: '#4B5563',
        textAlign: 'center',
        lineHeight: 24
    },
    skip: {
        paddingVertical: 12,
        paddingHorizontal: 24
    },
    skipText: {
        fontSize: 16,
        fontWeight: '600',
        color: '#2563EB'
    }
});
