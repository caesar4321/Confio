import { gql, useQuery } from '@apollo/client';

/** Referral commission history: until 2026-12-06 a referrer received half
 *  of the 0.9% Confío fee an invited friend paid (cusd_plus/fee_referral.py).
 *  The share has stopped; this app reads the summary only for what was
 *  already received. A SEPARATE query on purpose: against a server without
 *  the field it only hides the history row, never breaks the invite screen. */
export const FEE_REFERRAL_SUMMARY = gql`
  query FeeReferralSummary {
    feeReferralSummary {
      enabled
      shareBps
      feeBps
      windowDays
      viewerVerified
      monthTotalUsd
      totalEarnedUsd
      friendCount
      waitingCount
    }
  }
`;

export interface FeeReferralSummary {
  enabled: boolean;
  shareBps: number;
  feeBps: number;
  windowDays: number;
  viewerVerified: boolean;
  monthTotalUsd: string;
  totalEarnedUsd: string;
  /** All invitations (the `friends` list is capped, newest first). */
  friendCount: number;
  waitingCount: number;
}

/** This member's commission summary, or null while loading / unavailable.
 *  Screens use only the totals (history); `enabled` is false for good. */
export const useFeeReferralSummary = (skip = false): FeeReferralSummary | null => {
  const { data } = useQuery(FEE_REFERRAL_SUMMARY, {
    skip,
    fetchPolicy: 'cache-and-network',
    errorPolicy: 'ignore',
  });
  return data?.feeReferralSummary ?? null;
};
