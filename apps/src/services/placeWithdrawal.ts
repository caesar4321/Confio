// A bank withdrawal: create the provider's order, then fund it, once.
// One copy for the withdrawal screen (screens/SellScreen) and the form in the
// conversation (assistant/WithdrawForm), so both follow the same money rules:
//   - the amount approved is the amount ordered and the amount funded;
//   - an answer that never came is said as "it may have gone out", never as a
//     failure: that is what sends people to fund the same order twice;
//   - no verified deposit address, no transfer.
import { FaceCheckError, isFaceStepUpRequired, withFaceStepUp } from './faceStepUp';

export type FundingOutcome = { status: string; reason?: string };

export type PlacedWithdrawal =
  | { kind: 'cancelled' }
  | { kind: 'refused'; error?: string | null }
  | { kind: 'created'; order: any; funding: FundingOutcome | null; warning: string | null };

/** The exact micros to order and send: what was typed, never above the balance (floored). */
export function withdrawalMicros(requested: bigint, availableUsd: number): bigint {
  const available = availableUsd > 0 ? BigInt(Math.floor(availableUsd * 1e6)) : requested;
  return requested < available ? requested : available;
}

/** What to tell the person when the order exists but its funding did not plainly go out. */
export function fundingWarning(funding: FundingOutcome | null): string | null {
  if (funding?.status === 'unknown') {
    // Handed to the network, verdict lost.
    return 'No pudimos confirmar si tu retiro salió. Es posible que ya se '
      + 'haya enviado: revisa tu historial en unos minutos antes de intentarlo de nuevo.';
  }
  if (funding?.status === 'failed') {
    return funding.reason === 'invalid_amount'
      ? 'No pudimos iniciar el envío automático del retiro.'
      : `No pudimos iniciar el envío automático del retiro: ${funding.reason}.`;
  }
  if (funding?.status === 'skipped') {
    // The server declined to vouch for a destination: no money moves, and
    // there is no verified in-app way to complete it (round 3 [P2] #10).
    return 'No pudimos verificar los datos de depósito de tu retiro, '
      + 'así que no enviamos nada. Tu dinero sigue en tu cuenta. '
      + 'Escríbenos para completar esta orden.';
  }
  return null;
}

export async function placeWithdrawal({ createOrder, fund }: {
  createOrder: () => Promise<any>;
  /** Sends the order's dollars; runs at most once, only for an order that asks for them. */
  fund: (order: any) => Promise<FundingOutcome>;
}): Promise<PlacedWithdrawal> {
  let response: any;
  try {
    // One Confío Face check covers this withdrawal and its funding
    // transfer (the server accepts a check from the last few minutes).
    response = await withFaceStepUp('withdrawal', createOrder,
      (r: any) => isFaceStepUpRequired(r?.data?.createRampOrder?.nextStep));
  } catch (faceError) {
    if (faceError instanceof FaceCheckError) return { kind: 'cancelled' };
    throw faceError;
  }
  const order = response?.data?.createRampOrder;
  if (!order?.success || !order?.orderId) {
    return { kind: 'refused', error: order?.error };
  }
  let funding: FundingOutcome | null = null;
  if (String(order.nextStep || '').toUpperCase() === 'WAIT_FOR_USDC_TRANSFER') {
    funding = await fund(order);
  }
  return { kind: 'created', order, funding, warning: fundingWarning(funding) };
}
