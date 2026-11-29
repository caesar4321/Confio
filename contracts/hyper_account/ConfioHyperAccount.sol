// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import {EIP712} from "@openzeppelin/contracts/utils/cryptography/EIP712.sol";
import {ReentrancyGuardTransient} from "@openzeppelin/contracts/utils/ReentrancyGuardTransient.sol";
import {CoreWriterLib} from "@hyper-evm-lib/src/CoreWriterLib.sol";
import {PrecompileLib} from "@hyper-evm-lib/src/PrecompileLib.sol";
import {HLConstants} from "@hyper-evm-lib/src/common/HLConstants.sol";
import {RelayOrder} from "./RelayOrder.sol";

interface IHyperAccountParameters {
    function parameters() external view returns (address owner, address home);
    function SOLVER() external view returns (address);
    function DEPOSITORY() external view returns (address);
    function USDC() external view returns (address);
}

interface IRelayDepository {
    function depositErc20(address depositor, address token, uint256 amount, bytes32 id) external;
}

/// One member's Futuros-for-agents account on HyperEVM
/// (docs/designs/futuros-agent-account.md §3–§6). Its address is also a
/// HyperCore account; through CoreWriter it trades that account's perps by
/// its own code, so the rules and the way home are fixed here:
///
/// - `owner` is the member's personal wallet; `home` is their Cuenta
///   inteligente on BSC. Both immutable; nothing is upgradeable or ownable
///   by Confío.
/// - Orders are instructions signed (EIP-712, this contract's domain) by the
///   owner or by an instruction key the owner granted (their bot), within
///   that key's limits: markets, maximum leverage against the money here,
///   maximum money. Confío's relayer only carries them and pays gas.
/// - One open per round trip (the founder's rule, 2026-11-28: the full 0.9%
///   on entry and on exit, every time). Money arrives from a fresh Card pull
///   on BSC (0.9% exit there); after a trade it must go home (0.9% entry
///   there) before the next open. An IOC open that did not fill (flat, the
///   money untouched, past OPEN_SETTLE) may be tried again.
/// - Home is the only way out: Relay deposits whose order this contract
///   verifies (recipient `home`, refunds only here or to `home`, no calls,
///   no fees, signed by the pinned solver). The owner can always close,
///   cancel, sweep and send home without any Confío server.
contract ConfioHyperAccount is EIP712, ReentrancyGuardTransient {
    using SafeERC20 for IERC20;

    // ── Relay's protocol names and currencies (recorded quotes, 2026-11-28) ──
    string constant HYPEREVM = "hyperevm";
    string constant BNB = "bnb";
    address constant BSC_USDT = 0x55d398326f99059fF775485246999027B3197955;
    /// A return pays at least this much of what it sends (USDC 6 → USDT 18 decimals).
    uint256 public constant MAX_RETURN_SLIPPAGE_BPS = 300;
    uint256 constant BPS = 10_000;

    /// Default perp dex only (assets below the spot range; HIP-3 dexes are
    /// another dex whose positions the flat check would not see).
    uint32 constant SPOT_ASSET_BASE = 10_000;
    uint32 constant MAX_KEY_LEVERAGE = 50;
    /// CoreWriter orders run a few seconds late; past this an IOC open that
    /// left everything as it was certainly did not fill (generous: a retry
    /// stacked on a still-pending IOC would be a second trade on one pull).
    uint64 public constant OPEN_SETTLE = 300;
    uint8 constant TIF_IOC = 3;
    /// Spot USDC (8 decimals) moves to HyperEVM USDC (6 decimals) in steps of
    /// one HyperEVM unit (100 spot wei).
    uint64 constant EVM_WEI_STEP = 100;
    /// What is left after a round trip below this (USD, 6 decimals) counts as
    /// empty: dust (a rounding, a refund, a stranger's donation) never locks
    /// the account out of its next open; it rides along with the next pull.
    uint256 public constant DUST_USD6 = 0.5e6;
    /// A key's order price stays within this of the mark, both ways.
    uint256 public constant MAX_PRICE_DEVIATION_BPS = 1_000;
    /// A return's guaranteed minimum stays within this of what Relay expects.
    /// Relay's default return quotes guarantee 2% under what they expect (recorded 2026-11-28).
    uint256 public constant MAX_QUOTE_SPREAD_BPS = 250;

    address public immutable owner;
    address public immutable home;
    address public immutable factory;
    address public immutable solver;
    address public immutable depository;
    IERC20 public immutable usdc;

    struct Key {
        bool live;
        uint32 maxLeverage;
        /// The most money (perp USD, 6 decimals) the key may trade with.
        uint64 maxMargin;
        uint64 epoch;
    }

    mapping(address => Key) public keys;
    /// key → asset → the key epoch it is allowed in (0 = never).
    mapping(address => mapping(uint32 => uint64)) public allowedIn;
    mapping(address => mapping(uint256 => bool)) public nonceUsed;

    /// Relay orders already deposited for (each order is paid once).
    mapping(bytes32 => bool) public orderUsed;

    /// The round trip: an open happened and the money has not gone home.
    bool public traded;
    /// A close was sent in this round trip.
    bool public closing;
    uint64 public openedAt;
    int64 public valueAtOpen;

    bytes32 constant OPEN_TYPEHASH = keccak256(
        "Open(uint32 asset,bool isBuy,uint64 limitPx,uint64 sz,uint128 cloid,uint256 nonce,uint64 deadline)"
    );
    bytes32 constant CLOSE_TYPEHASH = keccak256(
        "Close(uint32 asset,uint64 limitPx,uint64 sz,uint8 tif,uint128 cloid,uint256 nonce,uint64 deadline)"
    );
    bytes32 constant CANCEL_TYPEHASH = keccak256("Cancel(uint32 asset,uint128 cloid,uint256 nonce,uint64 deadline)");
    bytes32 constant SWEEP_TYPEHASH = keccak256("Sweep(uint256 nonce,uint64 deadline)");
    bytes32 constant GRANT_TYPEHASH = keccak256(
        "Grant(address key,uint32 maxLeverage,uint64 maxMargin,uint32[] assets,uint256 nonce,uint64 deadline)"
    );
    bytes32 constant REVOKE_TYPEHASH = keccak256("Revoke(address key,uint256 nonce,uint64 deadline)");

    struct Open {
        uint32 asset;
        bool isBuy;
        uint64 limitPx;
        uint64 sz;
        uint128 cloid;
        uint256 nonce;
        uint64 deadline;
    }

    struct Close {
        uint32 asset;
        uint64 limitPx;
        uint64 sz;
        uint8 tif;
        uint128 cloid;
        uint256 nonce;
        uint64 deadline;
    }

    struct Cancel {
        uint32 asset;
        uint128 cloid;
        uint256 nonce;
        uint64 deadline;
    }

    struct Grant {
        address key;
        uint32 maxLeverage;
        uint64 maxMargin;
        uint32[] assets;
        uint256 nonce;
        uint64 deadline;
    }

    event KeyGranted(address indexed key, uint32 maxLeverage, uint64 maxMargin, uint32[] assets, uint64 epoch);
    event KeyRevoked(address indexed key);
    event Opened(
        address indexed signer, uint256 nonce, uint32 asset, bool isBuy, uint64 limitPx, uint64 sz, uint128 cloid,
        int64 accountValue
    );
    event CloseSent(address indexed signer, uint256 nonce, uint32 asset, bool isBuy, uint64 limitPx, uint64 sz,
        uint8 tif, uint128 cloid);
    event CancelSent(address indexed signer, uint256 nonce, uint32 asset, uint128 cloid);
    event Swept(uint64 perpToSpot, uint64 spotToEvm);
    event SentHome(bytes32 indexed orderId, uint256 amount, uint256 minimumOut);
    event RoundTripEnded();
    event CoreGasFunded(uint256 amount);

    error Expired();
    error NonceUsed();
    error BadSignature();
    error NotAllowed();
    error BadAsset();
    error BadOrder();
    error AlreadyTraded();
    error NotFlat();
    error NoMoney();
    error OverLimit();
    error NoPosition();
    error BadReturn();
    error NotOwner();

    constructor() EIP712("ConfioHyperAccount", "1") {
        IHyperAccountParameters f = IHyperAccountParameters(msg.sender);
        (address owner_, address home_) = f.parameters();
        if (owner_ == address(0) || home_ == address(0)) revert NotAllowed();
        owner = owner_;
        home = home_;
        factory = msg.sender;
        solver = f.SOLVER();
        depository = f.DEPOSITORY();
        usdc = IERC20(f.USDC());
    }

    // ═════════════════════════ Keys (the owner) ═════════════════════════

    /// The owner grants (or re-grants, replacing the old limits) an
    /// instruction key: signed by the owner, carried by anyone, or called by
    /// the owner directly.
    function grantKey(Grant calldata g, bytes calldata signature) external {
        if (g.key == address(0) || g.key == owner || g.maxLeverage == 0 || g.maxLeverage > MAX_KEY_LEVERAGE
            || g.maxMargin == 0 || g.assets.length == 0) {
            revert NotAllowed();
        }
        bytes32 digest = _hashTypedDataV4(
            keccak256(
                abi.encode(
                    GRANT_TYPEHASH, g.key, g.maxLeverage, g.maxMargin, keccak256(abi.encodePacked(g.assets)), g.nonce,
                    g.deadline
                )
            )
        );
        _ownerOnly(digest, g.nonce, g.deadline, signature);
        Key storage k = keys[g.key];
        uint64 epoch = k.epoch + 1;
        keys[g.key] = Key({live: true, maxLeverage: g.maxLeverage, maxMargin: g.maxMargin, epoch: epoch});
        for (uint256 i; i < g.assets.length; ++i) {
            if (g.assets[i] >= SPOT_ASSET_BASE) revert BadAsset();
            allowedIn[g.key][g.assets[i]] = epoch;
        }
        emit KeyGranted(g.key, g.maxLeverage, g.maxMargin, g.assets, epoch);
    }

    function revokeKey(address key, uint256 nonce, uint64 deadline, bytes calldata signature) external {
        bytes32 digest = _hashTypedDataV4(keccak256(abi.encode(REVOKE_TYPEHASH, key, nonce, deadline)));
        _ownerOnly(digest, nonce, deadline, signature);
        keys[key].live = false;
        emit KeyRevoked(key);
    }

    // ═════════════════════════ Trading ══════════════════════════════════

    /// Open a position with the money that is here (a fresh pull): IOC
    /// only, never while a position or an earlier trade's money is here.
    function open(Open calldata o, address signer, bytes calldata signature) external nonReentrant {
        bytes32 digest = _hashTypedDataV4(
            keccak256(
                abi.encode(OPEN_TYPEHASH, o.asset, o.isBuy, o.limitPx, o.sz, o.cloid, o.nonce, o.deadline)
            )
        );
        _authorize(signer, digest, o.nonce, o.deadline, signature);
        if (!canTrade(signer, o.asset)) revert BadAsset();
        if (o.limitPx == 0 || o.sz == 0) revert BadOrder();
        PrecompileLib.AccountMarginSummary memory m = PrecompileLib.accountMarginSummary(0, address(this));
        if (m.ntlPos != 0) revert NotFlat();
        // Never on dust alone: a trade needs a pull (and its 0.9%).
        if (m.accountValue <= int64(int256(DUST_USD6))) revert NoMoney();
        if (traded) {
            // A retry only of an open that certainly did not fill: settled,
            // no close sent, and the money as it was (a stranger's dust
            // donation does not count as a change).
            if (closing || block.timestamp < uint256(openedAt) + OPEN_SETTLE || _moved(m.accountValue)) {
                revert AlreadyTraded();
            }
        }
        if (signer != owner) {
            Key storage k = keys[signer];
            uint256 value = uint64(m.accountValue); // > 0 (checked above)
            if (value > k.maxMargin) revert OverLimit();
            // The mark in the order's units (1e8 × USD). A sell's limit is only
            // a floor (it fills at the bid), so notional is priced at the
            // higher of the two, and the limit stays near the mark.
            uint256 mark = PrecompileLib.normalizedMarkPx(o.asset) * 100;
            if (mark == 0) revert BadOrder();
            uint256 lowest = mark * (BPS - MAX_PRICE_DEVIATION_BPS) / BPS;
            uint256 highest = mark * (BPS + MAX_PRICE_DEVIATION_BPS) / BPS;
            if (o.limitPx < lowest || o.limitPx > highest) revert BadOrder();
            uint256 px = o.limitPx > mark ? o.limitPx : mark;
            // Notional in USD (6 decimals): px and sz are 1e8 × the human value.
            if (px * o.sz > value * k.maxLeverage * 1e10) revert OverLimit();
        }
        traded = true;
        openedAt = uint64(block.timestamp);
        valueAtOpen = m.accountValue;
        CoreWriterLib.placeLimitOrder(o.asset, o.isBuy, o.limitPx, o.sz, false, TIF_IOC, o.cloid);
        emit Opened(signer, o.nonce, o.asset, o.isBuy, o.limitPx, o.sz, o.cloid, m.accountValue);
    }

    /// A reduce-only order against the position on `asset`, in any time in
    /// force (a resting take-profit included); never one that opens.
    function close(Close calldata c, address signer, bytes calldata signature) external nonReentrant {
        bytes32 digest = _hashTypedDataV4(
            keccak256(abi.encode(CLOSE_TYPEHASH, c.asset, c.limitPx, c.sz, c.tif, c.cloid, c.nonce, c.deadline))
        );
        _authorize(signer, digest, c.nonce, c.deadline, signature);
        if (!canTrade(signer, c.asset)) revert BadAsset();
        if (c.limitPx == 0 || c.sz == 0 || c.tif == 0 || c.tif > TIF_IOC) revert BadOrder();
        int64 szi = PrecompileLib.position(address(this), c.asset).szi;
        if (szi == 0) revert NoPosition();
        bool isBuy = szi < 0;
        closing = true;
        CoreWriterLib.placeLimitOrder(c.asset, isBuy, c.limitPx, c.sz, true, c.tif, c.cloid);
        emit CloseSent(signer, c.nonce, c.asset, isBuy, c.limitPx, c.sz, c.tif, c.cloid);
    }

    function cancel(Cancel calldata x, address signer, bytes calldata signature) external nonReentrant {
        bytes32 digest =
            _hashTypedDataV4(keccak256(abi.encode(CANCEL_TYPEHASH, x.asset, x.cloid, x.nonce, x.deadline)));
        _authorize(signer, digest, x.nonce, x.deadline, signature);
        if (!canTrade(signer, x.asset)) revert BadAsset();
        CoreWriterLib.cancelOrderByCloid(x.asset, x.cloid);
        emit CancelSent(signer, x.nonce, x.asset, x.cloid);
    }

    // ═════════════════════════ The way home ═════════════════════════════

    /// Bring the money from HyperCore to this contract on HyperEVM: perp to
    /// spot, then spot to HyperEVM (each runs on what HyperCore shows now;
    /// call again once the first has landed). Anyone, once a trade certainly
    /// happened in this round trip (a close was sent, or the money changed
    /// after the open settled) and it is flat; otherwise only the owner or a
    /// key (a signed Sweep, or the owner directly): nobody else can sweep
    /// the money from under an open still in flight, nor end the retry of
    /// an IOC that did not fill.
    function sweep(address signer, uint256 nonce, uint64 deadline, bytes calldata signature) external nonReentrant {
        PrecompileLib.AccountMarginSummary memory m = PrecompileLib.accountMarginSummary(0, address(this));
        bool done = traded && (closing
            || (block.timestamp >= uint256(openedAt) + OPEN_SETTLE && _moved(m.accountValue)));
        if (!done) {
            bytes32 digest = _hashTypedDataV4(keccak256(abi.encode(SWEEP_TYPEHASH, nonce, deadline)));
            _authorizeAny(signer, digest, nonce, deadline, signature);
        }
        if (m.ntlPos != 0) revert NotFlat();
        uint64 perp = PrecompileLib.withdrawable(address(this));
        if (perp > 0) CoreWriterLib.transferUsdClass(perp, false);
        uint64 spot = PrecompileLib.spotBalance(address(this), HLConstants.USDC_TOKEN_INDEX).total;
        spot -= spot % EVM_WEI_STEP;
        if (spot > 0) CoreWriterLib.bridgeToEvm(HLConstants.USDC_TOKEN_INDEX, spot, false);
        emit Swept(perp, spot);
    }

    /// HyperCore charges HYPE for moving a non-HYPE token to HyperEVM: anyone
    /// may fund it (Confío's relayer does; the owner never holds HYPE).
    function fundCoreGas() external payable {
        CoreWriterLib.bridgeToCore(HLConstants.hypeTokenIndex(), msg.value);
        emit CoreGasFunded(msg.value);
    }

    /// Send every USDC here to `home` through a Relay deposit whose order
    /// this contract checks term by term. Anyone may call it.
    function sendHome(RelayOrder.Order calldata order, bytes calldata solverSignature) external nonReentrant {
        uint256 balance = usdc.balanceOf(address(this));
        if (balance == 0) revert NoMoney();
        bytes32 orderId = RelayOrder.id(order);
        if (orderUsed[orderId]) revert BadReturn();
        orderUsed[orderId] = true;
        if (!RelayOrder.signedBy(orderId, solverSignature, solver) || order.solver != solver) revert BadReturn();
        if (!RelayOrder.same(order.version, "v1") || order.inputs.length != 1 || order.fees.length != 0) {
            revert BadReturn();
        }
        RelayOrder.InputPayment calldata pay = order.inputs[0].payment;
        // All of it, give or take dust (a stranger's 1-unit donation cannot block the return; the dust stays).
        uint256 amount = pay.amount;
        if (!RelayOrder.same(pay.chainId, HYPEREVM) || !RelayOrder.isAddress(pay.currency, address(usdc))
            || amount == 0 || amount > balance || balance - amount > DUST_USD6) {
            revert BadReturn();
        }
        RelayOrder.InputRefund[] calldata refunds = order.inputs[0].refunds;
        // A refund must exist and go only here or home.
        if (refunds.length == 0) revert BadReturn();
        for (uint256 i; i < refunds.length; ++i) {
            RelayOrder.InputRefund calldata r = refunds[i];
            bool here = RelayOrder.same(r.chainId, HYPEREVM) && RelayOrder.isAddress(r.recipient, address(this))
                && RelayOrder.isAddress(r.currency, address(usdc));
            bool atHome = RelayOrder.same(r.chainId, BNB) && RelayOrder.isAddress(r.recipient, home)
                && RelayOrder.isAddress(r.currency, BSC_USDT);
            if (!here && !atHome) revert BadReturn();
        }
        RelayOrder.Output calldata out = order.output;
        if (!RelayOrder.same(out.chainId, BNB) || out.payments.length != 1 || out.calls.length != 0
            || out.deadline <= block.timestamp) {
            revert BadReturn();
        }
        RelayOrder.OutputPayment calldata paid = out.payments[0];
        uint256 floor = (amount * 1e12 * (BPS - MAX_RETURN_SLIPPAGE_BPS)) / BPS;
        // Anyone may bring the quote: its guaranteed minimum must be near what Relay itself expects, not
        // only above the floor (no wide-slippage quote chosen to lose up to it).
        if (!RelayOrder.isAddress(paid.recipient, home) || !RelayOrder.isAddress(paid.currency, BSC_USDT)
            || paid.minimumAmount < floor
            || paid.minimumAmount * BPS < paid.expectedAmount * (BPS - MAX_QUOTE_SPREAD_BPS)) {
            revert BadReturn();
        }
        usdc.forceApprove(depository, amount);
        IRelayDepository(depository).depositErc20(address(this), address(usdc), amount, orderId);
        usdc.forceApprove(depository, 0);
        if (usdc.balanceOf(address(this)) != balance - amount) revert BadReturn();
        emit SentHome(orderId, amount, paid.minimumAmount);
        _endRoundTripIfEmpty();
    }

    /// The money fell by more than dust since the open: a fill (its fee at
    /// least), a loss, a liquidation. A rise is never a trade of this round
    /// trip (closes go through close(), which sets `closing`): it is money
    /// someone sent, which neither ends the owner's retry nor opens sweep.
    function _moved(int64 value) private view returns (bool) {
        return int256(value) - int256(valueAtOpen) < -int256(DUST_USD6);
    }

    /// Invariant: USDC on HyperEVM has no way back to HyperCore here (no
    /// bridge-to-Core for USDC, ever): money in flight to HyperEVM when a
    /// round trip ends can only go home.
    /// The round trip ends once nothing but dust is left anywhere (perp,
    /// spot, HyperEVM): a new open then needs a new pull (and its 0.9%).
    function _endRoundTripIfEmpty() private {
        if (!traded) return;
        PrecompileLib.AccountMarginSummary memory m = PrecompileLib.accountMarginSummary(0, address(this));
        if (m.ntlPos != 0) return;
        uint256 left = m.accountValue > 0 ? uint256(uint64(m.accountValue)) : 0;
        left += PrecompileLib.spotBalance(address(this), HLConstants.USDC_TOKEN_INDEX).total / 100;
        left += usdc.balanceOf(address(this));
        if (left > DUST_USD6) return;
        traded = false;
        closing = false;
        emit RoundTripEnded();
    }

    /// Anyone may end a round trip that has only dust left.
    function endRoundTrip() external nonReentrant {
        _endRoundTripIfEmpty();
    }

    // ═════════════════════════ Signatures ═══════════════════════════════

    function _authorize(address signer, bytes32 digest, uint256 nonce, uint64 deadline, bytes calldata signature)
        private
    {
        _authorizeAny(signer, digest, nonce, deadline, signature);
    }

    /// The owner or a live key; the owner may also call directly (no
    /// signature: their own transaction is the signature).
    function _authorizeAny(address signer, bytes32 digest, uint256 nonce, uint64 deadline, bytes calldata signature)
        private
    {
        if (signer != owner && !keys[signer].live) revert NotAllowed();
        _spend(signer, nonce, deadline);
        if (msg.sender == owner && signer == owner) return;
        (address recovered, ECDSA.RecoverError err,) = ECDSA.tryRecover(digest, signature);
        if (err != ECDSA.RecoverError.NoError || recovered != signer) revert BadSignature();
    }

    function _ownerOnly(bytes32 digest, uint256 nonce, uint64 deadline, bytes calldata signature) private {
        _spend(owner, nonce, deadline);
        if (msg.sender == owner) return;
        (address recovered, ECDSA.RecoverError err,) = ECDSA.tryRecover(digest, signature);
        if (err != ECDSA.RecoverError.NoError || recovered != owner) revert NotOwner();
    }

    function _spend(address signer, uint256 nonce, uint64 deadline) private {
        if (block.timestamp > deadline) revert Expired();
        if (nonceUsed[signer][nonce]) revert NonceUsed();
        nonceUsed[signer][nonce] = true;
    }

    /// Whether `key` may trade `asset` now.
    function canTrade(address key, uint32 asset) public view returns (bool) {
        if (asset >= SPOT_ASSET_BASE) return false;
        if (key == owner) return true;
        Key storage k = keys[key];
        return k.live && k.epoch != 0 && allowedIn[key][asset] == k.epoch;
    }

    function domainSeparator() external view returns (bytes32) {
        return _domainSeparatorV4();
    }

}
