"""Writes test/RelayFixtures.sol from recorded Relay quotes (test/fixtures/*.json).

Run from anywhere: python3 contracts/hyper_account/test/gen_relay_fixtures.py contracts/hyper_account"""
import json, sys, pathlib
root = pathlib.Path(sys.argv[1])
def s(v): return json.dumps(v)
def b(v): return f'hex"{v[2:]}"'
def u(v): return str(int(v, 16) if isinstance(v, str) and v.startswith('0x') else int(v))
out = ['// SPDX-License-Identifier: MIT', '// Generated from test/fixtures/*.json (recorded Relay /quote/v2 answers, placeholder addresses).',
       'pragma solidity ^0.8.26;', '', 'import {RelayOrder} from "../RelayOrder.sol";', '', 'library RelayFixtures {']
for path in sorted((root / 'test/fixtures').glob('*.json')):
    v2 = json.load(open(path)); o = v2['orderData']; name = path.stem
    L = [f'    function {name}() internal pure returns (RelayOrder.Order memory o, bytes32 orderId, bytes memory sig) {{',
         f'        o.version = {s(o["version"])};', f'        o.solverChainId = {s(o["solverChainId"])};',
         f'        o.solver = address(uint160(uint256(0x{o["solver"][2:].rjust(64, "0")})));', f'        o.salt = {u(o["salt"])};',
         f'        o.inputs = new RelayOrder.Input[]({len(o["inputs"])});']
    for i, inp in enumerate(o['inputs']):
        p = inp['payment']
        L.append(f'        o.inputs[{i}].payment = RelayOrder.InputPayment({s(p["chainId"])}, {b(p["currency"])}, {u(p["amount"])}, {u(p["weight"])});')
        L.append(f'        o.inputs[{i}].refunds = new RelayOrder.InputRefund[]({len(inp["refunds"])});')
        for j, r in enumerate(inp['refunds']):
            L.append(f'        o.inputs[{i}].refunds[{j}] = RelayOrder.InputRefund({s(r["chainId"])}, {b(r["recipient"])}, {b(r["currency"])}, {u(r["minimumAmount"])}, {u(r["deadline"])}, {b(r["extraData"])});')
    out_ = o['output']
    L.append(f'        o.output.chainId = {s(out_["chainId"])};')
    L.append(f'        o.output.payments = new RelayOrder.OutputPayment[]({len(out_["payments"])});')
    for j, p in enumerate(out_['payments']):
        L.append(f'        o.output.payments[{j}] = RelayOrder.OutputPayment({b(p["recipient"])}, {b(p["currency"])}, {u(p["minimumAmount"])}, {u(p["expectedAmount"])});')
    L.append(f'        o.output.deadline = {u(out_["deadline"])};')
    L.append(f'        o.output.calls = new bytes[]({len(out_["calls"])});')
    for j, c in enumerate(out_['calls']):
        L.append(f'        o.output.calls[{j}] = {b(c)};')
    L.append(f'        o.output.extraData = {b(out_["extraData"])};')
    L.append(f'        o.fees = new RelayOrder.Fee[]({len(o["fees"])});')
    for j, f in enumerate(o['fees']):
        L.append(f'        o.fees[{j}] = RelayOrder.Fee({s(f["recipientChainId"])}, {b(f["recipient"])}, {s(f["currencyChainId"])}, {b(f["currency"])}, {u(f["amount"])});')
    L.append(f'        orderId = {v2["orderId"]};')
    L.append(f'        sig = {b(v2["orderSignature"])};')
    L.append('    }'); L.append('')
    out += L
out.append('}')
(root / 'test/RelayFixtures.sol').write_text('\n'.join(out) + '\n')
