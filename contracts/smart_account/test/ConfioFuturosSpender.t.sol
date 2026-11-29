// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {ConfioFuturosSpender} from "../ConfioFuturosSpender.sol";
import {IConfioSmartAccount} from "../interfaces/IConfioSmartAccount.sol";
import {ConfioSmartAccount} from "../ConfioSmartAccount.sol";
import {RelayOrder} from "hyper-account/RelayOrder.sol";
import {SmartAccountBase} from "./Base.t.sol";

/// Records what a Relay deposit received.
contract MockRelayDepository {
    address public lastDepositor;
    address public lastToken;
    uint256 public lastAmount;
    bytes32 public lastId;

    function depositErc20(address depositor, address token, uint256 amount, bytes32 id) external {
        IERC20(token).transferFrom(msg.sender, address(this), amount);
        (lastDepositor, lastToken, lastAmount, lastId) = (depositor, token, amount, id);
    }
}

/// Futuros for agents, BSC side: the spender pulls exactly the open's money
/// from the owner's "Futuros" Card rule (the normal 0.9% exit, against the
/// signed cap) and deposits all of it to Relay for an order that pays only
/// the owner's own ConfioHyperAccount. Against the REAL account and factory.
contract ConfioFuturosSpenderTest is SmartAccountBase {
    uint256 constant SOLVER_PK = 0x501;
    uint256 constant STRANGER_PK = 0x5743;
    address operator = makeAddr("futurosOperator");
    address hyperFactory = makeAddr("hyperFactory");
    bytes32 constant INIT_HASH = keccak256("ConfioHyperAccount init code");
    ConfioFuturosSpender spender;
    MockRelayDepository depository;
    address hyper;
    uint256 ruleId;

    function setUp() public override {
        super.setUp();
        _subscribedMonthly(1_000e18);
        depository = new MockRelayDepository();
        spender = new ConfioFuturosSpender(operator, IERC20(address(usdt)), address(depository), vm.addr(SOLVER_PK),
            hyperFactory, INIT_HASH);
        vm.prank(safe);
        factory.setCardSpender(address(spender), true);
        IConfioSmartAccount.RuleInput memory r = _rule(IConfioSmartAccount.RuleKind.Card, address(cusd), 300e18);
        r.frequency = IConfioSmartAccount.Frequency.Monthly;
        r.payee = address(spender);
        vm.prank(alice, relayer);
        ruleId = acct.createRule(r);
        hyper = spender.hyperAccountOf(alice, address(acct));
    }

    function orderId(RelayOrder.Order calldata o) external pure returns (bytes32) {
        return RelayOrder.id(o);
    }

    function _order(uint256 usdtOut) internal view returns (RelayOrder.Order memory o) {
        o.version = "v1";
        o.solverChainId = "base";
        o.solver = vm.addr(SOLVER_PK);
        o.salt = 11;
        o.inputs = new RelayOrder.Input[](1);
        o.inputs[0].payment = RelayOrder.InputPayment("bnb", abi.encodePacked(address(usdt)), usdtOut, 1);
        o.inputs[0].refunds = new RelayOrder.InputRefund[](2);
        o.inputs[0].refunds[0] = RelayOrder.InputRefund("bnb", abi.encodePacked(address(acct)),
            abi.encodePacked(address(usdt)), 0, uint32(vm.getBlockTimestamp() + 3600), hex"");
        o.inputs[0].refunds[1] = RelayOrder.InputRefund("hyperliquid", abi.encodePacked(hyper),
            abi.encodePacked(bytes16(0)), 0, uint32(vm.getBlockTimestamp() + 3600), hex"");
        o.output.chainId = "hyperliquid";
        o.output.payments = new RelayOrder.OutputPayment[](1);
        o.output.payments[0] = RelayOrder.OutputPayment(abi.encodePacked(hyper), abi.encodePacked(bytes16(0)),
            usdtOut / 1e10 * 99 / 100, usdtOut / 1e10);
        o.output.deadline = uint32(vm.getBlockTimestamp() + 3600);
        o.output.calls = new bytes[](0);
        o.output.extraData = hex"";
        o.fees = new RelayOrder.Fee[](0);
    }

    function _sig(uint256 pk, RelayOrder.Order memory o) internal view returns (bytes memory) {
        (uint8 v, bytes32 r, bytes32 s) =
            vm.sign(pk, keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", this.orderId(o))));
        return abi.encodePacked(r, s, v);
    }

    function _pull(uint256 usdtOut, RelayOrder.Order memory o, bytes memory sig) internal {
        _pull(usdtOut, o, sig, false);
    }

    function _pull(uint256 usdtOut, RelayOrder.Order memory o, bytes memory sig, bool first) internal {
        vm.prank(operator, operator);
        spender.pullToHyper(address(acct), ruleId, usdtOut, o, sig, first);
    }

    function _refused(uint256 usdtOut, RelayOrder.Order memory o, bytes memory sig) internal {
        vm.prank(operator, operator);
        vm.expectRevert(ConfioFuturosSpender.BadOrder.selector);
        spender.pullToHyper(address(acct), ruleId, usdtOut, o, sig, false);
    }

    function test_the_hyper_account_is_the_create2_address_of_owner_and_home() public {
        bytes32 salt = keccak256(abi.encode(alice, address(acct)));
        address expected = address(uint160(uint256(keccak256(abi.encodePacked(bytes1(0xff), hyperFactory, salt, INIT_HASH)))));
        assertEq(hyper, expected);
        assertTrue(spender.hyperAccountOf(alice, makeAddr("otherHome")) != hyper);
    }

    function test_a_pull_pays_the_exit_fee_and_deposits_all_of_it_for_the_owners_account() public {
        uint256 net = 99.1e18;
        uint256 fees = cusd.accruedExitFees();
        RelayOrder.Order memory o = _order(net);
        _pull(net, o, _sig(SOLVER_PK, o));
        assertEq(usdt.balanceOf(address(depository)), net, "all of it reached Relay");
        assertEq(depository.lastAmount(), net);
        assertEq(depository.lastDepositor(), address(acct));
        assertEq(depository.lastId(), this.orderId(o));
        assertEq(usdt.balanceOf(address(spender)), 0, "nothing stays with the spender");
        assertEq(usdt.allowance(address(spender), address(depository)), 0);
        assertEq(acct.cardSpentUsd(ruleId), 100e18, "the gross counts against the cap");
        assertEq(cusd.accruedExitFees() - fees, 0.9e18, "the full 0.9% exit");
    }

    function test_any_order_that_does_not_pay_the_owners_account_is_refused() public {
        uint256 net = 50e18;
        RelayOrder.Order memory o;
        o = _order(net);
        o.output.payments[0].recipient = abi.encodePacked(makeAddr("attacker"));
        _refused(net, o, _sig(SOLVER_PK, o));
        o = _order(net);
        o.inputs[0].refunds[0].recipient = abi.encodePacked(makeAddr("attacker"));
        _refused(net, o, _sig(SOLVER_PK, o));
        o = _order(net);
        o.inputs[0].refunds[1].chainId = "bnb"; // the hyper account's address, on BSC
        _refused(net, o, _sig(SOLVER_PK, o));
        o = _order(net);
        o.output.calls = new bytes[](1);
        _refused(net, o, _sig(SOLVER_PK, o));
        o = _order(net);
        o.fees = new RelayOrder.Fee[](1);
        _refused(net, o, _sig(SOLVER_PK, o));
        o = _order(net + 1);
        _refused(net, o, _sig(SOLVER_PK, o)); // another amount than the pull
        o = _order(net);
        o.output.payments[0].minimumAmount = net / 1e10 * 95 / 100 - 1.2e8 - 1;
        _refused(net, o, _sig(SOLVER_PK, o));
        o = _order(net);
        o.output.chainId = "arbitrum";
        _refused(net, o, _sig(SOLVER_PK, o));
        o = _order(net);
        o.output.payments[0].currency = abi.encodePacked(address(usdt));
        _refused(net, o, _sig(SOLVER_PK, o));
        o = _order(net);
        _refused(net, o, _sig(STRANGER_PK, o)); // not the pinned solver
        o = _order(net);
        o.output.deadline = uint32(vm.getBlockTimestamp());
        _refused(net, o, _sig(SOLVER_PK, o));
        assertEq(acct.cardSpentUsd(ruleId), 0, "nothing was pulled");
    }

    function test_only_a_first_open_may_lose_the_activation_charge() public {
        uint256 net = 12e18;
        RelayOrder.Order memory o = _order(net);
        o.output.payments[0].minimumAmount = net / 1e10 * 97 / 100 - 1.2e8;
        bytes memory sig = _sig(SOLVER_PK, o);
        _refused(net, o, sig); // not the first deposit: the plain 3% floor
        _pull(net, o, sig, true);
        assertEq(depository.lastAmount(), net);
    }

    function test_an_order_is_paid_once_and_needs_a_refund() public {
        RelayOrder.Order memory o = _order(20e18);
        bytes memory sig = _sig(SOLVER_PK, o);
        _pull(20e18, o, sig);
        _refused(20e18, o, sig);
        o = _order(20e18);
        o.salt = 12;
        o.inputs[0].refunds = new RelayOrder.InputRefund[](0);
        _refused(20e18, o, _sig(SOLVER_PK, o));
    }

    function test_only_the_operator_and_never_above_the_cap() public {
        RelayOrder.Order memory o = _order(50e18);
        bytes memory sig = _sig(SOLVER_PK, o);
        vm.prank(makeAddr("someone"), makeAddr("someone"));
        vm.expectRevert(ConfioFuturosSpender.NotOperator.selector);
        spender.pullToHyper(address(acct), ruleId, 50e18, o, sig, false);
        vm.prank(operator); // a contract the operator called, not the operator's own transaction
        vm.expectRevert(ConfioFuturosSpender.NotOperator.selector);
        spender.pullToHyper(address(acct), ruleId, 50e18, o, sig, false);
        o = _order(299e18); // 299 / 0.991 > the 300 cap
        sig = _sig(SOLVER_PK, o);
        vm.prank(operator, operator);
        vm.expectRevert(ConfioSmartAccount.CapExceeded.selector);
        spender.pullToHyper(address(acct), ruleId, 299e18, o, sig, false);
    }

    function test_constructor_refuses_zeroes() public {
        vm.expectRevert(ConfioFuturosSpender.BadTarget.selector);
        new ConfioFuturosSpender(address(0), IERC20(address(usdt)), address(depository), vm.addr(SOLVER_PK), hyperFactory, INIT_HASH);
        vm.expectRevert(ConfioFuturosSpender.BadTarget.selector);
        new ConfioFuturosSpender(operator, IERC20(address(usdt)), address(depository), vm.addr(SOLVER_PK), hyperFactory, bytes32(0));
    }
}
