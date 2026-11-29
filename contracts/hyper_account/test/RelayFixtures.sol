// SPDX-License-Identifier: MIT
// Generated from test/fixtures/*.json (recorded Relay /quote/v2 answers, placeholder addresses).
pragma solidity ^0.8.26;

import {RelayOrder} from "../RelayOrder.sol";

library RelayFixtures {
    function open_bsc_to_hypercore() internal pure returns (RelayOrder.Order memory o, bytes32 orderId, bytes memory sig) {
        o.version = "v1";
        o.solverChainId = "base";
        o.solver = address(uint160(uint256(0x000000000000000000000000f70da97812cb96acdf810712aa562db8dfa3dbef)));
        o.salt = 73449586708167291453860395441187131939288518305089390669577895268285105305695;
        o.inputs = new RelayOrder.Input[](1);
        o.inputs[0].payment = RelayOrder.InputPayment("bnb", hex"55d398326f99059ff775485246999027b3197955", 100000000000000000000, 1);
        o.inputs[0].refunds = new RelayOrder.InputRefund[](2);
        o.inputs[0].refunds[0] = RelayOrder.InputRefund("bnb", hex"00000000000000000000000000000000000000b5", hex"55d398326f99059ff775485246999027b3197955", 0, 1796514238, hex"0000000000000000000000000729e2a4716d9f7dd17858d5d504426d228697f7");
        o.inputs[0].refunds[1] = RelayOrder.InputRefund("hyperliquid", hex"00000000000000000000000000000000000000c1", hex"00000000000000000000000000000000", 0, 1796514238, hex"");
        o.output.chainId = "hyperliquid";
        o.output.payments = new RelayOrder.OutputPayment[](1);
        o.output.payments[0] = RelayOrder.OutputPayment(hex"00000000000000000000000000000000000000c1", hex"00000000000000000000000000000000", 9661416100, 9858587800);
        o.output.deadline = 1796514238;
        o.output.calls = new bytes[](0);
        o.output.extraData = hex"";
        o.fees = new RelayOrder.Fee[](0);
        orderId = 0x2e2deba3409c53bf6795dde420e34ef49998a20e6068e78a3cb5559924c773e1;
        sig = hex"d2f3fdd50f7783dcc9e74c1a48ec2b6495938b4cab08a2e4ea9ff9f3437b72c40892706b6cd9f16f83595787b8b6bc100076f45898c48ce98a01915963815ce21c";
    }

    function return_hyperevm_to_bsc() internal pure returns (RelayOrder.Order memory o, bytes32 orderId, bytes memory sig) {
        o.version = "v1";
        o.solverChainId = "base";
        o.solver = address(uint160(uint256(0x000000000000000000000000f70da97812cb96acdf810712aa562db8dfa3dbef)));
        o.salt = 30233952071748941968903137021049511837845125690526374718480143906441541463807;
        o.inputs = new RelayOrder.Input[](1);
        o.inputs[0].payment = RelayOrder.InputPayment("hyperevm", hex"b88339cb7199b77e23db6e890353e22632ba630f", 100000000, 1);
        o.inputs[0].refunds = new RelayOrder.InputRefund[](2);
        o.inputs[0].refunds[0] = RelayOrder.InputRefund("hyperevm", hex"00000000000000000000000000000000000000c1", hex"b88339cb7199b77e23db6e890353e22632ba630f", 0, 1796514237, hex"0000000000000000000000000729e2a4716d9f7dd17858d5d504426d228697f7");
        o.inputs[0].refunds[1] = RelayOrder.InputRefund("bnb", hex"00000000000000000000000000000000000000b5", hex"55d398326f99059ff775485246999027b3197955", 0, 1796514237, hex"0000000000000000000000000729e2a4716d9f7dd17858d5d504426d228697f7");
        o.output.chainId = "bnb";
        o.output.payments = new RelayOrder.OutputPayment[](1);
        o.output.payments[0] = RelayOrder.OutputPayment(hex"00000000000000000000000000000000000000b5", hex"55d398326f99059ff775485246999027b3197955", 97735841843184829484, 99730450860392683147);
        o.output.deadline = 1796514237;
        o.output.calls = new bytes[](0);
        o.output.extraData = hex"0000000000000000000000000729e2a4716d9f7dd17858d5d504426d228697f7";
        o.fees = new RelayOrder.Fee[](0);
        orderId = 0xa746a23d22de57de1b871dd820648df74f4df5ccce306ca1c6ebcb3fbe38541d;
        sig = hex"8e7e4d5006db18db932c1b9b69e4195292dfafac141010c3a9383166fa5ba66a22aa66081ef184b0d8258973ca91002a6bb3b3c0ba1281437b3ae55b57dc9cdf1b";
    }

}
