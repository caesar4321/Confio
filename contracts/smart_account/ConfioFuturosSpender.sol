// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {RelayOrder} from "hyper-account/RelayOrder.sol";
import {HyperAccountAddress} from "hyper-account/HyperAccountAddress.sol";
import {IConfioSmartAccount} from "./interfaces/IConfioSmartAccount.sol";

interface IRelayDepositoryBsc {
    function depositErc20(address depositor, address token, uint256 amount, bytes32 id) external;
}

/// The card spender for Futuros for agents
/// (docs/designs/futuros-agent-account.md §3, §5).
///
/// An owner's "Futuros" Card rule names this contract as its payee; the Safe
/// allowlists it in the factory. For one open, Confío's operator calls
/// `pullToHyper`: the account's own `cardPull` sends exactly `usdtOut` USDT
/// here (the normal 0.9% exit, counted against the owner's signed cap), and
/// in the same transaction all of it goes into Relay's BSC depository for an
/// order that pays the owner's own ConfioHyperAccount on HyperCore. The
/// order is checked here term by term (Relay's depository takes no
/// recipient: it is inside the order): one input of exactly this USDT,
/// output to that account only, refunds only to the Cuenta inteligente or to
/// that account, no calls, no fees, signed by the pinned solver.
///
/// The owner's ConfioHyperAccount address is computed, never told: the
/// HyperEVM factory deploys it with CREATE2 from (owner, home) and an init
/// code without arguments, so `HYPER_FACTORY` and `HYPER_INIT_CODE_HASH`
/// determine it. A compromised operator key can pull at most the owner's
/// cap into the owner's own contract; nothing here is upgradeable or
/// ownable.
contract ConfioFuturosSpender {
    using SafeERC20 for IERC20;

    string constant BNB = "bnb";
    string constant HYPERLIQUID = "hyperliquid";
    /// HyperCore USDC in Relay's orders: 16 zero bytes, 8 decimals.
    bytes16 constant HL_USDC = bytes16(0);
    uint256 public constant MAX_SLIPPAGE_BPS = 300;
    /// Hyperliquid's one-time new-account charge, taken from a first deposit
    /// (8 decimals): allowed only when the operator says it is the first (the
    /// server reads coreUserExists); a compromised operator can claim it on
    /// every pull, so it is bounded to this amount per pull.
    uint256 public constant ACTIVATION_ALLOWANCE = 1.2e8;
    uint256 constant BPS = 10_000;

    address public immutable operator;
    IERC20 public immutable usdt;
    address public immutable depository;
    address public immutable solver;
    address public immutable HYPER_FACTORY;
    bytes32 public immutable HYPER_INIT_CODE_HASH;

    bool private _entered;
    /// Relay orders already deposited for (each order is paid once).
    mapping(bytes32 => bool) public orderUsed;

    event PulledToHyper(
        address indexed account, uint256 indexed ruleId, address indexed hyperAccount, uint256 usdtOut, bytes32 orderId
    );

    error NotOperator();
    error BadTarget();
    error BadAmount();
    error BadOrder();
    error NotReceived();
    error Reentered();

    constructor(
        address operator_,
        IERC20 usdt_,
        address depository_,
        address solver_,
        address hyperFactory_,
        bytes32 hyperInitCodeHash_
    ) {
        if (operator_ == address(0) || address(usdt_) == address(0) || depository_ == address(0)
            || solver_ == address(0) || hyperFactory_ == address(0) || hyperInitCodeHash_ == bytes32(0)) {
            revert BadTarget();
        }
        operator = operator_;
        usdt = usdt_;
        depository = depository_;
        solver = solver_;
        HYPER_FACTORY = hyperFactory_;
        HYPER_INIT_CODE_HASH = hyperInitCodeHash_;
    }

    /// The owner's ConfioHyperAccount (ConfioHyperAccountFactory.predict).
    function hyperAccountOf(address owner, address home) public view returns (address) {
        return HyperAccountAddress.compute(HYPER_FACTORY, HYPER_INIT_CODE_HASH, owner, home);
    }

    /// Pull `usdtOut` from `account`'s Card rule `ruleId` and deposit all of
    /// it to Relay for `order` (to the owner's ConfioHyperAccount). Reverts
    /// as a whole when anything differs.
    function pullToHyper(
        address account,
        uint256 ruleId,
        uint256 usdtOut,
        RelayOrder.Order calldata order,
        bytes calldata solverSignature,
        bool firstDeposit
    ) external {
        // Only a transaction the operator key itself signed (as ConfioPurchaseSpender).
        if (msg.sender != operator || tx.origin != operator) revert NotOperator();
        if (_entered) revert Reentered();
        _entered = true;
        if (usdtOut == 0) revert BadAmount();
        address hyper = hyperAccountOf(IConfioSmartAccount(account).owner(), account);
        bytes32 orderId = _checked(order, solverSignature, account, hyper, usdtOut, firstDeposit);
        if (orderUsed[orderId]) revert BadOrder();
        orderUsed[orderId] = true;

        uint256 before = usdt.balanceOf(address(this));
        IConfioSmartAccount(account).cardPull(ruleId, usdtOut);
        if (usdt.balanceOf(address(this)) != before + usdtOut) revert NotReceived();
        usdt.forceApprove(depository, usdtOut);
        IRelayDepositoryBsc(depository).depositErc20(account, address(usdt), usdtOut, orderId);
        usdt.forceApprove(depository, 0);
        // All of it left: dust someone sent before is untouched, nothing of this pull stays.
        if (usdt.balanceOf(address(this)) != before) revert NotReceived();
        emit PulledToHyper(account, ruleId, hyper, usdtOut, orderId);
        _entered = false;
    }

    function _checked(
        RelayOrder.Order calldata order,
        bytes calldata solverSignature,
        address account,
        address hyper,
        uint256 usdtOut,
        bool firstDeposit
    ) private view returns (bytes32 orderId) {
        orderId = RelayOrder.id(order);
        if (!RelayOrder.signedBy(orderId, solverSignature, solver) || order.solver != solver) revert BadOrder();
        if (!RelayOrder.same(order.version, "v1") || order.inputs.length != 1 || order.fees.length != 0) {
            revert BadOrder();
        }
        RelayOrder.InputPayment calldata pay = order.inputs[0].payment;
        if (!RelayOrder.same(pay.chainId, BNB) || !RelayOrder.isAddress(pay.currency, address(usdt))
            || pay.amount != usdtOut) {
            revert BadOrder();
        }
        RelayOrder.InputRefund[] calldata refunds = order.inputs[0].refunds;
        if (refunds.length == 0) revert BadOrder();
        for (uint256 i; i < refunds.length; ++i) {
            RelayOrder.InputRefund calldata r = refunds[i];
            bool atHome = RelayOrder.same(r.chainId, BNB) && RelayOrder.isAddress(r.recipient, account)
                && RelayOrder.isAddress(r.currency, address(usdt));
            bool there = RelayOrder.same(r.chainId, HYPERLIQUID) && RelayOrder.isAddress(r.recipient, hyper)
                && _isHlUsdc(r.currency);
            if (!atHome && !there) revert BadOrder();
        }
        RelayOrder.Output calldata out = order.output;
        if (!RelayOrder.same(out.chainId, HYPERLIQUID) || out.payments.length != 1 || out.calls.length != 0
            || out.deadline <= block.timestamp) {
            revert BadOrder();
        }
        RelayOrder.OutputPayment calldata paid = out.payments[0];
        // USDT has 18 decimals, HyperCore USDC 8.
        uint256 floor = (usdtOut / 1e10) * (BPS - MAX_SLIPPAGE_BPS) / BPS;
        if (firstDeposit) floor = floor > ACTIVATION_ALLOWANCE ? floor - ACTIVATION_ALLOWANCE : 0;
        if (!RelayOrder.isAddress(paid.recipient, hyper) || !_isHlUsdc(paid.currency) || paid.minimumAmount < floor
            || paid.minimumAmount == 0) {
            revert BadOrder();
        }
    }

    function _isHlUsdc(bytes calldata raw) private pure returns (bool) {
        return raw.length == 16 && bytes16(raw) == HL_USDC;
    }
}
