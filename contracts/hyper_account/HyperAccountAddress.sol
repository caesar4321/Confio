// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

/// The one formula for a member's ConfioHyperAccount address, used by the
/// HyperEVM factory (to deploy and predict) and by BSC's
/// ConfioFuturosSpender (to know where it may pay): CREATE2 from the
/// factory, salt keccak(owner, home), and the account's init code hash
/// (the init code takes no arguments).
library HyperAccountAddress {
    function salt(address owner, address home) internal pure returns (bytes32) {
        return keccak256(abi.encode(owner, home));
    }

    function compute(address factory, bytes32 initCodeHash, address owner, address home) internal pure returns (address) {
        return address(uint160(uint256(keccak256(abi.encodePacked(bytes1(0xff), factory, salt(owner, home),
            initCodeHash)))));
    }
}
