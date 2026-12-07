# cUSD+ deployment record — BSC mainnet

## Referral fee share stop — LIVE (server 57f3fc66f 2026-12-06, Safe nonce 36 executed 2026-12-07)

Cuenta inteligente spec decision 46 / open point I5: the referrer's 50% of
the 0.9% fee stops for everyone, existing relationships included, and the
US$5 $CONFIO bonus it replaced stays ended.

Go-live order (each step needs the founder's go):

1. **Server first.** Deploy the code that hard-codes the stop
   (`cusd_plus/fee_referral.py` `SHARE_STOPPED`; `confio_bonus_ended()` always
   True), the copy changes and Terms 1.11.0 (§15). Do **not** set
   `FEE_REFERRAL_ENABLED=False` on prod before this code is live: on the old
   code that restarts the US$5 bonus for every new referral. After the deploy
   the setting no longer matters; leave it. Check prod does not set
   `SMART_ACCOUNT_RELAYER_REFERRAL_ENABLED` (default off; even on, no arm is
   issued now).
   Post-checks: `feeReferralArm` answers null; `feeReferralSummary` answers
   `enabled false`, `shareBps 0`, `friendCount 0`; the admin dashboard shows
   fee referral off.
2. **Then the Safe transaction** `cUSD.setReferralShareCapBps(0)`: from then
   on any arm is a no-op on chain, including sends prepared before step 1
   whose signed batch still carries one (the server cannot drop a signed
   call). Run it soon after step 1: until then such a send can still pay one
   commission, which is recorded and pushed like any other. **Executed
   2026-12-07** by KMS owners 1/3/5, tx
   `0xdb7f19e274dab03437de553f90e64363d23abc1d665f23993a331f5bb9e6165f`
   (block 137911606, ExecutionSuccess): `referralShareCapBps()` = 0, Safe
   nonce 37. Signed file:
   `.kms-local/kms_evm_multisig/safe_tx_bsc_nonce36_referral_cap_zero.json`.
   - to `0x6101cC370635cF2c7f2725EaB010aC407A8d543F` (cUSD proxy), operation 0
     (CALL), value 0, data
     `0x6cda03d70000000000000000000000000000000000000000000000000000000000000000`
   - nonce 36, SafeTxHash
     `0x24ff939f1aeb65ae03417108567000dd2cd7ac016325a13b74564c0790aa2fb7`
     (read from `Safe.getTransactionHash`). Rebuilt 2026-12-06 after nonce 35
     went to the free-factory batch; the nonce-35 file is superseded and must
     not be signed. If another Safe transaction executes first, rebuild with
     the new nonce.
   - Simulated 2026-12-06: `eth_call` from the Safe to the cUSD proxy
     succeeds (owner = Safe, cap 5000), re-run after nonce 35 executed.
   - Sign and execute: `venv/bin/python sign_safe_transaction.py --network bsc
     --to 0x6101cC370635cF2c7f2725EaB010aC407A8d543F --data <data> --operation 0
     --nonce <N> --kms-signers 1 3 5 --output
     safe_tx_bsc_nonce<N>_referral_cap_zero_signed.json --execute`, then type
     `execute bsc`.
   - Post-checks: `referralShareCapBps()` = 0, Safe nonce +1, and no new
     `ReferralPaid` events (FeeReferralPayout rows stop growing).
3. **App build.** The invite screens, Mis comisiones (history only) and the
   share messages lose the reward in the next build. Released builds draw the
   program from the server's summary until people update: they show "0%",
   "Dura 0 años", no invitees and no "verify to start earning" prompt. Text
   built into those builds stays until people update: the WhatsApp share
   text (the inviter gets part of the fee), the chat cards "Invitar y ganar"
   / "Invita y gana en dólares", and a 50% fallback while the summary loads,
   fails, or for business accounts.

Order rationale: server first, so no setting can bring the US$5 bonus back
and apps stop being offered arms; the cap then closes what the server cannot
withdraw (arms inside already-signed batches).

## Cuenta inteligente — DEPLOYED 2026-11-21 (cUSD upgrade EXECUTED, Safe nonce 30)

**Inheritance ENABLED 2026-11-22** at Safe nonce 31: `factory.enableInheritance()`
(one-way), signers 1/3/5, tx `0x7583e5c70def03b00117a0b762110319ce714efc409eff5ce7664be6e2a91963`,
block 134982365. Verified `inheritanceEnabled()` true, Safe nonce 32. Server launch
switches on the same day: `SMART_ACCOUNT_ENABLED`, `ALLOWED_USER_IDS=*`,
`MIN_APP_VERSION=5.3.9`, `BENEFICIARY_ENABLED`, `REQUIRE_CANCEL_CLAIM`.

**cUSD upgrade EXECUTED 2026-11-21** at Safe nonce 30 (signers 1/3/5, tx
`0x7f29e5a9650fc146c3e270cef8d48cf17c460e50b47ba5d8c490962af1f05816`, block
134969843; the founder ran the signer in his terminal). Verified live: impl
slot = `0xcB75…E707`, `isSmartAccountFactory(0x3390…f953)` true, Safe nonce
31, owner Safe, `feeBps` 90, unpaused, fully backed, `referralShareCapBps`
5000, `batchDelegate` `0xC06B…bc00` unchanged. cUSD proxy re-linked on
BscScan to the new implementation. The notes below about the pending
signature are history.

Deployed by the KMS sponsor `0xf9f9…dfc9D` via `deploy_smart_account
--broadcast --yes-mainnet` (all post-deploy checks passed), all five
verified on BscScan, factory proxy linked to its logic:

| Contract | Address | Block / tx |
| --- | --- | --- |
| Fee collector | `0x1AE0ACB82bAb9F506188c49305953CB655A539CD` | 134967771 · `0x3ae6af6a…c78d` |
| Account implementation | `0x8a20a0B3d2C0c6BED8BeB00bB6Bc7AE3c7ace44A` | 134967777 · `0xda966048…1376` |
| Factory logic | `0x1FE1701915F6A85B218f5B7521A01fd3642f6C50` | 134967777 · `0x9a87cfdd…cfc5` |
| **Factory proxy** | `0x339094A17605B842e0b2fc01441204E67020f953` | 134967777 · `0xed0ef571…f037` |
| CusdVault implementation (not yet live) | `0xcB75f9Ea2cF662754f0Cdd8671A4d9CA65EcE707` | tx `0x2e002f44…5997` |

Server: `SMART_ACCOUNT_FACTORY_ADDRESS`, `SMART_ACCOUNT_FEE_COLLECTOR_ADDRESS`,
`SMART_ACCOUNT_START_BLOCK=134967777` in `.env.mainnet`; `SMART_ACCOUNT_ENABLED`
off. PENDING: Safe nonce 30, built and fork-replayed (pass):
`cUSD.upgradeToAndCall(0xcB75…E707, setSmartAccountFactory(0x3390…f953, true))`,
SafeTxHash `0x17f90062…b0b4`, file
`.kms-local/kms_evm_multisig/safe_tx_bsc_nonce30_smart_account_cusd_upgrade.json`.
Signing failed on 2026-11-21 because aws-vault cannot read the signer keys
from the keychain ("item could not be found in the keyring"). After it
executes: steps 9 and 10 (post-checks, cUSD proxy re-link on BscScan).
Until then accounts work, but their conversions pay no referral commission.

Factory, account implementation and fee collector (`../smart_account`), plus
the cUSD upgrade that lets the factory's accounts arm the fee referral (spec
decision 32). Nothing below has run. Order matters; do not reorder.

Tools:

- `manage.py deploy_smart_account`: the KMS-sponsor twin of
  `../smart_account/script/DeploySmartAccount.s.sol` (same four creations,
  order, constructor args and constants). Implementation, factory logic and
  proxy go out at three consecutive sponsor nonces inside one lease of the
  shared nonce lock, so the predicted factory address holds while the relay
  runs. Resume-safe: each creation is recorded as `signed` before broadcast
  and `landed` after, in `.kms-local/kms_evm_multisig/smart_account_deploy_bsc.json`
  (gitignored). `--rehearse-fork` runs the real thing on a local anvil fork.
- `manage.py deploy_cusd_impl`: now refuses an artifact without
  `setSmartAccountFactory` or built from another `CusdVault.sol`, takes the
  shared nonce lock, writes `.kms-local/kms_evm_multisig/cusd_impl_deploy_bsc.json`.
- `.kms-local/kms_evm_multisig/build_smart_account_cusd_upgrade.py`: the one
  Safe transaction, a plain CALL (operation 0, no MultiSend):
  `cUSD.upgradeToAndCall(newImpl, setSmartAccountFactory(factory, true))`.
  It checks the new implementation's bytecode against the local artifact,
  simulates the bytes from the Safe and cross-checks the SafeTxHash.
- `test/SafeTxSmartAccountFactory.fork.t.sol`: replays those literal bytes as
  the Safe on a fork. Asserts they are exactly that call, the impl slot moves,
  the factory is recognised (slot 8), slots 0-7 and every getter are
  unchanged, a member's mint and redeem work, and a real account of the
  deployed factory arms a referral and pays the referrer.

Storage: `forge inspect CusdVault storageLayout` at HEAD equals the live
implementation's (`0xBE85…b249`, commit `96bdebb86`, bytecode matched) in
slots 0-7, with `isSmartAccountFactory` appended at slot 8.

Rehearsed end to end on an anvil fork 2026-11-21 (deploy, post-checks, cUSD
impl, builder, fork replay: all pass). Gas used: collector 273,279,
implementation 4,478,428, factory logic 2,344,688, proxy 332,193, cUSD impl
about 3.58M. About 0.0006 BNB at 0.06 gwei.

**Preconditions.** `../smart_account` sources committed, audited (Codex loop
clean, spec 10.1 step 0) and on prod. CONFIO v2 final. Chainlink BTC/USD
`0x2649…5Ebf` and XAU/USD `0x8689…1CD0` matched against Chainlink's BNB Chain
list.

1. **Build on a laptop** (prod has no forge): `forge build` in
   `contracts/smart_account` and in `contracts/cusd_plus`. Copy to prod,
   same paths: `contracts/smart_account/out/{ConfioSmartAccountFeeCollector.sol,ConfioSmartAccount.sol,ConfioSmartAccountFactory.sol,ERC1967Proxy.sol}/`
   and `contracts/cusd_plus/out/CusdVault.sol/`. Both commands refuse an
   artifact whose source hashes differ from the checkout they run in.
2. **Dry run** on prod:
   `myvenv/bin/python manage.py deploy_smart_account --expected-confio-token 0xF5765933764562A51e179F6AF2b19b7a3d506101`
   (preflight, gas estimates, predicted addresses) and
   `myvenv/bin/python manage.py deploy_cusd_impl`.
3. **Broadcast** on prod: the same with `--broadcast --yes-mainnet`. It runs
   the post-deploy checks (bytecode and immutables of all four contracts,
   factory owner Safe, implementation, `feeUsd(1/2)` 14.99 / 149.99, windows,
   cooldown, notice, inheritance off) and prints the env lines and the
   verify commands. A rerun skips what landed; after a failed triple it asks
   for `--redeploy-triple`. `--check-only` re-runs the checks.
4. **Deploy the cUSD implementation**:
   `manage.py deploy_cusd_impl --broadcast --yes-mainnet`.
5. **Copy both records back** to the laptop's `.kms-local/kms_evm_multisig/`
   (`smart_account_deploy_bsc.json`, `cusd_impl_deploy_bsc.json`).
6. **Build the Safe transaction**, in `.kms-local/kms_evm_multisig`:
   `venv/bin/python build_smart_account_cusd_upgrade.py`. Writes
   `safe_tx_bsc_nonce<N>_smart_account_cusd_upgrade.json` (unsigned) and
   prints the next two commands.
7. **Fork replay**, in `contracts/cusd_plus`:
   `SA_FACTORY=<factory> CUSD_IMPL=<impl> SAFE_TX_DATA=<data> forge test --match-contract SafeTxSmartAccountFactoryForkTest --fork-url https://bsc-dataseed.bnbchain.org -vv`.
   Also run `UpgradeCusdReferral` and `UpgradeCusdFreeze` with `CUSD_IMPL`.
8. **Sign and execute**: `venv/bin/python sign_safe_transaction.py --network bsc --to 0x6101cC370635cF2c7f2725EaB010aC407A8d543F --data <data> --operation 0 --nonce <N> --kms-signers 1 3 5 --output safe_tx_bsc_nonce<N>_smart_account_cusd_upgrade_signed.json --execute`.
   It asks `Type 'execute bsc' to submit:`.
9. **Post-checks** on mainnet: cUSD impl slot = new impl;
   `isSmartAccountFactory(factory)` true; owner Safe, `feeBps` 90, unpaused,
   `isFullyBacked`, `referralShareCapBps` 5000, `batchDelegate` unchanged.
10. **Verify on BscScan.** Run the four `forge verify-contract` lines that
    `deploy_smart_account` printed, in `contracts/smart_account` (via_ir,
    100 runs, solc `v0.8.26+commit.8a97fa7a`; constructor args are also in
    the record under `verify_args`) and the `CusdVault` line that
    `deploy_cusd_impl` printed, in `contracts/cusd_plus` (200 runs, no
    via_ir). `ETHERSCAN_API_KEY` is in the git-crypted `.env`. Then link both
    proxies to their implementation (cUSD: this is the re-link after an
    upgrade):

    ```sh
    curl -s https://api.etherscan.io/v2/api?chainid=56 \
      --data-urlencode module=contract --data-urlencode action=verifyproxycontract \
      --data-urlencode address=<proxy> --data-urlencode expectedimplementation=<impl> \
      --data-urlencode apikey="$ETHERSCAN_API_KEY"
    # then action=checkproxyverification&guid=<guid from the answer>
    ```

    Factory proxy → factory logic; cUSD `0x6101…543F` → the new CusdVault
    implementation.
11. **Server settings** (`.env.mainnet`): `SMART_ACCOUNT_FACTORY_ADDRESS`,
    `SMART_ACCOUNT_FEE_COLLECTOR_ADDRESS`, `SMART_ACCOUNT_START_BLOCK` (the
    proxy's creation block), as printed. `SMART_ACCOUNT_ENABLED` stays False
    until the canary (spec 10.1, step 1).
12. Record addresses, tx hashes and blocks in this section.

Not in this Safe transaction, later and separately: `enableInheritance`
(rollout step 2), `setConfioSale`, card spenders.

## CusdVault — fee referral (LIVE 2026-11-09, Safe nonce 27)

Referrers receive a share of the cUSD perimeter fee their invited friends pay,
minted as cUSD in the same transaction (`armReferral` + `_payReferral`;
server side in `cusd_plus/fee_referral.py`).

- Implementation: `0xBE85E4E75a27d1E6Cb1777259Bd909d2953eb249`, commit
  `96bdebb86`, deployed by the KMS sponsor via `manage.py deploy_cusd_impl`
  (tx `0x4cfc97c9e28b86fb926f6c88d68daff9f3475ac42af21b8d2f320c10ef87bf0e`).
  BscScan source verified.
- Execution, one atomic MultiSendCallOnly DELEGATECALL, tx
  `0x022c3deb1b0fc5be897a126633428df6bd3f840215ac55cd6d4b0df3b9738fff`, block
  132614103, signers 1/3/5:
  1. `upgradeToAndCall(impl, "")`
  2. `setBatchDelegate(0xC06BD197b34a587026615C6AEd21301F5E99bc00)`
     (ConfioBatchDelegate: only Confío 7702 accounts may arm)
  3. `setReferralShareCapBps(5000)`
  Payload builder: `.kms-local/kms_evm_multisig/build_fee_referral_multisend.py`.
- Storage: two slots appended after `frozen` (`referralShareCapBps`,
  `batchDelegate`); no initializer.
- `test/UpgradeCusdReferral.fork.t.sol` (with `CUSD_IMPL` set) and
  `test/UpgradeCusdFreeze.fork.t.sol` passed against the live proxy before
  execution. Verified after: impl slot, Safe owner, feeBps 90, unpaused, fully
  backed, delegate and cap as above.
- Nothing pays until the server sets `FEE_REFERRAL_ENABLED` and
  `FEE_REFERRAL_LAUNCH_AT` (the US$5 $CONFIO referral bonus stops at that
  instant). The server also refuses to arm unless the vault reports this
  delegate, a cap covering the share, and not paused.

## CusdPlusVault v6 — continuous oracle (LIVE 2026-11-01, Safe nonce 26)

Ondo's `ScheduledOracleSwitch` moved USDY pricing from the daily-step
`RWADynamicOracle` to a per-second `ContinuousPriceOracle` at 2026-11-01
00:00 UTC. The vault still read the step oracle, so exits settled up to about
1 bps below its price, and that oracle's last range ends 2026-12-01.

- Implementation: `0x9A3BC52D65bCB32efCAC8814Aa0dFAA6cbB6F0f0`, commit
  `ec034eeaa`. Deployed bytecode matches the build apart from immutables.
- ORACLE is now Ondo's `USDYOracleWrapper`, the Instant Manager's price source.
- Execution, one atomic CALL: `upgradeToAndCall(impl,
  initializeContinuousOracle())`, tx
  `0x3ce9a12b8cc3c3f15de23ddd89e68c99b8297d3bfea87d526636a81f726e2787`, block
  131075080. Signers 1/3/5.
- Baseline moved from 1.15167847 to 1.151638459446088980. That re-credits the
  0.35 bps gap once, paid from surplus. pPlus unchanged. Backing 10036 bps.
- No storage change. Initialized version 3.
- `test/UpgradeRehearsalV6.fork.t.sol` 6/6 against the live proxy before
  execution. BscScan source verified and proxy re-linked.
- Server ships alongside: APY from `getCurrentAPY()`, keeper waits for 1 bps.

## CONFIO v2 and cUSD freeze — PREPARED 2026-10-30, NOT DEPLOYED

Adds address freeze and delayed recovery to CONFIO, address freeze to cUSD,
and a daily claim cap to the reward vault. Nothing below has run. Everything
must land before any claim opens: today no CONFIO circulates, so a re-issue
costs only gas. Run it top to bottom; do not reorder.

**Preconditions.** Claims locked on both vaults. No `PresaleMigrationCredit`
row in `queued`. All BSC presale buys settled.

1. **DONE 2026-10-30.** ConfioToken v2 is `0xF5765933764562A51e179F6AF2b19b7a3d506101`
   (tx `0xa83bc67e39639acd2ad534eebebfe383e4e0e93fa74b3bfa917e5384000410a8`, KMS
   nonce 1072). Read back: `owner == guardian == Safe`, 1B held by the Safe,
   BscScan verified. Not yet referenced by any vault, prod or the docs.
2. **DONE 2026-10-30.** Deployed by the KMS sponsor against v2, owned by the
   Safe, BscScan verified, unfunded:
   - ConfioRewardVault `0x3E022ADD4b3ae8618e431D83004e2aeb5F76AA49` (signer =
     Safe, cap = 74,000 CONFIO/day);
   - ConfioVestingVault founder `0x873A68182A384DD84385C7B610Df5D2A3746D75a`;
   - ConfioVestingVault co-builder `0x854b3692Bd3eaCfD6BCdd14C726326B883568396`;
   - ConfioVestingVault cultural `0x285963eD9D170C5762e0E3EA8efa027f9808DeE3`.
3. **DONE 2026-10-30.** Safe nonce 21 paused the presale
   (`0xbfb31ac96bc8c9a8942a9c4f881d603c5ae0b382ddc3e40f40e1e07c9033499f`). The
   snapshot at block 130643579 proves 25 buyers holding exactly the
   15,460.12116831388 CONFIO of assigned allocations, with 5,116.95 CONFIO left
   in `migratedPool`. Candidates came from production; dedupe them by checksum,
   as mixed casing double-counts a buyer. Output:
   `.kms-local/kms_evm_multisig/presale_snapshot_nonce21.json`.
4. **DONE 2026-10-30.** Replacement ConfioPresaleVault is
   `0xB13Cda84348609c534aD1eFA9D4D39a62b2F18b4`
   (tx `0x3c0daca7dad913cdf2837632555f9c47fad3c4bec998c4611e750d9bd385b339`):
   `initialSold` = 20,577.071168313880, `initialClaimed` = 0,
   `initialMigratedPool` = 5,116.95, `initialLegacyPool` =
   15,460.121168313880. Not wired, funded or referenced by prod.
5. **DONE 2026-10-30.** Safe nonce 22
   (`0xaa4daff45886b4d09f39b028dee7fb386f2d9913bb11fec5496ca5d5e8141817`)
   imported 25 buyers with `creditLegacy` (`legacyPool == 0`), wired v2, funded
   74M presale, 7.4M rewards, 893.6M founder, 10M co-builder and 15M cultural,
   and registered three unstarted grants to the Safe.

   Buyer audit before signing: `migratedPool` (5,116.95) is exactly what is
   still unassigned: 13 Algorand buyers with no BSC address (4,631.05) and 5
   with an address whose credit is `pending` (485.90). They keep their claim
   through `creditMigrated` on the new vault, which is why they are not in
   `creditLegacy`. The Algorand app 3353218127 shows 19,343.85 sold, and the
   other 400 of the 19,743.85 in the ledger were paid on earlier presale apps
   3327737507 and 3351520941.

   Claims stay locked and the old presale keeps its old-token balance sealed:
   `sweepExcessConfio` cannot reach it and its claims are never unlocked.
6. **DONE 2026-10-30.** Safe nonce 23
   (`0xb570eef443989a4f1f9062a6c55f55da37e602f3f37dba5ce50653ceab7a7ac8`)
   revoked the three old grants, swept the old vaults and burned the old token
   down to 20,577.071168313880 CONFIO, all sealed in the paused old presale. It
   moved 102.09 cUSD of proceeds to the Safe.
7. **DONE 2026-10-30.** Commit `f5f1afe15` moved seven `.env.mainnet` addresses
   to the v2 set (including the three split vesting settings). All six services
   restarted. Live: `confioCurrentPrice` 0.200514. The new vault's `buy` reached
   `transferFrom` for a sponsor caller with no allowance. No real purchase has
   run on the new vault yet.
8. **DONE 2026-10-30.** cUSD implementation
   `0x9BB0C796B234957a3FB6cA3bE99c807a604CE75e`
   (tx `0xdf46785a9076cccfb09596712ffeb8e8f0bff5c95df8a225d11dd5b5bd884acf`, via
   `manage.py deploy_cusd_impl`, BscScan verified), rehearsed with `CUSD_IMPL`,
   installed by Safe nonce 24
   (`0x3cfb9fdbc499aa3bc2054f7c31f4ead979d6c29f58791a4e59bfa729e03fe680`).
9. **DONE 2026-10-30.** Addresses and wording updated in tokenomics v3.3,
   whitepaper v4.4 (EN/ES/KO), README, the website, the assistant FAQ and the
   app sources. Shipped builds still bundle the old address, so a new app build
   must be widely installed before claims open.
10. BscScan: submit token info and logo for v2. Prove ownership by signing
    their message with `manage.py bsc_sign_message`; the deployer is the KMS
    sponsor. The repo records no completed submission for any earlier token.

**Credits after cutover.** Safe nonce 25
(`0x15a6df22d47652aa137c22712fa5b534957b6e0384089d8cec06454ec3a5da6c`) assigned
the 5 pending buyers (485.90 CONFIO). `migratedPool` is 4,631.05, held for the
13 Algorand buyers who have no BSC address yet.

**Deferred to claim opening.** `ConfioInviteEscrow` and `ConfioPayContract` fix
CONFIO at deploy. Neither needs moving until someone can hold v2.

**At claim opening.** Move Safe custody first. Then redeploy those two,
`setProtected` the vaults and the DEX pool, `setSigner` on rewards, and only
then `unlockClaims`.

## AccountActivationCollector — deployed 2026-09-15

| Field | Value |
| --- | --- |
| **Collector** | **`0x45f302BC7a81b74631Af2341f367D5Cddb754471`** |
| Immutable cUSD token | `0x6101cC370635cF2c7f2725EaB010aC407A8d543F` |
| Immutable treasury | `0xF29A418744E793973BF4eEc676F8a30B2793b623` (3-of-5 Safe) |
| Deployment transaction | `0x3d9d7af2284558655ba25c1d608586ea0cc6047d625a60527c0c7c9a60d90edf` |
| Block | `122055001` |
| Deployer | `0xf9f93Ba8ebf50515Ed2729Eb07657c8298cdfc9D` (existing KMS sponsor, nonce 530) |
| Deployment gas | 211,876 at 0.06 gwei; 0.00001271256 BNB |
| Compiler | Solidity 0.8.26, optimizer enabled, 200 runs |
| Runtime | 706 bytes; keccak256 `0x7df04e0405a5abea8a12485efbdd713d0b531b45da58c4f4f9e8afa492bfdc34` |

The collector receives earned account-opening fees as ordinary cUSD transfers.
Anyone can call `sweep()`, which sends its complete cUSD balance only to the fixed
treasury. There is no owner, signing key, refund, upgrade, or arbitrary withdrawal.

Preflight simulated the creation transaction on BSC mainnet. After deployment,
the receipt, both immutable getters, and every byte of runtime code were verified
against the compiled artifact with its immutable values populated. All four
contract tests passed, including 512 fixed-destination fuzz cases.

BscScan source verification passed:
[verified collector source](https://bscscan.com/address/0x45f302BC7a81b74631Af2341f367D5Cddb754471#code).
Public transaction and verification
evidence: [deployment JSON](../../docs/analysis/infinia-activation-collector-deployment-2026-09-15.json).
`INFINIA_ACTIVATION_COLLECTOR_ADDRESS` is recorded in the local `.env.mainnet`.
This contract deployment does not deploy the backend/mobile activation flow,
apply its database migration, or restart production services.

## Coordinated cUSD fee-perimeter release (90 bps) — deployed 2026-08-31

This release keeps the existing cUSD+ proxy and introduces a new UUPS cUSD
proxy. The contract rollout and post-deploy reads succeeded. Server config now
contains the new addresses and ships with `CUSD_CONVERSION_FEE_ENABLED=True`;
the EC2 cutover, migrations, service restart, and live canaries complete the
activation.

| Contract | Address | Deployment / upgrade transaction |
| --- | --- | --- |
| cUSD implementation | `0xf7F2062b4249aD91f061c29Ed059A3073213a93C` | `0x82f28fbd6fed1d353ecd7d49efacaffd61df5495f2cc14eea635148e8eefcfa3` |
| **cUSD ERC1967 proxy** | **`0x6101cC370635cF2c7f2725EaB010aC407A8d543F`** | `0x052947b6cd8bf6e6c19dd7e3e422d8aa17d91e9f72d6dfb0a1301ec8beb4b3e4` |
| cUSD+ implementation | `0x1E5D09badBaE8f7b1b81C30B612ef452e7F7eC44` | `0x223cb081c9a984bff1fd92a9a616877f3f69d0c9827984172c29e77c56eb5ba9` |
| Stock Router implementation | `0xF933976473Ba2291d5BA5934BA8915A058A3C83a` (superseded: v2 `0x51B26C9e…` 2026-10-19, v3 `0x054EDf7951B9e89734F4155d3465ed0f11DA0532` 2026-11-09, see below) | `0x87b7aae34cac09529697c7cb26ca7bf97e5fa7e0f574aa4a23b0b4d538fb45ba` |
| cUSD+/Stock coordinated Safe multisend | existing proxies retained | `0x4120a2c2be2151d264e208b0155578b586c6c58a3fbefe0ee5fa7b1db51c57aa` |
| ConfioPayContract | `0x942BF5F3C9079Ab29492324B9F1E501Db5B830bA` | `0x960d3d4070f7dbc857545027beadbea4fd97877580f215b7cfd909eb1a04137b` |
| ConfioPayrollVault | `0x851e1a56De5c0ADBB75e904B2E7325e132692027` | `0x34a17c3656add5b7276b7a6f398c31fe5ba3d4da677384ca851f2160542f6aba` |
| ConfioInviteEscrow | `0xe6c49CcEb57b86dfE2F597053f8f475F18AcDb59` | `0xe3ec4ecb06d0f871e4a3eb280e5f65ea2d1f13f4a5639fdb1e19085d4143f2a3` |
| ConfioPresaleVault | `0x8c3A1fffcFfE1B07108486Be85C0dC42B4aC0358` | `0x9954eaedadb9c551bab96cffbdc544c454208fecd19a74e1a14d6f33225806e7` |

Safe nonce 14 installed the cUSD/cUSD+/Stock topology atomically. Safe nonce
15 paused new purchases on the predecessor Presale
(`0xf668f9c3f141df415266affe3bb42d5b50d86510fd68ccd9efbcdf567a7d8bf4`).
The frozen snapshot proved three outstanding buyer allocations totaling
323.97608200352 CONFIO. Safe nonce 16 imported those allocations, funded the
replacement with exactly 18,037.82608200352 CONFIO (including the unassigned
17,713.85 migration pool), and wired the CONFIO token
(`0xe48de62ee2e758e9270c8bc8bb2ec5aa3ed2ad1d48210047005d51e12aeef65f`).
`legacyPool == 0`; claims remain deliberately locked.

Post-deploy: cUSD fee = 90 bps, sponsor and savings wiring correct, cUSD fully
backed at zero supply; cUSD+ owner/supply/pPlus/oracle/backing all survived and
its USDY yield surplus remained untouched; Stock Router retained owner/state,
uses the new implementation, and reports 30 bps. Fee event scan starts at
BSC block `119102396`.

BscScan source verification passed for the cUSD implementation and proxy,
cUSD+ implementation, Stock Router implementation, Pay, Payroll, Invite, and
Presale deployments. Existing cUSD+ and Stock proxy addresses remain linked by
their ERC-1967 implementation slots.

**Stock Router v3 — 2026-11-09.** The transitional 0.30% legacy path was
retired: relay switch off, accrued 9.917733 USDT withdrawn to the Safe (nonce
28), then the Safe (nonce 29, tx
`0xc77a551e52f7a6c28711393add613a5a8389f8672482dd99db23735d9fd72195`)
upgraded the proxy to v3 `0x054EDf7951B9e89734F4155d3465ed0f11DA0532` with
`initializeV3()`. The router now has no fee path; stock trades pay only cUSD's
0.9%. Details: `contracts/ondo_stocks/README.md`.

Production configuration is part of the coordinated cutover:

- Set `CUSD_VAULT_ADDRESS` to the deployed cUSD proxy.
- Set `CUSD_VAULT_FEE_EVENTS_START_BLOCK` to the exact earliest block of
  the cUSD proxy deployment or cUSD+ upgrade. First-boot fee reconciliation
  deliberately fails closed when this is zero.
- Set `KOYWE_BSC_SETTLEMENT_ADDRESSES` and
  `GUARDARIAN_BSC_SETTLEMENT_ADDRESSES` to verified provider settlement
  senders when a provider API does not supply its BSC transaction hash.
  Attribution otherwise fails closed; amount/time alone is never accepted
  as ramp-origin proof.

Record the final values and deployment transaction hashes here before
enabling client conversion flows. The fee watcher must first reconcile from
the configured start block.

### Pre-cutover USDT treasury drain — 2026-08-31

At BSC block ~119,099,137, every current and superseded Confío BSC contract
was inventoried for USDT before the cUSD fee-perimeter deployment. Four live
contracts held USDT. The 3-of-5 Safe withdrew only provably treasury-owned
proceeds/fees to the KMS sponsor; Payroll's business escrow was excluded by
the contract's accounting guard.

| Source | Treasury USDT withdrawn | Transaction |
| --- | ---: | --- |
| Stock Router accrued fees | 2.847502847193699995 | `0x53e38846ea34522544641a5f47ed15da2521d973382198301fbbbbf97fb6c2c6` |
| Pay accrued fees | 0.01017 | `0xc806c46060cd2a8760e5f5b5be6ffd5dc372a44d7bdf81c07c42673633d36c87` |
| Presale proceeds | 44.939999999983471928 | `0x263816d12606f643c5709465a83987164fd157b12325cf14a4a2b4f34ab0c32d` |
| Payroll accrued fees | 0.0099 | `0x882001251543df4f8bc7ef77fbfb8bc451fd7fec608438e5625391f9793ab7c9` |
| **Total** | **47.807572847177171923** | Safe nonces 10–13 |

The sponsor approved exactly that amount to PancakeSwap V2
(`0x1a7653d11cf399fa1a1c9029cef88960ad0b425f171e75d822de88288176c777`)
and swapped it through USDT→WBNB to native BNB with a 50 bps slippage cap
(`0x8a27f0e0e192f3b7c0b30481ece4c2f70d78428e754dcd49e093ac0f05336aae`).
Net sponsor BNB increased by 0.069463485346723784 after swap gas. The
sponsor's pre-existing 0.508264376741423219 USDT was deliberately left
untouched; Pancake allowance returned to zero.

Post-operation reconciliation at Safe nonce 14:

- Stock Router USDT / `accruedUsdtFees`: 0 / 0
- Pay USDT / accrued USDT fees: 0 / 0
- Presale USDT: 0
- Payroll USDT / `totalEscrowUsdt` / accrued fees / surplus:
  0.0191 / 0.0191 / 0 / 0 — exact protected business escrow
- cUSD+ vault, Invite, Reward, Vesting, Batch Delegate, and every recorded
  superseded Pay/Payroll/Presale/Stock deployment: 0 USDT
- sponsor: 0.508264376741423219 USDT and 0.089988206527913925 BNB

Deployment order:

1. Run `manage.py deploy_cusd_fee_system` as a dry run, review its predicted
   addresses and Safe calldata, then repeat with `--broadcast --yes-mainnet`.
   It deploys `CusdVault` implementation + ERC1967 proxy initialized with the
   3-of-5 Safe and `feeBps = 90`, the new `CusdPlusVault` implementation, and
   the new `ConfioStockRouter` implementation for the existing router proxy.
2. Rehearse the live cUSD+ proxy upgrade with
   `UpgradeRehearsalV5.fork.t.sol`, and compare storage layout before signing.
3. Execute one Safe multisend in the printed order: register the KMS sponsor
   on cUSD, set the existing cUSD+ proxy as cUSD's savings vault, upgrade and
   initialize cUSD+, upgrade the existing Stock Router proxy, then register
   that proxy through both cUSD+ `setSponsor(router, true)` and
   `setStockRouter(router)`.
4. Read back cUSD `owner`, `feeBps`, `savingsVault`, sponsor status and full
   backing; read back cUSD+ `CUSD`, `stockRouter`, router sponsor status,
   owner, supply, pPlus, oracle baseline and backing; read back the Stock
   Router implementation slot, owner, immutable wiring, `stockFeeBps == 30`,
   and permissionless `sellToUsdt` selector. Any mismatch aborts activation.
5. Redeploy `ConfioPayContract` with both cUSD+ and cUSD immutables. Verify all
   six constructor values using `manage.py deploy_pay_contract` before setting
   `BSC_PAY_CONTRACT_ADDRESS`/the matching ABI flag.
6. Redeploy the non-upgradeable `ConfioPayrollVault` with cUSD+ and cUSD. Its
   appended asset 2 is the active non-yield cUSD pool; asset 1 remains a
   legacy USDT pool only so old escrow can be drained/migrated. Verify
   `CUSD_PLUS()`, `CUSD()` and `owner()` before switching
   `BSC_PAYROLL_VAULT_ADDRESS`.
7. Redeploy `ConfioInviteEscrow` with cUSD+, cUSD, CONFIO, sponsor and Safe.
   Stop creating invitations in the predecessor first. Existing invitations
   remain claimable/reclaimable there until drained; new invitations use the
   replacement. Verify all five immutable/role reads before switching
   `BSC_INVITE_ESCROW_ADDRESS`.
8. Pause the predecessor `ConfioPresaleVault`, then snapshot `totalSold`,
   `totalClaimed`, the unassigned Algorand migration pool, and every BSC
   buyer's outstanding `purchased - claimed` allocation. Deploy the replacement
   with cUSD as `PAYMENT_TOKEN` and the exact four aggregate constructor values.
   Before switching `BSC_PRESALE_VAULT_ADDRESS`, execute `creditLegacy()` for
   every outstanding BSC buyer and prove that `legacyPool() == 0` and each
   imported `purchased(address)` equals the snapshot. Never infer these values
   from aggregate totals alone. Fund the replacement's outstanding CONFIO
   liability before claims are unlocked; keep the predecessor paused but
   claim-capable until its final reconciliation is recorded.
9. Configure server `CUSD_VAULT_ADDRESS`; compile the same proxy into the app
   as `BSC_CUSD_VAULT_ADDRESS`. Enable the fee feature flag for the coordinated
   production release, then run a $1
   entry, Guardarian checkout disclosure, internal cUSD↔cUSD+ round trip,
   fee-bearing exit, Pay, friend-send, Invite, Payroll, Presale, off-ramp and
   Emergency Exit canary all pass.
10. Enable the server/contract path first. Legacy builds remain operational and
   pay the 0.9% contract fee; for roughly the review window they can still
   display stale `Comisión de Confío — Gratis`. New builds disclose the exact
   contract preview and debit gross/send net on exits.

`StockRouter` remains the Ondo-eligible cUSD+/USDT trading path and must not
accept cUSD, but its existing proxy is part of this coordinated cutover. The
new implementation uses the vault's dedicated fee-free stock settlement so
app trades pay only 30 bps; its contract-only `sellToUsdt` exit is
permissionless and is never called by Confío's client or server.

Rollback before any new cUSD supply exists: disable the feature flag and Safe
upgrade cUSD+ back to the recorded implementation. After cUSD supply exists,
never detach the perimeter blindly. A global pause intentionally blocks both
conversion and raw-token transfers, including Emergency Exit fallbacks; Safe
must unpause or deploy a reviewed forward upgrade before holders can exit.
Diagnose first, then restore an audited exit path through governance.

## CusdPlusVault — deployed 2026-07-10, upgraded 2026-07-13 (v2) and 2026-07-20 (v4)

| Role | Address |
| --- | --- |
| **Vault (ERC1967 proxy)** | `0x3C29417eb4314155e63d4C7D4507852b87763Ed1` |
| Implementation (current, v4 — review-cycle hardened) | `0x1c12685ca9ceb8785171b3834BacDd5C881a4F5A` |
| Implementation (v3, ORPHAN — deployed, never attached) | `0x563B6FB5418101057809B457587e28A7aF8171E2` |
| Implementation (v2, superseded 07-20) | `0x578fd4d235acF608979b63BBB28bD2292E7e201e` |
| Implementation (v1, superseded 07-13) | `0xB0C2122047a69C8Ee336ce75fd61050a06630823` |
| Owner + treasury | `0xF29A418744E793973BF4eEc676F8a30B2793b623` (3-of-5 Safe) |
| Deployer | `0xf9f93Ba8ebf50515Ed2729Eb07657c8298cdfc9D` (KMS sponsor) |

Deploy txns (BscScan):
- impl v1: `0x44be3e14bd3d6886a929dff6664fa2901c300e817741c6930deaa9519f970a27`
- proxy:   `0x79326b3b7f124abe97b6d83cc7d5666dd1cce0c8f10a66a178726c74b7e1c58a`

Deployed via `manage.py deploy_cusd_plus_vault --broadcast --yes-mainnet`
(KMS-signed creation txns — no extractable deployer key). Cost ≈ 0.0032 BNB.

### UUPS upgrade 2026-07-13 — guard-gated resetOracleBaseline (commit `0a049edf`)

Closes the HIGH finding from the 2026-07-13 review: v1 let the owner call
`resetOracleBaseline()` on a healthy oracle, skipping holders' 85% of
pending sub-2% growth into collectable surplus. Executed at zero supply.

- impl v2 deploy: `0xdf8da12c04fb1f407db0856cc5564a21f5fc75621e36efc124569a06cd6bd3ec`
  (`manage.py deploy_cusd_plus_vault --impl-only --broadcast --yes-mainnet`)
- Safe `upgradeToAndCall(0x578f…201e, "")`, nonce 1, signers 1/3/5:
  `0xe9eeaf6f6b84f78e8d06fa0c8f1fdd2de2a5772e396394149579761cb05e5ff5`
- Post-upgrade verified live: impl slot = v2; owner/pPlus/supply/backing
  unchanged; `resetOracleBaseline()` from the Safe reverts
  `guard not tripped` (eth_call); non-owner still rejected.
- impl v2 source: Sourcify exact_match (creation + runtime) + BscScan
  verified, proxy re-linked to impl v2, 2026-07-13.

### UUPS upgrade 2026-07-20 — v4, the 8-round review-cycle build (commit `fbd3085f`)

Everything from the July external review cycle (ChatGPT + Claude + Codex),
executed at zero supply:
- raw-USDY paths owner-only, recipients hardcoded to the Safe (PP reps
  are a code invariant); holder exit = redeemToUsdt only
- tripped guard halts ALL value paths; evidence-tagged verdict pair
  (accept = 85/15 preserved / rebaseline = fault) with [min,max] TOCTOU
  pins + guardedOraclePrice forensics (slot 4)
- lockUpgrades REMOVED (Ondo-dependency foot-gun); deprecated
  upgradesLocked byte reserved at slot 2.1; layout pinned in CI
- zero/huge oracle-read defenses (Math.mulDiv guard math); value paths
  price at the guard-validated snapshot, never a re-read
- zero-address freeze blocked; zero-recipient redeemToUsdt blocked

Execution:
- fork rehearsal vs LIVE proxy state PASSED first
  (test/UpgradeRehearsal.fork.t.sol — state survival, removed surface,
  verdict gating, live-oracle accrual, PP gate)
- impl v4 deploy: `0x098d3756a335da23b091b12a3f8ab20142f199912ef782e5ad2fef1aa91f951e`
- Safe `upgradeToAndCall(0x1c12…4F5A, "")`, nonce 2, signers 1/3/5:
  `0x458f796bba1dc6f80feaab8f4ad949b9c61c863cc4f7b8645e82be72564183f7`
- post-upgrade verified live: impl slot = v4; owner/pPlus/baseline/
  supply/backing intact; guardedOraclePrice = 0; resetOracleBaseline /
  lockUpgrades / upgradesLocked selectors gone; verdicts revert
  "guard not tripped"; redeem onlyOwner; collectFees(0) rejected;
  accrue() simulates clean against the live oracle
- source: Sourcify exact_match (creation + runtime) + BscScan verified,
  proxy re-linked to v4, 2026-07-20

### On-chain wiring (immutables, verified live 2026-07-07 + fork rehearsal)

| Immutable | Address |
| --- | --- |
| USDY | `0x608593d17A2decBbc4399e4185bE4922F97eD32E` |
| USDT (BSC-USD, 18dp) | `0x55d398326f99059fF775485246999027B3197955` |
| Instant Manager | `0x9bA360087075A4Cef548eeD71Eed197bf4cFA4E2` |
| RWA price oracle | `0x1B508f3eF4a0c26fE9659eB1011BFb8E5e0c7782` (v6; was `0x8aaa843b848c2E3c83956Bc09aFBE4D9Dcf297b7`) |
| CONFIO_YIELD_SHARE_BPS | 1500 (15%) |

Post-deploy reads: `name()` = "Confio Dollar+", `symbol()` = "cUSD+",
`owner()` = Safe, `pPlus()` = 1e18 (genesis $1.00),
`backingRatioBps()` = 10000 (empty vault, fully backed).

### Status: WHITELISTED (2026-07-30) — ready for the $1 live E2E

Duende Limited fully approved for Ondo Global Markets 2026-07-30;
Subscription Form executed via Dropbox Sign; vault proxy registered via
app.ondo.finance/account/wallets and whitelisted within minutes.
On-chain proof: `IM.subscribe` eth_call as the vault no longer reverts
`UserNotRegistered()` — it proceeds to the USDT balance pull ("BEP20:
transfer amount exceeds balance" in simulation). Ondo GM keys
are split by scope: read key `prod/ondo-gm-read-key`, write key
`prod/ondo-gm-write-key` (since 2026-07-31; the older `prod/ondo-api-key`
and `prod/ondo-gm-api-key` were retired). Stored as SSM SecureStrings
`/confio/secrets/prod/ondo-gm-{read,write}-key` (eu-central-2), read via
`config.secrets.get_secret`.

### Remaining checklist

- [x] **Verified on BscScan + Sourcify** (exact_match, both impl + proxy)
      2026-07-10. Source is public and bytecode-matched on both explorers.
      Constructor args below (for reference / re-verification).
- [x] **UUPS upgrade to the guard-gated impl** (commit `0a049edf`) — DONE
      2026-07-13, impl v2 `0x578f…201e` (see upgrade record above).
- [x] BscScan verify impl v2 — DONE 2026-07-13 (Sourcify exact_match +
      BscScan source verified; proxy re-linked to impl v2 via
      verifyproxycontract). Etherscan v2 key lives in git-crypted `.env`
      as `ETHERSCAN_API_KEY`.
- [ ] **Storage-layout diff before EVERY upgrade**: `forge inspect
      CusdPlusVault storageLayout` vs the table below. Pinned in CI by
      `test_storageLayout_pinnedToLiveProxy` (raw vm.load asserts).

      Canonical layout (compiler-verified; contract-own vars start at
      slot 0 — OZ v5 parents are ERC-7201 namespaced):

      | Slot.Off | v2 (live 0xB0C2→0x578f lineage) | v4 candidate |
      | --- | --- | --- |
      | 0.0 | pPlus | pPlus |
      | 1.0 | lastOraclePrice | lastOraclePrice |
      | 2.0 | oracleGuardTripped | oracleGuardTripped |
      | 2.1 | upgradesLocked (false on-chain) | __deprecatedUpgradesLocked (reserved, never reuse) |
      | 3.0 | frozen (mapping base) | frozen (mapping base) |
      | 4.0 | — | guardedOraclePrice (appended) |

      New variables append at slot 5+, never between existing ones.
- [x] Send vault proxy address to Ondo — DONE; account approved and
      address whitelisted in the OndoIDRegistry 2026-07-30 (self-serve
      via the Ondo dashboard, confirmed on-chain by the IM probe).
- [ ] $1 live E2E (subscribeAndMint -> redeemToUsdt round trip) — vault
      needs ~1 USDT on BSC to run it
- [x] Router deploy (separate) once GM attestation ABI is wired — UUPS proxy
      deployed 2026-08-10 at `0x40c8e134BCAf44EEf9e7D184846F36c9862329c3`,
      proxy tx `0x6809c34e2483fa311ea60f0af183dc330a934dac0cfe1f531268f06706e9df8c`;
      implementation `0xb502b25eF3Bb431e869374a4e0df30daF8EC44B3`, tx
      `0x2f908d02b7cfed2d7891ce32751dd07a49c435982ff7bb11bf7c0bcb0c426046`.
      Both contracts passed BscScan/Etherscan verification 2026-08-10. The
      earlier non-upgradeable deployment at `0x57895513ad375B247d702D86DC545E8f880Cc8F6`
      was never activated and is superseded. Trading remains
      disabled pending Ondo address whitelisting, Safe sponsor registration,
      fork rehearsal, and a minimum-size canary.
- [x] ~~`lockUpgrades()` at the proven-stable milestone~~ — REMOVED from
      the contract 2026-07-20 (foot-gun: permanent Ondo oracle/IM
      dependency means a locked vault + Ondo migration = stranded funds;
      trust control is the timelocked Safe owner, not immutability)

### Verification constructor args (ABI-encoded, no 0x)

Impl `CusdPlusVault(address,address,address,address,uint256)`:
```
000000000000000000000000608593d17a2decbbc4399e4185be4922f97ed32e
00000000000000000000000055d398326f99059ff775485246999027b3197955
0000000000000000000000009ba360087075a4cef548eed71eed197bf4cfa4e2
0000000000000000000000008aaa843b848c2e3c83956bc09afbe4d9dcf297b7
00000000000000000000000000000000000000000000000000000000000005dc
```
Proxy `ERC1967Proxy(address,bytes)`: impl address +
`initialize(0xF29A…b623)` calldata — regenerate with
`scripts/print_verify_args.py` if needed.

## ConfioBatchDelegate — deployed 2026-07-30

The EIP-7702 sponsored-batch delegate (successor to gas dusting): every
user EOA designates this one shared contract via a 7702 authorization;
the KMS sponsor then executes user-signed batches (approve+subscribeAndMint,
redeemToUsdt) as type-4/type-2 transactions, paying all gas. Immutable,
ownerless, no constructor args — replace-by-redeploy like the router.

| Role | Address |
| --- | --- |
| **ConfioBatchDelegate** (v2, intent-bound) | `0xC06BD197b34a587026615C6AEd21301F5E99bc00` |
| ~~ConfioBatchDelegate v1~~ (no intentId, abandoned) | ~~`0xE9d9Ae4d97aE8128DF4501152540d7aA091b435C`~~ |
| Deployer | `0xf9f93Ba8ebf50515Ed2729Eb07657c8298cdfc9D` (KMS sponsor) |

**REDEPLOYED 2026-07-31 (migration audit P2 — intent binding):** the
`Execute` struct now carries a `bytes32 intentId` = keccak(kind:sourceId),
so the user's signature binds the flow purpose + the exact domain row (new
EXECUTE_TYPEHASH, three-way parity vector `0xf955b917…`). v2 at
`0xC06BD197b34a587026615C6AEd21301F5E99bc00`, creation tx
`0xc810100af1e6b2ef732a20748657018cbd1592a0b70d7a201accb39f773793c8`
(nonce 36), BscScan verified. **v1 signs the old struct and is abandoned;
already-shipped clients target v1, so `CUSD_PLUS_7702_ENABLED` is dark until
the intent-binding client ships.**

- Deployed via `manage.py deploy_batch_delegate --broadcast --yes-mainnet`
  (~719k gas ≈ 0.0007 BNB). Creation tx: (in deployer terminal output —
  fill in from BscScan contract page).
- On-chain runtime bytecode verified byte-equal to the forge artifact
  (solc 0.8.26, optimizer 200, cancun) post-deploy, 2026-07-30.
- BscScan source verified 2026-07-30 (`forge verify-contract`, "Pass -
  Verified"); Sourcify submitted same day.
- Server config: `CUSD_PLUS_BATCH_DELEGATE_ADDRESS` (this address),
  rollout gate `CUSD_PLUS_7702_ENABLED` (canary with
  `CUSD_PLUS_7702_MAX_PER_DAY=3`; `CUSD_PLUS_GAS_DUST_ENABLED` stays
  armed as the break-glass fallback). Policy/broadcast code:
  `cusd_plus/sponsor_7702.py`; audit ledger: SponsoredBatch (admin).

## ConfioPresaleVault — REDEPLOYED 2026-07-31 (audit)

> The 2026-07-30 deployment at `0x77e74deEed3A0f0e338EBd0A457dE3b3C0E95583`
> is **ABANDONED**. A Codex 5.6-Sol audit found three P1s in it: `claim()`
> left `migratedCredited` standing so `uncreditMigrated` could revoke
> tokens a buyer had PAID for; claims could become undercollateralized
> (unlock didn't prove backing, and post-unlock buys borrowed earlier
> buyers' collateral, so claim ORDER decided who got stranded); and
> `setClaimsUnlocked(bool)` let the Safe RE-LOCK claims — a freeze power
> `pause()` was deliberately denied. It was replaced while it still held
> **no funds, no assigned credits, and locked claims**, so nothing had to
> be migrated. Fixes in commit `9f9cdbf2`.

## ConfioPresaleVault — deployed 2026-07-31 (SUPERSEDED 2026-08-31)

> Paused by Safe nonce 15 and replaced by the cUSD-denominated vault
> `0x8c3A1fffcFfE1B07108486Be85C0dC42B4aC0358` in the 2026-08-31 fee-perimeter
> release above; its outstanding allocations were imported there. Kept as a
> historical record — not an official place to buy.

$CONFIO presale on curve "A" (0–4M @ $0.20→0.30, 4–24M @ $0.30→0.70,
24–74M @ $0.70→1.30; full sale $61M), USDT-denominated, sponsor-gated
buys, migratedPool credits for Algorand purchasers. Non-upgradeable —
the segment table has no setter.

| Role | Address |
| --- | --- |
| **ConfioPresaleVault** | `0x1a2dD9b49987DE86dC96fC86c715b62aaDFf095c` |
| Owner | `0xF29A418744E793973BF4eEc676F8a30B2793b623` (3-of-5 Safe) |
| Sponsor (gate) | `0xf9f93Ba8ebf50515Ed2729Eb07657c8298cdfc9D` (KMS) |
| Payment token | `0x55d398326f99059fF775485246999027B3197955` (USDT 18dp) |

- Creation tx: `0x5f30dea02a021cc4f3f72725badf19de606ab95c77fd50bf1429dcf3c1b43a3e`
  (KMS sponsor, nonce 23, ~2.31M gas ≈ 0.0023 BNB), deployed via
  `manage.py deploy_presale_vault --broadcast --yes-mainnet`. BscScan
  verified. Post-deploy reads: currentPrice 0.200443, totalSold =
  migratedPool = 17,713.85 CONFIO (re-seeded live from Algorand app
  3353218127), claimsUnlocked false.
- `initialSold` seeded LIVE from Algorand app 3353218127 `confio_sold`
  at broadcast: 17,713.85 CONFIO (17713850000 ×1e12). Post-deploy reads
  confirmed: currentPrice 0.200443 USDT, totalSold = migratedPool =
  17,713.85. Algorand sales after this moment are added via
  `expandMigratedPool()` at cutover.
- BscScan source verified 2026-07-30 (`forge verify-contract`, "Pass -
  Verified").
- Server config: `BSC_PRESALE_VAULT_ADDRESS` (.env.mainnet). Migration
  credits: `manage.py presale_migration_credits sync|batch|verify|status`
  (Safe executes the printed creditMigrated calldata). Claims stay closed
  until the CONFIO BEP-20 exists: `setConfioToken()` (one-shot) then
  `unlockClaims()` (one-way, and refuses unless every outstanding
  allocation is already funded), both Safe-only.

## ConfioToken ($CONFIO BEP-20) — deployed 2026-07-30

Fixed-supply BEP-20 home of $CONFIO after the Algorand→BSC migration.
Mirrors ASA 3351104258 (name "Confío", unit CONFIO, 1B total) at 18dp.
NO owner, NO minter, NO pause — the entire 1,000,000,000 CONFIO was
minted in the constructor to the Safe treasury; ERC20Permit + Burnable
are the only extensions.

| Role | Address |
| --- | --- |
| **ConfioToken (CONFIO)** | `0xd57BEc35857839DC33F6FaBE7356C6a19a8d72c1` |
| Treasury (full supply) | `0xF29A418744E793973BF4eEc676F8a30B2793b623` (3-of-5 Safe) |

- Creation tx: `0x178930be1412d14dcc721096765a744f50fef05ed02fe7a2f77e85509d5d2c95`
  (KMS sponsor, nonce 20, ~1.03M gas ≈ 0.001 BNB), deployed via
  `manage.py deploy_confio_token --broadcast --yes-mainnet`.
- Post-deploy reads: totalSupply = balanceOf(Safe) = 1,000,000,000 CONFIO.
- BscScan source verified 2026-07-30 (`forge verify-contract`, "Pass -
  Verified").
- Server config: `BSC_CONFIO_TOKEN_ADDRESS` (.env.mainnet).
- Pending Safe transactions to open presale claims:
  1. `ConfioPresaleVault.setConfioToken(0xd57BEc35857839DC33F6FaBE7356C6a19a8d72c1)`
     — calldata `0x76eba8ba000000000000000000000000d57bec35857839dc33f6fabe7356c6a19a8d72c1`
     to `0x77e74deEed3A0f0e338EBd0A457dE3b3C0E95583` (one-shot, verify first)
  2. `ConfioToken.transfer(0x77e74deEed3A0f0e338EBd0A457dE3b3C0E95583, amount ≥ totalSold)`
  3. `ConfioPresaleVault.unlockClaims()` when claims open — ONE-WAY, and
     it reverts unless the vault already holds `totalSold - totalClaimed`

### Token name display on BscScan (decision 2026-07-30)

BscScan HTML-escapes the accented on-chain name ("Conf&#237;o") as
anti-spoofing. DECIDED: keep `name() = "Confío"` on-chain (no redeploy);
fix presentation via the BscScan **token info update** instead. Process:
1. Log in at bscscan.com (account required) → token page → "Update Token
   Info" → ownership verification for
   `0xd57BEc35857839DC33F6FaBE7356C6a19a8d72c1`.
2. Ownership is proven by signing their nonce message with the DEPLOYER
   (KMS sponsor `0xf9f9…fc9D` — no wallet has this key):
   `manage.py bsc_sign_message "<exact message from the form>"`
   prints the EIP-191 signature to paste back (verified recovering
   correctly 2026-07-30).
3. Submit form: name "Confío", symbol CONFIO, logo (256px PNG from
   apps/src/assets/png/CONFIO.png), site https://confio.lat, socials.

## Phase 2 — ConfioPayContract + ConfioPayrollVault, deployed 2026-07-31

The cUSD phase-out's money-movement contracts. Both Safe-owned,
non-upgradeable, and both hold fee revenue IN the contract (Julian's
accounting rule, 07-31): balances read straight off-chain, no treasury
EOA exists to reconcile.

| Contract | Address |
| --- | --- |
| **ConfioPayContract** (v3, CONFIO in the allowlist) | `0x039Ebe91283c686F23F4C751600a39567967736D` |
| ~~ConfioPayContract v2~~ (superseded, 2-token allowlist) | ~~`0x71256d060Ba718ff758647Ab4CB91A113a09E93d`~~ |
| ~~ConfioPayContract v1~~ (STALE, permissionless) | ~~`0x1FAEFF796cd1a737FB8E1A660E84b80fd1702FCD`~~ |
| **ConfioPayrollVault** (v2, two-asset escrow) | `0x851cA801c3028D4C0e651d29803f8e35D86d7299` |
| ~~ConfioPayrollVault v1~~ (ABANDONED 2026-08-02, cUSD+ only) | ~~`0x664378b2668f320ce3573D0eD6DD154b8C8B3835`~~ |
| Owner (both) | `0xF29A418744E793973BF4eEc676F8a30B2793b623` (3-of-5 Safe) |
| cUSD+ vault | `0x3C29417eb4314155e63d4C7D4507852b87763Ed1` |

- **ConfioPayContract** — invoice payments. Payer's 7702 batch is
  `[token.approve(this, gross), pay(invoiceId, token, gross, merchant,
  deadline, authSig)]`; the CONTRACT computes the 0.9% ceiling fee
  (`feeFor`, wei-parity with the Algorand builder), pays the merchant net,
  and accrues fees per token.
  **REDEPLOYED 2026-07-31 (migration audit P1):** v1's replay guard traded
  griefing for an honest double-charge (two payers of one invoice both
  settled on distinct keys). v2 is SERVER-AUTHORIZED — the backend (the
  sponsor KMS key = `paymentSigner`) signs an EIP-712
  `Pay(invoiceId,payer,token,gross,merchant,deadline)`, and the guard is
  GLOBAL `invoiceDone[invoiceId]`: un-grief-able (no forge-able signature)
  AND exactly one settlement per invoice. Owner can rotate the signer
  (`setPaymentSigner`). Creation tx
  `0xc910369cea3736b6e5bac2bf644ee798277be928c42934db7d2e2feb812f51bc`
  (nonce 34, ~0.0014 BNB). BscScan verified ("Pass - Verified"). Post-deploy
  reads: `paymentSigner` = sponsor `0xf9f9…fc9D`, `owner` = Safe.
  **v1 `0x1FAEFF…` is abandoned — do not use.**
  **REDEPLOYED AGAIN 2026-08-01 → v3 `0x039Ebe91…736D` (ChargeScreen BSC
  migration):** the merchant charge menu became cUSD+ **and CONFIO**, and
  v2's allowlist was the immutable pair `{CUSD_PLUS, USDT}` — a CONFIO
  invoice reverted "token not allowed". v3 adds a third immutable `CONFIO`
  (`0xCcEb3F61…B3fa8`); USDT stays, since it is the PAYER's funding fallback
  (a raw-USDT holder, including anyone geo-ineligible to mint cUSD+, must
  still be able to pay), not a charge option. Nothing else changed; 22/22
  forge tests pass. Creation tx
  `0x3d8753c3f9fc5b56547872655875ee21814b7fb5e36109e7f89f0e0d0547f289`
  (nonce 46, ~0.0014 BNB). BscScan verified ("Pass - Verified").
  Post-deploy reads (now FATAL on mismatch, not merely printed): CUSD_PLUS,
  USDT, CONFIO, paymentSigner = sponsor `0xf9f9…fc9D`, owner = Safe — all
  OK. `BSC_PAY_CONTRACT_ADDRESS` updated in `.env.mainnet`.
  **v1 `0x1FAEFF…` and v2 `0x71256d06…` are abandoned — do not use.**

  **Before `BSC_PAY_ENABLED=True`** (Codex audit 2026-08-01, rounds 1-5 —
  all P1s closed, two P2s open): land a DB check constraint + outlier
  cleanup for the 24h invoice-lifetime ceiling (`Invoice.save()` bounds ORM
  writes, but `queryset.update()` / raw SQL / fixtures bypass it), and
  remove-or-track the non-invoice payment mode of
  `SubmitSponsoredPaymentMutation` (now requires `internal_id`, which no
  in-repo caller omits).
- **ConfioPayrollVault** — per-business cUSD+ share escrow with an
  on-chain delegate allowlist and EIP-712 delegate-signed payouts. The
  token's per-address freeze is honored through the escrow (audit P2:
  shares sit under THIS contract, so cUSD+ saw an unfrozen sender);
  `totalEscrowShares` makes the invariant `balance == Σescrow + fees`
  checkable, and `rescueSurplus` is bounded by it. `withdraw` is never
  pausable. Creation tx
  `0xe258a3eb257a54fbe1a043f1b31fb427646ccde03792aef8603378967dae2c1b`
  (nonce 25, ~0.0016 BNB). Verified.
- Config: `BSC_PAY_CONTRACT_ADDRESS`, `BSC_PAYROLL_VAULT_ADDRESS` in
  `.env.mainnet`. Flags `BSC_SEND_ENABLED` / `BSC_PAY_ENABLED` /
  `BSC_PAYROLL_ENABLED` all ship **False** — enable when bsc_address
  coverage is meaningful. Payroll `withdraw` ignores its flag by design.

### ConfioToken RE-ISSUE 2026-07-31 — ASCII name "Confio"

BscScan HTML-escapes non-ASCII token names; rather than live with
"Conf&#237;o" on every explorer surface, the token was re-issued with the
plain-ASCII on-chain name **"Confio"** (symbol CONFIO unchanged; the
accented "Confío" stays in UI/branding). Timing: zero holders beyond the
Safe, nothing wired (`setConfioToken` never executed) — the one cheap
moment for a metadata fix.

| Role | Address |
| --- | --- |
| **ConfioToken (CONFIO), CURRENT** | `0xCcEb3F6127FA9160a26A1B85857Ca4C9D56B3fa8` |
| Old token (SUPERSEDED, delisted + burned) | `0xd57BEc35857839DC33F6FaBE7356C6a19a8d72c1` |

- New creation tx: `0xac4a6e2b5cf40ed772b85dd74f83267066fbcc78b7db7ef9c990aa2413382abb`
  (KMS sponsor, ~1.03M gas). Post-deploy reads: name() = "Confio",
  totalSupply = balanceOf(Safe) = 1B. BscScan source verified 2026-07-31.
- Old token wind-down: BscScan ownership verification RELEASED (signed
  message 2026-07-31 via bsc_sign_message); Safe burns its full 1B —
  Safe tx to `0xd57BEc35857839DC33F6FaBE7356C6a19a8d72c1`, calldata
  `0x42966c680000000000000000000000000000000000000000033b2e3c9fd0803ce8000000`
  (`burn(1_000_000_000e18)` — drops totalSupply to 0, the clearest
  "dead token" signal an explorer can show).
- The pending claim-wiring Safe steps now use the NEW address:
  `presaleVault.setConfioToken(0xCcEb…3fa8)` — calldata
  `0x76eba8ba000000000000000000000000cceb3f6127fa9160a26a1b85857ca4c9d56b3fa8`.

## CusdPlusVault v5 — mint gate (LIVE 2026-07-31, Safe nonce 4)

Closes the open-mint gap: `subscribeAndMint` was permissionless on-chain,
so Ondo eligibility (§21(b)(F) continuing US-person representation) could
be bypassed by calling the vault directly, around Confío's phone + IP
checks. v5 requires `isSponsor[msg.sender] || isSponsor[tx.origin]` AND
`recipient == msg.sender || isSponsor[msg.sender]` (the second condition
came out of the Codex audit: `tx.origin` alone proves only that a sponsor
was somewhere above the call, not that it approved the recipient).

| Item | Value |
| --- | --- |
| **v5 implementation** | `0xAa9AFf7CD9B995DF7d54B1e646e2746a90DbF5a9` |
| Proxy (unchanged) | `0x3C29417eb4314155e63d4C7D4507852b87763Ed1` |
| Creation tx | `0xfc01a0fc914ae4c755e67f99924e0eec7a54e8ba1567acf8c55f46638469cbda` |

- Impl deployed via `manage.py deploy_cusd_plus_vault --impl-only
  --broadcast --yes-mainnet` (KMS nonce 27, ~0.0033 BNB). BscScan verified.
- **Proxy RE-LINKED on BscScan to v5** (`verifyproxycontract` +
  `checkproxyverification`, confirmed reading back
  `Implementation = 0xaa9aff7c…f5a9`). This is a SEPARATE step from
  verifying the implementation source: until it is done the explorer still
  resolves the proxy to the previous implementation, so "Read/Write as
  Proxy" shows the OLD ABI (no `isSponsor` / `setSponsor`). Do this after
  every UUPS upgrade.
- **The Safe transaction — ONE atomic tx:**
  - `to`: `0x3C29417eb4314155e63d4C7D4507852b87763Ed1`
  - `value`: `0`
  - `operation`: **CALL** (never DELEGATECALL)
  - `data`: `0x4f1ef286` … = `upgradeToAndCall(0xAa9AFf7C…F5a9,
    setSponsor(0xf9f93Ba8…fc9D, true))` — full bytes pinned in
    `test/SafeTxV5.fork.t.sol`, which REPLAYS those literal bytes against
    live state as the Safe and asserts the outcome.
- **Never use plain `upgradeTo`.** Without a sponsor seeded in the same
  transaction, minting is bricked until the Safe fixes it (exits are
  unaffected either way).
- Storage: `isSponsor` APPENDED at slot 5; slots 0–4 unchanged and pinned
  by `test_storageLayout_pinnedToLiveProxy`.
- **Future requirement:** when the standalone `contracts/ondo_stocks`
  `ConfioStockRouter` is deployed it MUST get
  both `setSponsor(router, true)` and `setStockRouter(router)`. Stock
  settlement then uses the dedicated fee-free cUSD+↔USDT surfaces, so the
  user pays exactly the router's fixed 30 bps instead of an additional
  90 bps conversion fee.
- **EXECUTED at Safe nonce 4** (signers 1/3/5 via
  `.kms-local/kms_evm_multisig/sign_safe_transaction.py --execute`; the
  script prompts `Type 'execute bsc' to submit:` — that exact phrase, or it
  signs and cancels without broadcasting).
- Post-execution VERIFIED live: impl slot = `0xaa9aff7c…f5a9`; Safe nonce 5;
  `isSponsor(KMS)` true / anyone else false; pPlus 1.001707…, lastOraclePrice
  1.141248…, supply 2.9849…, owner = Safe, unpaused, backing 10000 bps, guard
  untripped; a direct mint reverts `not sponsored`; `redeemToUsdt` reverts
  only on ERC20InsufficientBalance (i.e. the exit is NOT gated).
  `test/PostUpgradeV5.fork.t.sol` (5/5) exercises the DEPLOYED implementation
  against live state: production relayed mint works, unsponsored mint
  rejected, third-party recipient rejected, exit works with no sponsor.
- Trust model, stated honestly: this guarantees SPONSOR ROTATION CANNOT
  AFFECT EXITS. The owner Safe still can — `redeemToUsdt` is
  `whenNotPaused`, a frozen holder cannot burn, and UUPS could replace the
  logic. Those powers are deliberate (oracle/IM emergencies, Ondo
  dependency migration) and predate this gate.
- Old-token burn EXECUTED 2026-07-31: Safe nonce 3 (KMS owners 1/3/5,
  sponsor-submitted) — tx
  `0xa321f178f2c91d5807f5c56d0c12166f6b1ea8644430a5799660f2aca7fb6930`,
  block 113200348. Verified on-chain: OLD totalSupply = 0,
  OLD balanceOf(Safe) = 0; NEW balanceOf(Safe) = 1,000,000,000.
  (Etherscan.io "release verification" form for the old record rejects
  deployer signatures their own verify tool accepts — appears to compare
  against the token address itself; abandoned as cosmetic, support-ticket
  evidence pack = any signed release message + verifiedSignatures pass.)

## ConfioRewardVault — REDEPLOYED 2026-07-31 (DEX-locked signature-claim)

Rewards accrue OFF-CHAIN in the DB; nothing on-chain until a user claims,
and claims are LOCKED until the Safe opens them at DEX launch. Claim
authorization is a backend EIP-712 signature over the user's cumulative
earned CONFIO. **Supersedes the abandoned attestation-model vault
`0x1766A2Ac798dA2247E5Da6E410453D526FD2f6ab`** (empty, never funded — the
redesign scrapped on-chain per-reward attestation because CONFIO has no
liquidity before DEX; Julian 07-31).

| Item | Value |
| --- | --- |
| **ConfioRewardVault** | `0x812b8d86952123bED0a33E92a76211cbbACDe730` |
| CONFIO | `0xCcEb3F6127FA9160a26A1B85857Ca4C9D56B3fa8` |
| signer (backend hot key) | `0xf9f93Ba8ebf50515Ed2729Eb07657c8298cdfc9D` (KMS sponsor) |
| owner | `0xF29A418744E793973BF4eEc676F8a30B2793b623` (3-of-5 Safe) |

- Deployed via `manage.py deploy_reward_vault` (KMS nonce 31). BscScan
  verified. Live reads: claimsUnlocked false, signer/owner/CONFIO wired.
- Codex 5.6-Sol audit: no P1/P2; cumulative-claim double-spend argument
  verified. Trust model is explicit — a treasury-controlled pool, NOT
  trustless: the Safe can pause()+withdraw() and defund claims even after
  unlock; rewards are discretionary Safe obligations.
- **Before operational (in order):** (1) Safe funds a CONFIO tranche;
  (2) at DEX, Safe calls `unlockClaims()` (one-way); (3) build the KMS
  EIP-712 claim-SIGNER service (sign with SHORT deadlines — a corrected-down
  entitlement can't revoke an already-issued higher signature before its
  deadline) + the client `claim()` flow. Rewards accrue in the DB now
  (behind BSC_REWARD_ENABLED) regardless.
- Config: `BSC_REWARD_VAULT_ADDRESS`, `BSC_REWARD_ENABLED` (dark).

## ConfioVestingVault + ConfioInviteEscrow — deployed 2026-07-31

BSC mirrors of the Algorand vesting pool and invite_send (P2P deprecated,
not mirrored). Both Safe-owned, non-upgradeable, Codex-audited (vesting
clean at all severities; invite escrow had one P3 — invite-id squatting —
fixed by namespacing storage keccak256(inviter, inviteId)).

| Contract | Address |
| --- | --- |
| **ConfioVestingVault** | `0xb873e4dbFdf25EcB0F663CA9154F7384d780bE7A` |
| **ConfioInviteEscrow** | `0xeFF0Af29FcB8f010f3B1e58bd5bbA36AEad4D0d6` |
| CONFIO | `0xCcEb3F6127FA9160a26A1B85857Ca4C9D56B3fa8` |
| cUSD+ (escrow only) | `0x3C29417eb4314155e63d4C7D4507852b87763Ed1` |
| sponsor (escrow claims) | `0xf9f93Ba8ebf50515Ed2729Eb07657c8298cdfc9D` (KMS) |
| owner (both) | `0xF29A418744E793973BF4eEc676F8a30B2793b623` (3-of-5 Safe) |

- Vesting: linear per-grant (own start+duration → founder 36mo /
  co-builder 24mo / cultural 90d in one vault). Creation tx
  `0x1d1d295d…9252` (nonce 32). BscScan verified. Pending: fund CONFIO +
  `addGrant`/`startGrant` per beneficiary. **Migration note:** the
  founder/co-builder allocations are still vesting on ALGORAND (apps
  3359301443 / 3359297921) holding Algorand CONFIO; moving them to BSC is a
  token-migration decision (tokenomics §10 no-duplication).
- Invite escrow: cUSD+/CONFIO escrow for a not-yet-user; sponsor claims to
  the verified joining user, inviter reclaims after 7 days (never
  pausable). Creation tx `0x1b97c3e9…675d` (nonce 33). BscScan verified.
  Config `BSC_INVITE_ESCROW_ADDRESS` + `BSC_INVITE_ENABLED` (dark). Backend
  create/claim/reclaim flow + client are the next piece.

### ConfioPayrollVault v2 — two-asset escrow, deployed 2026-08-02

v1 escrowed cUSD+ SHARES only, which quietly made Nómina an
eligible-employers-only product. An Ondo-geo-blocked employer holds its
dollars as raw USDT and can never mint shares — the mint gate refuses it —
so `fundableBalance` read $0.00 and funding failed `insufficient_balance` on
money the business plainly owned. v1 already paid INELIGIBLE employees
(atomic `redeemToUsdt` inside `payout`); nothing handled an ineligible
EMPLOYER.

v2 escrows cUSD+ shares OR raw USDT, per business, never fungible between
them. `Payout` gained `asset` and renamed `netShares`/`feeShares` →
`netAmount`/`feeAmount`; the EIP-712 domain version moved `"1"` → `"2"`.

| Role | Address |
| --- | --- |
| **ConfioPayrollVault v2** | `0x851cA801c3028D4C0e651d29803f8e35D86d7299` |
| cUSD+ vault (constructor arg) | `0x3C29417eb4314155e63d4C7D4507852b87763Ed1` |
| USDT (read FROM the vault at construction, never passed in) | `0x55d398326f99059fF775485246999027B3197955` |
| Owner (3-of-5 Safe) | `0xF29A418744E793973BF4eEc676F8a30B2793b623` |
| Deployer | `0xf9f93Ba8ebf50515Ed2729Eb07657c8298cdfc9D` (KMS sponsor) |

- deploy tx: `0x81dbc3dc3ff31ad4f9b8f34a0e2a563ab325c200cb993a96b2ba0814769afe3a`
  (`manage.py deploy_payroll_vault --broadcast --yes-mainnet`, nonce 75,
  1,899,477 gas ≈ 0.0019 BNB)
- post-deploy verified live: CUSD_PLUS / USDT / owner wired as above,
  `paused = false`, all four counters (`totalEscrowShares`,
  `totalEscrowUsdt`, `accruedFeeShares`, `accruedFeeUsdt`) at zero, and
  `PAYOUT_TYPEHASH` equal to the v2 type string the server signs against.

Codex audit 2026-08-02 (2 P1 + 2 P2, all fixed before deploy):
- [P1] one server-side pool selector could not express "both pools hold
  money" — the caller now names the pool explicitly; `funding_token()`
  demoted to a default and to pinning a run at creation.
- [P1] the top-up screen validated withdrawals against the SUM of both
  pools and treated `insufficient_escrow` as licence to drain the Algorand
  vault instead. Per-pool validation; that fall-through is gone.
- [P2] `_decode_settled_amount` decoded the v1 `PaidOut` layout. Fixing it
  surfaced an older bug: `signer` was never indexed, so v1's decoder was
  off by one for its whole life and recorded the nominal wage instead of
  actual `usdtOut` for every redeemed payout.
- [P2] a frozen business could still `deposit()` into escrow it could not
  exit. Deposits are now freeze-gated like withdraw and payout.

**v1 is ABANDONED, not migrated** (Julian, 08-02). It held 0.000381 cUSD+ of
business escrow and 0.019581 of accrued fees — roughly two cents, not worth
a dual-vault code path. Note this is a *cutover*, not an upgrade: v2 starts
with EMPTY `isDelegate` mappings, so **every business must re-activate
payroll before it can pay anyone**. Items left `PREPARED` across the cutover
answer `payout_not_prepared`; the client re-prepares them.

## ConfioHeartbeat — deployed 2026-10-05 (Salida de emergencia trigger)

| | |
|---|---|
| Proxy (bundle THIS) | `0xAE49E3AD57531974CD2AEc2633b03770fF4a20FF` |
| Implementation | `0x91D9F13869aa8072E3890Bf4A5351eEA1eC86dc0` |
| Owner | Safe `0xF29A418744E793973BF4eEc676F8a30B2793b623` |
| Beater | `0xf9f93Ba8ebf50515Ed2729Eb07657c8298cdfc9D` (KMS sponsor) |
| silenceRequired | 1209600 s (14 days), bounds [1 day, 365 days] |
| Deployer | KMS sponsor, nonces 769–770 |

- Deployed via `manage.py deploy_confio_heartbeat --broadcast --yes-mainnet`;
  proxy created with its `initialize` calldata in the same transaction.
  Implementation tx `0xe0731f4b68667c97b8dbd30a0f56c1d9e3b8c6a831cc0cae460794ac2343d972`,
  proxy tx `0xaa0c1f71a6cbd15ba53a4eac286166c0b1a4e71b5f646aaa7694167011dcda8b`.
- Verified on chain after deploy: owner/beater/silence as above, `isSilent()`
  false, `assertSilent()` reverts `ConfioAlive(opensAt)`, ERC-1967 slot →
  implementation.
- Wired: app `BUNDLED_HEARTBEAT.address` (emergencyExit/heartbeat.ts), server
  `CONFIO_HEARTBEAT_ADDRESS` (.env.mainnet), GitHub repo variable for the
  watchdog. Design: docs/plans/salida-de-emergencia-design.md § Phase 3.

## ConfioMarketEscrow (Comprar) — deployed 2026-10-23

| | |
|---|---|
| Proxy (use THIS) | `0x2DFDC1fB809322c12f54beFE8CC98E0d103a99Fd` |
| Implementation | `0x0b618364936FA39aB325255e732831006895D4Fc` |
| Owner | Safe `0xF29A418744E793973BF4eEc676F8a30B2793b623` |
| orderSigner / arbiter | `0xf9f93Ba8ebf50515Ed2729Eb07657c8298cdfc9D` (KMS sponsor) |
| Windows | ship 259200 s (3d), release 345600 s (4d), dispute timeout 2592000 s (30d) |
| Deployer | KMS sponsor, nonces 928–929 |

- `manage.py deploy_confio_market_escrow --broadcast --yes-mainnet` on prod; proxy created
  with its `initialize` calldata in the same tx. Implementation tx
  `0xc73de29c1f5ef36c3300efa53ef77987ba3e8161846f399e1ffffc2ac0bd7abc`, proxy tx
  `0xd9477be5d999f9a14fbb5645d106b6705b99352342b80d71dc7363245adff0a3`.
- Verified independently after deploy (public RPC): owner/signer/arbiter/windows as above,
  not paused, ERC-1967 slot → implementation, cUSD `tokenLimits` = 0/0 (not yet accepted).
- Wired: server `CONFIO_MARKET_ESCROW_ADDRESS` (.env.mainnet).
- cUSD enabled with **no caps** (Julian 2026-10-23): Safe nonce 20,
  `setTokenLimits(0x6101cC37…543F, uint128.max, uint128.max)`, signed by KMS owners 1/3/5,
  executed by the sponsor in block 129236353, tx
  `0x1cfe4789b8fe5438a64d164cadf1fb0674eda963414c69c11f68f0d64cd5bf33`. SafeTxHash
  `0x64eb0d93…5e088`. Verified: Safe nonce 21, limits = uint128.max/uint128.max, prod
  `escrow.token_limits()` reads the same. Tightening later = another Safe tx (no release).
