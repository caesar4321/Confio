// BSC presale purchase — the client half of presale/bsc_flow.py.
//
// Two-step, server-authoritative: prepare returns the EXACT [approve, buy]
// batch the server stored (and will verify the signature against — this
// client cannot substitute calldata, it can only sign or not sign), then
// submit carries the EIP-712 intent signature and, on first use, the 7702
// authorization. The KMS sponsor pays all gas; the vault's curve alone
// decides the price, capped by maxPayment = the amount the user confirmed.

import { gql } from '@apollo/client';
import {
  BatchCall,
  BscReceiptTimeoutError,
  BscRevertedError,
  bscGetNonce,
  bscWaitForReceipt,
  hashBatchIntent,
  receiptExecutedBatch,
  signIntentDigest,
  signSetCodeAuthorization,
} from './evmWallet';
import {
  delegateNonce,
  isDelegatedTo,
} from './sponsored7702';

const PREPARE = gql`
  mutation PrepareBscPresalePurchase($amountUsd: Decimal!, $acceptedTerms: Boolean!, $notUsAttestation: Boolean!) {
    prepareBscPresalePurchase(amountUsd: $amountUsd, acceptedTerms: $acceptedTerms, notUsAttestation: $notUsAttestation) {
      success
      error
      purchaseId
      calls { to valueWei data }
      confioAmount
      cost
      maxPayment
      confioFee
      avgPrice
      fundingSource
      intentId
      delegateNonce
      isDelegated
      accountNonce
      delegateAddress
    }
  }
`;

const SUBMIT = gql`
  mutation SubmitBscPresalePurchase($purchaseId: String!, $nonce: String!, $deadline: String!, $intentSignature: String!, $authorization: BscPresaleAuthorizationInput) {
    submitBscPresalePurchase(purchaseId: $purchaseId, nonce: $nonce, deadline: $deadline, intentSignature: $intentSignature, authorization: $authorization) {
      success
      error
      authorizationRequired
      transactionHash
      execution
      delegateNonce
      isDelegated
      accountNonce
    }
  }
`;

export interface BscPresaleQuote {
  purchaseId: string;
  confioAmount: string;
  cost: string;
  avgPrice: string;
  /** 'cusd_direct' or 'cusd_plus_via_cusd'; neither exits to raw USDT. */
  fundingSource?: string;
}

export const buyPresaleBsc = async (
  amountUsd: string | number,
  // What the user actually ticked. The server only requires it while the
  // US is closed; older callers keep the old always-true.
  { notUsAttestation = true }: { notUsAttestation?: boolean } = {},
): Promise<{ txHash: string; quote: BscPresaleQuote }> => {
  const { apolloClient } = await import('../apollo/client');
  const { getActiveEvmWallet } = await import('./secureDeterministicWallet');

  // Route chain reads through OUR server (bscRpc), like every other BSC money
  // flow. Presale was the one path still calling a public node straight from
  // the device: that leaks the user's address and their activity to a third
  // party, and gets no failover when that node is down or rate-limiting.
  const { installBscServerTransport } = await import('./bscServerRpc');
  installBscServerTransport();

  const wallet = await getActiveEvmWallet();

  const { data } = await apolloClient.mutate({
    mutation: PREPARE,
    variables: {
      amountUsd: String(amountUsd),
      acceptedTerms: true,
      notUsAttestation,
    },
  });
  const prep = data?.prepareBscPresalePurchase;
  if (!prep?.success) throw new Error(prep?.error || 'prepare_failed');

  const calls: BatchCall[] = (prep.calls || []).map((c: any) => ({
    to: c.to,
    valueWei: BigInt(c.valueWei),
    data: c.data,
  }));

  const delegateAddress: string = prep.delegateAddress;
  if (!delegateAddress) throw new Error('sponsored_rail_unavailable');

  // ZERO chain reads on the happy path: prepare already returned the signing
  // params, because the server had to read them anyway (submit re-checks
  // delegation and the authorization's live account nonce before it
  // broadcasts). Every one of these is an execution parameter whose only
  // failure mode is a revert or a silent no-op — both server-detected — so
  // taking them from the server can cost a retry, never funds.
  let execNonce = BigInt(prep.delegateNonce ?? '0');
  let delegated = !!prep.isDelegated;
  let accountNonce = BigInt(prep.accountNonce ?? '0');

  let lastError = 'unknown';
  for (let attempt = 0; attempt < 2; attempt++) {
    const deadline = BigInt(Math.floor(Date.now() / 1000) + 600);

    const digest = hashBatchIntent(calls, execNonce, deadline, prep.intentId, wallet.address);
    const intentSignature = signIntentDigest(digest, wallet.privKeyHex);

    // First use (or re-delegation): the authorization tuple rides along.
    // The server re-checks delegation state authoritatively either way.
    // SetCodeAuthorization's shape matches BscPresaleAuthorizationInput.
    let authorization;
    if (!delegated) {
      authorization = signSetCodeAuthorization(
        delegateAddress, accountNonce, wallet.privKeyHex);
    }

    const res = await apolloClient.mutate({
      mutation: SUBMIT,
      variables: {
        purchaseId: prep.purchaseId,
        nonce: execNonce.toString(),
        deadline: deadline.toString(),
        intentSignature,
        authorization,
      },
    });
    const sub = res.data?.submitBscPresalePurchase;
    if (!sub?.success) {
      lastError = sub?.error || 'sponsor rejected';
      // Nonce races are retryable with FRESH params; policy errors are not.
      if (sub?.authorizationRequired || sub?.error === 'stale_auth_nonce') {
        if (sub.delegateNonce != null) {
          // The server re-read them when it rejected us — no chain hop.
          execNonce = BigInt(sub.delegateNonce);
          delegated = !!sub.isDelegated;
          accountNonce = BigInt(sub.accountNonce ?? '0');
        } else {
          // Server couldn't read them (RPC blip): fall back to reading the
          // chain ourselves, which now goes through our own transport.
          const [freshNonce, freshDelegated] = await Promise.all([
            delegateNonce(wallet.address),
            isDelegatedTo(wallet.address, delegateAddress),
          ]);
          execNonce = freshNonce;
          delegated = freshDelegated;
          if (!freshDelegated) accountNonce = await bscGetNonce(wallet.address);
        }
        continue;
      }
      throw new Error(lastError);
    }

    const done = {
      txHash: sub.transactionHash,
      quote: {
        purchaseId: prep.purchaseId,
        confioAmount: prep.confioAmount,
        cost: prep.cost,
        avgPrice: prep.avgPrice,
        fundingSource: prep.fundingSource,
      },
    };

    // The sponsor watched the chain before answering; null (it didn't see
    // the tx inside its budget) falls through to our own poll.
    //
    // There is NO "older server omits the field" case: GraphQL validates the
    // whole operation up front, so a server without `execution` fails this
    // ENTIRE mutation with "Cannot query field" and no send happens at all
    // (Codex audit 2026-08-02 [P1]). The server schema must therefore be
    // deployed BEFORE this bundle ships — the normal order, since app
    // releases lag server deploys.
    if (sub.execution === 'executed') return done;
    if (sub.execution === 'reverted') throw new BscRevertedError(sub.transactionHash);
    if (sub.execution !== 'noop') {
      // Proof of execution from the receipt we already hold: the delegate
      // emits BatchExecuted(nonce) as this EOA, which is exactly what a
      // second nonces() read used to ask the chain.
      const receipt = await bscWaitForReceipt(sub.transactionHash as string);
      const verdict = receiptExecutedBatch(receipt, wallet.address, execNonce);
      if (verdict === 'executed') return done;
      // We were never shown proof either way (no logs field, or a log list
      // missing the trailing BatchExecuted). Outcome-unknown, NOT failure —
      // callers must not re-send on it.
      if (verdict === 'unknown') throw new BscReceiptTimeoutError(sub.transactionHash);
    }
    // Mined without our BatchExecuted: silent 7702 no-op —
    // fresh reads, one more shot (the server marks the purchase failed;
    // a NEW prepare gives a fresh quote/purchase).
    lastError = 'delegation_not_applied';
    throw new Error(lastError);
  }
  throw new Error(lastError);
};

// The server refuses a purchase with a code (presale/bsc_flow.py). Shown raw,
// a person saw "below_minimum" and had to ask Confío IA what it meant
// (2026-12-08). Every code a person can reach gets words; the limits come
// from the screen's own phase data.
export function presaleErrorMessage(raw: unknown, limits: { min: number; max: number }): string {
  const code = String(raw || '').trim();
  const usd = (n: number) => (Number.isFinite(n) ? `US$${n.toLocaleString('es')}` : 'el monto indicado');
  const words: Record<string, string> = {
    // Also what the server says when the phase has less than the minimum left to sell (bsc_flow.py): the screen
    // already refuses amounts under the minimum, so a bigger amount does not help there.
    below_minimum: `La compra mínima es ${usd(limits.min)}. Si tu monto ya era mayor, en esta fase de la preventa `
      + 'queda menos que el mínimo por vender.',
    above_maximum: `El máximo por compra es ${usd(limits.max)}. Prueba con un monto menor.`,
    exceeds_user_limit: 'Con esta compra superarías el límite por persona de la preventa. Prueba con un monto menor.',
    review_amount_cap: 'Por ahora tu cuenta tiene un límite más bajo para esta compra. Prueba con un monto menor.',
    insufficient_cusd_balance: 'No tienes saldo suficiente para esta compra.',
    invalid_amount: 'Revisa el monto: no es válido.',
    sold_out: 'La preventa se agotó.',
    no_active_phase: 'La preventa no está abierta en este momento.',
    presale_inactive: 'La preventa no está abierta en este momento.',
    presale_vault_not_configured: 'La preventa no está abierta en este momento.',
    terms_acceptance_required: 'Acepta los Términos de la preventa para continuar.',
    not_us_attestation_required: 'Confirma que no vives en Estados Unidos para continuar.',
    purchase_in_progress: 'Ya tienes una compra en curso. Espera a que termine antes de hacer otra.',
    purchase_already_submitted: 'Esta compra ya se envió. Revisa tu saldo de $CONFIO en unos minutos.',
    savings_redeem_paused: 'Por ahora no se puede pagar con tu ahorro en Confío Dollar+. Inténtalo más tarde.',
    conversion_paused: 'Por ahora no se puede completar la compra. Inténtalo más tarde.',
    quote_unavailable: 'No pudimos calcular el precio en este momento. Inténtalo de nuevo.',
    no_bsc_address: 'Tu billetera todavía se está preparando. Vuelve a intentarlo en unos minutos.',
  };
  if (words[code]) return words[code];
  // Still being confirmed on the network: it may have gone through, so never "try again".
  if (code.startsWith('bsc tx timeout')) {
    return 'Tu compra todavía se está confirmando. Revisa tu saldo de $CONFIO en unos minutos antes de intentar otra.';
  }
  if (code.startsWith('bsc tx reverted')) return 'La compra no se completó y no se cobró. Inténtalo de nuevo.';
  // Any other code (snake_case) is ours, not words for a person.
  if (!code || /^[a-z0-9_ ]+$/.test(code)) return 'No se pudo completar la compra. Inténtalo de nuevo.';
  return code;
}
