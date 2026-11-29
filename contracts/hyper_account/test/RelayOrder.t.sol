// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Test} from "forge-std/Test.sol";
import {RelayOrder} from "../RelayOrder.sol";
import {RelayFixtures} from "./RelayFixtures.sol";

contract RelayOrderHarness {
    function id(RelayOrder.Order calldata o) external pure returns (bytes32) {
        return RelayOrder.id(o);
    }

    function signedBy(bytes32 orderId, bytes calldata sig, address solver) external pure returns (bool) {
        return RelayOrder.signedBy(orderId, sig, solver);
    }
}

/// Against orders Relay itself returned and signed (recorded quotes).
contract RelayOrderTest is Test {
    RelayOrderHarness h = new RelayOrderHarness();
    address constant SOLVER = 0xf70da97812CB96acDF810712Aa562db8dfA3dbEF;

    function test_the_open_order_hashes_to_relays_id_and_is_signed_by_the_solver() public view {
        (RelayOrder.Order memory o, bytes32 orderId, bytes memory sig) = RelayFixtures.open_bsc_to_hypercore();
        assertEq(h.id(o), orderId);
        assertTrue(h.signedBy(orderId, sig, SOLVER));
    }

    function test_the_return_order_hashes_to_relays_id_and_is_signed_by_the_solver() public view {
        (RelayOrder.Order memory o, bytes32 orderId, bytes memory sig) = RelayFixtures.return_hyperevm_to_bsc();
        assertEq(h.id(o), orderId);
        assertTrue(h.signedBy(orderId, sig, SOLVER));
    }

    function test_any_changed_term_is_another_order() public view {
        (RelayOrder.Order memory o, bytes32 orderId,) = RelayFixtures.return_hyperevm_to_bsc();
        o.output.payments[0].recipient = abi.encodePacked(address(0xbad));
        assertTrue(h.id(o) != orderId);
        (o, orderId,) = RelayFixtures.return_hyperevm_to_bsc();
        o.inputs[0].refunds[0].recipient = abi.encodePacked(address(0xbad));
        assertTrue(h.id(o) != orderId);
        (o, orderId,) = RelayFixtures.return_hyperevm_to_bsc();
        o.output.calls = new bytes[](1);
        assertTrue(h.id(o) != orderId);
    }

    function test_another_signer_or_a_bad_signature_is_refused() public view {
        (, bytes32 orderId, bytes memory sig) = RelayFixtures.open_bsc_to_hypercore();
        assertFalse(h.signedBy(orderId, sig, address(0xbad)));
        assertFalse(h.signedBy(orderId, sig, address(0)));
        assertFalse(h.signedBy(bytes32(uint256(orderId) ^ 1), sig, SOLVER));
        assertFalse(h.signedBy(orderId, hex"1234", SOLVER));
    }
}
