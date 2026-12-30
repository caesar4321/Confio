import { useState, useRef, useCallback, useEffect } from 'react';
import { useMutation, gql } from '@apollo/client';
import { useFocusEffect } from '@react-navigation/native';
import algorandService from '../services/algorandService';
import { cusdAppOptInService } from '../services/cusdAppOptInService';
import { migrationService } from '../services/migrationService';
import authService from '../services/authService';
import { AnalyticsService } from '../services/analyticsService';
import { isDriveRecoveryOpen, useDriveRecoveryOpen, useWalletRestores, walletRestoreCount } from '../setup/modalTurns';

const BUILD_AUTO_SWAP_TRANSACTIONS = gql`
  mutation BuildAutoSwapTransactions($inputAssetType: String!, $amount: String!) {
    buildAutoSwapTransactions(inputAssetType: $inputAssetType, amount: $amount) {
      success
      error
      transactions
    }
  }
`;

const SUBMIT_AUTO_SWAP_TRANSACTIONS = gql`
  mutation SubmitAutoSwapTransactions(
    $internalId: String!
    $signedTransactions: [String]!
    $sponsorTransactions: [String]!
  ) {
    submitAutoSwapTransactions(
      internalId: $internalId
      signedTransactions: $signedTransactions
      sponsorTransactions: $sponsorTransactions
    ) {
      success
      error
      txid
    }
  }
`;

interface UseAutoSwapProps {
    isAuthenticated: boolean;
    myBalancesLoading: boolean;
    usdcBalanceStr: string;
    algoBalanceStr: string;
    /** Settles once the balance passed above is the new one. */
    refreshAccountBalance: () => Promise<unknown>;
    activeAccount?: any;
}

const USDC_THRESHOLD_MICRO = 1_000_000;
const ALGO_RESERVE_THRESHOLD = 3; // Keep 3 ALGO in wallet before auto-swapping excess
const ALGO_MIN_SWAP_AMOUNT = 1; // Require at least 1 whole ALGO of excess to trigger
const MIN_MODAL_VISIBLE_MS = 1200;
const AUTO_SWAP_REQUEST_TIMEOUT_MS = 20000;
// Reading the key takes seconds on some phones, and the opt-in is two requests.
// Unanswered, it keeps the screen no longer: the next attempt finds it done.
const AUTO_SWAP_WALLET_TIMEOUT_MS = 45000;

const toMicroUnits = (value: string): number => {
    const trimmed = (value || '').trim();
    if (!trimmed) return 0;

    const negative = trimmed.startsWith('-');
    const normalized = negative ? trimmed.slice(1) : trimmed;
    const [wholePartRaw, fractionalRaw = ''] = normalized.split('.');
    const wholePart = wholePartRaw.replace(/\D/g, '') || '0';
    const fractionalPart = fractionalRaw.replace(/\D/g, '').padEnd(6, '0').slice(0, 6);
    const micros = Number(wholePart) * 1_000_000 + Number(fractionalPart);

    return negative ? -micros : micros;
};

// What a balance asks to convert, if anything.
const conversionFor = (usdc: string, algo: string): { asset: 'USDC' | 'ALGO' | null; amount: string } => {
    const usdcMicro = toMicroUnits(usdc);
    if (usdcMicro >= USDC_THRESHOLD_MICRO) return { asset: 'USDC', amount: usdcMicro.toString() };
    // Keep a hard reserve in ALGO and only swap true excess.
    const excessAlgo = Math.max(0, (parseFloat(algo) || 0) - ALGO_RESERVE_THRESHOLD);
    if (excessAlgo < ALGO_MIN_SWAP_AMOUNT) return { asset: null, amount: '0' };
    return { asset: 'ALGO', amount: Math.floor(excessAlgo * 1000000).toString() };
};

const microToUsdValue = (microAmount: string): number => {
    const micros = Number(microAmount);
    if (!Number.isFinite(micros) || micros <= 0) {
        return 0;
    }
    return Number((micros / 1_000_000).toFixed(2));
};

const withTimeout = async <T,>(promise: Promise<T>, ms: number, label: string): Promise<T> =>
    Promise.race([
        promise,
        new Promise<never>((_, reject) =>
            setTimeout(() => reject(new Error(`timeout:${label}`)), ms)
        )
    ]);

const parseAutoSwapPayload = (raw: any) => {
    if (!raw) {
        throw new Error('missing_auto_swap_payload');
    }

    let payload = typeof raw === 'string' ? JSON.parse(raw) : raw;
    if (typeof payload === 'string') {
        payload = JSON.parse(payload);
    }

    if (!payload || typeof payload !== 'object') {
        throw new Error('invalid_auto_swap_payload');
    }

    return payload;
};

// Home stays mounted under the account's screen, and both convert: what one of
// them tried, or is doing, counts for the other.
const attempts: Record<string, number> = {};
// The attempts that sent nothing, for want of the right wallet or anything
// else, or that the server refused for its signature.
const unsignedSwapKeys = new Set<string>();
// The ones that converted: the same amount again may be a new deposit.
const convertedSwapKeys = new Set<string>();
// The key's last return that ended their wait: opening a screen is not another.
let clearedAt = 0;
// Whose conversion is running, and who waits for it to look again.
const running = new Map<string, Set<() => void>>();
export const resetAutoSwapAttempts = () => {
    Object.keys(attempts).forEach(key => { delete attempts[key]; });
    unsignedSwapKeys.clear();
    convertedSwapKeys.clear();
    running.clear();
};

export const useAutoSwap = ({
    isAuthenticated,
    myBalancesLoading,
    usdcBalanceStr,
    algoBalanceStr,
    refreshAccountBalance,
    activeAccount
}: UseAutoSwapProps) => {
    const [buildAutoSwapTransactions] = useMutation(BUILD_AUTO_SWAP_TRANSACTIONS);
    const [submitAutoSwapTransactions] = useMutation(SUBMIT_AUTO_SWAP_TRANSACTIONS);

    // Auto-swap silently converts USDC once it reaches the 1 USDC contract minimum
    // or swaps ALGO only when it exceeds the configured reserve.
    const isSwappingRef = useRef(false);
    // Something changed while one ran: looked at once it ends.
    const turnedAwayRef = useRef(false);
    const [swapModalAsset, setSwapModalAsset] = useState<'ALGO' | 'USDC' | null>(null);
    const [walletRecoveryRequired, setWalletRecoveryRequired] = useState(false);

    // The wallet's key is being asked for: a conversion could not be signed.
    // It runs once that ends, and a warning from before no longer applies.
    const recovering = useDriveRecoveryOpen();
    // With the key back, also without the wait a failed one leaves.
    const restores = useWalletRestores();
    // Runs the check again after an attempt the key came back during.
    const [retries, setRetries] = useState(0);
    // Nor to whoever is here next.
    const sessionMark = authService.sessionMark;
    useEffect(() => setWalletRecoveryRequired(false), [recovering, restores, activeAccount?.id, sessionMark]);
    useEffect(() => setSwapModalAsset(null), [activeAccount?.id, sessionMark]);
    useEffect(() => {
        if (clearedAt === restores) return;
        clearedAt = restores;
        unsignedSwapKeys.forEach(key => { delete attempts[key]; });
        unsignedSwapKeys.clear();
    }, [restores]);
    // A check still running may never answer, and nothing else would come back
    // here: with the key back, look again once its wait is over.
    useEffect(() => {
        const running = Object.values(walletChecksRef.current);
        if (!running.length) return;
        const wait = Math.max(...running) + SWAP_COOLDOWN_MS - Date.now();
        const again = setTimeout(() => setRetries(count => count + 1), Math.max(wait, 0));
        return () => clearTimeout(again);
    }, [restores]);
    const SWAP_COOLDOWN_MS = 60_000; // 60-second cooldown after an attempt
    // Wallet checks still running, by when they started: one that never ends
    // stops counting after the same wait.
    const walletChecksRef = useRef<Record<string, number>>({});
    // What the balance on screen now asks for: it may have arrived during a wallet check.
    const wantedRef = useRef(conversionFor('', ''));
    wantedRef.current = conversionFor(usdcBalanceStr, algoBalanceStr);
    // Whose balance is on screen now: a conversion is built and signed for the
    // account that is open, whichever one its amount came from.
    const accountIdRef = useRef<string | undefined>(undefined);
    accountIdRef.current = isAuthenticated ? activeAccount?.id : undefined;
    // Off the screen it no longer hears of a change of account.
    const goneRef = useRef(false);
    useEffect(() => {
        goneRef.current = false;
        return () => { goneRef.current = true; };
    }, []);
    // Under another screen nothing is started: its spinner would not be seen.
    // Coming back looks again.
    const focusedRef = useRef(false);
    useFocusEffect(useCallback(() => {
        focusedRef.current = true;
        return () => { focusedRef.current = false; };
    }, []));

    useFocusEffect(
        useCallback(() => {
            let ended = false;
            let afterWait: ReturnType<typeof setTimeout> | undefined;
            const checkAndTriggerSwap = async () => {
                if (!isAuthenticated || myBalancesLoading || recovering) return;
                // The server builds these for the first personal account, whichever
                // one is open: another's balance would move that one's money.
                if (activeAccount?.id !== 'personal_0') return;
                // Concurrency guard — ref is always current, unlike state in stale closures
                if (isSwappingRef.current) {
                    turnedAwayRef.current = true;
                    return;
                }

                const { asset: swapAssetType, amount: swapAmount } = conversionFor(usdcBalanceStr, algoBalanceStr);

                if (!swapAssetType) return;
                if (walletRecoveryRequired) return;
                if (!Number.isFinite(Number(swapAmount)) || Number(swapAmount) <= 0) {
                    return;
                }

                // Before the wallet check too, which can itself refresh the
                // balances and bring us back here.
                // Theirs alone: the next person, or account, waits for nobody else's.
                const session = authService.sessionMark;
                const swapKey = `${session}-${activeAccount?.id}-${swapAssetType}-${swapAmount}`;
                const coolingDown = () => {
                    const wait = (attempts[swapKey] || 0) + SWAP_COOLDOWN_MS - Date.now();
                    if (wait <= 0) return false;
                    // An old balance, or as much money again: the balance asked
                    // for once the wait ends tells. Never after a failure, which
                    // would then be tried every minute.
                    if (convertedSwapKeys.has(swapKey) && !ended) {
                        clearTimeout(afterWait);
                        afterWait = setTimeout(async () => {
                            try {
                                await withTimeout(refreshAccountBalance(), AUTO_SWAP_REQUEST_TIMEOUT_MS, 'refresh_balance');
                            } catch {
                                return; // unread, it could be the money already converted
                            }
                            if (!ended) setRetries(count => count + 1);
                        }, wait);
                    }
                    return true;
                };
                const owner = `${session}-${activeAccount?.id}`;
                // The other screen's, which may still fail or leave something to convert.
                const runningElsewhere = () => {
                    running.get(owner)?.add(() => setRetries(count => count + 1));
                    return running.has(owner);
                };
                if (runningElsewhere() || coolingDown()) return;

                const checkStarted = Date.now();
                if (checkStarted - (walletChecksRef.current[swapKey] || 0) < SWAP_COOLDOWN_MS) return;
                walletChecksRef.current[swapKey] = checkStarted;
                const restoresAtCheck = walletRestoreCount();
                let migrationReady = false;
                try {
                    migrationReady = await migrationService.ensureMigrationReady(
                        activeAccount?.index || 0,
                        activeAccount?.id?.startsWith('business_') ? (activeAccount.id.split('_')[1] || undefined) : undefined
                    );
                } finally {
                    // One given up answers for nobody: a later check decides.
                    if (walletChecksRef.current[swapKey] === checkStarted) {
                        delete walletChecksRef.current[swapKey];
                        // The key came back meanwhile, and that turned nobody away for good.
                        if (!migrationReady && walletRestoreCount() !== restoresAtCheck) setRetries(count => count + 1);
                    } else migrationReady = false;
                }
                if (!migrationReady || isDriveRecoveryOpen()) {
                    return;
                }
                const sameOwner = () =>
                    accountIdRef.current === activeAccount?.id && session === authService.sessionMark;
                if (goneRef.current || !focusedRef.current) return;
                // Whoever is here now may have had no other reason to be checked.
                if (!sameOwner()) return setRetries(count => count + 1);

                // No longer what there is to convert: the new balance has its own check.
                if (wantedRef.current.asset !== swapAssetType || wantedRef.current.amount !== swapAmount) return;

                if (isSwappingRef.current || runningElsewhere() || coolingDown()) return;
                // Record this attempt time
                attempts[swapKey] = Date.now();
                unsignedSwapKeys.delete(swapKey);
                convertedSwapKeys.delete(swapKey);

                isSwappingRef.current = true;
                turnedAwayRef.current = false;
                const waiting = new Set<() => void>();
                running.set(owner, waiting);
                const restoresBefore = walletRestoreCount();
                let refusedWallet = false;
                let sent = false;
                // Late answers count for nothing once it was given up, or when
                // someone else, or another account, is there by then.
                let over = false;
                const stillOurs = () => !over && !goneRef.current && sameOwner();
                const modalStartTs = Date.now();
                setSwapModalAsset(swapAssetType as 'ALGO' | 'USDC');

                try {
                    // 1) Build swap txns, with one retry after cUSD app opt-in when required.
                    let data: any = null;
                    for (let attempt = 0; attempt < 2; attempt++) {
                        const res = await withTimeout(buildAutoSwapTransactions({
                            variables: {
                                inputAssetType: swapAssetType,
                                amount: swapAmount
                            }
                        }), AUTO_SWAP_REQUEST_TIMEOUT_MS, 'build_auto_swap');
                        data = res.data?.buildAutoSwapTransactions;
                        if (data?.success) break;

                        if (data?.error === 'requires_app_optin' && attempt === 0) {
                            const optInResult = await withTimeout(
                                cusdAppOptInService.handleAppOptIn(activeAccount, undefined, stillOurs), AUTO_SWAP_WALLET_TIMEOUT_MS, 'app_optin');
                            if (!optInResult.success) {
                                return;
                            }
                            if (!stillOurs()) return;
                            continue;
                        }

                        return;
                    }

                    if (!data?.success || !stillOurs()) return;

                    if (!data.transactions) {
                        return;
                    }

                    // graphene.JSONString can arrive as a dict (already parsed by Apollo) or as a string
                    const payload = parseAutoSwapPayload(data.transactions);

                    const unsignedBase64Txns: string[] = payload.transactions || [];
                    const sponsorTxns: string[] = payload.sponsor_transactions || [];
                    const internalId: string = payload.internal_id;

                    if (!unsignedBase64Txns || unsignedBase64Txns.length === 0) {
                        return;
                    }

                    // 2. Parse and locally sign the 'user' txns
                    const { Buffer } = require('buffer');
                    const signedUserTxns = await withTimeout(Promise.all(
                        unsignedBase64Txns.map(async (b64: string) => {
                            const txnBytes = Uint8Array.from(Buffer.from(b64, 'base64'));
                            try {
                                const signedBytes = await algorandService.signTransactionBytes(txnBytes, undefined, stillOurs);
                                return Buffer.from(signedBytes).toString('base64');
                            } catch (signError: any) {
                                const message = String(signError?.message || signError || '');
                                if (stillOurs() && (message.includes('wallet_sender_mismatch') || message.includes('No wallet seed in memory'))) {
                                    setWalletRecoveryRequired(true);
                                }
                                throw signError;
                            }
                        })
                    ), AUTO_SWAP_WALLET_TIMEOUT_MS, 'sign_auto_swap');

                    if (!stillOurs()) return;
                    // 3. Submit
                    const sponsorTxnStrings = sponsorTxns.map((s: any) =>
                        typeof s === 'string' ? s : JSON.stringify(s)
                    );

                    sent = true;
                    const submitRes = await withTimeout(submitAutoSwapTransactions({
                        variables: {
                            internalId,
                            signedTransactions: signedUserTxns,
                            sponsorTransactions: sponsorTxnStrings
                        }
                    }), AUTO_SWAP_REQUEST_TIMEOUT_MS, 'submit_auto_swap');

                    const submitData = submitRes.data?.submitAutoSwapTransactions;
                    if (!submitData?.success) {
                        const submitError = String(submitData?.error || '');
                        if (
                            submitError.includes('signature_verification_failed') ||
                            submitError.includes('wallet_sender_mismatch')
                        ) {
                            unsignedSwapKeys.add(swapKey);
                            refusedWallet = true;
                            if (stillOurs()) setWalletRecoveryRequired(true);
                        }
                    } else {
                        // Keep a post-success cooldown so stale balances do not immediately retrigger the same swap.
                        attempts[swapKey] = Date.now();
                        convertedSwapKeys.add(swapKey);
                        if (swapAssetType === 'USDC') {
                            const value = microToUsdValue(swapAmount);
                            const analyticsParams = {
                                transaction_id: internalId,
                                value,
                                currency: 'USD',
                                payment_type: 'USDC',
                                asset_in: 'USDC',
                                asset_out: 'CUSD',
                                source: 'auto_swap',
                                items: [
                                    {
                                        item_id: 'usdc_auto_swap',
                                        item_name: 'USDC auto-swap to cUSD',
                                        item_category: 'top_up',
                                        quantity: 1,
                                        price: value,
                                    },
                                ],
                            };
                            void AnalyticsService.logEvent('auto_swap_submitted', analyticsParams);
                            void AnalyticsService.logEvent('purchase', analyticsParams);
                        }
                        if (stillOurs()) refreshAccountBalance().catch(() => {});
                    }
                } catch (e: any) {
                    console.error('[AutoSwap Hook] Exception during auto-swap flow:', e);
                } finally {
                    over = true;
                    // Whatever stopped it, it need not wait once the key is back.
                    if (!sent) {
                        unsignedSwapKeys.add(swapKey);
                        refusedWallet = true;
                    }
                    const elapsedMs = Date.now() - modalStartTs;
                    if (elapsedMs < MIN_MODAL_VISIBLE_MS) {
                        await new Promise(resolve => setTimeout(resolve, MIN_MODAL_VISIBLE_MS - elapsedMs));
                    }
                    isSwappingRef.current = false;
                    // Closing the screen stopped it, nothing else: the other one goes on.
                    if (goneRef.current && !sent) delete attempts[swapKey];
                    // Asked of the app, not of this screen: closed, it hears no more.
                    const keyIsBack = refusedWallet && walletRestoreCount() !== restoresBefore;
                    if (keyIsBack) {
                        delete attempts[swapKey];
                        unsignedSwapKeys.delete(swapKey);
                    }
                    if (running.get(owner) === waiting) running.delete(owner);
                    waiting.forEach(look => look());
                    setSwapModalAsset(null);
                    // The next person's was held back while this one ran, or a new balance.
                    // Converted, as much money again looks like nothing changed.
                    if (!sameOwner() || turnedAwayRef.current || convertedSwapKeys.has(swapKey)) setRetries(count => count + 1);
                    if (keyIsBack) {
                        setWalletRecoveryRequired(false);
                        setRetries(count => count + 1);
                    }
                }
            };

            checkAndTriggerSwap();
            return () => {
                ended = true;
                clearTimeout(afterWait);
            };
        }, [usdcBalanceStr, algoBalanceStr, myBalancesLoading, isAuthenticated, buildAutoSwapTransactions, submitAutoSwapTransactions, refreshAccountBalance, activeAccount, walletRecoveryRequired, recovering, restores, retries, sessionMark])
    );

    return {
        swapModalAsset,
        walletRecoveryRequired,
        dismissWalletRecovery: () => setWalletRecoveryRequired(false)
    };
};
