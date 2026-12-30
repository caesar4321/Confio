import algosdk from 'algosdk';
import { inspectLegacyWalletBalance } from './legacyWalletBalance';
import { Buffer } from 'buffer';
import { apolloClient } from '../apollo/client';
import { SUBMIT_SPONSORED_GROUP } from '../apollo/mutations';
import { gql } from '@apollo/client';
import { oauthStorage } from './oauthStorageService';
import { GET_MY_MIGRATION_STATUS, GET_MY_WALLET_ANCHORS } from '../apollo/queries';

const MARK_WALLET_MIGRATED = gql`
    mutation MarkWalletMigrated($migratedFromAddress: String, $registeredAddress: String) {
        markWalletMigrated(migratedFromAddress: $migratedFromAddress, registeredAddress: $registeredAddress) {
            success
            error
        }
    }
`;

const PREPARE_ATOMIC_MIGRATION = gql`
    mutation PrepareAtomicMigration($v1Address: String!, $v2Address: String!) {
        prepareAtomicMigration(v1Address: $v1Address, v2Address: $v2Address) {
            success
            error
            transactions
        }
    }
`;
import { deriveEvmKeyFromMasterSecret } from './evmWallet';
import { noteWalletRestored } from '../setup/modalTurns';
import { secureDeterministicWallet, retrieveClientSecret, getOrCreateMasterSecret, recoverMasterSecretFromBlockStore, storeClientSecret, deriveWalletV2, deriveV2AddressPure, deriveV2KeyMaterial } from './secureDeterministicWallet';
import { GoogleDriveUnansweredError } from './googleDriveAuthPolicy';
import authService, { registerAlgorandAddressChecked, redactAddress } from './authService';
import { API_URL, CONFIO_ASSET_ID, CUSD_ASSET_ID, GOOGLE_CLIENT_IDS, USDC_ASSET_ID } from '../config/env';

// Legacy CONFÍO asset ID from before token migration
// Users who have this in V1 need it swept to V2
const LEGACY_CONFIO_ASSET_ID = '3198568509';


// Use public AlgoNode API for client-side state checks (Read-Only)
// This avoids needing Algod credentials on the client
const MAINNET_ALGOD = 'https://mainnet-api.algonode.cloud';
const TESTNET_ALGOD = 'https://testnet-api.algonode.cloud';

interface MigrationStatus {
    needsMigration: boolean;
    /**
     * The check could not complete (pepper unavailable, chain unreachable,
     * unexpected throw). NOT the same as "no migration needed": a user with
     * real V1 funds looks identical to a clean user when the check fails, so
     * readiness gates must treat this as "unknown", never as "ready".
     */
    statusUnknown?: boolean;
    /** Unknown because this phone's key is not the registered wallet's: only a new sign-in settles it. */
    walletMismatch?: boolean;
    v1Balance?: number;
    v1Assets?: number[];
    v1Address?: string;
    v2Address?: string;
}

/**
 * The V2 secret is backed up to Drive before any V1 funds move, and the Drive
 * token only lives in memory after a Google sign-in. On a cold start it is
 * gone, so the caller has to ask the user to reconnect Drive — an interactive
 * step — instead of reporting a generic failure the user can never clear.
 */
export class DriveAuthorizationRequiredError extends Error {
    constructor() {
        super('Debes activar el respaldo en Google Drive antes de migrar tu billetera.');
        this.name = 'DriveAuthorizationRequiredError';
    }
}

// Neither the chain client nor a mutation has a deadline of its own, and the
// Drive offer waits for this check.
const READ_DEADLINE_MS = 15_000;

async function withDeadline<T>(work: Promise<T>, what: string): Promise<T> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
        return await Promise.race([
            work,
            new Promise<never>((_, reject) => {
                timer = setTimeout(() => reject(new Error(`${what} timed out`)), READ_DEADLINE_MS);
            }),
        ]);
    } finally {
        if (timer) clearTimeout(timer);
    }
}

class WalletMigrationService {
    private algodClient: any;

    constructor() {
        this.initAlgod();
    }

    private initAlgod() {
        // Determine network based on API URL
        const safeUrl = API_URL || '';
        const isMainnet = safeUrl.includes('confio.lat') || safeUrl.includes('mainnet');
        const server = isMainnet ? MAINNET_ALGOD : TESTNET_ALGOD;
        this.algodClient = new algosdk.Algodv2('', server, '');
    }

    private async registerSelfHealedV2Address(pinnedAuthToken: string, v2Address: string, migratedFromAddress: string, alreadyRegistered: boolean, registeredBscAddress: string): Promise<void> {
        // Backend, local storage and migration status must agree once V1 is proven
        // empty, so a refusal must abort here: forcing the local address afterwards
        // is what pins a device to a wallet the server never accepted.
        // An address the server already has for this account is not sent again:
        // the server files it under the ACTIVE account, so with a business open
        // the personal address would land on the business.
        if (!alreadyRegistered) {
            const registration = await registerAlgorandAddressChecked(v2Address, {
                context: 'self_heal_v2',
                pinnedAuthToken,
                // Self-heal only ever replaces the V1 it has just inspected.
                expectedCurrentAddress: migratedFromAddress,
                // Nor does it join its address to another key's BSC address.
                expectedCurrentBscAddress: registeredBscAddress,
            });
            if (!registration.success) {
                throw new Error(`address_registration_refused: ${registration.error || 'unknown'}`);
            }
        }

        // The server refuses when the registration changed meanwhile, so a
        // refusal must stop here too, before anything local says otherwise.
        const markRes = await apolloClient.mutate({
            mutation: MARK_WALLET_MIGRATED,
            variables: {
                migratedFromAddress,
                registeredAddress: v2Address,
            },
            context: { pinnedAuthToken, skipProactiveRefresh: true },
        });
        const markPayload = markRes?.data?.markWalletMigrated;
        if (!markPayload?.success) {
            throw new Error(`mark_migrated_refused: ${markPayload?.error || 'unknown'}`);
        }
    }

    /**
     * Whether the node said in words that it has no such account. algod itself
     * answers 200 with zeros for an address never funded (checked 2026-12-23),
     * so a bare 404 is a proxy or a wrong route and no answer at all, like a
     * timeout, DNS, 5xx or rate limit: an old wallet still to be swept must
     * never pass for an empty one.
     */
    private isAccountAbsentError(error: any): boolean {
        const message = String(error?.message || '').toLowerCase();
        return (
            message.includes('no accounts found') ||
            message.includes('account does not exist')
        );
    }

    private async hasMaterialBalanceAtRisk(address: string): Promise<boolean> {
        let info;
        try {
            info = await this.algodClient.accountInformation(address).do();
        } catch (error) {
            if (this.isAccountAbsentError(error)) {
                console.log('[MigrationService] Address no longer on chain; no migration risk:', address);
                return false;
            }
            // Unknown, and this gates finalizing a migration. Answering "no
            // risk" here let a timeout or 5xx finalize without ever confirming
            // the V1 wallet was actually swept. Assume value is still at risk;
            // the caller refuses to finalize and the user retries.
            console.warn('[MigrationService] Could not confirm V1 is empty; assuming value is still at risk.', error);
            return true;
        }

        try {
            return inspectLegacyWalletBalance(info,
                [CONFIO_ASSET_ID, LEGACY_CONFIO_ASSET_ID, CUSD_ASSET_ID, USDC_ASSET_ID]).hasMaterialValue;
        } catch {
            return true; // Invalid account data is unknown, never proof of an empty wallet.
        }
    }

    /**
     * Whether the server would sweep this V1: PrepareAtomicMigration accepts
     * only a row the caller owns that registers it and is not yet migrated.
     * Undefined means "unknown", never "no".
     */
    private async isSweepableByServer(
        v1Address: string,
        accountIndex: number,
        businessId?: string,
    ): Promise<boolean | undefined> {
        try {
            const { data } = await apolloClient.query({
                query: GET_MY_MIGRATION_STATUS,
                fetchPolicy: 'network-only',
                context: { queryDeduplication: false }, // never an answer asked for earlier
            });
            const accounts = data?.userAccounts;
            if (!Array.isArray(accounts)) return undefined;
            const contextRow = accounts.find((a: any) => (businessId
                ? a?.accountType?.toLowerCase() === 'business' && String(a?.business?.id) === String(businessId)
                : a?.accountType?.toLowerCase() === 'personal' && (a?.accountIndex ?? 0) === accountIndex));
            // Without this context's own row we cannot tell "not registered"
            // from "not signed in": an anonymous request (a failed Keychain
            // read) gets an empty list.
            if (!contextRow) return undefined;
            // userAccounts also lists business rows the user only works for
            // and carries no ownership, while the server sweeps only rows the
            // caller owns. A V1 registered on some other row cannot be
            // classified from here: it is neither "sweep" nor "clear".
            if (accounts.some((a: any) => a !== contextRow && a?.algorandAddress === v1Address)) {
                return undefined;
            }
            return contextRow.algorandAddress === v1Address && !contextRow.isKeylessMigrated;
        } catch (e) {
            console.warn('[MigrationService] Could not read the registered wallet address; status unknown.', e);
            return undefined;
        }
    }

    /**
     * The Algorand address the server has for this context.
     *
     * `undefined` means we could not tell (no row, or the read failed), which
     * is never the same as "none": an anonymous request returns an empty list,
     * and treating that as "no legacy wallet" would skip a real migration.
     */
    private async serverWallet(
        accountIndex: number,
        businessId?: string,
    ): Promise<{ address: string | null; migrated: boolean } | undefined> {
        try {
            const { data } = await apolloClient.query({
                query: GET_MY_MIGRATION_STATUS,
                fetchPolicy: 'network-only',
                context: { queryDeduplication: false }, // never an answer asked for earlier
            });
            const accounts = data?.userAccounts;
            if (!Array.isArray(accounts)) return undefined;
            const contextRow = accounts.find((a: any) => (businessId
                ? a?.accountType?.toLowerCase() === 'business' && String(a?.business?.id) === String(businessId)
                : a?.accountType?.toLowerCase() === 'personal' && (a?.accountIndex ?? 0) === accountIndex));
            if (!contextRow) return undefined;
            return { address: contextRow.algorandAddress || null, migrated: !!contextRow.isKeylessMigrated };
        } catch (e) {
            console.warn('[MigrationService] Could not read the registered Algorand address; status unknown.', e);
            return undefined;
        }
    }

    private async askAnchors() {
        return (await apolloClient.query({
            query: GET_MY_WALLET_ANCHORS,
            fetchPolicy: 'network-only',
            context: { queryDeduplication: false }, // never another session's answer
        })).data?.myWalletAnchors;
    }

    /**
     * Shows this key's BSC address, and says whether its Algorand one may be
     * shown. People copy both, and what comes before can stall past a
     * sign-out, so only while they are still theirs. And still registered:
     * another phone may have replaced them since, and money sent to these
     * would be lost to them. To be asked last, right before each is kept or shown.
     */
    private showWhileRegistered(
        secret: Uint8Array,
        own: { iss: string; sub: string; aud: string; accountType: 'personal'; accountIndex: number },
    ): () => Promise<boolean> {
        const v2Address = deriveV2AddressPure(secret, own);
        const bscAddress = deriveEvmKeyFromMasterSecret(secret, own).address.toLowerCase();
        let bscShown = false;
        return async () => {
            const mark = authService.sessionMark;
            if (!await authService.sessionTokenFor(own.sub)) return false;
            const latest = await this.askAnchors();
            if (mark !== authService.sessionMark || latest?.algorandAddress !== v2Address
                || (latest.bscAddress && latest.bscAddress.toLowerCase() !== bscAddress)) return false;
            // The BSC address first: storing the other one takes time.
            if (!bscShown) deriveWalletV2(secret, own);
            bscShown = true;
            return true;
        };
    }

    /**
     * Check if the current user needs to migrate from V1 to V2.
     * Logic:
     * 1. If V2 secret exists AND V1 wallet is empty/closed -> False (Done).
     * 2. If V2 secret exists AND V1 wallet has balance -> True (Resume).
     * 3. If V2 secret missing AND V1 wallet exists -> True (Start).
     * 4. If V2 secret missing AND V1 wallet missing -> False (New User, handled by V2 creation).
     */
    async checkNeedsMigration(
        iss: string,
        sub: string,
        aud: string,
        provider: 'google' | 'apple',
        accountIndex: number = 0,
        businessId?: string
    ): Promise<MigrationStatus> {

        try {
            // SIMPLIFIED FLOW:
            // 1. Always derive and check V1 on-chain (source of truth)
            // 2. If V1 has relevant assets -> needsMigration = true
            // 3. If V1 is empty -> check V2 for self-heal
            //
            // We skip the backend status check entirely - chain state is the source of truth.
            // This eliminates the confusing "Trust But Verify" double-check.

            // Check for an existing V2 secret without creating one. V1 users
            // must only generate V2 inside performMigration, where we first
            // back it up to Drive and then sweep V1 -> V2.
            let v2Secret: Uint8Array | null = null;
            try {
                v2Secret = await getOrCreateMasterSecret(sub, undefined, {
                    allowGenerate: false,
                    provider,
                    backupReportSession: () => authService.sessionTokenFor(sub),
                });
            } catch (e) {
                console.log('[MigrationService] No existing V2 secret found during migration check.');
                // It may be where versions before May 2026 kept it. These
                // anchors are personal/0's, whatever account is active.
                const mark = authService.sessionMark;
                v2Secret = await recoverMasterSecretFromBlockStore(sub, async () => {
                    // The reads can outlast a sign-out, and this phone may hold
                    // the next person's wallet too: their answer would file
                    // their key as this person's. Asked first, so that nothing
                    // but the mark stands between the answer and its use.
                    const theirs = await authService.sessionTokenFor(sub);
                    const anchors = theirs ? await this.askAnchors() : null;
                    if (!theirs || mark !== authService.sessionMark) throw new Error('The session changed');
                    return anchors;
                }).catch(() => null);
                if (v2Secret && mark === authService.sessionMark) noteWalletRestored();
            }

            // Restore Legacy V1 Wallet to check its state
            // We purposefully don't use 'createOrRestoreWallet' because it might default to V2
            const v1Wallet = await withDeadline(secureDeterministicWallet.restoreLegacyV1Wallet(
                iss, sub, aud, provider, 'personal', accountIndex, businessId
            ), 'V1 derivation');

            const v1Address = v1Wallet.address;
            let v1Info;

            try {
                v1Info = await withDeadline<any>(this.algodClient.accountInformation(v1Address).do(), 'algod');
            } catch (e: any) {
                // Absent means nothing to migrate. Unreachable means we do not
                // know — and telling a funded V1 user "nothing to migrate"
                // because their network hiccuped is the bug this closes.
                if (!this.isAccountAbsentError(e)) {
                    console.warn('[MigrationService] Could not read V1 account state; status unknown.', e);
                    return { needsMigration: false, statusUnknown: true };
                }
                // Nothing to sweep, but the registration is still compared below:
                // this phone's key may not be the registered wallet's.
                v1Info = { amount: 0, minBalance: 0, assets: [] };
            }

            const balance = Number(v1Info.amount);
            const { assets, relevantAssets, hasMaterialValue } = inspectLegacyWalletBalance(v1Info,
                [CONFIO_ASSET_ID, LEGACY_CONFIO_ASSET_ID, CUSD_ASSET_ID, USDC_ASSET_ID]);
            // Migration must still sweep relevant empty opt-ins; recovery and
            // post-migration checks only count positive token/spendable value.
            const hasMaterialV1Value = relevantAssets.length > 0 || hasMaterialValue;

            // Only ask for what the server will sponsor: PrepareAtomicMigration
            // sweeps nothing but a V1 that one of the caller's rows registers
            // and has not migrated, and Algorand is deprecated, so no other V1
            // will ever be swept. Asking anyway trapped already-migrated users
            // behind a modal that could never succeed (user 1120, 2026-09-10).
            if (hasMaterialV1Value) {
                const sweepable = await this.isSweepableByServer(v1Address, accountIndex, businessId);
                if (sweepable === undefined) {
                    return { needsMigration: false, statusUnknown: true };
                }
                if (!sweepable) {
                    console.log('[MigrationService] V1 is not a registered unmigrated wallet; the server will not sweep it.');
                    // Not swept is not the same as fine: the registered wallet
                    // may be another phone's, and then this key's BSC address
                    // must be neither filed beside it nor shown.
                    if (v2Secret && !businessId && accountIndex === 0) {
                        const server = await this.serverWallet(accountIndex);
                        const anchors = await this.askAnchors();
                        if (!server || !anchors || (anchors.algorandAddress || null) !== server.address) {
                            return { needsMigration: false, statusUnknown: true };
                        }
                        const own = { accountType: 'personal' as const, accountIndex };
                        if ((server.address && server.address !== v1Address && server.address !== deriveV2AddressPure(v2Secret, own))
                            || (anchors.bscAddress && anchors.bscAddress.toLowerCase()
                                !== deriveEvmKeyFromMasterSecret(v2Secret, own).address.toLowerCase())) {
                            return { needsMigration: false, statusUnknown: true, walletMismatch: server.migrated };
                        }
                    }
                    return { needsMigration: false, v1Address, v1Balance: balance };
                }
            }

            // V1 is considered empty only if it has no relevant asset opt-ins and
            // no spendable ALGO worth sweeping. ALGO-only V1 wallets still need V2
            // migration because backend guards block active personal V1 addresses.
            if (!hasMaterialV1Value) {
                console.log('[MigrationService] V1 has no relevant asset opt-ins or spendable ALGO. Checking if we need to self-heal (Zombie State).');

                // If a V2 secret exists and V1 is empty, it is safe to align the backend
                // to the derived V2 address and mark the account as migrated. This covers:
                // - zombie states where backend missed migration completion
                // - users already operating on a V2 address with only zero-balance opt-ins
                // - fresh V2/native users whose legacy V1 derivation is empty
                // Only an account the server already knows on Algorand can be
                // healed INTO a V2 Algorand address. Without that, there is no
                // legacy registration to repair and nothing to drain, and
                // "healing" would register a brand-new account onto the
                // deprecated chain: it put an Algorand address, and no BSC
                // address, on a BSC-only account created minutes earlier
                // (2026-10-29). Algorand is unsupported; the app must stop
                // asking rather than enrol anyone new.
                // Healing is the main personal wallet's: these derivations carry
                // the personal salt, and marking always lands on personal/0.
                if (businessId || accountIndex !== 0) return { needsMigration: false, v1Address, v1Balance: 0 };
                const server = await this.serverWallet(accountIndex, businessId);
                if (!server) {
                    return { needsMigration: false, statusUnknown: true };
                }
                const serverAlgorandAddress = server.address;
                if (!serverAlgorandAddress) {
                    if (v2Secret) {
                        const anchors = await this.askAnchors();
                        if (!anchors || anchors.algorandAddress) return { needsMigration: false, statusUnknown: true };
                        // Another phone's wallet: this key's address must not be shown.
                        if (anchors.bscAddress && anchors.bscAddress.toLowerCase() !== deriveEvmKeyFromMasterSecret(
                            v2Secret, { accountType: 'personal', accountIndex }).address.toLowerCase()) {
                            return { needsMigration: false, statusUnknown: true, walletMismatch: server.migrated };
                        }
                    }
                    console.log('[MigrationService] No registered Algorand address; nothing to heal (BSC-only account).');
                    return { needsMigration: false };
                }
                if (v2Secret) {
                    // The chain reads are slow and someone else may have signed in
                    // meanwhile: the address just read and the writes below must
                    // be this person's, so the writes carry their token.
                    const anchors = await this.askAnchors();
                    const sessionToken = await authService.sessionTokenFor(sub);
                    if (!anchors || !sessionToken) return { needsMigration: false, statusUnknown: true };
                    // Another phone registered another wallet between the two answers.
                    if (anchors.algorandAddress !== serverAlgorandAddress) return { needsMigration: false, statusUnknown: true };
                    try {
                        const v2Address = deriveV2AddressPure(v2Secret, { accountType: 'personal', accountIndex });
                        // Healing moves a registration from V1 to V2. One that is
                        // neither was made by another phone with another key:
                        // never undo it; the next sign-in settles which is right.
                        // Nor is a BSC address of another key ever paired with ours:
                        // no single key could then restore the account.
                        const bscAddress = deriveEvmKeyFromMasterSecret(v2Secret, { accountType: 'personal', accountIndex }).address;
                        if ((serverAlgorandAddress !== v2Address && serverAlgorandAddress !== v1Address)
                            || (anchors.bscAddress && anchors.bscAddress.toLowerCase() !== bscAddress.toLowerCase())) {
                            // Unless migrated, the registered one may be this
                            // person's real V1, derived wrongly here: signing in
                            // again could strand what it holds, so never advise it.
                            return { needsMigration: false, statusUnknown: true, walletMismatch: server.migrated };
                        }
                        // Nothing to send when the server says both already.
                        if (serverAlgorandAddress !== v2Address || !server.migrated) {
                            await this.registerSelfHealedV2Address(
                                sessionToken, v2Address, v1Address, serverAlgorandAddress === v2Address, anchors.bscAddress || '',
                            );
                        }
                        // Every time: an app killed after the server was told, and
                        // before this, would keep showing the old address.
                        if (!await authService.forceUpdateLocalAlgorandAddress(
                            v2Address, { type: 'personal', index: accountIndex },
                            this.showWhileRegistered(v2Secret, { iss, sub, aud, accountType: 'personal', accountIndex }),
                            serverAlgorandAddress === v2Address && server.migrated,
                        )) return { needsMigration: false, statusUnknown: true };
                        console.log('[MigrationService] Self-healing complete. Switched to V2 and marked migrated.');
                        return { needsMigration: false, v2Address };
                    } catch (e) {
                        // Refused or unanswered: which wallet is registered is open.
                        console.warn('[MigrationService] Failed to check/heal V2 state:', e);
                        return { needsMigration: false, statusUnknown: true };
                    }
                }

                console.log('[MigrationService] V1 empty (no opt-ins/spendable ALGO) and no active V2 found. Marking as done/new.');
                return { needsMigration: false, v1Address, v1Balance: 0 };
            }

            // V1 has assets or spendable ALGO to sweep.

            if (v2Secret) {
                // V2 exists but V1 still has funds -> Resume Migration
                return {
                    needsMigration: true,
                    v1Balance: balance,
                    v1Assets: assets.map(a => Number(a.assetId)),
                    v1Address,
                    // Not shown yet: it is not the registered one.
                    v2Address: deriveV2AddressPure(v2Secret, { accountType: 'personal', accountIndex }),
                };
            } else {
                // No V2 secret, but V1 has funds -> Start Migration
                return {
                    needsMigration: true,
                    v1Balance: balance,
                    v1Assets: assets.map(a => Number(a.assetId)),
                    v1Address,
                    // V2 address unknown until generation
                };
            }

        } catch (error) {
            console.error('[MigrationService] Error checking status:', error);
            // NOT "no migration needed" — we do not know. Returning a bare
            // false here let a pepper outage or an unreachable algod mark a
            // funded V1 user as ready to proceed, which is the fail-open this
            // flag exists to close.
            return { needsMigration: false, statusUnknown: true };
        }
    }

    async ensureMigrationReady(
        accountIndex: number = 0,
        businessId?: string
    ): Promise<boolean> {
        try {
            const oauthData = await oauthStorage.getOAuthSubject();
            if (!oauthData?.subject || !oauthData?.provider) {
                console.warn('[MigrationService] Missing OAuth subject/provider; cannot enforce migration readiness.');
                return false;
            }

            const provider = oauthData.provider;
            const sub = oauthData.subject;
            const googleClientIds = GOOGLE_CLIENT_IDS[__DEV__ ? 'development' : 'production'];
            const iss = provider === 'google' ? 'https://accounts.google.com' : 'https://appleid.apple.com';
            const aud = provider === 'google' ? googleClientIds.web : 'com.confio.app';

            const migrationState = await this.checkNeedsMigration(
                iss,
                sub,
                aud,
                provider,
                accountIndex,
                businessId
            );

            if (migrationState.statusUnknown) {
                console.warn('[MigrationService] Migration status could not be determined; refusing to report readiness.');
                return false;
            }

            if (!migrationState.needsMigration) {
                return true;
            }

            return this.performMigration(
                iss,
                sub,
                aud,
                provider,
                accountIndex,
                businessId
            );
        } catch (error) {
            console.error('[MigrationService] Failed to ensure migration readiness:', error);
            return false;
        }
    }

    /**
     * Execute the Atomic Sweep Migration.
     * 1. Generate/Load V2 Secret.
     * 2. Opt-in V2 to all V1 assets (Mirroring).
     * 3. Close V1 assets to V2.
     * 4. Close V1 Algo to V2.
     * 5. Submit.
     */
    async performMigration(
        iss: string,
        sub: string,
        aud: string,
        provider: 'google' | 'apple',
        accountIndex: number = 0,
        businessId?: string
    ): Promise<boolean> {
        try {
            console.log('[MigrationService] Starting atomic migration...');
            // It derives with the personal salt and marks personal/0.
            if (businessId || accountIndex !== 0) {
                console.warn('[MigrationService] Only the main personal wallet is swept here.');
                return false;
            }

            const gone = () => {
                console.warn('[MigrationService] The session of this migration ended. The next check finishes it.');
                return false;
            };
            // The check before this one can end after a sign-out: no key is
            // made, nor backed up, for someone who left.
            if (!await authService.sessionTokenFor(sub)) return gone();
            // Drive and the network can take longer than the session. What is
            // registered or reported from here on is this person's alone, so each write
            // carries their token, asked right before it.
            const currentToken = async () => {
                // Any answer renews a token that expired meanwhile: a pinned one cannot.
                await this.serverWallet(accountIndex, businessId);
                return authService.sessionTokenFor(sub);
            };

            // 1. Get or Create Master Secret and secure it before moving any
            // V1 funds.
            let v2Secret: Uint8Array;
            if (provider === 'apple') {
                // Apple wallets have no Drive copy: the secret lives in the
                // iCloud-synced Keychain, the same rule Apple sign-in uses to
                // create one. Demanding a Drive token here sent every Apple
                // user to a "sign in again and accept Google Drive" prompt
                // that no Apple sign-in can ever satisfy (App Review,
                // 2026-10-19).
                v2Secret = await getOrCreateMasterSecret(sub, undefined, { provider, backupReportSession: currentToken });
                console.log('[MigrationService] V2 Secret ready in the iCloud Keychain');
            } else {
                // The migration flow must not prompt for Drive; it can only
                // use a token already obtained during login/backup.
                const driveAccessToken = authService.getCachedDriveAccessToken(sub);
                if (!driveAccessToken) {
                    // Signing in again would wait for the same unanswered request.
                    throw authService.driveUnanswered
                        ? new GoogleDriveUnansweredError() : new DriveAuthorizationRequiredError();
                }

                // Whose failure this would be. Statically imported and started
                // on this same tick on purpose: a dynamic import yields first,
                // and a sign-in completing in that yield would hand this
                // migration's failures to the user who just arrived.
                // requireCloudSync is NOT optional here. Without it,
                // getOrCreateMasterSecret reports sync failure through
                // onCloudSyncResult and returns the secret anyway — so this line
                // used to log "backed up to Drive" and then sweep the user's funds
                // into a V2 secret that existed only on this device. That is the
                // 10090 lockout shape, in the one path that moves money.
                let cloudSynced = false;
                // No recovery diagnostic here: migration runs long after
                // sign-in, so the only identity available is whatever is in
                // Keychain now, and that is not reliably the identity this
                // migration belongs to. Sign-in reports; this does not.
                v2Secret = await getOrCreateMasterSecret(sub, driveAccessToken, {
                    provider,
                    requireCloudSync: true,
                    backupReportSession: currentToken,
                    onCloudSyncResult: (synced) => { cloudSynced = synced; },
                });
                if (!cloudSynced) {
                    throw new Error(
                        'No pudimos guardar el respaldo de tu billetera en Google Drive. No movimos tus fondos. Revisa tu conexión e inténtalo de nuevo.'
                    );
                }
                console.log('[MigrationService] V2 Secret ready and backup to Drive confirmed');
            }

            if (!await authService.sessionTokenFor(sub)) return gone();
            const own = { iss, sub, aud, accountType: 'personal' as const, accountIndex };
            const { address: v2Address, seed32: v2Seed } = deriveV2KeyMaterial(v2Secret, own);
            // The place each address is kept in, and whoever hears of it, are
            // the same for everyone who signs in on this phone.
            const show = async () => {
                try {
                    if (!await authService.forceUpdateLocalAlgorandAddress(
                        v2Address, { type: 'personal', index: accountIndex }, this.showWhileRegistered(v2Secret, own),
                    )) return false;
                    console.log('[MigrationService] Local keychain synchronized with V2 address.');
                } catch {
                    // Unanswered, or not kept: the old address may still be on
                    // screen. The next check finds it registered and shows it.
                    console.error('[MigrationService] CRITICAL: Could not show the V2 address.');
                    return false;
                }
                return true;
            };

            // 2. Restore V1 Wallet for signing
            // The OAuth subject is the user's stable identifier at Google
            // or Apple, and V1 keys derive from it: it does not belong in a
            // device log. The shape of the derivation input does.
            console.log('[MigrationService] Restoring Legacy V1 Wallet with inputs:', JSON.stringify({
                iss, aud, provider, type: 'personal', index: accountIndex,
                hasSubject: !!sub, hasBusinessId: !!businessId,
            }));
            const v1Wallet = await secureDeterministicWallet.restoreLegacyV1Wallet(
                iss, sub, aud, provider, 'personal', accountIndex, businessId
            );
            const v1Address = v1Wallet.address;
            console.log('[MigrationService] DERIVED V1 ADDRESS:', redactAddress(v1Address));

            console.log(`[MigrationService] Migrating from ${redactAddress(v1Address)} to ${redactAddress(v2Address)}`);

            // 3. Call Backend to Prepare Atomic Migration Group
            // The backend Sponsors MBR and Fees, and constructs the optimized group
            const prepareToken = await currentToken();
            if (!prepareToken) return gone();
            const prepResult = await apolloClient.mutate({
                mutation: PREPARE_ATOMIC_MIGRATION,
                variables: {
                    v1Address,
                    v2Address
                },
                context: { pinnedAuthToken: prepareToken, skipProactiveRefresh: true },
            });

            if (!prepResult.data?.prepareAtomicMigration?.success) {
                throw new Error(prepResult.data?.prepareAtomicMigration?.error || 'Failed to prepare migration group');
            }

            const rawTransactions = JSON.parse(prepResult.data.prepareAtomicMigration.transactions);
            if (!rawTransactions || rawTransactions.length === 0) {
                // "Nothing to move" is the backend's view, and it is exactly what
                // an ALREADY-SUBMITTED sweep looks like on the automatic retry.
                // Without this check the retry finalized without ever confirming
                // V1 was empty — walking straight around the post-sweep guard
                // below, which only protected the first attempt.
                const stillAtRisk = await this.hasMaterialBalanceAtRisk(v1Address);
                if (stillAtRisk) {
                    console.error('[MigrationService] Backend reports nothing to move, but V1 still holds value (or could not be verified). Refusing to finalize.');
                    return false;
                }

                console.log('[MigrationService] No transactions returned and V1 confirmed empty. Marking complete.');
                const sessionToken = await currentToken();
                if (!sessionToken) return gone();
                const registration = await registerAlgorandAddressChecked(v2Address, {
                    isV2Wallet: true,
                    context: 'migration_nothing_to_move',
                    pinnedAuthToken: sessionToken,
                });
                if (!registration.success) {
                    // Reporting migration complete while the server still points
                    // at V1 is the false-success this whole change exists to stop.
                    console.error('[MigrationService] Server refused the V2 address; migration is NOT complete:', registration.error);
                    return false;
                }
                return show();
            }

            console.log(`[MigrationService] Received ${rawTransactions.length} atomic ops from backend`);

            // Nothing is signed, nor sent, for someone who left meanwhile.
            const submitToken = await authService.sessionTokenFor(sub);
            if (!submitToken) return gone();

            // 4. Sign Transactions
            // We need to sign V1 and V2 transactions. Sponsor txns are already signed.
            const nacl = require('tweetnacl');

            // Restore V1 Key
            const v1Seed = new Uint8Array(Buffer.from(v1Wallet.privSeedHex, 'hex'));
            const v1KeyPair = nacl.sign.keyPair.fromSeed(v1Seed);
            const v1Sk = new Uint8Array(64);
            v1Sk.set(v1Seed);
            v1Sk.set(v1KeyPair.publicKey, 32);

            // Restore V2 Key
            const v2KeyPair = nacl.sign.keyPair.fromSeed(v2Seed);
            const v2Sk = new Uint8Array(64);
            v2Sk.set(v2Seed);
            v2Sk.set(v2KeyPair.publicKey, 32);

            const signedBlobList: string[] = [];

            for (const item of rawTransactions) {
                const txnB64 = item.transaction;
                const signerType = item.signer; // 'sponsor', 'v1', 'v2'
                const isSigned = item.signed;

                if (isSigned) {
                    // Already signed (Sponsor), just pass through
                    signedBlobList.push(txnB64);
                } else {
                    // Needs signing
                    const txnBytes = Buffer.from(txnB64, 'base64');
                    const decoded = algosdk.decodeObj(txnBytes);
                    // Re-instantiate transaction object to sign it
                    // The SDK decodeObj returns a plain object structure usually, or specific SDK version might vary.
                    // Safe pattern: use algosdk.decodeUnsignedTransaction
                    const txn = algosdk.decodeUnsignedTransaction(txnBytes);

                    let signedTxn: Uint8Array;
                    if (signerType === 'v1') {
                        signedTxn = txn.signTxn(v1Sk);
                    } else if (signerType === 'v2') {
                        signedTxn = txn.signTxn(v2Sk);
                    } else {
                        throw new Error(`Unknown signer type: ${signerType}`);
                    }

                    signedBlobList.push(Buffer.from(signedTxn).toString('base64'));
                }
            }

            // 5. Submit Complete Group
            // We reuse SubmitSponsoredGroupMutation which takes signedUserTxn. 
            // Since we have a mixed list including Sponsor txns, we'll pass the whole list as a JSON string
            // OR use SubmitBusinessOptInGroupMutation which accepts a list.
            // Actually, SubmitSponsoredGroupMutation expects 'signedUserTxn' effectively as one blob if grouped?
            // Checking definition: SubmitSponsoredGroupMutation takes `signed_user_txn` (string) and `signed_sponsor_txn`.
            // But we have a complex group.

            // We should use a mutation that accepts a list of blobs.
            // `SubmitBusinessOptInGroupMutation` takes `signed_transactions` (JSON list).
            // Let's repurpose that or assuming `SubmitSponsoredGroupMutation` can handle a list if we created a new specific mutation?
            // Wait, we defined `PrepareAtomicMigrationMutation` but checking `blockchain/mutations.py`, we didn't add a specific "SubmitAtomicMigration".

            // However, `SubmitBusinessOptInGroupMutation` (which we have) calls `submit_sponsored_group` logic?
            // Let's double check `SubmitBusinessOptInGroupMutation` implementation in the artifacts/memory. 
            // It takes `signed_transactions` list and submits them. Perfect.

            const SUBMIT_ATOMIC_GROUP = gql`
                mutation SubmitBusinessOptInGroup($signedTransactions: JSONString!) {
                    submitBusinessOptInGroup(signedTransactions: $signedTransactions) {
                        success
                        error
                        transactionId
                    }
                }
            `;

            console.log('[MigrationService] Submitting signed atomic group...');
            const submitResult = await apolloClient.mutate({
                mutation: SUBMIT_ATOMIC_GROUP,
                variables: {
                    signedTransactions: JSON.stringify(signedBlobList)
                },
                context: { pinnedAuthToken: submitToken, skipProactiveRefresh: true },
            });

            if (submitResult.data?.submitBusinessOptInGroup?.success) {
                console.log('[MigrationService] Migration successful (TxID: ' + submitResult.data.submitBusinessOptInGroup.transactionId + ')');

                const v1StillHasValue = await this.hasMaterialBalanceAtRisk(v1Address);
                if (v1StillHasValue) {
                    console.error('[MigrationService] V1 wallet still holds material value after claimed migration success. Refusing to finalize migration.');
                    return false;
                }

                // 5. Success! Update address AND mark as migrated via dedicated mutation
                // Step A: Update the Algorand address on the backend
                console.log('[MigrationService] Updating backend with V2 address...');
                const sessionToken = await currentToken();
                if (!sessionToken) return gone();
                const addrRegistration = await registerAlgorandAddressChecked(v2Address, {
                    context: 'migration_post_sweep',
                    pinnedAuthToken: sessionToken,
                });
                if (addrRegistration.success) {
                    console.log('[MigrationService] Backend address updated to V2.');
                } else {
                    // Funds already moved to V2 while the server still points at
                    // V1. Marking migrated on top of that would bury it.
                    console.error('[MigrationService] Funds are on V2 but the server refused the address update:', addrRegistration.error);
                    return false;
                }

                // Step B: Mark as migrated via the dedicated MarkWalletMigrated mutation
                // This is the ONLY mutation that can set is_keyless_migrated=True.
                console.log('[MigrationService] Marking wallet as V2 migrated...');
                let markedSuccess = false;
                for (let attempt = 1; attempt <= 3; attempt++) {
                    const pinnedAuthToken = await authService.sessionTokenFor(sub);
                    if (!pinnedAuthToken) return gone();
                    try {
                        const markRes = await apolloClient.mutate({
                            mutation: MARK_WALLET_MIGRATED,
                            variables: {
                                migratedFromAddress: v1Address,
                                registeredAddress: v2Address,
                            },
                            context: { pinnedAuthToken, skipProactiveRefresh: true },
                        });
                        const markPayload = markRes?.data?.markWalletMigrated;
                        if (markPayload?.success) {
                            markedSuccess = true;
                            console.log(`[MigrationService] Marked as V2 migrated on backend.`);
                            break;
                        }
                        // The backend refuses with a normal GraphQL payload, not
                        // an exception. Without this branch every attempt counted
                        // as a success and the retry loop was decoration.
                        console.warn(`[MigrationService] Attempt ${attempt} to mark migration was REFUSED:`, markPayload?.error);
                        if (attempt < 3) await new Promise(r => setTimeout(r, 1000));
                    } catch (err) {
                        console.warn(`[MigrationService] Attempt ${attempt} to mark migration failed:`, err);
                        if (attempt < 3) await new Promise(r => setTimeout(r, 1000));
                    }
                }

                if (!markedSuccess) {
                    // Refused may mean that another phone registered another wallet:
                    // never show an address the server no longer has.
                    const server = await this.serverWallet(accountIndex, businessId);
                    if (server?.address !== v2Address) {
                        console.error('[MigrationService] Not marked, and the V2 address is not confirmed as registered. Refusing to finalize.');
                        return false;
                    }
                    console.error('[MigrationService] CRITICAL: Failed to mark migration on backend after 3 attempts. The next check marks it.');
                }

                return show();
            } else {
                console.error('[MigrationService] Migration submission failed:', submitResult.data?.submitBusinessOptInGroup?.error);
                return false;
            }


        } catch (error) {
            console.error('[MigrationService] Perform migration error:', error);
            throw error;
        }
    }
}

export const migrationService = new WalletMigrationService();
