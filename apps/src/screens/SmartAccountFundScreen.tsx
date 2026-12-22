// Cuenta inteligente: choose what to move in and open the account
// (spec 8.2 "Subscribe", step 2).
//
// One signature creates the account, moves the chosen assets and pays the
// first period. The first period is paid from inside the account, so at least
// the chosen plan's price (never less than the server's `minFirstDepositUsd`)
// of the viewer's Confío dollar has to go in: that is the
// one required field. Everything else the wallet holds is optional, one row
// each, moved whole.
//
// Nothing is signed from this screen's numbers: "Revisar" asks the server for
// the batch, and the confirm sheet shows the server's own summary lines.
import React, { useMemo, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { useNavigation, useRoute, type RouteProp } from '@react-navigation/native';
import { Text } from '../components/common/AppText';
import { AmountField } from '../components/smartAccount/AmountField';
import { AssetMark } from '../components/smartAccount/AssetMark';
import {
  ActionButton, Card, Chip, Fact, LoadError, Notice, Row, ScreenSkeleton, SectionTitle, SmartScreen, kitStyles,
} from '../components/smartAccount/kit';
import { SignFlowSheet } from '../components/smartAccount/SignFlowSheet';
import { useSignFlow } from '../components/smartAccount/useSignFlow';
import { logSmartAccountFunnel } from '../services/paidOffers';
import { useSmartRead } from '../components/smartAccount/useSmartRead';
import { HELP_MOVE } from '../components/smartAccount/help';
import {
  assetTitle, centsToInput, dollarName, isDollarAsset, isZeroUnits, planLabel, planPeriod, toCents, typedCents, usd, centsToDecimal,
  depositUnitsForUsd, mayFallShort, viewerDollarKey,
} from '../components/smartAccount/format';
import {
  fetchSmartAccountInvitations, fetchSmartAccountMovePreview, fetchSmartAccountOffer, prepareSmartAccountSubscribe,
  type SmartAccountDepositInput, type SmartAccountMoveAsset,
} from '../services/smartAccount';
import type { MainStackParamList } from '../types/navigation';
import { useOptionalAssistant } from '../assistant/AssistantContext';

/**
 * Opened from a chat card (D12): the offer's trigger. When the account is
 * open the done button goes back to what the person came for.
 */
export const CHAT_RETURN: Record<string, string> = {
  chat_purchase: 'Volver a mi compra',
  agent_purchase: 'Volver a mi compra',
  chat_trade: 'Volver al chat',
  chat_mail: 'Volver al chat',
};

/**
 * The dollar the first deposit is made in: the one the person actually holds.
 * Holding exactly one Confío dollar, that one; holding both, the offer's
 * dollar when it covers the minimum, else the other one when it does; else
 * (or holding none) the offer's dollar. Never names a dollar the person does
 * not hold while they hold the other.
 */
export function fundingDollarKey(
  assets: ReadonlyArray<SmartAccountMoveAsset>,
  offerDollar: string | null | undefined,
  minCents: bigint,
): string {
  const usable = assets.filter((a) => a.included);
  const held = viewerDollarKey(null, usable);
  if (held) {
    return held;
  }
  const covering = usable.filter((a) => isDollarAsset(a) && (toCents(a.valueUsd) ?? 0n) >= minCents && minCents > 0n);
  const pick = covering.find((a) => a.key === offerDollar) ?? covering[0];
  return pick?.key ?? offerDollar ?? 'cusd';
}

/**
 * One signature carries at most 4 calls (smart_account/services.py MAX_CALLS):
 * creating the account, the dollar deposit and the subscribe use 3, so one
 * more asset fits. The rest moves afterwards with "Agregar dinero" from
 * the account.
 */
export const MAX_SUBSCRIBE_EXTRAS = 1;

export function SmartAccountFundScreen() {
  const navigation = useNavigation<any>();
  const route = useRoute<RouteProp<MainStackParamList, 'SmartAccountFund'>>();
  const planKey = route.params?.plan ?? 'annual';
  const chatReturn = CHAT_RETURN[route.params?.trigger ?? ''] ?? null;
  const assistant = useOptionalAssistant();
  // Signed (or maybe signed): the account row appears only after the server
  // reconciles the chain, so the account screen waits for it instead of
  // offering the sign-up again.
  const toAccount = () => navigation.reset({
    index: 1,
    routes: [{ name: 'BottomTabs' }, { name: 'SmartAccountHome', params: { justSubscribed: true } }],
  });
  // From a chat order: the account waits behind the chat, which opens again on the order.
  const openingDone = () => {
    toAccount();
    if (chatReturn && assistant) {
      assistant.open({ channel: 'ia' });
    }
  };

  const offer = useSmartRead(fetchSmartAccountOffer);
  // Free (decision 43): nothing is charged, so nothing has to go in; moving
  // money is optional. An older server answers null: the paid screen as before.
  const invitations = useSmartRead(fetchSmartAccountInvitations);
  const free = invitations.data?.isFree === true;
  // An invited person's account opening gives them their own invitations (D13).
  const invitedNowInvites = free && invitations.data?.required === true;
  const preview = useSmartRead(() => fetchSmartAccountMovePreview('in'));
  // Logged once the subscribe batch is signed and executed on-chain; the
  // server records `subscribed` itself from the reconciled event.
  const flow = useSignFlow({ onExecuted: () => logSmartAccountFunnel('subscribe_signed', planKey) });

  const [amount, setAmount] = useState<string | null>(null);
  const [extras, setExtras] = useState<Record<string, boolean>>({});
  const [touched, setTouched] = useState(false);

  const plan = offer.data?.plans.find((p) => p.key === planKey) ?? null;
  const assets = preview.data?.assets ?? [];

  // The server's minFirstDepositUsd is the cheapest plan's first period; the
  // plan chosen on the offer (annual by default) can cost more, and the
  // server refuses a first deposit under it (`first_fee_short`). The minimum
  // is whichever is larger, used for the gate, the prefill, the chip and the copy.
  const serverMinCents = toCents(offer.data?.minFirstDepositUsd) ?? 0n;
  const planCents = toCents(plan?.priceUsd) ?? 0n;
  const minCents = free ? 0n : (planCents > serverMinCents ? planCents : serverMinCents);

  const dollarKey = fundingDollarKey(assets, offer.data?.dollar, minCents);
  const dollar = assets.find((a) => a.key === dollarKey && a.included) ?? null;
  // Only the viewer's dollar is the dollar row. The other Confío dollar (an
  // edge case) is listed with the other assets by its name, and zero rows
  // are never shown.
  const others = useMemo(
    () => assets.filter((a) => a.included && a.key !== dollarKey && !isZeroUnits(a.units)),
    [assets, dollarKey],
  );
  const notMoved = useMemo(
    () => assets.filter((a) => !a.included && !(isDollarAsset(a) && a.key !== dollarKey && isZeroUnits(a.units))),
    [assets, dollarKey],
  );

  const minUsd = usd(centsToDecimal(minCents));
  const availableCents = toCents(dollar?.valueUsd) ?? 0n;
  const enough = free || (availableCents >= minCents && minCents > 0n);
  // Prefilled with the minimum: the smallest amount that opens the account.
  // Free: empty, the person moves money only if they want to.
  const text = amount ?? (free ? '' : enough ? centsToInput(minCents) : '');
  const blank = text.trim() === '';
  const cents = typedCents(text);
  const canMoveDollars = !free || availableCents > 0n;

  let amountError = '';
  if (free && blank) {
    amountError = '';
  } else if (cents === null) {
    amountError = 'Escribe un monto.';
  } else if (cents < minCents) {
    amountError = `El mínimo es ${minUsd}: cubre tu primer período.`;
  } else if (cents > availableCents) {
    amountError = `Tienes ${usd(dollar?.valueUsd)} disponibles.`;
  }

  // Whether it is free must be known before any minimum is shown: an
  // unanswered read is a retry, never the paid flow (an older server answers
  // null, which is the paid screen on purpose).
  const loading = (offer.loading && !offer.data) || (preview.loading && !preview.data)
    || (invitations.loading && invitations.data === undefined);
  // A read that came back empty is a failure, never an empty wallet: "Hoy
  // tienes US$0,00" must only ever be a real zero.
  const failed = (offer.failed && !offer.data) || (!preview.loading && !preview.data)
    || (invitations.failed && invitations.data === undefined);

  const onReview = () => {
    setTouched(true);
    if (amountError) {
      return;
    }
    const extraDeposits: SmartAccountDepositInput[] = others
      .filter((a) => extras[a.key]).map((a) => ({ assetKey: a.key, units: 'max' }));
    if (free && (blank || cents === 0n || !dollar)) {
      // Opened with nothing moved, or only the extras picked.
      void flow.start({ prepare: () => prepareSmartAccountSubscribe(planKey, extraDeposits, true) });
      return;
    }
    if (cents === null || !dollar) {
      return;
    }
    const units = depositUnitsForUsd(cents, minCents, dollar);
    if (!units) {
      return;
    }
    const deposits: SmartAccountDepositInput[] = [{ assetKey: dollar.key, units }, ...extraDeposits];
    void flow.start({ prepare: () => prepareSmartAccountSubscribe(planKey, deposits, true) });
  };

  return (
    <SmartScreen
      title="Agrega dinero"
      help={HELP_MOVE}
      footer={!loading && !failed && enough ? (
        <ActionButton label="Revisar" onPress={onReview} testID="fund-review" />
      ) : undefined}
    >
      {loading ? <ScreenSkeleton /> : failed ? (
        <LoadError onRetry={() => { void offer.reload(); void preview.reload(); void invitations.reload(); }} />
      ) : (
        <View style={kitStyles.pad}>
          {free ? (
            <Card>
              <Fact label="Cuenta inteligente" value="Gratis" />
              <Text style={styles.cardNote}>No se cobra ningún plan. Mover dinero ahora es opcional.</Text>
            </Card>
          ) : (
          <Card>
            <Fact
              label={planLabel(planKey)}
              value={plan ? `${usd(plan.priceUsd)} ${planPeriod(planKey)}` : '—'}
            />
            <Text style={styles.cardNote}>Se cobra del dinero que muevas a la cuenta, al firmar.</Text>
          </Card>
          )}

          {!enough ? (
            <View style={kitStyles.gapLarge}>
              <Notice
                tone="notice"
                icon="arrow-down-circle"
                title={`Necesitas ${minUsd} en ${dollarName(dollarKey)}`}
                body={`Hoy tienes ${usd(dollar?.valueUsd ?? '0')} en tu billetera. Recarga y vuelve para abrir tu cuenta.`}
                testID="fund-short"
              />
              <ActionButton
                label="Volver a Inicio"
                variant="secondary"
                onPress={() => navigation.navigate('BottomTabs', { screen: 'Home' })}
                style={kitStyles.gap}
              />
            </View>
          ) : (
            <>
              {canMoveDollars ? (
              <>
              <SectionTitle>{`¿Cuánto ${dollarName(dollarKey)} mueves?`}</SectionTitle>
              <AmountField
                label={`Disponible en tu billetera: ${usd(dollar?.valueUsd)}`}
                value={text}
                onChange={(t) => { setAmount(t); setTouched(true); }}
                hint={free ? 'Opcional: también puedes moverlo después.' : `Mínimo ${minUsd}: cubre tu primer período.`}
                error={touched ? amountError : ''}
                testID="fund-amount"
              />
              {!free && mayFallShort(minCents, dollar) ? (
                <Text style={styles.under} testID="fund-may-fall-short">
                  {`Tu ${dollarName(dollarKey)} apenas llega a ${minUsd} y su valor se redondea al centavo: puede no alcanzar para el primer período. Si no alcanza, recarga un poco más.`}
                </Text>
              ) : null}
              <View style={styles.chips}>
                {free ? null : (
                <Chip
                  label="Mínimo"
                  selected={cents === minCents}
                  onPress={() => setAmount(centsToInput(minCents))}
                  accessibilityLabel={`Mínimo, ${minUsd}`}
                />
                )}
                <Chip
                  label="Todo"
                  selected={cents === availableCents}
                  onPress={() => setAmount(centsToInput(availableCents))}
                  accessibilityLabel={`Todo, ${usd(dollar?.valueUsd)}`}
                />
              </View>
              </>
              ) : null}

              {others.length > 0 ? (
                <>
                  <SectionTitle>También puedes mover</SectionTitle>
                  <Card>
                    {others.map((a, i) => (
                      <Row
                        key={a.key}
                        divider={i > 0}
                        left={<AssetMark asset={a} />}
                        title={assetTitle(a)}
                        subtitle={a.symbol}
                        value={usd(a.valueUsd)}
                        selected={!!extras[a.key]}
                        onPress={() => setExtras((prev) => {
                          if (prev[a.key]) {
                            return { ...prev, [a.key]: false };
                          }
                          const picked = Object.keys(prev).filter((k) => prev[k]);
                          // At the limit, the new pick replaces the old one.
                          const next: Record<string, boolean> = picked.length >= MAX_SUBSCRIBE_EXTRAS ? {} : { ...prev };
                          next[a.key] = true;
                          return next;
                        })}
                        testID={`fund-extra-${a.key}`}
                      />
                    ))}
                  </Card>
                  <Text style={[kitStyles.small, styles.under]}>
                    {others.length > MAX_SUBSCRIBE_EXTRAS
                      ? 'Al abrir tu cuenta puedes mover uno más, completo. El resto lo mueves después desde tu Cuenta inteligente, con «Agregar dinero».'
                      : 'Lo que marques se mueve completo. Puedes devolverlo a tu billetera cuando quieras.'}
                  </Text>
                </>
              ) : null}

              {notMoved.length > 0 ? (
                <>
                  <SectionTitle>Se queda en tu billetera</SectionTitle>
                  <Card flat>
                    {notMoved.map((a, i) => (
                      <Row
                        key={a.key}
                        divider={i > 0}
                        left={<AssetMark asset={a} />}
                        title={assetTitle(a)}
                        note={a.reason || 'La cuenta no lo admite.'}
                        value={usd(a.valueUsd)}
                      />
                    ))}
                  </Card>
                </>
              ) : null}
            </>
          )}
        </View>
      )}

      <SignFlowSheet
        flow={flow}
        copy={{
          confirmLabel: 'Firmar y abrir mi cuenta',
          confirmNote: free
            ? 'Con tu firma se abre la cuenta y se mueve lo que elegiste. No se cobra ningún plan.'
            : 'Con tu firma se abre la cuenta, se mueve tu dinero y se paga el primer período. No hay reembolsos.',
          signingMessage: 'Abriendo tu cuenta…',
          successTitle: 'Tu Cuenta inteligente está abierta',
          successBody: invitedNowInvites
            ? `Ya puedes crear tus reglas. Ahora tienes ${invitations.data!.perPerson} invitaciones para dar.`
            : 'Ya puedes crear tus reglas.',
          successLabel: chatReturn ?? 'Ir a mi cuenta',
        }}
        onDone={openingDone}
        onUnknownDone={openingDone}
        // Back to a chat order comes first: no second way on then.
        successAction={invitedNowInvites && !chatReturn
          ? { label: 'Invitar', onPress: () => navigation.navigate('Invite'), testID: 'sign-invite' }
          : null}
      />
    </SmartScreen>
  );
}

const styles = StyleSheet.create({
  cardNote: { fontSize: 14, lineHeight: 20, color: '#6B7280', paddingBottom: 14 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', marginTop: 12 },
  under: { marginTop: 10, marginHorizontal: 4 },
});
