# Futuros for agents: the canary (founder, by hand, a few dollars)

Answers the six UNVERIFIED points of `futuros-agent-account.md` §7 with the real contracts
(`contracts/hyper_account`), before anything is deployed for members. The founder runs every step with their own
signer (`--ledger` or `--account <keystore>`); no key is ever on disk in the repo, and the helper
(`scripts/ops/futuros_canary.py`) signs nothing: it reads state, checks Relay quotes with the contracts' own
rules, and prints the exact `cast` commands. Cost: about US$15 of USDT on BSC, two round-trip fees (Relay about
0.55%, Hyperliquid's one-time US$1 activation, trading fees) and some HYPE for gas (under US$1).

Notation: `OWNER` = the founder's wallet (the same key on HyperEVM and BSC), `HOME` = the founder's own BSC
address that receives the money back (for the canary the owner's wallet itself is fine: no Cuenta inteligente is
involved, no cUSD fee is charged), `ACCOUNT` = the ConfioHyperAccount deployed in step 2. Run the helper from the
repo root with `myvenv/bin/python`.

## 0. HYPE for gas
On Hyperliquid (app or API), buy about 0.05 HYPE on spot and transfer it to HyperEVM (the app's "Transfer to EVM"),
to `OWNER`. It pays HyperEVM gas for every step and step 6's `fundCoreGas`.

## 1. Large blocks for the deploy
The two deploy transactions need about 6.5M and 5.9M gas; HyperEVM's small blocks hold 3M (measured 2026-11-28),
so the owner's address must use the large blocks (30M, about one a minute):

    myvenv/bin/python scripts/ops/futuros_canary.py big-blocks prepare > typed.json
    cast wallet sign --data --from-file typed.json --ledger
    myvenv/bin/python scripts/ops/futuros_canary.py big-blocks submit <NONCE> <SIGNATURE>

(`prepare` prints the nonce on stderr.) After step 2, the same with `--off` brings the address back to small
blocks, so the later steps confirm in seconds.

## 2. Deploy the factory and the account
    cd contracts/hyper_account
    forge script script/Canary.s.sol --sig "deploy(address,address)" <HOME> <OWNER> \
      --rpc-url https://rpc.hyperliquid.xyz/evm --broadcast --sender <OWNER> --ledger

It refuses unless the signer is OWNER, and logs `factory`, `account` (= ACCOUNT) and `INIT_CODE_HASH`. Write them
down; a member deployment uses a new factory, never this one. On large blocks forge may time out waiting for a
receipt and report a failure while the transactions still land: check the explorer (or `state <ACCOUNT>`) before
running it again. Then:

    myvenv/bin/python scripts/ops/futuros_canary.py state <ACCOUNT>

and check `account.owner` is OWNER and `account.home` is HOME before any money is sent. (`quote-open`, `open`
and `sweep` refuse an ACCOUNT whose owner is not the one given.)

## 3. Fund it through Relay (point 1 and point 5's first half)
Relay's /quote/v3 needs the API key. The expected way: the script reads SSM
`/confio/secrets/prod/relay-api-key` itself (run with `AWS_PROFILE` set), so the key is never typed. A
`RELAY_API_KEY` already in the environment (e.g. put there by a secrets tool) is used instead.

    myvenv/bin/python scripts/ops/futuros_canary.py quote-open <ACCOUNT> 15 --payer <OWNER>

It fetches Relay's quote (BSC USDT → HyperCore USDC, recipient ACCOUNT), checks it like ConfioFuturosSpender and
prints two `cast send` commands (approve, `depositErc20`) for the owner's BSC wallet. Run them, then:

    myvenv/bin/python scripts/ops/futuros_canary.py state <ACCOUNT>

Answers:
- **Point 1:** `core_user_exists` true, the money credited to a contract address. Note the activation charge.
- **Where Relay credits:** `perp.account_value_usd` (expected) or `spot.usdc`. If it lands on spot, every open
  reverts `NoMoney`: stop and report (the contract would need a spot→perp step).
- **Point 2:** `position.leverage` and `is_isolated` before any trade (an empty address read 20, cross).

## 4. Open (points 2 and 3)
    myvenv/bin/python scripts/ops/futuros_canary.py open <ACCOUNT> <OWNER> --asset 0 --usd 11

It prints a marketable IOC (1% through the mark, about US$11 of BTC) as the owner's direct call. Send it, then run
`state` every few seconds and note: when the position appears (**point 3: CoreWriter's real delay**), the
leverage and margin mode it took (**point 2**), and `margin_used_usd`. Note the gas used (**point 6**).

## 5. Close
    myvenv/bin/python scripts/ops/futuros_canary.py close <ACCOUNT> <OWNER> --asset 0

A reduce-only IOC for the whole position. `state` should show `ntl_pos_usd` 0 and `closing` true.

## 6. Bring the money to HyperEVM (point 4)
    myvenv/bin/python scripts/ops/futuros_canary.py sweep <ACCOUNT> <OWNER>

It prints the owner's own sweep (valid in every case: after the close, after an IOC that did not fill, money that
landed on spot, or to stop before trading) and, if the account has no HYPE on HyperCore, the `fundCoreGas` call.
It prints two sweeps with their own nonces: run the first (perp → spot), check `state` (`spot.usdc`), run the
second (spot → HyperEVM), check
`hyperevm_usdc`. **Point 4:** whether the second step needs the Core HYPE (try one sweep before `fundCoreGas` to
see), its cost and delay. If `hyperevm_usdc` stays 0 while `spot.usdc` drops, stop and report.

## 7. Send it home (point 5)
    myvenv/bin/python scripts/ops/futuros_canary.py quote-return <ACCOUNT>

It fetches Relay's quote (HyperEVM USDC → BSC USDT to HOME), checks it like `sendHome` and prints the full
calldata. Send it (anyone may), then watch HOME on BSC: **point 5** is the USDT arriving (and, if Relay ever
refunds, the USDC back on ACCOUNT). `state` should then show `traded` false: the round trip ended.

## 8. Report
For each point: what happened, the transaction hashes, gas used (**point 6**: open, close, each sweep, sendHome,
fundCoreGas, the account deploy) and the delays. Add it to `futuros-agent-account.md` §7 as verified (or not),
and only then decide the member deployment (a new factory, the BSC spender with that factory's `INIT_CODE_HASH`,
the Safe allowlist, the relayer, the terms clause).

## If something goes wrong
- The money is the founder's and only the founder's key can act on it: every step above can be repeated.
- Money landed on spot, or the IOC did not fill, or you want out before trading: step 6 (`sweep`, as the owner),
  then step 7.
- A position that will not close: `close` again with a wider price (edit the printed price), or let it be.
- Money on HyperCore that will not move to HyperEVM: it is still the account's; report, nothing is lost.
- The contract has no other way out than `sendHome` to HOME: that is the design. Test with what you are ready to
  leave there if a step fails.
