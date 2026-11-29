// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ECDSA} from "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import {MessageHashUtils} from "@openzeppelin/contracts/utils/cryptography/MessageHashUtils.sol";

/// Relay's settlement order (protocol v2, order version "v1"), as its quote
/// returns it in `protocol.v2.orderData`.
///
/// Relay's depository takes `depositErc20(depositor, token, amount, id)` and
/// no recipient: the recipient is inside the order `id` is the hash of. So a
/// contract that deposits must check the order itself: `id` is the order's
/// EIP-712 hashStruct (no domain, Relay's `getOrderId`), signed with eth_sign
/// by Relay's solver. Mirrors cusd_plus/perps_relay.py (`_ORDER_TYPES`,
/// `order_id`, `authenticate_order`), which the server checks every quote
/// with; tested against recorded quotes (test/fixtures).
library RelayOrder {
    struct InputPayment {
        string chainId;
        bytes currency;
        uint256 amount;
        uint256 weight;
    }

    struct InputRefund {
        string chainId;
        bytes recipient;
        bytes currency;
        uint256 minimumAmount;
        uint32 deadline;
        bytes extraData;
    }

    struct Input {
        InputPayment payment;
        InputRefund[] refunds;
    }

    struct OutputPayment {
        bytes recipient;
        bytes currency;
        uint256 minimumAmount;
        uint256 expectedAmount;
    }

    struct Output {
        string chainId;
        OutputPayment[] payments;
        uint32 deadline;
        bytes[] calls;
        bytes extraData;
    }

    struct Fee {
        string recipientChainId;
        bytes recipient;
        string currencyChainId;
        bytes currency;
        uint256 amount;
    }

    struct Order {
        string version;
        string solverChainId;
        address solver;
        uint256 salt;
        Input[] inputs;
        Output output;
        Fee[] fees;
    }

    // Each type string is the struct followed by its dependencies in
    // alphabetical order (EIP-712), exactly as perps_relay._type_string.
    bytes constant FEE_T = "Fee(string recipientChainId,bytes recipient,string currencyChainId,bytes currency,uint256 amount)";
    bytes constant INPUT_PAYMENT_T = "InputPayment(string chainId,bytes currency,uint256 amount,uint256 weight)";
    bytes constant INPUT_REFUND_T =
        "InputRefund(string chainId,bytes recipient,bytes currency,uint256 minimumAmount,uint32 deadline,bytes extraData)";
    bytes constant OUTPUT_PAYMENT_T =
        "OutputPayment(bytes recipient,bytes currency,uint256 minimumAmount,uint256 expectedAmount)";
    bytes constant INPUT_T = "Input(InputPayment payment,InputRefund[] refunds)";
    bytes constant OUTPUT_T = "Output(string chainId,OutputPayment[] payments,uint32 deadline,bytes[] calls,bytes extraData)";
    bytes constant ORDER_T =
        "Order(string version,string solverChainId,address solver,uint256 salt,Input[] inputs,Output output,Fee[] fees)";

    bytes32 constant FEE_TYPEHASH = keccak256(FEE_T);
    bytes32 constant INPUT_PAYMENT_TYPEHASH = keccak256(INPUT_PAYMENT_T);
    bytes32 constant INPUT_REFUND_TYPEHASH = keccak256(INPUT_REFUND_T);
    bytes32 constant OUTPUT_PAYMENT_TYPEHASH = keccak256(OUTPUT_PAYMENT_T);
    bytes32 constant INPUT_TYPEHASH = keccak256(abi.encodePacked(INPUT_T, INPUT_PAYMENT_T, INPUT_REFUND_T));
    bytes32 constant OUTPUT_TYPEHASH = keccak256(abi.encodePacked(OUTPUT_T, OUTPUT_PAYMENT_T));
    bytes32 constant ORDER_TYPEHASH = keccak256(
        abi.encodePacked(ORDER_T, FEE_T, INPUT_T, INPUT_PAYMENT_T, INPUT_REFUND_T, OUTPUT_T, OUTPUT_PAYMENT_T)
    );

    /// The order's id: Relay's hashStruct of it.
    function id(Order calldata o) internal pure returns (bytes32) {
        bytes32[] memory inputs = new bytes32[](o.inputs.length);
        for (uint256 i; i < o.inputs.length; ++i) {
            inputs[i] = _input(o.inputs[i]);
        }
        bytes32[] memory fees = new bytes32[](o.fees.length);
        for (uint256 i; i < o.fees.length; ++i) {
            Fee calldata f = o.fees[i];
            fees[i] = keccak256(
                abi.encode(
                    FEE_TYPEHASH,
                    keccak256(bytes(f.recipientChainId)),
                    keccak256(f.recipient),
                    keccak256(bytes(f.currencyChainId)),
                    keccak256(f.currency),
                    f.amount
                )
            );
        }
        return keccak256(
            abi.encode(
                ORDER_TYPEHASH,
                keccak256(bytes(o.version)),
                keccak256(bytes(o.solverChainId)),
                o.solver,
                o.salt,
                keccak256(abi.encodePacked(inputs)),
                _output(o.output),
                keccak256(abi.encodePacked(fees))
            )
        );
    }

    function _input(Input calldata input) private pure returns (bytes32) {
        InputPayment calldata p = input.payment;
        bytes32 payment = keccak256(
            abi.encode(INPUT_PAYMENT_TYPEHASH, keccak256(bytes(p.chainId)), keccak256(p.currency), p.amount, p.weight)
        );
        bytes32[] memory refunds = new bytes32[](input.refunds.length);
        for (uint256 i; i < input.refunds.length; ++i) {
            InputRefund calldata r = input.refunds[i];
            refunds[i] = keccak256(
                abi.encode(
                    INPUT_REFUND_TYPEHASH,
                    keccak256(bytes(r.chainId)),
                    keccak256(r.recipient),
                    keccak256(r.currency),
                    r.minimumAmount,
                    r.deadline,
                    keccak256(r.extraData)
                )
            );
        }
        return keccak256(abi.encode(INPUT_TYPEHASH, payment, keccak256(abi.encodePacked(refunds))));
    }

    function _output(Output calldata out) private pure returns (bytes32) {
        bytes32[] memory payments = new bytes32[](out.payments.length);
        for (uint256 i; i < out.payments.length; ++i) {
            OutputPayment calldata p = out.payments[i];
            payments[i] = keccak256(
                abi.encode(
                    OUTPUT_PAYMENT_TYPEHASH, keccak256(p.recipient), keccak256(p.currency), p.minimumAmount, p.expectedAmount
                )
            );
        }
        bytes32[] memory calls = new bytes32[](out.calls.length);
        for (uint256 i; i < out.calls.length; ++i) {
            calls[i] = keccak256(out.calls[i]);
        }
        return keccak256(
            abi.encode(
                OUTPUT_TYPEHASH,
                keccak256(bytes(out.chainId)),
                keccak256(abi.encodePacked(payments)),
                out.deadline,
                keccak256(abi.encodePacked(calls)),
                keccak256(out.extraData)
            )
        );
    }

    /// `signature` is `solver`'s eth_sign of `orderId` (as Relay returns it
    /// in `orderSignature`).
    function signedBy(bytes32 orderId, bytes calldata signature, address solver) internal pure returns (bool) {
        (address signer, ECDSA.RecoverError err,) =
            ECDSA.tryRecover(MessageHashUtils.toEthSignedMessageHash(orderId), signature);
        return err == ECDSA.RecoverError.NoError && signer == solver && solver != address(0);
    }

    function same(string calldata a, string memory b) internal pure returns (bool) {
        return keccak256(bytes(a)) == keccak256(bytes(b));
    }

    /// An address in an order (`bytes`, 20 bytes) is exactly `who`.
    function isAddress(bytes calldata raw, address who) internal pure returns (bool) {
        return raw.length == 20 && address(bytes20(raw)) == who;
    }
}
