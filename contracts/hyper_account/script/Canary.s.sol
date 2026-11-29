// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Script, console} from "forge-std/Script.sol";
import {ConfioHyperAccountFactory} from "../ConfioHyperAccountFactory.sol";

/// Canary step 1 (docs/designs/futuros-canary.md): deploy a factory and the
/// founder's own ConfioHyperAccount on HyperEVM mainnet, with the founder's
/// wallet as owner and the founder's own BSC address as home. Run by the
/// founder with their own signer (never a key on disk here):
///
///   forge script script/Canary.s.sol --sig "deploy(address,address)" <HOME_ON_BSC> <OWNER> \
///     --rpc-url https://rpc.hyperliquid.xyz/evm --broadcast --sender <OWNER> --ledger   (or --account <keystore>)
///
/// The broadcaster is the owner. Relay's pinned solver, its HyperEVM
/// depository and Circle's USDC are the values recorded 2026-11-28.
contract Canary is Script {
    address constant SOLVER = 0xf70da97812CB96acDF810712Aa562db8dfA3dbEF;
    address constant DEPOSITORY = 0x4cD00E387622C35bDDB9b4c962C136462338BC31;
    address constant USDC = 0xb88339CB7199b77E23DB6E890353E22632Ba630f;

    function deploy(address home, address expectedOwner) external {
        require(block.chainid == 999, "HyperEVM mainnet only");
        require(home != address(0), "home");
        vm.startBroadcast();
        (, address owner,) = vm.readCallers();
        // The signer must be the owner the founder means (the same key on BSC and HyperEVM).
        require(owner == expectedOwner, "the signer is not the expected owner");
        ConfioHyperAccountFactory factory = new ConfioHyperAccountFactory(SOLVER, DEPOSITORY, USDC);
        address account = factory.create(owner, home);
        vm.stopBroadcast();
        console.log("factory", address(factory));
        console.log("account", account);
        console.log("owner", owner);
        console.log("home", home);
        console.logBytes32(factory.INIT_CODE_HASH());
    }
}
