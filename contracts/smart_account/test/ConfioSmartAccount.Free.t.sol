// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {OwnableUpgradeable} from "@openzeppelin/contracts-upgradeable/access/OwnableUpgradeable.sol";
import {SmartAccountV2Base} from "./ConfioSmartAccountV2.t.sol";
import {ConfioSmartAccount} from "../ConfioSmartAccount.sol";
import {ConfioSmartAccountV2} from "../ConfioSmartAccountV2.sol";
import {ConfioSmartAccountFactory} from "../ConfioSmartAccountFactory.sol";
import {IConfioSmartAccount} from "../interfaces/IConfioSmartAccount.sol";
import {IConfioSmartAccountV2} from "../interfaces/IConfioSmartAccountV2.sol";

/// Decision 43 / spec 5.6: Cuenta inteligente is free. The Safe upgrades the
/// factory (zero is a price; a price at or below the one in force applies at
/// once) and sets both plans to zero in the same batch. No account is
/// replaced: v1 (`acct`, alice) and v2 (`a2`, dana) accounts read the price
/// live, a zero charge moves nothing and still starts the next period, and
/// no payment notice or forced sale can ever run.
contract ConfioSmartAccountFreeTest is SmartAccountV2Base {
    event FeeScheduled(uint8 plan, uint256 newFeeUsd, uint64 effectiveAt);
    event FeeCollected(
        IConfioSmartAccount.Plan plan,
        uint256 feeUsd,
        uint256 cusdAmount,
        uint256 cusdPlusShares,
        uint256 pPlus,
        uint64 paidUntil
    );

    address card = makeAddr("cardIssuer");

    function setUp() public override {
        super.setUp();
        vm.prank(safe);
        factory.setCardSpender(card, true);
    }

    /// The Safe batch, as signed: upgradeToAndCall(logic, "") then
    /// scheduleFee(plan, 0, signedAt) for both plans. `signedAt` may already
    /// be in the past when the batch executes.
    function _goFree(uint64 signedAt) internal {
        _upgradeOnly();
        _scheduleZero(signedAt);
    }

    function _upgradeOnly() internal {
        ConfioSmartAccountFactory logic = _newFactoryLogic();
        vm.prank(safe);
        factory.upgradeToAndCall(address(logic), "");
    }

    function _scheduleZero(uint64 signedAt) internal {
        vm.startPrank(safe);
        factory.scheduleFee(1, 0, signedAt);
        factory.scheduleFee(2, 0, signedAt);
        vm.stopPrank();
    }

    function _scheduleZeroExpecting(uint64 signedAt, uint64 expectedAt) internal {
        vm.startPrank(safe);
        vm.expectEmit(false, false, false, true, address(factory));
        emit FeeScheduled(1, 0, expectedAt);
        factory.scheduleFee(1, 0, signedAt);
        vm.expectEmit(false, false, false, true, address(factory));
        emit FeeScheduled(2, 0, expectedAt);
        factory.scheduleFee(2, 0, signedAt);
        vm.stopPrank();
    }

    function _goFree() internal {
        _goFree(uint64(vm.getBlockTimestamp()));
    }

    function _now() internal view returns (uint64) {
        return uint64(vm.getBlockTimestamp());
    }

    function _collectorEmpty() internal view {
        assertEq(cusd.balanceOf(address(collector)), 0, "collector cUSD");
        assertEq(plus.balanceOf(address(collector)), 0, "collector cUSD+");
    }

    // ═════════════════════════ Factory ═══════════════════════════════════

    function test_free_batch_zeroInForceAtOnce_bothPlans() public {
        assertEq(factory.feeUsd(1), MONTHLY);
        uint64 t = _now();
        _upgradeOnly();
        assertEq(factory.feeUsd(1), MONTHLY, "the upgrade alone changes no price");
        _scheduleZeroExpecting(t, t);
        assertEq(factory.feeUsd(1), 0);
        assertEq(factory.feeUsd(2), 0);
        assertEq(factory.monthlyFeeUsd(), 0);
        assertEq(factory.annualFeeUsd(), 0);
        (uint256 next, uint64 at) = factory.scheduledFee(1);
        assertEq(next, 0);
        assertEq(at, 0, "nothing pending: zero is in force");
        (next, at) = factory.scheduledFee(2);
        assertEq(at, 0);
        assertEq(acct.feeUsd(), 0, "v1 reads it live");
        assertEq(a2.feeUsd(), 0, "v2 reads it live");
    }

    /// Signed ahead, executed later: an effectiveAt already past is taken as
    /// now (only for a price at or below the one in force).
    function test_free_batchSignedEarlier_stillLands_effectiveAtIsNow() public {
        uint64 signedAt = _now();
        vm.warp(signedAt + 3 days);
        _upgradeOnly();
        _scheduleZeroExpecting(signedAt, signedAt + 3 days);
        assertEq(factory.feeUsd(1), 0);
        assertEq(factory.feeUsd(2), 0);
        // A rise with a past effectiveAt is still refused.
        vm.prank(safe);
        vm.expectRevert(bytes("notice too short"));
        factory.scheduleFee(1, 1e18, signedAt);
    }

    function test_free_aRiseStillNeedsThirtyDays_aCutDoesNot() public {
        _goFree();
        vm.startPrank(safe);
        vm.expectRevert(bytes("notice too short"));
        factory.scheduleFee(1, MONTHLY, _now());
        vm.expectRevert(bytes("notice too short"));
        factory.scheduleFee(2, 1, _now() + 30 days - 1);
        factory.scheduleFee(1, MONTHLY, _now() + 30 days);
        vm.stopPrank();
        assertEq(factory.feeUsd(1), 0, "free until the notice runs out");
        (uint256 next, uint64 at) = factory.scheduledFee(1);
        assertEq(next, MONTHLY);
        assertEq(at, _now() + 30 days);

        // Back to free at once cancels the pending rise.
        vm.prank(safe);
        factory.scheduleFee(1, 0, _now());
        (, at) = factory.scheduledFee(1);
        assertEq(at, 0);
        vm.warp(_now() + 31 days);
        assertEq(factory.feeUsd(1), 0);

        // Same price again: not a rise.
        vm.prank(safe);
        factory.scheduleFee(2, 0, _now());
        assertEq(factory.feeUsd(2), 0);
        // A cut measured against the price in force, not a pending one:
        // in force 10, pending 5; 8 applies at once and replaces the 5.
        vm.startPrank(safe);
        factory.scheduleFee(1, 10e18, _now() + 30 days);
        vm.warp(_now() + 30 days);
        factory.scheduleFee(1, 5e18, _now() + 40 days);
        factory.scheduleFee(1, 8e18, _now());
        vm.stopPrank();
        assertEq(factory.feeUsd(1), 8e18);
        (, at) = factory.scheduledFee(1);
        assertEq(at, 0);
        // A cut at a future date of the Safe's choosing (any notice, even
        // under 30 days).
        vm.prank(safe);
        factory.scheduleFee(1, 0, _now() + 1 days);
        assertEq(factory.feeUsd(1), 8e18);
        vm.warp(_now() + 1 days);
        assertEq(factory.feeUsd(1), 0);
        // And still never above the account's hard maximum, nor a bad plan.
        vm.startPrank(safe);
        vm.expectRevert(bytes("fee out of range"));
        factory.scheduleFee(1, 29.99e18 + 1, _now() + 30 days);
        vm.expectRevert(bytes("bad plan"));
        factory.scheduleFee(0, 0, _now());
        vm.stopPrank();
    }

    function test_free_onlyTheSafe() public {
        bytes memory notOwner = abi.encodeWithSelector(OwnableUpgradeable.OwnableUnauthorizedAccount.selector, eve);
        ConfioSmartAccountFactory logic = _newFactoryLogic();
        vm.prank(eve);
        vm.expectRevert(notOwner);
        factory.upgradeToAndCall(address(logic), "");
        _goFree();
        vm.prank(eve);
        vm.expectRevert(notOwner);
        factory.scheduleFee(1, 0, _now());
        vm.prank(eve);
        vm.expectRevert(notOwner);
        factory.scheduleFee(2, 0, _now());
    }

    /// Pins the slot of every variable of the hands-off layout and shows the
    /// free price in the same _fees struct. Here the proxy already runs this
    /// source, so this is not the compatibility proof against the LIVE logic:
    /// that is `forge inspect ConfioSmartAccountFactory storageLayout`
    /// compared with the deployed source (identical, 17 entries) and the
    /// fork test, which upgrades the deployed proxy.
    function test_free_upgrade_slotsPinned() public {
        address issuer = makeAddr("issuer");
        vm.startPrank(safe);
        factory.setCardSpender(issuer, true);
        factory.setCardPaused(true);
        factory.setTradePaused(true);
        factory.setRelayerPaused(true);
        factory.enableInheritance();
        vm.stopPrank();
        bytes32[14] memory before;
        for (uint256 i = 0; i < 14; ++i) {
            before[i] = vm.load(address(factory), bytes32(i));
        }

        uint64 t = _now();
        _goFree();

        for (uint256 i = 0; i < 14; ++i) {
            if (i == 3) continue; // _fees: a mapping, its slot holds nothing
            assertEq(vm.load(address(factory), bytes32(i)), before[i], "slot changed by the upgrade");
        }
        assertEq(address(uint160(uint256(vm.load(address(factory), bytes32(uint256(0)))))), address(implV2));
        assertEq(
            address(uint160(uint256(vm.load(address(factory), keccak256(abi.encode(alice, uint256(1))))))),
            address(acct),
            "accountOf at 1"
        );
        assertEq(uint256(vm.load(address(factory), keccak256(abi.encode(address(a2), uint256(2))))), 1, "isAccount at 2");
        // _fees[plan] at slot 3: current, next, effectiveAt.
        for (uint256 p = 1; p <= 2; ++p) {
            bytes32 base = keccak256(abi.encode(p, uint256(3)));
            assertEq(uint256(vm.load(address(factory), base)), p == 1 ? MONTHLY : ANNUAL, "current");
            assertEq(uint256(vm.load(address(factory), bytes32(uint256(base) + 1))), 0, "next");
            assertEq(uint256(vm.load(address(factory), bytes32(uint256(base) + 2))), t, "effectiveAt");
        }
        assertEq(uint256(vm.load(address(factory), keccak256(abi.encode(issuer, uint256(11))))), 1);
        uint256 slot12 = uint256(vm.load(address(factory), bytes32(uint256(12))));
        assertEq(uint8(slot12), 1, "cardPaused at 12/0");
        assertEq(uint8(slot12 >> 8), 1, "tradePaused at 12/1");
        assertEq(uint256(vm.load(address(factory), bytes32(uint256(13)))), 2, "_implementations length");
        // Getters agree.
        assertEq(factory.implementation(), address(implV2));
        assertEq(factory.implementationCount(), 2);
        assertEq(factory.implementationAt(0), address(implV1));
        assertEq(factory.accountOf(dana), address(a2));
        assertEq(factory.claimCooldown(), 30 days);
        assertEq(factory.forcedSaleNotice(), 7 days);
        assertTrue(factory.inheritanceEnabled());
        assertTrue(factory.relayerPaused());
        assertTrue(factory.allowedChallengeWindows(180 days));
        assertEq(factory.owner(), safe);
        // The reinitializer stays spent.
        vm.prank(safe);
        vm.expectRevert();
        factory.initializeV2(address(implV2));
    }

    // ═════════════════════════ v1 account (ConfioSmartAccount.sol) ══════

    function test_free_v1_subscribe_renew_neverNoticeNorSale() public {
        _goFree();
        // Nothing in the account, maxFee 0: subscribed, a period starts.
        vm.expectEmit(false, false, false, true, address(acct));
        emit FeeCollected(IConfioSmartAccount.Plan.Monthly, 0, 0, 0, 0, _now() + 30 days);
        vm.prank(alice, relayer);
        acct.subscribe(IConfioSmartAccount.Plan.Monthly, 0);
        assertEq(acct.paidUntil(), _now() + 30 days);
        assertEq(acct.status(), 1, "Active");
        _collectorEmpty();

        for (uint256 i = 0; i < 3; ++i) {
            vm.warp(acct.paidUntil());
            assertEq(acct.billingStatus(), 1, "PaymentDue until the relayer renews");
            _asRelayer();
            vm.expectRevert(ConfioSmartAccount.DollarsCover.selector);
            acct.startPaymentNotice();
            _asRelayer();
            vm.expectRevert(ConfioSmartAccount.BadState.selector); // no notice can exist
            acct.forcedSale(new IConfioSmartAccount.SaleLeg[](0), 0, address(0), 0);
            _asRelayer();
            acct.collectFee();
            assertEq(acct.paidUntil(), _now() + 30 days, "renewed a full period");
            assertEq(acct.billingStatus(), 0, "Current");
        }
        _collectorEmpty();
        // Not before the period ends (one charge per period, even at zero).
        _asRelayer();
        vm.expectRevert(ConfioSmartAccount.BadState.selector);
        acct.collectFee();
    }

    function test_free_v1_annual() public {
        _goFree();
        vm.prank(alice, relayer);
        acct.subscribe(IConfioSmartAccount.Plan.Annual, 0);
        assertEq(acct.paidUntil(), _now() + 365 days);
        vm.warp(acct.paidUntil());
        _asRelayer();
        acct.collectFee();
        assertEq(acct.paidUntil(), _now() + 365 days);
        _collectorEmpty();
    }

    /// A notice started at the old price, before the batch: the forced sale
    /// it would have allowed is refused (zero is covered), and the renewal
    /// at zero clears the notice.
    function test_free_v1_noticeFromBeforeTheBatch_saleRevertsDollarsCover() public {
        _subscribedMonthly(0);
        btcb.mint(address(acct), 1e16);
        vm.warp(acct.paidUntil());
        _asRelayer();
        acct.startPaymentNotice();
        assertGt(acct.noticeStartedAt(), 0);
        _goFree();
        vm.warp(_now() + 7 days);
        _freshFeeds();
        assertEq(acct.billingStatus(), 3, "SaleAllowed by the clock");
        _saleReverts(
            ConfioSmartAccount.DollarsCover.selector,
            _legs(_cryptoLeg(btcb, BTC_PRICE, PLUS, 10e18)),
            0
        );
        assertEq(btcb.balanceOf(address(acct)), 1e16, "nothing sold");
        _asRelayer();
        acct.collectFee();
        assertEq(acct.noticeStartedAt(), 0, "notice cleared");
        assertEq(acct.paidUntil(), _now() + 30 days);
        assertEq(cusd.balanceOf(address(collector)), MONTHLY, "only the first, paid, fee");
    }

    /// Already subscribed at the paid price: the next renewal is free.
    function test_free_v1_paidSubscriber_renewsAtZero_keepsDollars() public {
        _subscribedMonthly(50e18);
        _goFree();
        vm.warp(acct.paidUntil());
        _asRelayer();
        acct.collectFee();
        assertEq(cusd.balanceOf(address(acct)), 50e18, "nothing taken");
        assertEq(cusd.balanceOf(address(collector)), MONTHLY);
    }

    function test_free_v1_rulesAndCardStayCurrent() public {
        _goFree();
        vm.prank(alice, relayer);
        acct.subscribe(IConfioSmartAccount.Plan.Monthly, 0);
        _giveCusd(address(acct), 500e18);

        IConfioSmartAccount.RuleInput memory s = _rule(IConfioSmartAccount.RuleKind.Send, address(cusd), 10e18);
        s.payee = carol;
        IConfioSmartAccount.RuleInput memory c = _rule(IConfioSmartAccount.RuleKind.Card, address(cusd), 100e18);
        c.payee = card;
        vm.startPrank(alice, relayer);
        uint256 sendId = acct.createRule(s);
        uint256 cardId = acct.createRule(c);
        vm.stopPrank();

        for (uint256 i = 0; i < 2; ++i) {
            vm.prank(relayer, relayer);
            acct.executeRule(sendId, abi.encode(CUSD_, uint256(1)), address(0), 0);
            vm.prank(card);
            acct.cardPull(cardId, 9.91e18);

            // The period ends: rules and card stop until the relayer renews.
            vm.warp(acct.paidUntil());
            _freshFeeds();
            vm.prank(relayer, relayer);
            vm.expectRevert(ConfioSmartAccount.BadState.selector);
            acct.executeRule(sendId, abi.encode(CUSD_, uint256(1)), address(0), 0);
            vm.prank(card);
            vm.expectRevert(ConfioSmartAccount.BadState.selector);
            acct.cardPull(cardId, 1e18);
            _asRelayer();
            acct.collectFee();
            assertGt(acct.paidUntil(), _now(), "paidUntil current again (IA+ follows it)");
        }
        assertEq(cusd.balanceOf(carol), 20e18);
        assertEq(usdt.balanceOf(card), 2 * 9.91e18);
        _collectorEmpty();
    }

    /// changePlan at zero: the signed switch takes effect at the next
    /// renewal, which charges nothing and starts a period of the new length.
    function test_free_v1_changePlan_renewsOnTheNewPeriod() public {
        _goFree();
        vm.startPrank(alice, relayer);
        acct.subscribe(IConfioSmartAccount.Plan.Monthly, 0);
        acct.changePlan(IConfioSmartAccount.Plan.Annual);
        vm.stopPrank();
        vm.warp(acct.paidUntil());
        _asRelayer();
        acct.collectFee();
        assertEq(uint8(acct.plan()), uint8(IConfioSmartAccount.Plan.Annual));
        assertEq(acct.paidUntil(), _now() + 365 days);
        _collectorEmpty();
    }

    /// The owner's migration batch at zero: cancel the v1 subscription,
    /// migrate; the remaining paid period carries over and the v2 account
    /// renews at zero.
    function test_free_migrateV1ToV2_carriesThePeriod_renewsAtZero() public {
        _subscribedMonthly(0); // paid at the old price before the batch
        _goFree();
        vm.warp(_now() + 10 days);
        uint64 paidUntil = acct.paidUntil();
        vm.startPrank(alice, relayer);
        acct.cancelSubscription();
        ConfioSmartAccountV2 n = ConfioSmartAccountV2(factory.migrate());
        vm.stopPrank();
        assertEq(factory.implementationOf(address(n)), address(implV2));
        assertEq(n.paidUntil(), paidUntil, "unused period carried");
        assertEq(n.status(), 1);
        vm.warp(n.paidUntil());
        vm.prank(relayer, relayer);
        n.collectFee();
        assertEq(n.paidUntil(), _now() + 30 days);
        assertEq(cusd.balanceOf(address(collector)), MONTHLY, "only the fee paid before the batch");
    }

    // ═════════════════════════ v2 account (ConfioSmartAccountV2.sol) ════

    function test_free_v2_subscribe_renew_neverNoticeNorSale() public {
        _goFree();
        vm.prank(dana, relayer);
        a2.subscribe(IConfioSmartAccountV2.Plan.Monthly, 0);
        assertEq(a2.paidUntil(), _now() + 30 days);
        assertEq(a2.status(), 1);
        for (uint256 i = 0; i < 3; ++i) {
            vm.warp(a2.paidUntil());
            vm.prank(relayer, relayer);
            vm.expectRevert(ConfioSmartAccountV2.DollarsCover.selector);
            a2.startPaymentNotice();
            vm.prank(relayer, relayer);
            vm.expectRevert(ConfioSmartAccountV2.BadState.selector);
            a2.forcedSale(new IConfioSmartAccountV2.SaleLeg[](0), 0, address(0), 0);
            vm.prank(relayer, relayer);
            a2.collectFee();
            assertEq(a2.paidUntil(), _now() + 30 days);
        }
        _collectorEmpty();

        // A new account opened after the batch (v2) subscribes annual at 0.
        vm.prank(carol);
        ConfioSmartAccountV2 fresh = ConfioSmartAccountV2(factory.createAccount());
        assertEq(factory.implementationOf(address(fresh)), address(implV2));
        vm.prank(carol, relayer);
        fresh.subscribe(IConfioSmartAccountV2.Plan.Annual, 0);
        assertEq(fresh.paidUntil(), _now() + 365 days);
        vm.warp(fresh.paidUntil());
        vm.prank(relayer, relayer);
        fresh.collectFee();
        assertEq(fresh.paidUntil(), _now() + 365 days);
        _collectorEmpty();
    }

    function test_free_v2_noticeFromBeforeTheBatch_saleRevertsDollarsCover() public {
        _danaSubscribed(0, 0);
        btcb.mint(address(a2), 1e16);
        vm.warp(a2.paidUntil());
        vm.prank(relayer, relayer);
        a2.startPaymentNotice();
        _goFree();
        _skip(7 days);
        assertEq(a2.billingStatus(), 3);
        uint256 amount = _unitsForNet(10e18, BTC_PRICE, 18);
        IConfioSmartAccountV2.SaleLeg[] memory legs = new IConfioSmartAccountV2.SaleLeg[](1);
        legs[0] = IConfioSmartAccountV2.SaleLeg({
            venue: address(swapRouter),
            tokenIn: address(btcb),
            maxIn: amount,
            data: _swapSellData(PLUS, address(btcb), amount)
        });
        vm.prank(relayer, relayer);
        vm.expectRevert(ConfioSmartAccountV2.DollarsCover.selector);
        a2.forcedSale(legs, 0, address(0), 0);
        assertEq(btcb.balanceOf(address(a2)), 1e16);
        vm.prank(relayer, relayer);
        a2.collectFee();
        assertEq(a2.noticeStartedAt(), 0);
        assertEq(a2.paidUntil(), _now() + 30 days);
    }

    function test_free_v2_rulesCardTradeAndPurchaseStayCurrent() public {
        _goFree();
        vm.prank(dana, relayer);
        a2.subscribe(IConfioSmartAccountV2.Plan.Monthly, 0);
        _giveCusd(address(a2), 1_000e18);
        uint256 sendId = _danaRule(_input(IConfioSmartAccountV2.RuleKind.Send, address(cusd), address(0), carol, 10e18));
        uint256 cardId = _danaRule(_input(IConfioSmartAccountV2.RuleKind.Card, address(cusd), address(0), card, 100e18));
        uint256 tradeId = _tradeRule(address(cusd), address(0), CAP);
        uint256 buyId = _purchaseRule(address(cusd), 200e18);

        for (uint256 i = 0; i < 2; ++i) {
            vm.prank(relayer, relayer);
            a2.executeRule(sendId, abi.encode(CUSD_, uint256(1)), address(0), 0);
            vm.prank(card);
            a2.cardPull(cardId, 9.91e18);
            _buyBtc(tradeId, 20e18);
            _purchase(buyId, 30e18);

            vm.warp(a2.paidUntil());
            _freshFeeds();
            vm.prank(relayer, relayer);
            vm.expectRevert(ConfioSmartAccountV2.BadState.selector);
            a2.executeRule(sendId, abi.encode(CUSD_, uint256(1)), address(0), 0);
            vm.prank(card);
            vm.expectRevert(ConfioSmartAccountV2.BadState.selector);
            a2.cardPull(cardId, 1e18);
            vm.prank(relayer, relayer);
            a2.collectFee();
            assertGt(a2.paidUntil(), _now(), "paidUntil current again (IA+ follows it)");
            _skip(61);
        }
        assertEq(cusd.balanceOf(carol), 20e18);
        assertEq(usdt.balanceOf(card), 2 * 9.91e18);
        assertGt(btcb.balanceOf(address(a2)), 0);
        assertEq(cusd.balanceOf(address(escrow)), 60e18);
        _collectorEmpty();
    }
}
