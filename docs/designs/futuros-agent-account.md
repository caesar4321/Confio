# Futuros for agents: a Cuenta inteligente trading account on Hyperliquid — draft 2026-11-27

Status: DRAFT for the founder. The contracts are written and tested, not deployed (section 8b); the Futuros
order path on the server is not built; the API keys, the
read API and spot orders are (section 9, "Built 2026-11-27" and "Changed 2026-11-28"). Sections marked UNVERIFIED were checked against documents and
read-only quotes only, never with money.

A member who trades Futuros asked for an API to run a trading bot with Confío as the account. This is the first
concrete case of the direction the founder named on 2026-11-27: Cuenta inteligente as the account an AI or a bot
operates, inside limits the owner signed. This document covers Futuros (Hyperliquid perps). Spot (stocks, Oro y
Bitcoin) already has its hands-off path in account v2 (`relayTrade` under a Trade rule,
`docs/designs/hands-off-account.md`) and needs only an API over it; that is out of scope here.

## 1. Decisions (founder, 2026-11-27)

- It is a Cuenta inteligente benefit. Not offered from the personal wallet.
- The 0.9% perimeter fee is charged on every trade, each way: on each open (money leaves the owner's dollar) and
  on each return (money enters it). Same rule as today's Futuros (`docs/designs/hyperliquid-perps.md`, and the
  2026-10-28 decision against a balance that stays on Hyperliquid between trades).
- No builder fee, no fee per API call. The whitepaper says "no separate trading or builder fee".
- Confío holds no key that can trade. Every order is an instruction signed by a key the owner controls (their
  bot's, or their own); a contract checks the signature and places the order itself. Confío's relayer only
  carries the instruction and pays gas.
- The Hyperliquid-side contract is created the first time the owner sets up Futuros for agents, not with the
  Cuenta inteligente.

## 2. Why the personal Futuros account cannot do it

Today a member's Hyperliquid account is their personal wallet address, and the app signs every action on the
device. An API wallet ("agent", `approveAgent`) can place and cancel orders and set leverage for that account, but
it cannot move money out: `withdraw3`, `usdSend`, `sendAsset` to another address and `approveAgent` itself are
owner-signed only. So with the personal account the return to BSC always needs the owner's signature. And an
agent key cannot be scoped: whoever holds it may place any trade.

A contract on HyperEVM has neither limit. Its address is also a HyperCore account, and through the CoreWriter
system contract (`0x3333…3333`) it acts on that account by its own code: place and cancel orders (actions 1, 10,
11), move between perp and spot (7), send assets (6, 13). Read precompiles (from `0x…0800`) let it see its own
positions and balances. So both the orders and the way home can be code, with the rules and the destination fixed.

## 3. Shape

One small contract per owner on HyperEVM (chain 999), `ConfioHyperAccount`, created by a factory at the owner's
first Futuros-for-agents setup: `owner` = the owner's personal address, `home` = the owner's Cuenta inteligente
address on BSC. Both immutable. Its address is its own (it need not equal the BSC account's: a contract's address
comes from its factory, salt and code, not from a key); the factory keeps the mapping owner → account, and the
BSC spender is told it.

Setup, once, with Face:
1. BSC: the owner signs a Card rule "Futuros" on the account (cap per period), payee = `ConfioFuturosSpender`.
2. HyperEVM: the factory deploys the owner's `ConfioHyperAccount`. The owner registers one or more instruction
   keys in it (the bot's public address), each with its own limits: markets, maximum leverage, maximum margin per
   trade. Gas (HYPE) is paid by Confío's relayer; the owner never holds HYPE.

Open (0.9%):
1. The bot signs an instruction (EIP-712: account, market, side, size, limit price, margin, nonce, deadline) and
   sends it to Confío's API.
2. `ConfioFuturosSpender` calls the account's `cardPull` for exactly that margin: the normal exit, 0.9%, counted
   against the signed cap. In the same transaction all of it goes to Relay's BSC depository for an order whose
   output recipient is the owner's `ConfioHyperAccount` on HyperCore.
3. Relay credits USDC to that HyperCore account. The relayer calls `ConfioHyperAccount.open(instruction, sig)`: the
   contract checks the signature against a registered key, the key's limits, the nonce and the deadline, that it
   holds no position and no leftover money from an earlier trade, and sends the order through CoreWriter.

Close and return (0.9%):
1. The bot signs a close instruction; `close(instruction, sig)` sends a reduce-only order through CoreWriter.
2. Once flat, anyone may call `returnHome(order, signature)`: perp to spot, HyperCore to the contract's own
   HyperEVM address, then a Relay deposit for an order the contract itself verified (section 4).
3. USDT lands on the owner's Cuenta inteligente on BSC. The relayer calls the existing `convertUsdt`: the normal
   entry, 0.9%, recipient fixed to the account.

Closed money is never reused: `open` refuses while money from an earlier trade is still in the account, so every
open is a fresh pull. The fee per trade is the contract's rule, not the server's promise.

The owner is always a valid signer of every instruction (from the app), so a dead bot never traps a position.

## 4. The return destination is enforced on chain

Relay's `deposit(depositor, token, amount, orderId)` carries no recipient: the recipient is inside the order the
id is a hash of. So `ConfioHyperAccount.returnHome` takes the full order and checks, before depositing:

- `orderId` is the EIP-712 struct hash of the order (the same hash `cusd_plus/perps_relay.py::order_id` computes);
- the order is signed by a pinned Relay solver (today `0xf70d…dbef`, the same key the app and server pin);
- the order has one output payment: chain BNB, currency BSC USDT, recipient == `home`, minimum amount within a
  bound of the amount sent;
- every refund recipient is this contract or `home`.

Anything else reverts. Alternatives if on-chain order verification proves too heavy to audit: Across and deBridge
both list HyperEVM and BSC and take the recipient as a call argument. CCTP does not serve BSC.

The owner has an escape that needs no Confío server: `owner` may call the same exits directly (cancel orders,
close, bring everything to HyperEVM, send home), and nothing else.

## 5. What a stolen key can do

| Key | Worst case |
|---|---|
| The bot's instruction key (the owner's) | Trades inside that key's limits with money it can make the account pull: bounded by the owner's cap (up to twice the cap around a period boundary, as for purchases). Never a withdrawal. The owner removes the key. |
| Spender operator key (BSC, Confío) | Pulls up to the cap toward the fixed Relay depository for the owner's own `ConfioHyperAccount` (recipient bound from the factory's registry or by verifying the order). The money then sits in the owner's contract, where only a signed instruction or the way home can touch it. |
| HyperEVM relayer key (Confío) | Delivers or withholds instructions; calls `returnHome`. Cannot open, close or redirect. Withholding is answered by the owner's escape. |
| Safe | Allowlists spenders and pauses cards, as today. The factory and accounts on HyperEVM are not upgradeable. |

Confío holds no key that can place a trade.

## 6. Limits of placing orders from a contract

- No leverage or margin-mode action in CoreWriter. Leverage is expressed by the order's size against the margin
  pulled, up to the account's default leverage; the account holds only that trade's money, so the loss is bounded
  like isolated margin. Markets that require isolated mode may be unavailable. UNVERIFIED.
- No trigger orders (TP/SL) in CoreWriter: stops are the bot's job. Liquidation by the venue bounds the loss.
- Orders sent through CoreWriter are delayed a few seconds by the venue. Fine for positions held for hours.
- The assistant cannot trade Futuros hands-off for the owner under this design: every order needs the owner's or
  their bot's signature. If that is wanted later, it is a server-held instruction key with its own limits in the
  contract, a separate decision.

## 7. What was checked on 2026-11-27

- Relay quote, BSC USDT to HyperCore USDC with recipient different from the sender: returned, about 0.22% on 100.
- Relay quote, HyperEVM USDC to BSC USDT with a different recipient: returned, about 0.33% on 100; the same
  depository address and `deposit` selector as on BSC; order data carries the output recipient and refund
  recipients, with the order id and a solver signature.
- CoreWriter action table (Hyperliquid docs): 1 limit order (ALO/GTC/IOC, reduce-only), 6 spot send, 7 USD class
  transfer, 9 add API wallet, 10/11 cancel, 13 send asset; no leverage, no trigger orders. Read precompiles for
  perp positions and balances.
- Circle docs: USDC leaves HyperCore to the same address on HyperEVM; USDC enters HyperCore through Circle's
  CoreDepositWallet, not the system address. CCTP serves every domain except BSC.
- Account v2: `cardPull` (Card rule, allowlisted spender, 0.9% exit, cap) and `convertUsdt` (relayer, whole USDT
  balance, 0.9% entry, recipient the account) exist as described.

UNVERIFIED, needs a mainnet canary with a few dollars before any design freeze (runbook: `futuros-canary.md`):
1. A contract address is credited and can trade on HyperCore like any account (activation fee, first deposit).
2. A contract account's default leverage and margin mode, per market; which markets refuse it.
3. A CoreWriter order's real delay and how the contract learns it filled (read precompiles).
4. HyperCore to HyperEVM USDC from a contract (action 13 or 6 to the system address), cost and delay.
5. Relay fills a HyperEVM order deposited by a contract, and refunds one that is not filled.
6. HYPE gas per open, close and return.

## 8. What changes elsewhere

- Spec decision 7 (`docs/designs/cuenta-inteligente-spec.md`): "Futures/perps are excluded from the account" is
  FINAL today. Here the position is held by a contract whose only way out is the account. Open questions for the
  amendment: an open position at expiry of the paid period, at a missed payment and during a beneficiary claim
  (close and return, or leave it until the owner acts).
- Terms: the member still signs every operation with a key of their own; the clause needs to say that key may be
  one they gave their bot, and that its trades are theirs.
- Two Futuros paths: the personal one (device-signed, unchanged) and this one. `PerpPosition` and the reconciler
  need the account as the wallet and facts read from HyperEVM as well as HyperCore.
- Costs: bridge about 0.55% per round trip (as today), venue fees, the one-time Hyperliquid activation, HYPE gas.
  At US$100 margin the perimeter fee is US$1.78 per round trip, unchanged.
- Android only, as Futuros is today.

## 8b. Contracts written 2026-11-28 (not deployed; canary first)

`contracts/hyper_account/` (HyperEVM, solc 0.8.28, Hyperliquid's hyper-evm-lib vendored at a pinned commit, its
HyperCore simulator for the tests) and `contracts/smart_account/ConfioFuturosSpender.sol` (BSC).

- `RelayOrder.sol`: Relay's order hashStruct and the solver's eth_sign, checked on chain; it reproduces the
  `orderId` of real recorded quotes both ways (`test/fixtures`).
- `ConfioHyperAccountFactory`: CREATE2 per (owner, home), init code without arguments (read back through
  `parameters()`), so the account's address is `keccak(0xff, factory, keccak(owner, home), INIT_CODE_HASH)`.
  Solver, HyperEVM depository and USDC fixed at the factory's deployment.
- `ConfioHyperAccount`: instructions EIP-712 (`ConfioHyperAccount` v1, chain 999, the account) signed by the owner
  or a granted key: `Open` (IOC only), `Close` (reduce-only, any TIF, direction from the live position), `Cancel`,
  `Sweep`, `Grant`/`Revoke` (owner only). A key's limits: markets (default perp dex only), max leverage, max money;
  its order price within 10% of the mark, notional priced at the higher of limit and mark (a sell's limit is only a
  floor). One open per round trip: after an open, the next needs the money home first; an IOC that did not fill
  may be retried after 300 s if nothing moved. The round trip ends when only dust (under US$0.50) is left anywhere.
  `sweep` (perp to spot to HyperEVM) is open to anyone only once a trade certainly happened (a close sent, or the
  money changed after the open settled). `sendHome` deposits to Relay for an order checked term by term: home is
  the only payee, refunds only here or home and at least one, no calls, no fees, the pinned solver, at most 3% under
  the amount and 1.5% under Relay's own expectation, each order once. The owner's own transaction needs no
  signature (the escape), but needs HYPE for gas: without HYPE the owner depends on Confío's relayer.
- `ConfioFuturosSpender`: `pullToHyper(account, rule, usdtOut, order, solverSig, firstDeposit)`: the account's
  `cardPull` (0.9% exit, cap) then Relay's BSC depository for an order paying only the owner's own Hyper account
  (computed, never told), refunds only to the account or that Hyper account, at most 3% under (US$1.20 more only
  when the operator flags the first deposit), each order once.

Audit (Claude reviewer, 4 rounds to clean). Round 1 found and fixed: a key's short past its leverage through a low limit, a stranger's
sweep racing an open or ending its retry, dust locking every later open, an empty refund list, order-id reuse, a
wide-slippage return quote, the activation allowance on every pull, stray HYPE (`receive` removed).

Known and accepted (documented, not fixed in code):
- Relay's `extraData` (an address in real quotes) and refund minimums/deadlines are signed by the solver but not
  interpreted: their meaning is Relay's.
- Money sent to the Hyper account from outside (a stranger, the owner's own Hyperliquid account) can fund an open
  without a pull; no cUSD exit is skipped by it, since that money never was cUSD. Only a fall of the money (a fill,
  a loss, a liquidation) ends an unfilled open's retry; a rise (a donation, a second pull) never does.
- A tiny fill that ends without close() (a liquidation or ADL) at a net change under US$0.50 looks like an unfilled
  IOC and re-arms the retry: a losing or forced trade, bounded by the dust.
- A filled position the venue itself closes at a gain (auto-deleveraging, a delisted market's settlement) leaves
  the account flat with more money and no close sent: a second open on that pull is then allowed. Neither the bot
  nor the owner can cause it; the key's limits still bound it.
- A compromised operator key can pull up to the cap while a round trip is in progress (each such pull costs the
  owner the fees without a trade); the cap bounds it.
- Inheritance: after a claim the old Hyper account still answers only the old owner and their keys (section 8 open
  point: what happens to an open position at a claim).
- Deploy: the spender's `HYPER_INIT_CODE_HASH` and `HYPER_FACTORY` must be read from the deployed HyperEVM factory
  (`INIT_CODE_HASH()`), never recomputed elsewhere; a mismatch pays an address no factory can deploy. Canary one
  small deposit first. Account deployment may need HyperEVM's large blocks.

Canary (section 7) still decides: that a contract trades on HyperCore; its default leverage and margin mode
(unified or portfolio margin would change the flat and empty checks); where Relay credits (perp, as for the
personal path; if spot, opens would fail with NoMoney); whether USDC HyperCore to HyperEVM needs Core HYPE
(`fundCoreGas`); CoreWriter's real delay (OPEN_SETTLE 300 s assumes seconds); HYPE gas per step.

## 8c. Drafts for the founder's word: spec amendment and terms clause (not applied)

Spec decision 7 (`cuenta-inteligente-spec.md`) is FINAL and says futures/perps are excluded from the account. The
proposed amendment, unchanged otherwise:

> Futures/perps are excluded from the account itself. Futuros for agents (futuros-agent-account.md) is not inside
> the account: the position is held by the member's own ConfioHyperAccount on HyperEVM, whose money comes only from
> a Card rule the owner signed (cardPull, the 0.9% exit, the cap) and goes back only to the account (the 0.9%
> entry). Confío holds no key that can trade, close or move it.
> - At the end of the paid period, at a missed payment and during a beneficiary claim: new opens stop by
>   themselves (cardPull needs an active, current account); an open position stays until the owner or their bot
>   closes it, and its money then goes home. Confío cannot close it (no key can).
> - After a claim the old Hyper account answers only the old owner and their keys (§8b): the heir cannot close an
>   open position there. Accepted: Futuros for agents is for active traders; the claim notice says so.
> - The expiry return and "Mover todo" do not move it (as locked presale today).

Terms clause (Spanish, for the next Terms version; wording to approve):

> **Futuros con tu propio bot.** Si conectas un bot a tu Cuenta inteligente, el bot opera futuros con tu dinero
> dentro de los límites que tú firmas: el límite del período, los mercados, el apalancamiento y el monto por
> operación. La clave del bot es tuya: Confío no la conoce ni la guarda, y no puede abrir, cerrar ni mover tus
> posiciones. Las operaciones de tu bot son tuyas, con sus ganancias y sus pérdidas, incluida la liquidación.
> Cada operación paga la comisión de 0,9% al salir de tus dólares y al volver, además de los costos de la red y
> del puente. Puedes revocar la clave cuando quieras; revocarla no cierra una posición abierta.

## 8d. Server written 2026-11-29 (`futuros_agent/`, not deployed)

- `hyperevm.py`: Confío's HyperEVM relayer, two KMS keys (`HYPEREVM_RELAYER_*` on small blocks, `HYPEREVM_DEPLOYER_*`
  on large blocks for `factory.create`), durable `HyperEvmTx` written before broadcast, its own nonce lock per role,
  simulation with the call's value, large-block gas price for the deployer, an ops alert after 15 minutes unmined.
- `FuturosRound`: pulling → bridging → funded → opening → open/unfilled → closing → flat → sweeping → returning →
  done (or failed / attention). Every step and every API write takes the round's lock and moves by compare-and-set;
  quotes are recorded in the same transaction as the transaction that carries them. A total loss or a remainder
  under US$0.50 ends the round trip on chain (`endRoundTrip`) after two empty reads a minute apart. `attention`
  alerts ops; a signed Sweep (the bot's, or the owner's from the app) or the admin "Resume" moves it on.
- Every check the contracts make is made first, so nothing that would be refused on chain costs a pull: the bot's
  signature (v 27/28, low s) by the API key for this account, the key granted on chain for this market, the on-chain
  nonce, leverage priced at the mark, the price within 10%, the card cap, money left from an earlier round trip.
- Revoking or replacing the API key fails a pull not yet sent and holds an Open not yet relayed.
- API: `POST https://api.confio.lat/agent/v1/futuros/orders` (`open` with `margin_usd` and the signed Open; `close`; `sweep` with one to
  three signed Sweeps), `GET …/futuros/orders[/<id>]`.
- App (GraphQL): `futurosAgentSetup`; `prepareFuturosAgentGrant` / `submitFuturosAgentGrant` (Face);
  `prepareFuturosAgentRevoke(key)` / `submitFuturosAgentRevoke`; `prepareFuturosAgentOwnerAction(close|sweep)` /
  `submitFuturosAgentOwnerAction` (the owner's way out without the bot). The Card rule uses the existing
  `prepareSmartAccountCardRule` with the Futuros spender. The app screen is not built.
- Settings (all empty = off): `HYPEREVM_RPC_URLS`, `HYPEREVM_RELAYER_KMS_KEY_ALIAS` / `_ADDRESS`,
  `HYPEREVM_DEPLOYER_KMS_KEY_ALIAS` / `_ADDRESS`, `HYPEREVM_MAX_GAS_PRICE_WEI`, `HYPER_ACCOUNT_FACTORY_ADDRESS`,
  `FUTUROS_SPENDER_ADDRESS`, `FUTUROS_CORE_GAS_WEI`; beat `futuros_agent.reconcile` every 30 s.
- Audited by an independent Claude reviewer until clean (4 rounds).

## 9. API surface (first cut)

Authenticated by a key bound to the owner (the person), usable while their Cuenta inteligente period is
paid. Since 2026-11-28 (founder) the key IS the bot's own signing key: the bot generates a secp256k1 key pair
and keeps the private half; the owner registers its public address in Perfil with Face, and can replace it (the
old one stops at once) or revoke it. Every request is signed by it (EIP-712), so the same key that reads
positions signs every order, and later every Futuros instruction the contract checks on chain. Confío stores
only the address: a leak of Confío's database, logs or a URL lets nobody read or trade. (The first cut, a
bearer `cfa_…` key Confío sealed and showed again, was never deployed.)

`GET` markets, prices, positions, history (also as a file); `POST` signed instructions: open, close, cancel.

Traceability (founder, 2026-11-27): every API call and every trade it causes is recorded and attributable:
the API key id, the instruction key that signed, the instruction itself and its signature, the request time and
IP, and the resulting chain transactions (pull, bridge order, HyperCore order ids, return). Trades from the API
are marked as such in the member's history and in admin, and ops can list them per key and per owner. On chain
the contract emits an event per instruction (key, nonce, hash) so the server record and the chain can be matched.

Who gets what (founder, 2026-11-27):
- API keys: Cuenta inteligente subscribers only. The whole API sits behind the key.
- History download as a file, in the app: anyone who trades Futuros, no key needed.
- The server builds and deploys first; the Perfil screen ships in the next app release.

Eligibility per product, never one gate for the API (founder, 2026-11-27). Every API call runs the same server
check the app's flow for that product runs, so the API can never reach more than the app does:
- Ondo stocks: the issuer's lists (`cusd_plus/eligibility.py`, `ONDO_BLOCKED`, request-aware checks) plus
  Confío's buy-only overlay. (cUSD+ is no API product; it shows only as a holding in positions.)
- Oro y Bitcoin: its own list (`_crypto_blocked_countries`).
- Futuros: sanctioned countries in code plus `PERPS_BLOCKED_COUNTRIES` (US, CA, GB, BE today).
  In the app both are Android only; through the API the app's platform rule does not apply (the platform
  headers are dropped before the check). The owner's country and the caller's IP decide, as in the app.
A key whose owner can use none of the products still reads positions and history.

Platform (founder, 2026-11-27): the API itself has no platform rule; a key works the same whoever calls it, so an
owner who uses Confío on iOS can trade through the API. Keys are obtained by a person who passed KYC, in their personal
context (no business keys), in the Android app's Perfil only: never in the iOS app, and no member login on the website, which only promotes the API.
So no web sign-in, no Drive scope or app token in a browser, no new script-injection surface. An owner who uses
Confío only on iOS with Apple sign-in cannot get a key until they sign in on Android (open).

History export for the personal Futuros account does not depend on any of this and can ship first.

Built 2026-11-27 (server, `agent_api/`; the Android Perfil screen ships in the next release):
- Keys: `agentApiKey` (status, never the key), `createAgentApiKey`, `revealAgentApiKey`, `rotateAgentApiKey`
  (each spends a fresh full Confío Face check of its own purpose, `agent_api_key`: it never approves a send,
  and a send's check never shows a key), `revokeAgentApiKey` (asks nothing, any platform). Personal JWT
  context only; Android on a Face build only; KYC passed and a paid Cuenta inteligente period. One live key per
  person; sealed with `AGENT_API_SECRET_KEY` (a Fernet key of its own; unset = refused). Every operation is an
  `AgentApiKeyEvent`, refusals too (one per person, operation and reason per minute, and at most 200 a day per
  person). Deleting the account
  revokes its key. A refusal or failure after the Face check gives the check back (same transaction).
  Changing `AGENT_API_SECRET_KEY` ends every key (Perfil says so before any Face; the owner rotates).
- Read API, `Authorization: Bearer cfa_…`, under `https://api.confio.lat/agent/v1/` (its own host, `settings.API_HOST`; the app's host serves none of it): `account`, `markets`, `prices`, `positions`,
  `history` (CSV or JSON, the app file's rows). The key stops working while the subscription is not paid, the
  account is banned, inactive or deleted, or the KYC no longer stands (a document found borrowed; an expired one
  still stands). App platform headers are dropped before each product's own check; the caller's
  IP still counts, as in the app (a bot on a server in a blocked country is refused that product). Calls are
  `AgentApiRequest` rows (kept `AGENT_API_REQUEST_RETENTION_DAYS`, 365 by default, never under 30); floods are
  bounded and not all written (a failing address's bad keys are not written at all, except a revoked key's
  use or a guess at a real key's prefix; repeated 429s, a revoked key, or a lapsed or banned owner's key, past
  once a minute,
  keyless calls past 30 a minute per address or 120 a minute in all; a wrong secret on a real key's
  prefix is recorded once a minute on its own). Rows naming no key are kept 30 days, except calls that claim a real key's prefix (guesses at,
  or URL leaks of, a key: the full retention); kept key events lose their
  address at the retention age. A key sent in the URL is refused (400 `key_in_url`, rotate it). An owner's data is never answered
  when its row could not be written (500 `unavailable`).
  Each Face-gated operation names the check it spends (`faceSessionId`, the sessionId startFaceCheck gave the
  device), so a stolen session cannot race the owner for their own check.
  60 calls a minute per key, refused calls included; markets are cached 10 s per product (5 s after a
  failure or with a dex's prices missing), rebuilt by one request at a time (the others get the last good copy, up to 120 s
  old, with its `built_at`; 503 only without one), and Futuros market rebuilds are charged to the same Hyperliquid
  budget dex by dex (dexes past it come back without prices); `positions` is cached 15 s per person (5 s when part
  of it could not be read; it reads Hyperliquid from Confío's one server address), `history` 30 s per person and product.
  All owners together spend at most 300 Hyperliquid weight a minute on positions through the API (of the
  server address's 1200; account reads, plus market-context reads not already in the shared 15 s cache) and read holdings for at most 240
  addresses a minute, each owner at most 100 weight and 8 addresses of that; past any: `null`. (A shared cache
  entry lapsing between charge and read goes uncharged, at most once per dex per 15 s.) The identity-review hold does not apply to keys (they move no money);
  bans do.
  An address Confío's security middleware blocks gets that middleware's plain 403, not the API's JSON
  error (and no request row). Docs without a key at `GET https://api.confio.lat/agent/v1/`.
- Deploy: `AGENT_API_SECRET_KEY` — ONE Fernet key, generated once and set identically on every host and process
  serving GraphQL or the agent API (it seals and checks every key) — must be set first, else every key operation
  answers `unavailable`. The app starts the Face check with `startFaceCheck(purpose: "agent_api_key")`.
- Superseded on 2026-11-28 (next item): the bearer key, `AGENT_API_SECRET_KEY`, reveal and `key_in_url`.

Changed 2026-11-28 (founder: "implement that key", spot orders, "full 0.9% entry and exit every time"):
- The key is the bot's public address. `registerAgentApiKey(address, signature, signedAt, faceSessionId)`,
  `replaceAgentApiKey(…the same)`, `revokeAgentApiKey`; `agentApiKey` returns the address. The signature is
  the bot's proof that it holds the key: EIP-712 `RegisterAgentKey{owner: the person's personal Confío wallet,
  signedAt}`, within 10 minutes (an address is public; without the proof anyone could register someone else's
  bot to their own account). Mixed case must be a correct EIP-55 checksum; the person's own Confío wallet
  addresses are refused; one live key per person and per address. Nothing to set at deploy: `AGENT_API_SECRET_KEY` is gone.
- Every request: `Authorization: Confio-Agent address=0x…,timestamp=<unix s>,signature=0x…`, an EIP-712
  signature (domain `Confio Agent API` v1, chainId = the network's, 56 mainnet / 97 testnet, so a testnet
  signature is never good on mainnet; `AgentRequest{method, path, query, timestamp, bodyHash}`,
  bodyHash = keccak256 of the exact body). Within 30 s of the server's clock. No replay cache: every write is
  idempotent by a signed id (an order's `client_order_id`), so a copied request repeats, never adds; a copy of
  a refused order is refused again for 70 s (by its digest), even once the reason cleared. Any new write
  endpoint must keep that. Bodies up to 8 KB. Bad signatures and unknown keys are 401 `invalid_api_key`;
  a forgery naming a real key's address is recorded against the address (`claimed_address`), never against
  its owner.
- Spot orders, `POST https://api.confio.lat/agent/v1/orders` (stocks, BTCB, XAUT), `GET /orders`, `GET /orders/<id>`: the
  signed body is the order (the owner's bot's signature per order, as section 1 asks). It becomes a
  `SmartRelayTrade` with `source='api'` (nonce `api:<client_order_id>`, idempotent) and runs the hands-off chat
  path: the account's own Trade rule bounds it on chain (weekly cap with buys and sells, 60 s between trades,
  swaps within the feed band), the server re-checks route and calldata. No chat cards or notes: a cap, no
  rule, no dollars or a v1 account end the order with its code; the owner gets the push for every executed
  trade ("Lo pidió tu bot con tu clave de API."), never the "no lo pediste" security alert. Sells only from the
  Cuenta inteligente. At most 5 unfinished API orders per person (counted again under the person's row lock). Each order is an `AgentApiOrder` (key, the
  signed request's id, the trade).
- Fees: every API order pays cUSD's conversion fee in full, 0.9%: a buy as the dollars leave cUSD+ (exit), a
  sell as they come back (entry). `relay_trades.full_fee_refusal` reads the fee cap from the exact router call
  and cUSD's live `feeBps()` (read fresh, not the 60 s cache) and sends nothing unless both are 90 and the stock fee policy is the perimeter one
  (never the legacy router's 0.30%); unreadable fails closed (`fee_not_full` / `fee_unreadable`). Both routers
  bind the cap to cUSD's live rate on chain, the one rate cUSD charges anyone, so the order pays exactly 0.9%.
  Residual: the routers check rate <= cap, so a rate the Safe lowered in the seconds between that read and
  inclusion would be charged; only the Safe can do that. Exact equality on chain would need a router change.
  Chat trades are not held to this check.
- Not built: Futuros orders (section 10: contracts, canary, audit).

## 10. Order of work

1. History export (personal Futuros), no contracts.
2. Canary of section 7's six points with founder money, by hand.
3. Contracts: `ConfioHyperAccount` + factory (HyperEVM), `ConfioFuturosSpender` (BSC); audit until clean.
4. Server: relayer on HyperEVM, reconciler, API keys, API.
5. Spec amendment and terms clause; app: setup with Face, cap, instruction keys.

## Sources

- Hyperliquid docs: Exchange endpoint; Nonces and API wallets; Interacting with HyperCore (CoreWriter).
- Circle docs: Withdraw USDC from HyperCore to HyperEVM; CCTP supported chains and domains.
- Relay `POST /quote/v2`, read-only quotes with placeholder addresses, 2026-11-27.
