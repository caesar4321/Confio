import { gql } from '@apollo/client';
import { COMMUNITY_MEMBER_PROFILE_FIELDS } from './queries';

export const CREATE_MEMBER_PAYMENT_INTENT = gql`
  mutation CreateMemberPaymentIntent($obligationId: String!) {
    createMemberPaymentIntent(obligationId: $obligationId) {
      success
      invoiceId
      expiresAt
      errors
    }
  }
`;

export const CLAIM_INSTITUTION_MEMBERSHIP = gql`
  mutation ClaimInstitutionMembership($provider: String!, $token: String!) {
    claimInstitutionMembership(provider: $provider, token: $token) {
      success
      errors
    }
  }
`;

export const APPLY_HUMANITARIAN_VOLUNTEER = gql`
  mutation ApplyHumanitarianVolunteer(
    $campaignSlug: String!
    $serviceArea: String
    $localPhone: String
    $notes: String
  ) {
    applyHumanitarianVolunteer(
      campaignSlug: $campaignSlug
      serviceArea: $serviceArea
      localPhone: $localPhone
      notes: $notes
    ) {
      success
      error
      application {
        publicId
        status
        serviceArea
        localPhone
        notes
        hasVerifiedCountryKyc
        createdAt
        updatedAt
      }
    }
  }
`;

// Savings-rail variant: separate document so the legacy flow keeps working
// against servers that predate the cUSD+ deploy (an unknown argument would
// invalidate the whole operation). Used ONLY when destination==='cusd_plus'.
export const CREATE_RAMP_ORDER_SAVINGS = gql`
  mutation CreateRampOrderSavings(
    $direction: String!
    $amount: String!
    $countryCode: String
    $fiatCurrency: String
    $paymentMethodCode: String!
    $bankInfoId: ID
    $authEmail: String
    $destination: String!
  ) {
    createRampOrder(
      direction: $direction
      amount: $amount
      countryCode: $countryCode
      fiatCurrency: $fiatCurrency
      paymentMethodCode: $paymentMethodCode
      bankInfoId: $bankInfoId
      authEmail: $authEmail
      destination: $destination
    ) {
      success
      error
      orderId
      direction
      countryCode
      fiatCurrency
      paymentMethodCode
      paymentMethodDisplay
      amountIn
      amountOut
      totalChangeDisplay
      rateDisplay
      nextStep
      nextActionUrl
      paymentDetails
      destination
    }
  }
`;

export const CREATE_RAMP_ORDER = gql`
  mutation CreateRampOrder(
    $direction: String!
    $amount: String!
    $countryCode: String
    $fiatCurrency: String
    $paymentMethodCode: String!
    $bankInfoId: ID
    $authEmail: String
  ) {
    createRampOrder(
      direction: $direction
      amount: $amount
      countryCode: $countryCode
      fiatCurrency: $fiatCurrency
      paymentMethodCode: $paymentMethodCode
      bankInfoId: $bankInfoId
      authEmail: $authEmail
    ) {
      success
      error
      orderId
      direction
      countryCode
      fiatCurrency
      paymentMethodCode
      paymentMethodDisplay
      amountIn
      amountOut
      totalChangeDisplay
      rateDisplay
      nextStep
      nextActionUrl
      paymentDetails
      destination
    }
  }
`;

/**
 * The savings rail adds `destination` to the GraphQL operation itself.
 * Passing an extra value in Apollo's variables object is not enough when the
 * selected document does not declare and forward that variable: the backend
 * then takes its legacy `cusd` default. Keep the document choice centralized
 * so Recargar and Retirar cannot drift onto different settlement rails.
 */
export const selectCreateRampOrderMutation = (isSavingsRail: boolean) =>
  isSavingsRail ? CREATE_RAMP_ORDER_SAVINGS : CREATE_RAMP_ORDER;

export const CREATE_MOCK_RAMP_ORDER = gql`
  mutation CreateMockRampOrder(
    $direction: String!
    $amount: String!
    $countryCode: String
    $fiatCurrency: String
    $paymentMethodCode: String!
  ) {
    createMockRampOrder(
      direction: $direction
      amount: $amount
      countryCode: $countryCode
      fiatCurrency: $fiatCurrency
      paymentMethodCode: $paymentMethodCode
    ) {
      success
      error
      orderId
      direction
      countryCode
      fiatCurrency
      paymentMethodCode
      paymentMethodDisplay
      amountIn
      amountOut
      totalChangeDisplay
      rateDisplay
      nextStep
      nextActionUrl
      paymentDetails
    }
  }
`;

// Web3Auth and Algorand mutations
export const WEB3AUTH_LOGIN = gql`
  mutation Web3AuthLogin(
    $firebaseIdToken: String!
    $algorandAddress: String
    $deviceFingerprint: JSONString
    $platformOs: String
  ) {
    web3AuthLogin(
      firebaseIdToken: $firebaseIdToken
      algorandAddress: $algorandAddress
      deviceFingerprint: $deviceFingerprint
      platformOs: $platformOs
    ) {
      success
      error
      accessToken
      refreshToken
      needsOptIn
      optInTransactions
      isKeylessMigrated
      isNewUser
      requiresBackupCompletion
      walletReenrollmentRequired
      walletReenrollmentPreparationToken
      walletReenrollmentAllowed
      walletReenrollmentChallenge
      walletReenrollmentGrant
      user {
        id
        email
        algorandAddress
        bscAddress
        isPhoneVerified
      }
    }
  }
`;

export const ADD_ALGORAND_WALLET = gql`
  mutation AddAlgorandWallet($algorandAddress: String!, $web3authId: String, $provider: String) {
    addAlgorandWallet(
      algorandAddress: $algorandAddress
      web3authId: $web3authId
      provider: $provider
    ) {
      success
      error
      isNewWallet
      optedInAssets
      needsOptIn
      algoBalance
      user {
        id
        email
        algorandAddress
        isPhoneVerified
      }
    }
  }
`;

export const GENERATE_OPT_IN_TRANSACTIONS = gql`
  mutation GenerateOptInTransactions($assetIds: [String]) {
    generateOptInTransactions(assetIds: $assetIds) {
      success
      error
      transactions
    }
  }
`;

export const SEND_SUPPORT_MESSAGE = gql`
  mutation SendSupportMessage($body: String!) {
    sendSupportMessage(body: $body) {
      success
      message {
        id
        type
        text
        body
        time
        senderType
        senderName
        canReact
      }
    }
  }
`;

export const ALGORAND_SPONSORED_SEND = gql`
  mutation AlgorandSponsoredSend(
    $recipientAddress: String
    $recipientUserId: ID
    $recipientPhone: String
    $amount: Float!
    $assetType: String
    $note: String
  ) {
    algorandSponsoredSend(
      recipientAddress: $recipientAddress
      recipientUserId: $recipientUserId
      recipientPhone: $recipientPhone
      amount: $amount
      assetType: $assetType
      note: $note
    ) {
      success
      error
      userTransaction
      sponsorTransaction
      groupId
      totalFee
      feeInAlgo
    }
  }
`;

export const ALGORAND_SPONSORED_OPT_IN = gql`
  mutation AlgorandSponsoredOptIn($assetId: String) {
    algorandSponsoredOptIn(assetId: $assetId) {
      success
      error
      alreadyOptedIn
      requiresUserSignature
      userTransaction
      sponsorTransaction
      groupId
      assetId
      assetName
    }
  }
`;


export const SUBMIT_SPONSORED_GROUP = gql`
  mutation SubmitSponsoredGroup(
    $signedUserTxn: String!
    $signedSponsorTxn: String!
  ) {
    submitSponsoredGroup(
      signedUserTxn: $signedUserTxn
      signedSponsorTxn: $signedSponsorTxn
    ) {
      success
      error
      transactionId
      confirmedRound
      feesSaved
    }
  }
`;

export const REFRESH_ACCOUNT_BALANCE = gql`
  mutation RefreshAccountBalance {
    refreshAccountBalance {
      balances {
        cusd
        confio
        confioPresaleLocked
        usdc
      }
      lastSynced
      success
      errors
    }
  }
`;

// Removed: the Algorand referral-claim pair (prepare/submit). Rewards are
// earned in the DB and stay there until $CONFIO launches, so the client has
// no claim flow to drive; the server refuses both mutations while claims are
// locked. The post-launch payout is an EIP-712 signature claim against the
// BSC reward vault — a different shape entirely, not these.

// SEND_TOKENS removed - all sends now go through CREATE_SEND_TRANSACTION

/* Removed: use ws/convert_session */
/* export const CONVERT_USDC_TO_CUSD = gql`
  mutation ConvertUSDCToCUSD($amount: String!) {
    convertUsdcToCusd(amount: $amount) {
      conversion {
        id
        conversionId
        conversionType
        fromAmount
        toAmount
        exchangeRate
        feeAmount
        status
        createdAt
        fromTransactionHash
        toTransactionHash
      }
      success
      errors
      transactionsToSign
      sponsorTransactions
      groupId
      requiresAppOptin
      appId
    }
  }
`; */

/* Removed: use ws/convert_session */
/* export const CONVERT_CUSD_TO_USDC = gql`
  mutation ConvertCUSDToUSDC($amount: String!) {
    convertCusdToUsdc(amount: $amount) {
      conversion {
        id
        conversionId
        conversionType
        fromAmount
        toAmount
        exchangeRate
        feeAmount
        status
        createdAt
        fromTransactionHash
        toTransactionHash
      }
      success
      errors
      transactionsToSign
      sponsorTransactions
      groupId
      requiresAppOptin
      appId
    }
  }
`; */

// Invite & Send — prepare invite for phone
export const PREPARE_INVITE_FOR_PHONE = gql`
  mutation PrepareInviteForPhone(
    $phone: String!,
    $phoneCountry: String,
    $amount: Float!,
    $assetType: String,
    $message: String
  ) {
    prepareInviteForPhone(
      phone: $phone,
      phoneCountry: $phoneCountry,
      amount: $amount,
      assetType: $assetType,
      message: $message
    ) {
      success
      error
      userTransaction { txn groupId first last gh gen }
      sponsorTransactions { txn index }
      groupId
      invitationId
    }
  }
`;

// KYC presigned uploads + submit
export const REQUEST_IDENTITY_UPLOAD = gql`
  mutation RequestIdentityUpload($part: String!, $filename: String, $contentType: String, $sha256: String) {
    requestIdentityUpload(part: $part, filename: $filename, contentType: $contentType, sha256: $sha256) {
      success
      error
      upload { url key method headers fields expiresIn }
    }
  }
`;

export const CREATE_DIDIT_VERIFICATION_SESSION = gql`
  mutation CreateDiditVerificationSession {
    createDiditVerificationSession {
      success
      error
      session {
        sessionId
        sessionToken
        sessionUrl
        status
      }
      verification {
        id
        status
      }
    }
  }
`;

// Separate document so an older server without `inBrowser` fails only this
// fallback, never the in-app verification.
export const CREATE_DIDIT_BROWSER_VERIFICATION_SESSION = gql`
  mutation CreateDiditBrowserVerificationSession {
    createDiditVerificationSession(inBrowser: true) {
      success
      error
      session {
        sessionId
        sessionUrl
      }
    }
  }
`;

export const RESUME_DIDIT_VERIFICATION = gql`
  mutation ResumeDiditVerification($verificationId: ID!) {
    resumeDiditVerification(verificationId: $verificationId) {
      success
      error
      sessionUrl
    }
  }
`;

export const SYNC_DIDIT_VERIFICATION_SESSION = gql`
  mutation SyncDiditVerificationSession($sessionId: String!) {
    syncDiditVerificationSession(sessionId: $sessionId) {
      success
      error
      verificationStatus
      statusDetail
      requiresManualReview
      verification {
        id
        status
        verifiedAt
        statusDetail
        requiresManualReview
      }
    }
  }
`;

export const SUBMIT_IDENTITY_VERIFICATION_S3 = gql`
  mutation SubmitIdentityVerificationS3(
    $frontKey: String!,
    $selfieKey: String!,
    $backKey: String,
    $payoutMethodLabel: String,
    $payoutProofKey: String,
    $verifiedDateOfBirth: Date
    $businessKey: String
  ) {
    submitIdentityVerificationS3(
      frontKey: $frontKey,
      selfieKey: $selfieKey,
      backKey: $backKey,
      payoutMethodLabel: $payoutMethodLabel,
      payoutProofKey: $payoutProofKey,
      verifiedDateOfBirth: $verifiedDateOfBirth,
      businessKey: $businessKey
    ) {
      success
      error
      verification { id status }
    }
  }
`;

// Request upgrade to Trader Premium (verification level 2)
export const REQUEST_PREMIUM_UPGRADE = gql`
  mutation RequestPremiumUpgrade($reason: String) {
    requestPremiumUpgrade(reason: $reason) {
      success
      error
      verificationLevel
    }
  }
`;

// Invite & Send — submit invite group
export const SUBMIT_INVITE_FOR_PHONE = gql`
  mutation SubmitInviteForPhone(
    $signedUserTxn: String!,
    $sponsorTransactions: [SponsorTxnInput!]!,
    $invitationId: String!,
    $message: String
  ) {
    submitInviteForPhone(
      signedUserTxn: $signedUserTxn,
      sponsorTransactions: $sponsorTransactions,
      invitationId: $invitationId,
      message: $message
    ) {
      success
      error
      txid
      internalId
    }
  }
`;

// Invite & Send — claim invite for phone
export const CLAIM_INVITE_FOR_PHONE = gql`
  mutation ClaimInviteForPhone($recipientAddress: String!, $invitationId: String, $phone: String, $phoneCountry: String) {
    claimInviteForPhone(recipientAddress: $recipientAddress, invitationId: $invitationId, phone: $phone, phoneCountry: $phoneCountry) {
      success
      error
      txid
    }
  }
`;

export const PREPARE_RECLAIM_INVITE = gql`
  mutation PrepareReclaimInvite($invitationId: String!) {
    prepareReclaimInvite(invitationId: $invitationId) {
      success
      error
      userTransaction { txn groupId first last gh gen }
      sponsorTransactions { txn index }
      groupId
    }
  }
`;

export const SUBMIT_RECLAIM_INVITE = gql`
  mutation SubmitReclaimInvite(
    $invitationId: String!,
    $signedUserTxn: String!,
    $sponsorTransactions: [SponsorTxnInput!]!
  ) {
    submitReclaimInvite(
      invitationId: $invitationId,
      signedUserTxn: $signedUserTxn,
      sponsorTransactions: $sponsorTransactions
    ) {
      success
      error
      txid
    }
  }
`;

// P2P Trade — prepare create (seller deposits escrow)
export const PREPARE_P2P_CREATE_TRADE = gql`
  mutation PrepareP2PCreateTrade($tradeId: String!, $amount: Float!, $assetType: String) {
    prepareP2pCreateTrade(tradeId: $tradeId, amount: $amount, assetType: $assetType) {
      success
      error
      userTransactions
      sponsorTransactions { txn index }
      groupId
      tradeId
    }
  }
`;

export const SUBMIT_P2P_CREATE_TRADE = gql`
  mutation SubmitP2PCreateTrade($signedUserTxns: [String!]!, $sponsorTransactions: [JSONString!]!, $tradeId: String!) {
    submitP2pCreateTrade(signedUserTxns: $signedUserTxns, sponsorTransactions: $sponsorTransactions, tradeId: $tradeId) {
      success
      error
      txid
    }
  }
`;

export const ACCEPT_P2P_TRADE = gql`
  mutation AcceptP2pTrade($tradeId: String!) {
    acceptP2pTrade(tradeId: $tradeId) {
      success
      error
      txid
    }
  }
`;

export const PREPARE_P2P_ACCEPT_TRADE = gql`
  mutation PrepareP2pAcceptTrade($tradeId: String!) {
    prepareP2pAcceptTrade(tradeId: $tradeId) {
      success
      error
      userTransactions
      sponsorTransactions { txn index }
      groupId
      tradeId
    }
  }
`;

export const SUBMIT_P2P_ACCEPT_TRADE = gql`
  mutation SubmitP2pAcceptTrade($tradeId: String!, $signedUserTxn: String!, $sponsorTransactions: [JSONString!]!) {
    submitP2pAcceptTrade(tradeId: $tradeId, signedUserTxn: $signedUserTxn, sponsorTransactions: $sponsorTransactions) {
      success
      error
      txid
    }
  }
`;

export const PREPARE_P2P_MARK_PAID = gql`
  mutation PrepareP2pMarkPaid($tradeId: String!, $paymentRef: String!) {
    prepareP2pMarkPaid(tradeId: $tradeId, paymentRef: $paymentRef) {
      success
      error
      userTransactions
      sponsorTransactions { txn index }
      groupId
      tradeId
    }
  }
`;

export const MARK_P2P_TRADE_PAID = gql`
  mutation MarkP2pTradePaid($tradeId: String!, $signedUserTxn: String!, $sponsorTransactions: [JSONString!]!, $paymentRef: String!) {
    markP2pTradePaid(tradeId: $tradeId, signedUserTxn: $signedUserTxn, sponsorTransactions: $sponsorTransactions, paymentRef: $paymentRef) {
      success
      error
      txid
    }
  }
`;

export const PREPARE_P2P_CONFIRM_RECEIVED = gql`
  mutation PrepareP2pConfirmReceived($tradeId: String!) {
    prepareP2pConfirmReceived(tradeId: $tradeId) {
      success
      error
      userTransactions
      sponsorTransactions { txn index }
      groupId
      tradeId
    }
  }
`;

export const CONFIRM_P2P_TRADE_RECEIVED = gql`
  mutation ConfirmP2pTradeReceived($tradeId: String!, $signedUserTxn: String!, $sponsorTransactions: [JSONString!]!) {
    confirmP2pTradeReceived(tradeId: $tradeId, signedUserTxn: $signedUserTxn, sponsorTransactions: $sponsorTransactions) {
      success
      error
      txid
    }
  }
`;

// Recuperar/cancelar via HTTP GraphQL is disabled. Use WebSocket prepare/submit instead.
// export const PREPARE_P2P_CANCEL = gql`...`;
// export const CANCEL_P2P_TRADE = gql`...`;

// P2P Trade — open dispute (buyer or seller)
export const PREPARE_P2P_OPEN_DISPUTE = gql`
  mutation PrepareP2pOpenDispute($tradeId: String!, $reason: String!) {
    prepareP2pOpenDispute(tradeId: $tradeId, reason: $reason) {
      success
      error
      userTransactions
      sponsorTransactions { txn index }
      groupId
      tradeId
    }
  }
`;

export const SUBMIT_P2P_OPEN_DISPUTE = gql`
  mutation SubmitP2pOpenDispute($tradeId: String!, $signedUserTxn: String!, $sponsorTransactions: [JSONString!]!, $reason: String) {
    submitP2pOpenDispute(tradeId: $tradeId, signedUserTxn: $signedUserTxn, sponsorTransactions: $sponsorTransactions, reason: $reason) {
      success
      error
      txid
    }
  }
`;

// Dispute evidence: request presigned upload URL (PUT to S3)
export const REQUEST_DISPUTE_EVIDENCE_UPLOAD = gql`
  # Dispute opening via HTTP is removed; use WebSocket for open_dispute.
  # RequestDisputeEvidenceUpload remains available.
  mutation RequestDisputeEvidenceUpload($tradeId: ID!, $filename: String, $contentType: String, $sha256: String) {
    requestDisputeEvidenceUpload(tradeId: $tradeId, filename: $filename, contentType: $contentType, sha256: $sha256) {
      success
      error
      upload {
        url
        key
        method
        headers
        fields
        expiresIn
        confioCode
      }
    }
  }
`;

// Dispute evidence: attach uploaded object key to dispute
export const ATTACH_DISPUTE_EVIDENCE = gql`
  mutation AttachDisputeEvidence($tradeId: ID!, $key: String!, $size: Int, $sha256: String, $etag: String) {
    attachDisputeEvidence(tradeId: $tradeId, key: $key, size: $size, sha256: $sha256, etag: $etag) {
      success
      error
      dispute { id }
    }
  }
`;

export const GET_DISPUTE_EVIDENCE_CODE = gql`
  mutation GetDisputeEvidenceCode($tradeId: ID!) {
    getDisputeEvidenceCode(tradeId: $tradeId) {
      success
      error
      confioCode
      expiresAt
    }
  }
`;

export const GET_CONVERSIONS = gql`
  query GetConversions($limit: Int, $status: String) {
    conversions(limit: $limit, status: $status) {
      id
      internalId
      conversionType
      fromAmount
      toAmount
      exchangeRate
      feeAmount
      fromToken
      toToken
      status
      createdAt
      completedAt
      actorType
      actorDisplayName
      actorUser {
        id
        username
        email
      }
      actorBusiness {
        id
        name
      }
    }
  }
`;

export const GET_UNIFIED_USDC_TRANSACTIONS = gql`
  query GetUnifiedUSDCTransactions($limit: Int, $offset: Int, $transactionType: String) {
    unifiedUsdcTransactions(limit: $limit, offset: $offset, transactionType: $transactionType) {
      transactionId
      internalId
      transactionHash
      transactionType
      actorType
      actorDisplayName
      actorUser {
        id
        username
        firstName
        lastName
      }
      actorBusiness {
        id
        name
      }
      amount
      currency
      secondaryAmount
      secondaryCurrency
      exchangeRate
      networkFee
      serviceFee
      sourceAddress
      destinationAddress
      network
      status
      errorMessage
      createdAt
      updatedAt
      completedAt
      formattedTitle
      iconName
      iconColor
      signedAmount
      signedSecondaryAmount
    }
  }
`;

// Removed: USDC withdrawals now use WebSocket ws/withdraw_session (prepare + submit)

// Notification mutations
export const MARK_NOTIFICATION_READ = gql`
  mutation MarkNotificationRead($notificationId: ID!) {
    markNotificationRead(notificationId: $notificationId) {
      success
      notification {
        id
        isRead
      }
    }
  }
`;

export const MARK_ALL_NOTIFICATIONS_READ = gql`
  mutation MarkAllNotificationsRead {
    markAllNotificationsRead {
      success
      markedCount
    }
  }
`;

export const MARK_MESSAGE_CHANNEL_SEEN = gql`
  mutation MarkMessageChannelSeen($channelId: String!) {
    markMessageChannelSeen(channelId: $channelId) {
      success
      totalUnreadCount
    }
  }
`;

export const REACT_TO_MESSAGE_CONTENT = gql`
  mutation ReactToMessageContent($contentItemId: ID!, $emoji: String!) {
    reactToMessageContent(contentItemId: $contentItemId, emoji: $emoji) {
      success
      contentItemId
      viewerReaction
      reactionSummary {
        emoji
        count
      }
    }
  }
`;

export const TRACK_CONTENT_PLATFORM_CLICK = gql`
  mutation TrackContentPlatformClick($contentItemId: ID!, $platform: String!, $surface: String!) {
    trackContentPlatformClick(contentItemId: $contentItemId, platform: $platform, surface: $surface) {
      success
    }
  }
`;

export const UPDATE_MESSAGE_CHANNEL_MUTE = gql`
  mutation UpdateMessageChannelMute($channelId: String!, $isMuted: Boolean!) {
    updateMessageChannelMute(channelId: $channelId, isMuted: $isMuted) {
      success
      channelId
      isMuted
    }
  }
`;

export const UPDATE_NOTIFICATION_PREFERENCES = gql`
  mutation UpdateNotificationPreferences(
    $pushEnabled: Boolean
    $pushTransactions: Boolean
    $pushP2p: Boolean
    $pushSecurity: Boolean
    $pushPromotions: Boolean
    $pushAnnouncements: Boolean
    $pushFioDaily: Boolean
    $pushFioUpdates: Boolean
    $inAppEnabled: Boolean
    $inAppTransactions: Boolean
    $inAppP2p: Boolean
    $inAppSecurity: Boolean
    $inAppPromotions: Boolean
    $inAppAnnouncements: Boolean
  ) {
    updateNotificationPreferences(
      pushEnabled: $pushEnabled
      pushTransactions: $pushTransactions
      pushP2p: $pushP2p
      pushSecurity: $pushSecurity
      pushPromotions: $pushPromotions
      pushAnnouncements: $pushAnnouncements
      pushFioDaily: $pushFioDaily
      pushFioUpdates: $pushFioUpdates
      inAppEnabled: $inAppEnabled
      inAppTransactions: $inAppTransactions
      inAppP2p: $inAppP2p
      inAppSecurity: $inAppSecurity
      inAppPromotions: $inAppPromotions
      inAppAnnouncements: $inAppAnnouncements
    ) {
      success
      preferences {
        pushEnabled
        pushTransactions
        pushP2p
        pushSecurity
        pushPromotions
        pushAnnouncements
        pushFioDaily
        pushFioUpdates
        inAppEnabled
        inAppTransactions
        inAppP2p
        inAppSecurity
        inAppPromotions
        inAppAnnouncements
      }
    }
  }
`;

/* Removed legacy conversion execution */
/* export const EXECUTE_PENDING_CONVERSION = gql`
  mutation ExecutePendingConversion($conversionId: ID!, $signedTransactions: String!) {
    executePendingConversion(conversionId: $conversionId, signedTransactions: $signedTransactions) {
      success
      conversion {
        id
        conversionId
        status
        fromTransactionHash
        toTransactionHash
      }
      transactionId
      errors
    }
  }
`; */

/* Removed legacy conversion tx fetch */
/* export const GET_CONVERSION_TRANSACTIONS = gql`
  mutation GetConversionTransactions($conversionId: ID!) {
    getConversionTransactions(conversionId: $conversionId) {
      success
      transactions
      errors
    }
  }
`; */

// Payment contract mutations for seamless sponsored payments to businesses
// Note: Recipient business is determined from JWT context on server side
export const CREATE_SPONSORED_PAYMENT = gql`
  mutation CreateSponsoredPayment(
    $amount: Float!
    $assetType: String
    $paymentId: String
    $note: String
    $createReceipt: Boolean
  ) {
    createSponsoredPayment(
      amount: $amount
      assetType: $assetType
      paymentId: $paymentId
      note: $note
      createReceipt: $createReceipt
    ) {
      success
      error
      transactions
      userSigningIndexes
      groupId
      grossAmount
      netAmount
      feeAmount
      paymentId
    }
  }
`;

export const SUBMIT_SPONSORED_PAYMENT = gql`
  mutation SubmitSponsoredPayment(
    $signedTransactions: JSONString!
    $internalId: String
  ) {
    submitSponsoredPayment(
      signedTransactions: $signedTransactions
      internalId: $internalId
    ) {
      success
      error
      transactionId
      confirmedRound
      netAmount
      feeAmount
    }
  }
`;

export const CREATE_DIRECT_PAYMENT = gql`
  mutation CreateDirectPayment(
    $recipientAddress: String!
    $amount: Float!
    $assetType: String
    $paymentId: String
    $note: String
    $createReceipt: Boolean
  ) {
    createDirectPayment(
      recipientAddress: $recipientAddress
      amount: $amount
      assetType: $assetType
      paymentId: $paymentId
      note: $note
      createReceipt: $createReceipt
    ) {
      success
      error
      transactions
      userSigningIndexes
      groupId
      grossAmount
      netAmount
      feeAmount
      totalTransactionFee
    }
  }
`;

export const CHECK_BUSINESS_OPT_IN = gql`
  mutation CheckBusinessOptIn {
    checkBusinessOptIn {
      needsOptIn
      assets
      optInTransactions
      error
    }
  }
`;

export const COMPLETE_BUSINESS_OPT_IN = gql`
  mutation CompleteBusinessOptIn($txIds: [String!]!) {
    completeBusinessOptIn(txIds: $txIds) {
      success
      error
    }
  }
`;


export const JOIN_PRESALE_WAITLIST = gql`
  mutation JoinPresaleWaitlist {
    joinPresaleWaitlist {
      success
      message
      alreadyJoined
    }
  }
`;

export const SET_REFERRER = gql`
  mutation SetReferrer($referrerIdentifier: String!, $attributionData: JSONString) {
    setReferrer(referrerIdentifier: $referrerIdentifier, attributionData: $attributionData) {
      success
      error
      referralType
      message
    }
  }
`;

// Client-emittable funnel event. Fire-and-forget: errors are swallowed by the
// caller and must never block UX.
export const TRACK_FUNNEL_EVENT = gql`
  mutation TrackFunnelEvent(
    $eventName: String!
    $sessionId: String
    $platform: String
    $country: String
    $sourceType: String
    $channel: String
    $properties: JSONString
  ) {
    trackFunnelEvent(
      eventName: $eventName
      sessionId: $sessionId
      platform: $platform
      country: $country
      sourceType: $sourceType
      channel: $channel
      properties: $properties
    ) {
      success
      recorded
    }
  }
`;

export const VOTE_ON_CONTENT_POLL = gql`
  mutation VoteOnContentPoll($contentItemId: ID!, $optionId: ID!) {
    voteOnContentPoll(contentItemId: $contentItemId, optionId: $optionId) {
      success
      poll { id question closed totalVotes viewerOptionId options { id label count } }
    }
  }
`;

export const REQUEST_COMMUNITY_IMAGE_UPLOAD = gql`
  mutation RequestCommunityImageUpload($contentType: String) {
    requestCommunityImageUpload(contentType: $contentType) {
      success
      error
      upload {
        url
        key
        fields
      }
    }
  }
`;

export const CREATE_COMMUNITY_POST = gql`
  mutation CreateCommunityPost($body: String!, $imageKey: String) {
    createCommunityPost(body: $body, imageKey: $imageKey) {
      success
      error
      errorCode
      post {
        id
        status
        reason
      }
    }
  }
`;

export const DELETE_COMMUNITY_POST = gql`
  mutation DeleteCommunityPost($contentItemId: ID!) {
    deleteCommunityPost(contentItemId: $contentItemId) {
      success
    }
  }
`;

export const REPORT_COMMUNITY_POST = gql`
  mutation ReportCommunityPost($contentItemId: ID!, $reason: String!) {
    reportCommunityPost(contentItemId: $contentItemId, reason: $reason) {
      success
      error
    }
  }
`;

export const CREATE_COMMUNITY_COMMENT = gql`
  mutation CreateCommunityComment($contentItemId: ID!, $body: String!, $parentId: ID, $mentionUserIds: [ID!]) {
    createCommunityComment(
      contentItemId: $contentItemId
      body: $body
      parentId: $parentId
      mentionUserIds: $mentionUserIds
    ) {
      success
      error
      errorCode
      comment {
        id
        status
      }
    }
  }
`;

export const DELETE_COMMUNITY_COMMENT = gql`
  mutation DeleteCommunityComment($commentId: ID!) {
    deleteCommunityComment(commentId: $commentId) {
      success
    }
  }
`;

export const REPORT_COMMUNITY_COMMENT = gql`
  mutation ReportCommunityComment($commentId: ID!, $reason: String!) {
    reportCommunityComment(commentId: $commentId, reason: $reason) {
      success
      error
    }
  }
`;

export const REACT_TO_COMMUNITY_COMMENT = gql`
  mutation ReactToCommunityComment($commentId: ID!, $emoji: String!) {
    reactToCommunityComment(commentId: $commentId, emoji: $emoji) {
      success
      error
      viewerReaction
      reactionSummary {
        emoji
        count
      }
    }
  }
`;

const MY_PROFILE_PICTURE_FIELDS = `
  url
  latestStatus
  latestReason
  blockMessage
  rulesRequired
`;

export const REQUEST_PROFILE_PICTURE_UPLOAD = gql`
  mutation RequestProfilePictureUpload($contentType: String) {
    requestProfilePictureUpload(contentType: $contentType) {
      success
      error
      upload {
        url
        key
        fields
      }
    }
  }
`;

export const SUBMIT_PROFILE_PICTURE = gql`
  mutation SubmitProfilePicture($imageKey: String!) {
    submitProfilePicture(imageKey: $imageKey) {
      success
      error
      picture {
        ${MY_PROFILE_PICTURE_FIELDS}
      }
    }
  }
`;

export const REMOVE_PROFILE_PICTURE = gql`
  mutation RemoveProfilePicture {
    removeProfilePicture {
      success
      picture {
        ${MY_PROFILE_PICTURE_FIELDS}
      }
    }
  }
`;

export const ACCEPT_COMMUNITY_RULES = gql`
  mutation AcceptCommunityRules($version: String!) {
    acceptCommunityRules(version: $version) {
      success
      error
    }
  }
`;

export const BLOCK_COMMUNITY_MEMBER = gql`
  mutation BlockCommunityMember($userId: ID!) {
    blockCommunityMember(userId: $userId) {
      success
      error
    }
  }
`;

export const UNBLOCK_COMMUNITY_MEMBER = gql`
  mutation UnblockCommunityMember($userId: ID!) {
    unblockCommunityMember(userId: $userId) {
      success
    }
  }
`;

// Activity shares and follows (fields shared with queries.ts).
export const SHARE_ACTIVITY = gql`
  mutation ShareActivity($unifiedTransactionId: ID!, $note: String, $showAmount: Boolean) {
    shareActivity(unifiedTransactionId: $unifiedTransactionId, note: $note, showAmount: $showAmount) {
      success
      error
      errorCode
      post {
        id
        status
        reason
      }
    }
  }
`;

export const FOLLOW_COMMUNITY_MEMBER = gql`
  mutation FollowCommunityMember($userId: ID!) {
    followCommunityMember(userId: $userId) {
      success
      error
      profile {
        ${COMMUNITY_MEMBER_PROFILE_FIELDS}
      }
    }
  }
`;

export const UNFOLLOW_COMMUNITY_MEMBER = gql`
  mutation UnfollowCommunityMember($userId: ID!) {
    unfollowCommunityMember(userId: $userId) {
      success
      profile {
        ${COMMUNITY_MEMBER_PROFILE_FIELDS}
      }
    }
  }
`;

export const SET_COMMUNITY_FOLLOW_NOTIFY = gql`
  mutation SetCommunityFollowNotify($userId: ID!, $notify: Boolean!) {
    setCommunityFollowNotify(userId: $userId, notify: $notify) {
      success
      error
      profile {
        ${COMMUNITY_MEMBER_PROFILE_FIELDS}
      }
    }
  }
`;

export const SET_COMMUNITY_PORTFOLIO_HIDDEN = gql`
  mutation SetCommunityPortfolioHidden($hidden: Boolean!) {
    setCommunityPortfolioHidden(hidden: $hidden) {
      success
      hidden
    }
  }
`;

// Same switch, with the reason it was refused (hiding within 24h of making
// the profile public). Own operation: an older server rejects only this one.
export const SET_COMMUNITY_PORTFOLIO_HIDDEN_WITH_ERROR = gql`
  mutation SetCommunityPortfolioHiddenWithError($hidden: Boolean!) {
    setCommunityPortfolioHidden(hidden: $hidden) {
      success
      hidden
      error
    }
  }
`;

export const SEND_DIRECT_MESSAGE = gql`
  mutation SendDirectMessage($body: String!, $conversationId: ID, $recipientUserId: ID, $clientKey: String) {
    sendDirectMessage(body: $body, conversationId: $conversationId, recipientUserId: $recipientUserId, clientKey: $clientKey) {
      success
      error
      code
      conversationId
      message {
        id
        body
        kind
        tipAmount
        fromMe
        status
        reason
        clientKey
        createdAt
      }
    }
  }
`;

export const ACCEPT_DIRECT_REQUEST = gql`
  mutation AcceptDirectRequest($conversationId: ID!) {
    acceptDirectRequest(conversationId: $conversationId) {
      success
    }
  }
`;

export const DELETE_DIRECT_CONVERSATION = gql`
  mutation DeleteDirectConversation($conversationId: ID!) {
    deleteDirectConversation(conversationId: $conversationId) {
      success
    }
  }
`;

export const MARK_DIRECT_CONVERSATION_READ = gql`
  mutation MarkDirectConversationRead($conversationId: ID!, $upTo: DateTime) {
    markDirectConversationRead(conversationId: $conversationId, upTo: $upTo) {
      success
    }
  }
`;

export const REPORT_DIRECT_MESSAGE = gql`
  mutation ReportDirectMessage($messageId: ID!, $reason: String) {
    reportDirectMessage(messageId: $messageId, reason: $reason) {
      success
      error
    }
  }
`;

export const SET_DIRECT_MESSAGES_ENABLED = gql`
  mutation SetDirectMessagesEnabled($enabled: Boolean!) {
    setDirectMessagesEnabled(enabled: $enabled) {
      success
      enabled
    }
  }
`;

// Propina, step 1 (no money): rules + the note's review. The send runs
// through the normal BSC flow with idempotencyKey = sendKey.
export const PREPARE_TIP = gql`
  mutation PrepareTip($recipientUserId: ID!, $amount: String!, $note: String, $clientKey: String, $allowRepeat: Boolean) {
    prepareTip(recipientUserId: $recipientUserId, amount: $amount, note: $note, clientKey: $clientKey, allowRepeat: $allowRepeat) {
      success
      error
      code
      tipId
      sendKey
      amount
    }
  }
`;

const TEAM_RESULT = `
  success
  error
  code
  outcome
  team {
    id
  }
`;

export const CREATE_TEAM = gql`
  mutation CreateTeam($name: String!, $description: String, $emoji: String, $color: String, $joinMode: String) {
    createTeam(name: $name, description: $description, emoji: $emoji, color: $color, joinMode: $joinMode) {
      ${TEAM_RESULT}
    }
  }
`;

export const UPDATE_TEAM = gql`
  mutation UpdateTeam($teamId: ID!, $name: String, $description: String, $emoji: String, $color: String, $joinMode: String) {
    updateTeam(teamId: $teamId, name: $name, description: $description, emoji: $emoji, color: $color, joinMode: $joinMode) {
      ${TEAM_RESULT}
    }
  }
`;

export const JOIN_TEAM = gql`
  mutation JoinTeam($teamId: ID!) {
    joinTeam(teamId: $teamId) {
      ${TEAM_RESULT}
    }
  }
`;

export const LEAVE_TEAM = gql`
  mutation LeaveTeam {
    leaveTeam {
      ${TEAM_RESULT}
    }
  }
`;

export const CANCEL_TEAM_JOIN_REQUEST = gql`
  mutation CancelTeamJoinRequest($teamId: ID!) {
    cancelTeamJoinRequest(teamId: $teamId) {
      ${TEAM_RESULT}
    }
  }
`;

export const DECIDE_TEAM_JOIN_REQUEST = gql`
  mutation DecideTeamJoinRequest($requestId: ID!, $approve: Boolean!) {
    decideTeamJoinRequest(requestId: $requestId, approve: $approve) {
      ${TEAM_RESULT}
    }
  }
`;

export const EXPEL_TEAM_MEMBER = gql`
  mutation ExpelTeamMember($teamId: ID!, $userId: ID!) {
    expelTeamMember(teamId: $teamId, userId: $userId) {
      ${TEAM_RESULT}
    }
  }
`;

export const TRANSFER_TEAM_CAPTAIN = gql`
  mutation TransferTeamCaptain($teamId: ID!, $userId: ID!) {
    transferTeamCaptain(teamId: $teamId, userId: $userId) {
      ${TEAM_RESULT}
    }
  }
`;

export const FOLLOW_TEAM = gql`
  mutation FollowTeam($teamId: ID!, $follow: Boolean!) {
    followTeam(teamId: $teamId, follow: $follow) {
      ${TEAM_RESULT}
    }
  }
`;

export const SET_TEAM_GOAL = gql`
  mutation SetTeamGoal($teamId: ID!, $kind: String!, $target: String!, $deadline: Date) {
    setTeamGoal(teamId: $teamId, kind: $kind, target: $target, deadline: $deadline) {
      ${TEAM_RESULT}
    }
  }
`;

export const CREATE_TEAM_INVITE = gql`
  mutation CreateTeamInvite($teamId: ID!) {
    createTeamInvite(teamId: $teamId) {
      success
      error
      code
      token
    }
  }
`;

export const INVITE_CONTACTS_TO_TEAM = gql`
  mutation InviteContactsToTeam($teamId: ID!, $phones: [String!]!) {
    inviteContactsToTeam(teamId: $teamId, phones: $phones) {
      success
      error
      code
      sent
    }
  }
`;

export const JOIN_TEAM_WITH_INVITE = gql`
  mutation JoinTeamWithInvite($teamId: ID!, $inviteToken: String!) {
    joinTeamWithInvite(teamId: $teamId, inviteToken: $inviteToken) {
      ${TEAM_RESULT}
    }
  }
`;

export const COPY_PLAY = gql`
  mutation CopyPlay($playId: ID!) {
    copyPlay(playId: $playId) {
      success
      error
      code
      play {
        symbol
        asset
        disclosure
      }
    }
  }
`;

export const UPDATE_INVESTOR_BIO = gql`
  mutation UpdateInvestorBio($bio: String!) {
    updateInvestorBio(bio: $bio) {
      success
      error
      bio
      rulesRequired
    }
  }
`;

// The investor profile cover: the profile-picture pipeline with kind "cover".
export const REQUEST_COVER_PICTURE_UPLOAD = gql`
  mutation RequestCoverPictureUpload($contentType: String) {
    requestProfilePictureUpload(contentType: $contentType, kind: "cover") {
      success
      error
      upload {
        url
        key
        fields
      }
    }
  }
`;

export const SUBMIT_COVER_PICTURE = gql`
  mutation SubmitCoverPicture($imageKey: String!) {
    submitProfilePicture(imageKey: $imageKey, kind: "cover") {
      success
      error
    }
  }
`;

export const REMOVE_COVER_PICTURE = gql`
  mutation RemoveCoverPicture {
    removeProfilePicture(kind: "cover") {
      success
    }
  }
`;

// The share sheet closed without sharing. Own operation: an older server
// without it rejects only this call, which the sheet ignores.
// Its own document: an older server rejects the unknown field, and that
// failure must never touch another request (the app ignores it).
export const RECORD_EXTERNAL_SHARE = gql`
  mutation RecordExternalShare($surface: String!, $product: String!, $target: String!, $ticker: String,
    $reference: String, $showAmount: Boolean) {
    recordExternalShare(surface: $surface, product: $product, target: $target, ticker: $ticker,
      reference: $reference, showAmount: $showAmount) {
      success
    }
  }
`;

export const RECORD_ACTIVITY_SHARE_DISMISSAL = gql`
  mutation RecordActivityShareDismissal($group: String!, $reference: String!) {
    recordActivityShareDismissal(group: $group, reference: $reference) {
      success
    }
  }
`;

export const SHARE_ACTIVITY_INTENT = gql`
  mutation ShareActivityIntent($group: String!, $reference: String!, $note: String, $showAmount: Boolean) {
    shareActivityIntent(group: $group, reference: $reference, note: $note, showAmount: $showAmount) {
      success
      error
      errorCode
      status
      post {
        id
        status
        reason
      }
    }
  }
`;

// The country the user picked for Recargar/Retirar; it leads railCountries.
export const SET_PREFERRED_RAIL_COUNTRY = gql`
  mutation SetPreferredRailCountry($country: String!) {
    setPreferredRailCountry(country: $country) {
      success
      error
    }
  }
`;
