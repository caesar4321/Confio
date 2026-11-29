// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {ConfioHyperAccount} from "./ConfioHyperAccount.sol";
import {HyperAccountAddress} from "./HyperAccountAddress.sol";

/// Deploys one ConfioHyperAccount per (owner, home) with CREATE2. The
/// account's init code takes no arguments (it reads them back from here
/// while it is being built), so its address depends only on this factory,
/// the owner and home: BSC's ConfioFuturosSpender computes it from those
/// alone (`INIT_CODE_HASH`) and can only pay into the owner's own account.
/// Anyone may deploy (Confío's relayer pays the gas). Nothing is
/// upgradeable; the pinned Relay solver, depository and USDC are this
/// factory's, fixed at its deployment.
contract ConfioHyperAccountFactory {
    address public immutable SOLVER;
    address public immutable DEPOSITORY;
    address public immutable USDC;

    bytes32 public constant INIT_CODE_HASH = keccak256(type(ConfioHyperAccount).creationCode);

    struct Parameters {
        address owner;
        address home;
    }

    Parameters public parameters;

    mapping(address owner => mapping(address home => address)) public accountOf;

    event AccountCreated(address indexed owner, address indexed home, address account);

    error BadAddress();

    constructor(address solver_, address depository_, address usdc_) {
        if (solver_ == address(0) || depository_ == address(0) || usdc_ == address(0)) revert BadAddress();
        SOLVER = solver_;
        DEPOSITORY = depository_;
        USDC = usdc_;
    }

    function salt(address owner, address home) public pure returns (bytes32) {
        return HyperAccountAddress.salt(owner, home);
    }

    function predict(address owner, address home) public view returns (address) {
        return HyperAccountAddress.compute(address(this), INIT_CODE_HASH, owner, home);
    }

    /// The owner's account, created on first use.
    function create(address owner, address home) external returns (address account) {
        if (owner == address(0) || home == address(0)) revert BadAddress();
        account = accountOf[owner][home];
        if (account != address(0)) return account;
        parameters = Parameters(owner, home);
        account = address(new ConfioHyperAccount{salt: salt(owner, home)}());
        delete parameters;
        accountOf[owner][home] = account;
        emit AccountCreated(owner, home, account);
    }
}
