// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/**
 * Cuenta inteligente free (decision 43, spec 5.6), NOT RUN. Deploys:
 *
 *   1. ConfioSmartAccountFactory logic: zero is a price, and a price at or
 *      below the one in force may take effect at once (a rise still needs
 *      FEE_CHANGE_DELAY). Nothing else changes; the storage layout is
 *      identical to the live logic's.
 *
 * and prints the ONE Safe transaction (MultiSendCallOnly, DELEGATECALL):
 *
 *   factory.upgradeToAndCall(logic, "")
 *   factory.scheduleFee(1, 0, effectiveAt)     Monthly -> 0
 *   factory.scheduleFee(2, 0, effectiveAt)     Annual  -> 0
 *
 * effectiveAt is the time this script runs. The Safe executes later, so it
 * is already past by then; the new logic takes a past effectiveAt as "now"
 * for a price that does not rise, so the batch lands whenever it executes
 * and the price is zero from that block on. No reinitializer runs (the
 * hands-off initializeV2 is spent and stays spent). No account is replaced
 * and no owner signs anything: every account reads the price live.
 *
 * Rehearsed on a mainnet fork by test/ConfioSmartAccountFactory.Free.fork.t.sol,
 * which executes this exact batch through the real Safe.
 *
 * NEVER broadcast from a laptop (README.md, "Deploy"). Dry run:
 *   SMART_ACCOUNT_FACTORY_ADDRESS=0x339094A17605B842e0b2fc01441204E67020f953 \
 *   forge script script/FreeSmartAccountFactory.s.sol --rpc-url https://bsc-dataseed.bnbchain.org --sender <deployer>
 * Batch for an already deployed logic (view, no deployment):
 *   ... --sig "batch(address)" <logic>
 */
import {Script, console2} from "forge-std/Script.sol";
import {UUPSUpgradeable} from "@openzeppelin/contracts-upgradeable/proxy/utils/UUPSUpgradeable.sol";
import {ConfioSmartAccountFactory} from "../ConfioSmartAccountFactory.sol";

contract FreeSmartAccountFactory is Script {
    address constant SAFE = 0xF29A418744E793973BF4eEc676F8a30B2793b623;
    address constant FACTORY_PROXY = 0x339094A17605B842e0b2fc01441204E67020f953;
    address constant CUSD_PLUS = 0x3C29417eb4314155e63d4C7D4507852b87763Ed1;
    address constant STOCK_ROUTER = 0x40c8e134BCAf44EEf9e7D184846F36c9862329c3;
    /// Canonical Safe v1.3.0 MultiSendCallOnly on BSC (works with the v1.4.1
    /// Safe; the hands-off batch used it).
    address constant MULTISEND_CALL_ONLY = 0x40A2aCCbd92BCA938b02010E17A5b8929b49130D;
    bytes32 constant UUPS_SLOT = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc;

    function run() external {
        require(block.chainid == 56, "BSC mainnet only");
        ConfioSmartAccountFactory factory = _factory();
        _preChecks(factory);

        vm.startBroadcast();
        // Same immutables as the live logic (an upgrade must pass them).
        ConfioSmartAccountFactory logic = new ConfioSmartAccountFactory(CUSD_PLUS, STOCK_ROUTER);
        vm.stopBroadcast();

        console2.log("ConfioSmartAccountFactory (free logic):", address(logic));
        _print(factory, address(logic));
    }

    /// The batch for a logic deployed earlier (checks it, deploys nothing).
    function batch(address logic) external {
        require(block.chainid == 56, "BSC mainnet only");
        ConfioSmartAccountFactory factory = _factory();
        _preChecks(factory);
        _print(factory, logic);
    }

    /// The three inner calls and the MultiSendCallOnly calldata.
    function batchCalldata(address factory, address logic, uint64 effectiveAt)
        public
        pure
        returns (bytes memory upgrade, bytes memory monthly, bytes memory annual, bytes memory multiSend)
    {
        upgrade = abi.encodeCall(UUPSUpgradeable.upgradeToAndCall, (logic, ""));
        monthly = abi.encodeCall(ConfioSmartAccountFactory.scheduleFee, (uint8(1), uint256(0), effectiveAt));
        annual = abi.encodeCall(ConfioSmartAccountFactory.scheduleFee, (uint8(2), uint256(0), effectiveAt));
        bytes memory payload = bytes.concat(_packed(factory, upgrade), _packed(factory, monthly), _packed(factory, annual));
        multiSend = abi.encodeWithSignature("multiSend(bytes)", payload);
    }

    function _packed(address to, bytes memory data) internal pure returns (bytes memory) {
        return abi.encodePacked(uint8(0), to, uint256(0), uint256(data.length), data);
    }

    function _factory() internal view returns (ConfioSmartAccountFactory) {
        return ConfioSmartAccountFactory(vm.envAddress("SMART_ACCOUNT_FACTORY_ADDRESS"));
    }

    function _preChecks(ConfioSmartAccountFactory factory) internal view {
        require(address(factory) == FACTORY_PROXY, "not the Cuenta inteligente factory proxy");
        require(factory.owner() == SAFE, "factory not Safe-owned");
        require(factory.CUSD_PLUS() == CUSD_PLUS && factory.STOCK_ROUTER() == STOCK_ROUTER, "factory immutables");
        require(factory.implementationCount() == 2, "expected the hands-off factory (two implementations)");
    }

    /// Runs the three calls as the Safe on the local simulation (never
    /// broadcast) and requires both prices to end at zero: a logic that is
    /// not this source would make the Safe batch revert.
    function _simulate(
        ConfioSmartAccountFactory factory,
        bytes memory upgrade,
        bytes memory monthly,
        bytes memory annual
    ) internal {
        uint256 snap = vm.snapshotState();
        bytes[3] memory calls = [upgrade, monthly, annual];
        for (uint256 i = 0; i < 3; ++i) {
            vm.prank(SAFE);
            (bool ok,) = address(factory).call(calls[i]);
            require(ok, "batch call reverts in simulation");
        }
        require(factory.feeUsd(1) == 0 && factory.feeUsd(2) == 0, "prices not zero after the batch");
        vm.revertToState(snap);
    }

    function _print(ConfioSmartAccountFactory factory, address logic) internal {
        require(logic.code.length > 0, "logic not deployed");
        ConfioSmartAccountFactory l = ConfioSmartAccountFactory(logic);
        require(l.CUSD_PLUS() == CUSD_PLUS && l.STOCK_ROUTER() == STOCK_ROUTER, "logic immutables");
        require(l.proxiableUUID() == UUPS_SLOT, "logic not UUPS");
        require(l.FEE_CHANGE_DELAY() == 30 days, "logic delay");
        address live = address(uint160(uint256(vm.load(address(factory), UUPS_SLOT))));
        require(live != logic, "already upgraded");

        uint64 effectiveAt = uint64(block.timestamp);
        (bytes memory upgrade, bytes memory monthly, bytes memory annual, bytes memory multiSend) =
            batchCalldata(address(factory), logic, effectiveAt);
        _simulate(factory, upgrade, monthly, annual);
        console2.log("live logic (before):", live);
        console2.log("prices now (monthly, annual):", factory.feeUsd(1), factory.feeUsd(2));
        console2.log("effectiveAt (past by execution; taken as now):", effectiveAt);
        console2.log("inner 1: to factory proxy", address(factory), "upgradeToAndCall(logic, 0x)");
        console2.logBytes(upgrade);
        console2.log("inner 2: to factory proxy, scheduleFee(1, 0, effectiveAt)");
        console2.logBytes(monthly);
        console2.log("inner 3: to factory proxy, scheduleFee(2, 0, effectiveAt)");
        console2.logBytes(annual);
        console2.log("Safe tx: to MultiSendCallOnly", MULTISEND_CALL_ONLY, "operation 1 (DELEGATECALL), value 0, data:");
        console2.logBytes(multiSend);
        console2.log("After execution: factory.feeUsd(1) == 0, factory.feeUsd(2) == 0, implementation unchanged.");
    }
}
