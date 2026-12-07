const fs = require('fs');
const path = require('path');

// Inviting pays nothing anymore (2026-12-07): no tier badges, tier emoji or
// referral-earned check marks next to anyone's name, and neutral history labels.
const read = (file: string) => fs.readFileSync(path.join(__dirname, '..', file), 'utf8');

const screens = [
  'ProfileScreen.tsx',
  'AccountDetailScreen.tsx',
  'TransactionDetailScreen.tsx',
  'TransactionSuccessScreen.tsx',
  'TransferScreen.tsx',
  'FriendDetailScreen.tsx',
  'LinkClaimScreen.tsx',
  'SendToFriendScreen.tsx',
];

it.each(screens)('%s renders no tier badge, tier emoji or referral check', (file) => {
  const source = read(file);
  expect(source).not.toMatch(/StatusTierBadge|getTierMeta|getTierNameColor|TierProgress/);
  expect(source).not.toMatch(/avatarEmbajador|Embajador|Early Supporter|Community Builder/);
  // The referral "verified" flag may still be passed along as data, but never
  // decides what is drawn.
  expect(source).not.toMatch(/\w*isReferralVerified\s*&&|\(\s*!\s*\w*isReferralVerified\b|\w*isReferralVerified\s*\?\s*[<(]/i);
});

it('the status tier badge component is gone', () => {
  expect(fs.existsSync(path.join(__dirname, '../../components/StatusTierBadge.tsx'))).toBe(false);
});

it('Profile no longer mounts the referral input modal', () => {
  expect(read('ProfileScreen.tsx')).not.toMatch(/ReferralInputModal|showReferralModal/);
});

it('AccountDetail no longer declares the set-referrer mutation', () => {
  expect(read('AccountDetailScreen.tsx')).not.toMatch(/SET_REFERRER|setReferrerMutation/);
});

it.each(screens)('%s uses neutral invite wording in history', (file) => {
  const source = read(file);
  expect(source).not.toMatch(/Recompensa por referidos|Mis comisiones por invitar|referido/i);
});

it('reward and commission rows use the new labels', () => {
  const account = read('AccountDetailScreen.tsx');
  expect(account).toContain("transaction.isCommission ? 'Comisión por invitar' : 'Bono por invitar'");
  expect(account).toContain("'Bono por invitar'");
  expect(read('TransactionDetailScreen.tsx')).toContain("return inviteHistoryLabel(tx.description) || 'Bono por invitar';");
});
