// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/**
 * Mainnet-fork rehearsal of the free-price factory upgrade (decision 43,
 * spec 5.6) against the DEPLOYED factory proxy, through the REAL Safe:
 *
 *   forge test --match-path "test/ConfioSmartAccountFactory.Free.fork.t.sol" \
 *     --fork-url https://bsc-rpc.publicnode.com -vv
 *
 * The batch is the exact calldata script/FreeSmartAccountFactory.s.sol
 * prints (MultiSendCallOnly, DELEGATECALL), executed by the live Safe with
 * three owners' approveHash impersonated on the fork. Then: linear slots
 * 0..13, the Ownable/Pausable state and the main getters are unchanged, both prices are zero, a new account
 * subscribes and renews at zero, and live accounts renew at zero.
 *
 * Live accounts to renew: FREE_FORK_ACCOUNTS=0x..,0x.. (comma separated,
 * from the factory's AccountCreated logs). They are passed in, never
 * committed (the repository is public). On a fork the live-account test
 * FAILS when it is unset, so a green fork run always renewed live accounts.
 *
 * Skips (passes as a no-op) when not run against a BSC fork.
 */
import {Test, console2} from "forge-std/Test.sol";
import {ConfioSmartAccountFactory} from "../ConfioSmartAccountFactory.sol";
import {FreeSmartAccountFactory} from "../script/FreeSmartAccountFactory.s.sol";

interface ISafeFork {
    function nonce() external view returns (uint256);
    function getOwners() external view returns (address[] memory);
    function getThreshold() external view returns (uint256);
    function approveHash(bytes32) external;
    function getTransactionHash(
        address to,
        uint256 value,
        bytes calldata data,
        uint8 operation,
        uint256 safeTxGas,
        uint256 baseGas,
        uint256 gasPrice,
        address gasToken,
        address refundReceiver,
        uint256 nonce
    ) external view returns (bytes32);
    function execTransaction(
        address to,
        uint256 value,
        bytes calldata data,
        uint8 operation,
        uint256 safeTxGas,
        uint256 baseGas,
        uint256 gasPrice,
        address gasToken,
        address payable refundReceiver,
        bytes memory signatures
    ) external payable returns (bool);
}

/// The subset every account implementation (v1 and v2) shares.
interface IAccountFork {
    function owner() external view returns (address);
    function status() external view returns (uint8);
    function billingStatus() external view returns (uint8);
    function plan() external view returns (uint8);
    function nextPlan() external view returns (uint8);
    function paidUntil() external view returns (uint64);
    function noticeStartedAt() external view returns (uint64);
    function feeUsd() external view returns (uint256);
    function subscribe(uint8 plan, uint256 maxFeeUsd) external;
    function collectFee() external;
    function startPaymentNotice() external;
}

interface IERC20Fork {
    function balanceOf(address) external view returns (uint256);
}

contract ConfioSmartAccountFactoryFreeForkTest is Test {
    ConfioSmartAccountFactory constant FACTORY = ConfioSmartAccountFactory(0x339094A17605B842e0b2fc01441204E67020f953);
    ISafeFork constant SAFE = ISafeFork(0xF29A418744E793973BF4eEc676F8a30B2793b623);
    address constant MULTISEND_CALL_ONLY = 0x40A2aCCbd92BCA938b02010E17A5b8929b49130D;
    address constant CUSD = 0x6101cC370635cF2c7f2725EaB010aC407A8d543F;
    address constant CUSD_PLUS = 0x3C29417eb4314155e63d4C7D4507852b87763Ed1;
    address constant USDT = 0x55d398326f99059fF775485246999027B3197955;
    /// Live KMS sponsor (relayer): a cUSD+ sponsor, used as tx.origin.
    address constant KMS = 0xf9f93Ba8ebf50515Ed2729Eb07657c8298cdfc9D;
    bytes32 constant IMPL_SLOT = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc;
    bytes4 constant DOLLARS_COVER = bytes4(keccak256("DollarsCover()"));
    uint256 constant SLOTS = 14;

    bool forked;
    address v1Impl;
    address v2Impl;

    function setUp() public {
        forked = block.chainid == 56 && address(FACTORY).code.length > 0;
        if (!forked) return;
        v1Impl = FACTORY.implementationAt(0);
        v2Impl = FACTORY.implementationAt(1);
    }

    function _now() internal view returns (uint64) {
        return uint64(vm.getBlockTimestamp());
    }

    /// The Safe executes `data` at `to`: owners approveHash up to the
    /// threshold, then anyone executes with pre-validated signatures.
    function _execSafe(address to, bytes memory data, uint8 operation) internal {
        uint256 n = SAFE.nonce();
        bytes32 h = SAFE.getTransactionHash(to, 0, data, operation, 0, 0, 0, address(0), address(0), n);
        address[] memory owners = SAFE.getOwners();
        uint256 k = SAFE.getThreshold();
        address[] memory signers = new address[](k);
        for (uint256 i = 0; i < k; ++i) {
            signers[i] = owners[i];
            vm.prank(owners[i]);
            SAFE.approveHash(h);
        }
        for (uint256 i = 0; i < k; ++i) {
            for (uint256 j = i + 1; j < k; ++j) {
                if (signers[j] < signers[i]) (signers[i], signers[j]) = (signers[j], signers[i]);
            }
        }
        bytes memory sigs;
        for (uint256 i = 0; i < k; ++i) {
            sigs = bytes.concat(sigs, bytes32(uint256(uint160(signers[i]))), bytes32(0), bytes1(0x01));
        }
        vm.prank(KMS, KMS);
        assertTrue(SAFE.execTransaction(to, 0, data, operation, 0, 0, 0, address(0), payable(address(0)), sigs));
        assertEq(SAFE.nonce(), n + 1, "Safe nonce");
    }

    /// Deploys the logic as the script does, then runs its batch through the
    /// Safe. `signedAt` is the script's effectiveAt (past by execution).
    function _upgrade(uint64 signedAt) internal returns (address logic) {
        FreeSmartAccountFactory script = new FreeSmartAccountFactory();
        logic = address(new ConfioSmartAccountFactory(FACTORY.CUSD_PLUS(), FACTORY.STOCK_ROUTER()));
        (,,, bytes memory multiSend) = script.batchCalldata(address(FACTORY), logic, signedAt);
        _execSafe(MULTISEND_CALL_ONLY, multiSend, 1);
    }

    function test_fork_freeUpgrade_throughTheSafe_stateKept_pricesZero() public {
        if (!forked) return;
        assertEq(FACTORY.owner(), address(SAFE));
        bytes32[SLOTS] memory before;
        for (uint256 i = 0; i < SLOTS; ++i) {
            before[i] = vm.load(address(FACTORY), bytes32(i));
        }
        uint256 monthly = FACTORY.feeUsd(1);
        uint256 annual = FACTORY.feeUsd(2);
        assertGt(monthly, 0, "paid before");
        address implementation = FACTORY.implementation();
        bool inheritance = FACTORY.inheritanceEnabled();
        bool relayerPaused = FACTORY.relayerPaused();
        bool cardPaused = FACTORY.cardPaused();
        bool tradePaused = FACTORY.tradePaused();
        bool creationPaused = FACTORY.paused();
        address pendingOwner = FACTORY.pendingOwner();
        uint64 cooldown = FACTORY.claimCooldown();
        uint64 notice = FACTORY.forcedSaleNotice();
        (address venue, address ref) = FACTORY.confioSale();
        console2.log("before: monthly", monthly, "annual", annual);

        // Signed a day before it executes.
        uint64 signedAt = _now() - 1 days;
        address logic = _upgrade(signedAt);

        assertEq(address(uint160(uint256(vm.load(address(FACTORY), IMPL_SLOT)))), logic, "proxy logic");
        for (uint256 i = 0; i < SLOTS; ++i) {
            if (i == 3) continue;
            assertEq(vm.load(address(FACTORY), bytes32(i)), before[i], "slot changed");
        }
        for (uint256 p = 1; p <= 2; ++p) {
            bytes32 base = keccak256(abi.encode(p, uint256(3)));
            // The price in force before becomes `current`; zero is `next`,
            // in force from the execution block.
            assertEq(uint256(vm.load(address(FACTORY), base)), p == 1 ? monthly : annual, "current");
            assertEq(uint256(vm.load(address(FACTORY), bytes32(uint256(base) + 1))), 0, "next");
            assertEq(uint256(vm.load(address(FACTORY), bytes32(uint256(base) + 2))), _now(), "effectiveAt = execution");
        }
        assertEq(FACTORY.feeUsd(1), 0, "monthly free");
        assertEq(FACTORY.feeUsd(2), 0, "annual free");
        (, uint64 at) = FACTORY.scheduledFee(1);
        assertEq(at, 0, "nothing pending");
        assertEq(FACTORY.implementation(), implementation, "implementation unchanged");
        assertEq(FACTORY.implementationCount(), 2);
        assertEq(FACTORY.owner(), address(SAFE));
        assertEq(FACTORY.inheritanceEnabled(), inheritance);
        assertEq(FACTORY.relayerPaused(), relayerPaused);
        assertEq(FACTORY.cardPaused(), cardPaused);
        assertEq(FACTORY.tradePaused(), tradePaused);
        assertEq(FACTORY.paused(), creationPaused);
        assertEq(FACTORY.pendingOwner(), pendingOwner);
        assertEq(FACTORY.claimCooldown(), cooldown);
        assertEq(FACTORY.forcedSaleNotice(), notice);
        (address venue2, address ref2) = FACTORY.confioSale();
        assertEq(venue2, venue);
        assertEq(ref2, ref);

        // A rise still needs the 30-day notice, through the Safe too.
        vm.prank(address(SAFE));
        vm.expectRevert(bytes("notice too short"));
        FACTORY.scheduleFee(1, monthly, _now());
    }

    function test_fork_freeUpgrade_newAccount_subscribesAndRenewsAtZero() public {
        if (!forked) return;
        _upgrade(_now());
        address owner_ = makeAddr("free-fork-owner");
        vm.prank(owner_);
        IAccountFork a = IAccountFork(FACTORY.createAccount());
        assertEq(FACTORY.implementationOf(address(a)), FACTORY.implementation());
        vm.prank(owner_, KMS);
        a.subscribe(2, 0); // annual, maxFee 0, nothing deposited
        assertEq(a.status(), 1, "Active");
        assertEq(a.paidUntil(), _now() + 365 days);
        _renewTwice(a);
    }

    /// Live accounts (FREE_FORK_ACCOUNTS) renew at zero: no dollars move,
    /// paidUntil moves a full period on, notices are refused.
    function test_fork_freeUpgrade_liveAccounts_renewAtZero() public {
        if (!forked) return;
        address[] memory accounts = vm.envOr("FREE_FORK_ACCOUNTS", ",", new address[](0));
        assertGt(accounts.length, 0, "set FREE_FORK_ACCOUNTS to live account addresses");
        _upgrade(_now());
        uint256 renewed;
        uint256 v1Count;
        for (uint256 i = 0; i < accounts.length; ++i) {
            IAccountFork a = IAccountFork(accounts[i]);
            assertTrue(FACTORY.isAccount(address(a)), "not a factory account");
            address impl = FACTORY.implementationOf(address(a));
            uint8 st = a.status();
            console2.log(i, impl == v1Impl ? "v1" : "v2", "status", st);
            assertEq(a.feeUsd(), 0, "account reads zero");
            if (st != 1) continue; // only an Active subscription renews
            uint256 snap = vm.snapshotState();
            _renewTwice(a);
            ++renewed;
            if (impl == v1Impl) ++v1Count;
            vm.revertToState(snap);
        }
        console2.log("renewed live accounts:", renewed, "of which v1:", v1Count);
        assertGt(renewed, 0, "no Active live account to renew");
    }

    function _renewTwice(IAccountFork a) internal {
        uint256 cusdBefore = IERC20Fork(CUSD).balanceOf(address(a));
        uint256 plusBefore = IERC20Fork(CUSD_PLUS).balanceOf(address(a));
        uint256 usdtBefore = IERC20Fork(USDT).balanceOf(address(a));
        for (uint256 r = 0; r < 2; ++r) {
            if (a.paidUntil() > _now()) vm.warp(a.paidUntil());
            if (a.noticeStartedAt() == 0) {
                vm.prank(KMS, KMS);
                vm.expectRevert(DOLLARS_COVER);
                a.startPaymentNotice();
            }
            vm.prank(KMS, KMS);
            a.collectFee();
            uint64 period = a.plan() == 2 ? 365 days : 30 days;
            assertEq(a.paidUntil(), _now() + period, "renewed a full period");
            assertEq(a.noticeStartedAt(), 0);
            assertEq(a.billingStatus(), 0, "Current");
            assertEq(a.status(), 1, "Active");
        }
        assertEq(IERC20Fork(CUSD).balanceOf(address(a)), cusdBefore, "cUSD untouched");
        assertEq(IERC20Fork(CUSD_PLUS).balanceOf(address(a)), plusBefore, "cUSD+ untouched");
        assertEq(IERC20Fork(USDT).balanceOf(address(a)), usdtBefore, "USDT untouched");
    }
}
