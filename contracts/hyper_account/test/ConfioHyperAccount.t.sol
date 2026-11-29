// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Test} from "forge-std/Test.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {HyperCore} from "@hyper-evm-lib/test/simulation/HyperCore.sol";
import {CoreSimulatorLib} from "@hyper-evm-lib/test/simulation/CoreSimulatorLib.sol";
import {PrecompileLib} from "@hyper-evm-lib/src/PrecompileLib.sol";
import {HLConstants} from "@hyper-evm-lib/src/common/HLConstants.sol";
import {ConfioHyperAccount} from "../ConfioHyperAccount.sol";
import {ConfioHyperAccountFactory} from "../ConfioHyperAccountFactory.sol";
import {RelayOrder} from "../RelayOrder.sol";
import {RelayFixtures} from "./RelayFixtures.sol";
import {HyperAccountAddress} from "../HyperAccountAddress.sol";

/// Records what a Relay deposit received (Relay's depository is not on the fork's path under test).
contract MockDepository {
    address public lastDepositor;
    address public lastToken;
    uint256 public lastAmount;
    bytes32 public lastId;

    function depositErc20(address depositor, address token, uint256 amount, bytes32 id) external {
        IERC20(token).transferFrom(msg.sender, address(this), amount);
        (lastDepositor, lastToken, lastAmount, lastId) = (depositor, token, amount, id);
    }
}

/// The Futuros-for-agents account against Hyperliquid's own HyperCore
/// simulator (hyper-evm-lib), on a read-only fork of HyperEVM mainnet for
/// market metadata.
contract ConfioHyperAccountTest is Test {
    HyperCore hyperCore;
    ConfioHyperAccountFactory factory;
    ConfioHyperAccount account;
    MockDepository depository;

    uint256 constant OWNER_PK = 0xA11CE;
    uint256 constant BOT_PK = 0xB07;
    uint256 constant STRANGER_PK = 0x5743;
    uint256 constant SOLVER_PK = 0x501;
    address owner = vm.addr(OWNER_PK);
    address bot = vm.addr(BOT_PK);
    address home = address(0xB5C0);
    address usdc = HLConstants.USDC_EVM_CONTRACT;
    address constant BSC_USDT = 0x55d398326f99059fF775485246999027B3197955;

    uint32 constant BTC = 0;
    uint64 constant BTC_PX = 100_000e8; // limitPx is 1e8 × USD

    uint256 nonce = 1;

    function setUp() public {
        vm.createSelectFork("https://rpc.hyperliquid.xyz/evm");
        hyperCore = CoreSimulatorLib.init();
        depository = new MockDepository();
        factory = new ConfioHyperAccountFactory(vm.addr(SOLVER_PK), address(depository), usdc);
        account = ConfioHyperAccount(payable(factory.create(owner, home)));
        CoreSimulatorLib.forceAccountActivation(address(account));
        CoreSimulatorLib.setMarkPx(BTC, uint64(BTC_PX / 1e8 * 1e1)); // markPx is 10^(6 - szDecimals) scaled (BTC: 5)
        CoreSimulatorLib.forcePerpLeverage(address(account), BTC, 20);
    }

    // ── helpers ──

    /// A HyperCore block, in its own call frame: under via_ir a block.timestamp
    /// read inlined after vm.warp can be stale (the simulator would warp back).
    function tick() external {
        CoreSimulatorLib.nextBlock();
    }

    function _sign(uint256 pk, bytes32 structHash) internal view returns (bytes memory) {
        bytes32 digest = keccak256(abi.encodePacked("\x19\x01", account.domainSeparator(), structHash));
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(pk, digest);
        return abi.encodePacked(r, s, v);
    }

    function _grant(address key, uint32 lev, uint64 maxMargin, uint32[] memory assets) internal {
        ConfioHyperAccount.Grant memory g = ConfioHyperAccount.Grant(key, lev, maxMargin, assets, nonce++, uint64(vm.getBlockTimestamp() + 600));
        bytes memory sig = _sign(OWNER_PK, keccak256(abi.encode(
            keccak256("Grant(address key,uint32 maxLeverage,uint64 maxMargin,uint32[] assets,uint256 nonce,uint64 deadline)"),
            g.key, g.maxLeverage, g.maxMargin, keccak256(abi.encodePacked(g.assets)), g.nonce, g.deadline)));
        account.grantKey(g, sig);
    }

    function _btcOnly() internal pure returns (uint32[] memory a) {
        a = new uint32[](1);
        a[0] = BTC;
    }

    function _open(uint256 pk, uint32 asset, bool isBuy, uint64 px, uint64 sz) internal returns (ConfioHyperAccount.Open memory o, bytes memory sig) {
        o = ConfioHyperAccount.Open(asset, isBuy, px, sz, 0, nonce++, uint64(vm.getBlockTimestamp() + 600));
        sig = _sign(pk, keccak256(abi.encode(
            keccak256("Open(uint32 asset,bool isBuy,uint64 limitPx,uint64 sz,uint128 cloid,uint256 nonce,uint64 deadline)"),
            o.asset, o.isBuy, o.limitPx, o.sz, o.cloid, o.nonce, o.deadline)));
    }

    function _close(uint256 pk, uint32 asset, uint64 px, uint64 sz) internal returns (ConfioHyperAccount.Close memory c, bytes memory sig) {
        c = ConfioHyperAccount.Close(asset, px, sz, 3, 0, nonce++, uint64(vm.getBlockTimestamp() + 600));
        sig = _sign(pk, keccak256(abi.encode(
            keccak256("Close(uint32 asset,uint64 limitPx,uint64 sz,uint8 tif,uint128 cloid,uint256 nonce,uint64 deadline)"),
            c.asset, c.limitPx, c.sz, c.tif, c.cloid, c.nonce, c.deadline)));
    }

    function _fund(uint64 usd6) internal {
        CoreSimulatorLib.forcePerpBalance(address(account), usd6);
    }

    function _szi() internal view returns (int64) {
        return PrecompileLib.position(address(account), BTC).szi;
    }

    /// A return order the pinned (test) solver signed: `home` gets BSC USDT for `amount` HyperEVM USDC.
    function _returnOrder(uint256 amount) internal view returns (RelayOrder.Order memory o) {
        o.version = "v1";
        o.solverChainId = "base";
        o.solver = vm.addr(SOLVER_PK);
        o.salt = 7;
        o.inputs = new RelayOrder.Input[](1);
        o.inputs[0].payment = RelayOrder.InputPayment("hyperevm", abi.encodePacked(usdc), amount, 1);
        o.inputs[0].refunds = new RelayOrder.InputRefund[](2);
        o.inputs[0].refunds[0] = RelayOrder.InputRefund("hyperevm", abi.encodePacked(address(account)), abi.encodePacked(usdc), 0, uint32(vm.getBlockTimestamp() + 3600), hex"");
        o.inputs[0].refunds[1] = RelayOrder.InputRefund("bnb", abi.encodePacked(home), abi.encodePacked(BSC_USDT), 0, uint32(vm.getBlockTimestamp() + 3600), hex"");
        o.output.chainId = "bnb";
        o.output.payments = new RelayOrder.OutputPayment[](1);
        o.output.payments[0] = RelayOrder.OutputPayment(abi.encodePacked(home), abi.encodePacked(BSC_USDT), amount * 1e12 * 99 / 100, amount * 1e12);
        o.output.deadline = uint32(vm.getBlockTimestamp() + 3600);
        o.output.calls = new bytes[](0);
        o.output.extraData = hex"";
        o.fees = new RelayOrder.Fee[](0);
    }

    function _solverSig(RelayOrder.Order memory o) internal view returns (bytes memory) {
        bytes32 id = this.orderId(o);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(SOLVER_PK, keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", id)));
        return abi.encodePacked(r, s, v);
    }

    function orderId(RelayOrder.Order calldata o) external pure returns (bytes32) {
        return RelayOrder.id(o);
    }

    // ── the factory ──

    function test_the_address_depends_only_on_owner_and_home() public {
        assertEq(address(account), factory.predict(owner, home));
        assertEq(factory.create(owner, home), address(account)); // idempotent
        (address o, address h) = factory.parameters();
        assertEq(o, address(0));
        assertEq(h, address(0));
        assertEq((account.owner()), owner);
        assertEq(account.home(), home);
        assertTrue(factory.predict(owner, address(0xB5C1)) != address(account));
    }

    // ── keys and limits ──

    function test_a_granted_key_opens_within_its_limits() public {
        _fund(100e6);
        _grant(bot, 5, 1_000e6, _btcOnly());
        // 100 USD × 5 = 500 USD notional at most: 0.005 BTC at 100k is fine.
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(BOT_PK, BTC, true, BTC_PX, 0.005e8);
        account.open(o, bot, sig);
        this.tick();
        assertGt(_szi(), 0);
        assertTrue(account.traded());
    }

    function test_over_leverage_over_money_or_another_market_is_refused() public {
        _fund(100e6);
        _grant(bot, 5, 1_000e6, _btcOnly());
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(BOT_PK, BTC, true, BTC_PX, 0.006e8); // 600 > 500
        vm.expectRevert(ConfioHyperAccount.OverLimit.selector);
        account.open(o, bot, sig);
        (o, sig) = _open(BOT_PK, 1, true, BTC_PX, 1); // ETH: not granted
        vm.expectRevert(ConfioHyperAccount.BadAsset.selector);
        account.open(o, bot, sig);
        _grant(bot, 5, 50e6, _btcOnly()); // a smaller money limit
        (o, sig) = _open(BOT_PK, BTC, true, BTC_PX, 0.001e8);
        vm.expectRevert(ConfioHyperAccount.OverLimit.selector);
        account.open(o, bot, sig);
    }

    function test_strangers_replays_expired_and_revoked_keys_are_refused() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(STRANGER_PK, BTC, true, BTC_PX, 0.001e8);
        vm.expectRevert(ConfioHyperAccount.NotAllowed.selector);
        account.open(o, vm.addr(STRANGER_PK), sig);
        _grant(bot, 5, 1_000e6, _btcOnly());
        // Signed by the stranger, claimed as the bot.
        vm.expectRevert(ConfioHyperAccount.BadSignature.selector);
        account.open(o, bot, sig);
        (o, sig) = _open(BOT_PK, BTC, true, BTC_PX, 0.001e8);
        vm.warp(o.deadline + 1);
        vm.expectRevert(ConfioHyperAccount.Expired.selector);
        account.open(o, bot, sig);
        vm.warp(vm.getBlockTimestamp() - 2);
        bytes memory revokeSig = _sign(OWNER_PK, keccak256(abi.encode(keccak256("Revoke(address key,uint256 nonce,uint64 deadline)"), bot, nonce, uint64(vm.getBlockTimestamp() + 600))));
        account.revokeKey(bot, nonce++, uint64(vm.getBlockTimestamp() + 600), revokeSig);
        vm.expectRevert(ConfioHyperAccount.NotAllowed.selector);
        account.open(o, bot, sig);
    }

    function test_a_nonce_is_used_once() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX / 2, 0.001e8); // not marketable
        account.open(o, owner, sig);
        vm.warp(vm.getBlockTimestamp() + 61);
        vm.expectRevert(ConfioHyperAccount.NonceUsed.selector);
        account.open(o, owner, sig);
    }

    function test_only_the_owner_grants_keys() public {
        ConfioHyperAccount.Grant memory g = ConfioHyperAccount.Grant(bot, 5, 1e6, _btcOnly(), 99, uint64(vm.getBlockTimestamp() + 600));
        bytes memory sig = _sign(BOT_PK, keccak256(abi.encode(
            keccak256("Grant(address key,uint32 maxLeverage,uint64 maxMargin,uint32[] assets,uint256 nonce,uint64 deadline)"),
            g.key, g.maxLeverage, g.maxMargin, keccak256(abi.encodePacked(g.assets)), g.nonce, g.deadline)));
        vm.expectRevert(ConfioHyperAccount.NotOwner.selector);
        account.grantKey(g, sig);
        vm.prank(owner); // the owner's own transaction needs no signature
        account.grantKey(g, "");
        assertTrue(account.canTrade(bot, BTC));
        assertFalse(account.canTrade(bot, 1));
    }

    // ── one open per round trip ──

    function test_after_a_trade_the_money_must_go_home_before_another_open() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        account.open(o, owner, sig);
        this.tick();
        (ConfioHyperAccount.Close memory c, bytes memory csig) = _close(OWNER_PK, BTC, BTC_PX / 2, 0.001e8);
        account.close(c, owner, csig);
        this.tick();
        assertEq(_szi(), 0);
        vm.warp(vm.getBlockTimestamp() + 120);
        (o, sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        vm.expectRevert(ConfioHyperAccount.AlreadyTraded.selector);
        account.open(o, owner, sig);
    }

    function test_an_unfilled_ioc_may_be_tried_again_only_once_settled() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX / 2, 0.001e8); // below mark: no fill
        account.open(o, owner, sig);
        this.tick();
        assertEq(_szi(), 0);
        (o, sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        vm.expectRevert(ConfioHyperAccount.AlreadyTraded.selector);
        account.open(o, owner, sig); // still within the settle time: it might yet fill
        vm.warp(vm.getBlockTimestamp() + 301);
        account.open(o, owner, sig);
        this.tick();
        assertGt(_szi(), 0);
    }

    function test_no_open_while_a_position_is_open_and_closes_only_reduce() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        account.open(o, owner, sig);
        this.tick();
        (o, sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        vm.expectRevert(ConfioHyperAccount.NotFlat.selector);
        account.open(o, owner, sig);
        (ConfioHyperAccount.Close memory c, bytes memory csig) = _close(OWNER_PK, 1, BTC_PX, 1); // no ETH position
        vm.expectRevert(ConfioHyperAccount.NoPosition.selector);
        account.close(c, owner, csig);
    }

    // ── the way home ──

    function test_a_stranger_cannot_push_untraded_money_home() public {
        _fund(100e6);
        vm.prank(address(0xdead));
        vm.expectRevert(ConfioHyperAccount.NotAllowed.selector);
        account.sweep(address(0xdead), 1, uint64(vm.getBlockTimestamp() + 60), "");
        vm.prank(owner);
        account.sweep(owner, 1, uint64(vm.getBlockTimestamp() + 60), ""); // the owner may
    }

    function test_after_the_trade_anyone_sweeps_and_sends_home_through_a_checked_order() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        account.open(o, owner, sig);
        this.tick();
        (ConfioHyperAccount.Close memory c, bytes memory csig) = _close(OWNER_PK, BTC, BTC_PX / 2, 0.001e8);
        account.close(c, owner, csig);
        this.tick();
        vm.deal(address(this), 1e18);
        account.fundCoreGas{value: 0.01e18}();
        this.tick();
        vm.prank(address(0xdead));
        account.sweep(address(0), 0, 0, ""); // perp → spot
        this.tick();
        vm.prank(address(0xdead));
        account.sweep(address(0), 0, 0, ""); // spot → HyperEVM
        this.tick();
        uint256 amount = IERC20(usdc).balanceOf(address(account));
        assertGt(amount, 99e6);
        RelayOrder.Order memory order = _returnOrder(amount);
        vm.prank(address(0xdead));
        account.sendHome(order, _solverSig(order));
        assertEq(IERC20(usdc).balanceOf(address(account)), 0);
        assertEq((depository.lastAmount()), amount);
        assertEq(depository.lastDepositor(), address(account));
        assertEq(depository.lastId(), this.orderId(order));
        assertFalse(account.traded()); // the round trip ended: the next open needs a new pull
    }

    function test_any_order_that_does_not_pay_home_is_refused() public {
        deal(usdc, address(account), 50e6);
        RelayOrder.Order memory good = _returnOrder(50e6);
        RelayOrder.Order memory o;

        o = _returnOrder(50e6);
        o.output.payments[0].recipient = abi.encodePacked(address(0xbad));
        _expectBadReturn(o, _solverSig(o));
        o = _returnOrder(50e6);
        o.inputs[0].refunds[1].recipient = abi.encodePacked(address(0xbad));
        _expectBadReturn(o, _solverSig(o));
        o = _returnOrder(50e6);
        o.output.calls = new bytes[](1);
        _expectBadReturn(o, _solverSig(o));
        o = _returnOrder(50e6);
        o.fees = new RelayOrder.Fee[](1);
        _expectBadReturn(o, _solverSig(o));
        o = _returnOrder(50e6);
        o.output.payments[0].minimumAmount = 50e18 * 96 / 100; // more than 3% short
        _expectBadReturn(o, _solverSig(o));
        o = _returnOrder(49e6); // not all of it
        _expectBadReturn(o, _solverSig(o));
        o = _returnOrder(50e6);
        o.output.chainId = "base";
        _expectBadReturn(o, _solverSig(o));
        o = _returnOrder(50e6);
        o.output.payments[0].currency = abi.encodePacked(address(0x1234));
        _expectBadReturn(o, _solverSig(o));
        // Signed by someone else than the pinned solver.
        bytes32 id = this.orderId(good);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(STRANGER_PK, keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", id)));
        _expectBadReturn(good, abi.encodePacked(r, s, v));
        // Past its deadline.
        o = _returnOrder(50e6);
        o.output.deadline = uint32(vm.getBlockTimestamp());
        _expectBadReturn(o, _solverSig(o));
        account.sendHome(good, _solverSig(good));
        assertEq(IERC20(usdc).balanceOf(address(account)), 0);
    }

    // ── audit round 1 ──

    function test_a_keys_short_is_priced_at_the_mark_not_at_its_low_limit() public {
        _fund(100e6);
        _grant(bot, 2, 1_000e6, _btcOnly());
        // A sell limited at 5% of the mark would fill at the bid: 0.04 BTC is $4,000, 40x on $100.
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(BOT_PK, BTC, false, BTC_PX / 20, 0.04e8);
        vm.expectRevert(ConfioHyperAccount.BadOrder.selector);
        account.open(o, bot, sig);
        // Near the mark, the notional is priced at the mark: 0.003 BTC is $300 > $200 (2x).
        (o, sig) = _open(BOT_PK, BTC, false, BTC_PX * 95 / 100, 0.003e8);
        vm.expectRevert(ConfioHyperAccount.OverLimit.selector);
        account.open(o, bot, sig);
        (o, sig) = _open(BOT_PK, BTC, false, BTC_PX * 95 / 100, 0.0019e8);
        account.open(o, bot, sig);
        this.tick();
        assertLt(_szi(), 0);
    }

    function test_a_stranger_cannot_sweep_before_a_trade_is_certain() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX / 2, 0.001e8); // will not fill
        account.open(o, owner, sig);
        vm.prank(address(0xdead)); // in flight
        vm.expectRevert(ConfioHyperAccount.NotAllowed.selector);
        account.sweep(address(0xdead), 1, uint64(vm.getBlockTimestamp() + 60), "");
        this.tick();
        vm.warp(vm.getBlockTimestamp() + 301);
        vm.prank(address(0xdead)); // settled and untouched: the retry is the owner's, not a stranger's to end
        vm.expectRevert(ConfioHyperAccount.NotAllowed.selector);
        account.sweep(address(0xdead), 1, uint64(vm.getBlockTimestamp() + 60), "");
        vm.prank(owner);
        account.sweep(owner, 2, uint64(vm.getBlockTimestamp() + 60), "");
    }

    function test_dust_never_locks_the_next_open() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        account.open(o, owner, sig);
        this.tick();
        (ConfioHyperAccount.Close memory c, bytes memory csig) = _close(OWNER_PK, BTC, BTC_PX / 2, 0.001e8);
        account.close(c, owner, csig);
        this.tick();
        // Everything went home some way; a stranger leaves 30 cents of dust here.
        CoreSimulatorLib.forcePerpBalance(address(account), 0.3e6);
        deal(usdc, address(account), 0.1e6);
        account.endRoundTrip();
        assertFalse(account.traded());
        _fund(100e6);
        (o, sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        account.open(o, owner, sig);
    }

    function test_a_return_order_is_paid_once_needs_a_refund_and_a_tight_quote() public {
        deal(usdc, address(account), 50e6);
        RelayOrder.Order memory o = _returnOrder(50e6);
        o.inputs[0].refunds = new RelayOrder.InputRefund[](0);
        _expectBadReturn(o, _solverSig(o));
        o = _returnOrder(50e6);
        o.output.payments[0].minimumAmount = 50e18 * 971 / 1000; // inside the 3% floor, but 2.9% under Relay's own expectation
        _expectBadReturn(o, _solverSig(o));
        RelayOrder.Order memory good = _returnOrder(50e6);
        bytes memory sig = _solverSig(good);
        account.sendHome(good, sig);
        deal(usdc, address(account), 50e6);
        _expectBadReturn(good, sig); // the same order again
        // A 1-unit donation does not block a return: the order sends what it says, the dust stays.
        RelayOrder.Order memory again = _returnOrder(50e6);
        again.salt = 8;
        deal(usdc, address(account), 50e6 + 1);
        account.sendHome(again, _solverSig(again));
        assertEq(IERC20(usdc).balanceOf(address(account)), 1);
    }

    function test_the_owner_needs_no_signature_on_their_own_transaction() public {
        _fund(100e6);
        ConfioHyperAccount.Open memory o =
            ConfioHyperAccount.Open(BTC, true, BTC_PX, 0.001e8, 0, nonce++, uint64(vm.getBlockTimestamp() + 600));
        vm.prank(owner);
        account.open(o, owner, "");
        this.tick();
        ConfioHyperAccount.Close memory c =
            ConfioHyperAccount.Close(BTC, BTC_PX / 2, 0.001e8, 3, 0, nonce++, uint64(vm.getBlockTimestamp() + 600));
        vm.prank(address(0xdead)); // anyone else must bring the owner's signature
        vm.expectRevert(ConfioHyperAccount.BadSignature.selector);
        account.close(c, owner, "");
        vm.prank(owner);
        account.close(c, owner, "");
        this.tick();
        assertEq(_szi(), 0);
    }

    /// The one formula BSC's spender uses (HyperAccountAddress.compute) finds what this factory deploys.
    function test_the_bsc_spenders_formula_finds_this_factorys_account() public view {
        assertEq(HyperAccountAddress.compute(address(factory), factory.INIT_CODE_HASH(), owner, home), address(account));
        assertEq(factory.INIT_CODE_HASH(), keccak256(type(ConfioHyperAccount).creationCode));
    }

    /// Relay's real return quote (recorded): its own amounts and slippage, its USDC and USDT, re-addressed to this
    /// account and home and re-signed by the test solver.
    function test_relays_real_return_quote_is_accepted() public {
        (RelayOrder.Order memory o,,) = RelayFixtures.return_hyperevm_to_bsc();
        o.solver = vm.addr(SOLVER_PK);
        o.inputs[0].refunds[0].recipient = abi.encodePacked(address(account));
        o.inputs[0].refunds[1].recipient = abi.encodePacked(home);
        o.output.payments[0].recipient = abi.encodePacked(home);
        o.output.deadline = uint32(vm.getBlockTimestamp() + 3600);
        deal(usdc, address(account), o.inputs[0].payment.amount);
        account.sendHome(o, _solverSig(o));
        assertEq(depository.lastAmount(), o.inputs[0].payment.amount);
    }

    function test_a_dust_donation_does_not_end_the_retry() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX / 2, 0.001e8); // no fill
        account.open(o, owner, sig);
        this.tick();
        CoreSimulatorLib.forcePerpBalance(address(account), 100e6 + 1); // a stranger's 1e-6 USDC
        vm.warp(vm.getBlockTimestamp() + 301);
        vm.prank(address(0xdead));
        vm.expectRevert(ConfioHyperAccount.NotAllowed.selector); // still not a stranger's to sweep
        account.sweep(address(0xdead), 1, uint64(vm.getBlockTimestamp() + 60), "");
        (o, sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        account.open(o, owner, sig); // the retry stands
        this.tick();
        assertGt(_szi(), 0);
    }

    function test_a_donation_of_any_size_does_not_end_the_retry() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX / 2, 0.001e8); // no fill
        account.open(o, owner, sig);
        this.tick();
        CoreSimulatorLib.forcePerpBalance(address(account), 100.6e6); // a stranger's 60 cents
        vm.warp(vm.getBlockTimestamp() + 301);
        vm.prank(address(0xdead));
        vm.expectRevert(ConfioHyperAccount.NotAllowed.selector);
        account.sweep(address(0xdead), 1, uint64(vm.getBlockTimestamp() + 60), "");
        (o, sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        account.open(o, owner, sig);
    }

    function test_a_loss_after_the_open_ends_the_retry() public {
        _fund(100e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX / 2, 0.001e8);
        account.open(o, owner, sig);
        this.tick();
        CoreSimulatorLib.forcePerpBalance(address(account), 90e6); // as after a fill that was liquidated
        vm.warp(vm.getBlockTimestamp() + 301);
        (o, sig) = _open(OWNER_PK, BTC, true, BTC_PX, 0.001e8);
        vm.expectRevert(ConfioHyperAccount.AlreadyTraded.selector);
        account.open(o, owner, sig);
        vm.prank(address(0xdead)); // and the money may now be sent home by anyone
        account.sweep(address(0), 0, 0, "");
    }

    function test_no_open_on_dust_alone() public {
        _fund(0.4e6);
        (ConfioHyperAccount.Open memory o, bytes memory sig) = _open(OWNER_PK, BTC, true, BTC_PX, 1);
        vm.expectRevert(ConfioHyperAccount.NoMoney.selector);
        account.open(o, owner, sig);
    }

    function _expectBadReturn(RelayOrder.Order memory o, bytes memory sig) internal {
        vm.expectRevert(ConfioHyperAccount.BadReturn.selector);
        account.sendHome(o, sig);
    }
}
