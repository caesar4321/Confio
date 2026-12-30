import { gql } from '@apollo/client';

export const GET_MY_BILLING_SUMMARY = gql`
  query GetMyBillingSummary {
    myBillingSummary {
      linked
      openCount
      totalDueMinor
      currency
      entry {
        id institutionName periodStart dueAt amountRemainingMinor currency status applicationStatus
      }
    }
  }
`;

export const GET_INSTITUTION_DIRECTORY = gql`
  query GetInstitutionDirectory {
    institutionDirectory {
      id
      name
      provider
      logoUrl
      linkingAvailable
    }
  }
`;

export const GET_MY_BILLING_OBLIGATIONS = gql`
  query GetMyBillingObligations {
    myBillingObligations {
      id
      institutionName
      memberReference
      amountMinor
      amountRemainingMinor
      currency
      periodKey
      periodStart
      periodEnd
      dueAt
      status
      description
      institutionApplicationStatus
      institutionMemberStatus
      institutionAppliedAt
    }
  }
`;

export const GET_STATS_SUMMARY = gql`
  query GetStatsSummary {
    statsSummary {
      totalUsers
      diditVerifiedUsers
      usersNew7d
      protectedSavings
      totalValueLocked
      usdyReserve
      cusdBscCirculating
      cusdBscReserve
      presaleCusdRaised
      presaleCusdRaised7d
      ondoStocksTvl
      statsSource
      cusdAssetPeraUrl
      usersByCountry {
        countryIso
        countryName
        verifiedCount
      }
    }
  }
`;

// User Queries
export const GET_ME = gql`
  query GetMe {
    me {
      id
      username
      isStaff
      email
      firstName
      lastName
      phoneCountry
      phoneNumber
      country
      directReceiveStatus
      isIdentityVerified
      lastVerifiedDate
      verificationStatus
      backupProvider
      requiresBackupCompletion
      statusTier
      referralCount
      nextTierName
      nextTierReferralsNeeded
      isReferralVerified
      pendingModal
      confioIcpCapturedAt
      confioRatingPromptedAt
    }
  }
`;

export const GET_MY_RAMP_ADDRESS = gql`
  query GetMyRampAddress {
    myRampAddress {
      addressStreet
      addressNeighborhood
      addressCity
      addressState
      addressZipCode
      addressCountry
      countryName
      economicActivity
      authEmail
      isComplete
      updatedAt
    }
    economicActivities {
      label
      value
    }
    rampAddressRequirements {
      requiresAddressNeighborhood
      addressNeighborhoodLabel
      addressNeighborhoodPlaceholder
    }
  }
`;

export const GET_PORTAL_SUPPORT_CONVERSATIONS = gql`
  query GetPortalSupportConversations($status: String, $search: String) {
    portalSupportConversations(status: $status, search: $search) {
      id
      customerName
      customerEmail
      contextLabel
      status
      assignedToName
      lastMessageAt
      lastPreview
      unreadCount
      messages {
        id
        senderType
        senderName
        body
        createdAt
      }
    }
  }
`;

export const GET_PORTAL_CONTENT_ITEMS = gql`
  query GetPortalContentItems($channelSlug: String, $status: String) {
    portalContentItems(channelSlug: $channelSlug, status: $status) {
      id
      channelSlug
      channelTitle
      itemType
      status
      title
      body
      tag
      publishedAt
      sendPush
      sendInApp
      pushSentAt
      surfaces
      metadata
    }
  }
`;

// Live personal KYC status (latest record for current user)
export const GET_MY_KYC_STATUS = gql`
  query GetMyKycStatus {
    myKycStatus {
      id
      status
      statusDetail
      requiresManualReview
    }
  }
`;

// Filtered KYC statuses
export const GET_MY_PERSONAL_KYC_STATUS = gql`
  query GetMyPersonalKycStatus {
    myPersonalKycStatus {
      id
      status
      verifiedAt
      statusDetail
      requiresManualReview
    }
  }
`;

export const GET_MY_PERSONAL_VERIFIED_KYC = gql`
  query GetMyPersonalVerifiedKyc {
    myPersonalVerifiedKyc {
      id
      status
      verifiedAt
      statusDetail
      requiresManualReview
    }
  }
`;

// Who is verified (security/identity_status.py). Its own query: a server
// predating it fails only this one, never GET_ME.
// ISO-2 countries in the order Recibir/Enviar/Recargar show their rails:
// picked > residence > document countries > device (ramps/rail_country.py).
export const GET_RAIL_COUNTRIES = gql`
  query GetRailCountries {
    railCountries
  }
`;

export const GET_MY_IDENTITY_STATUS = gql`
  query GetMyIdentityStatus {
    myIdentityStatus {
      verified
      phoneCountryVerified
      verifiedDocumentCountries
      everPassedKyc
      status
      verifiedAt
    }
  }
`;

export const GET_ACTIVE_HUMANITARIAN_CAMPAIGNS = gql`
  query GetActiveHumanitarianCampaigns {
    activeHumanitarianCampaigns {
      publicId
      slug
      title
      description
      countryCode
      goalAmount
      totalDonated
      donationCount
    }
  }
`;

export const GET_HUMANITARIAN_CAMPAIGN = gql`
  query GetHumanitarianCampaign($slug: String!) {
    humanitarianCampaign(slug: $slug) {
      publicId
      slug
      title
      description
      volunteerSectionTitle
      volunteerSectionSubtitle
      volunteerServiceAreaPlaceholder
      volunteerNotesPlaceholder
      volunteerCtaLabel
      status
      countryCode
      goalAmount
      totalDonated
      totalReleased
      donationCount
      releaseCount
      vaultAddress
      updatedAt
      releases(limit: 20) {
        publicId
        volunteerName
        amount
        status
        purpose
        publicNote
        transactionHash
        releasedAt
        proofLinks {
          url
          title
          platform
          position
        }
      }
    }
  }
`;

export const GET_HUMANITARIAN_DONATIONS = gql`
  query GetHumanitarianDonations($slug: String!, $offset: Int, $limit: Int) {
    humanitarianDonations(slug: $slug, offset: $offset, limit: $limit) {
      publicId
      donorDisplayName
      donorCountryCode
      amount
      transactionHash
      donatedAt
    }
  }
`;

export const GET_MY_HUMANITARIAN_VOLUNTEER_APPLICATION = gql`
  query GetMyHumanitarianVolunteerApplication($slug: String!) {
    myHumanitarianVolunteerApplication(slug: $slug) {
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
`;

export const GET_BUSINESS_KYC_STATUS = gql`
  query GetBusinessKycStatus($businessId: ID!) {
    businessKycStatus(businessId: $businessId) {
      id
      status
      statusDetail
      requiresManualReview
    }
  }
`;

// Payroll recipients for current business (no permissions)
export const GET_PAYROLL_RECIPIENTS = gql`
  query GetPayrollRecipients {
    payrollRecipients {
      id
      displayName
      recipientUser {
        id
        firstName
        lastName
        username
      }
      recipientAccount {
        id
      }
      isEmployee
      employeeRole
      employeeEffectivePermissions
    }
  }
`;

export const GET_PAYROLL_RUNS = gql`
  query GetPayrollRuns {
    payrollRuns {
      id
      runId
      status
      scheduledAt
      createdAt
      tokenType
      business {
        name
      }
      items {
        id
        internalId
        status
        netAmount
        settledAmount
        grossAmount
        tokenType
        recipientAccount {
          id
          accountType
          accountIndex
          user {
            firstName
            lastName
            username
          }
        }
        recipientUser {
          id
          firstName
          lastName
          username
        }
      }
    }
  }
`;

// Payroll: pending items for delegate (personal account)
export const GET_PENDING_PAYROLL_ITEMS = gql`
  query GetPendingPayrollItems {
    pendingPayrollItems {
      id
      internalId
      netAmount
      grossAmount
      feeAmount
      status
      run {
        id
        runId
        business {
          id
          name
        }
        tokenType
      }
      recipientUser {
        id
        firstName
        lastName
      }
      recipientAccount {
        id
      }
    }
  }
`;

export const GET_PAYROLL_VAULT_BALANCE = gql`
  query GetPayrollVaultBalance {
    payrollVaultBalance
  }
`;

export const CREATE_PAYROLL_RUN = gql`
  mutation CreatePayrollRun($items: [PayrollItemInput!]!, $tokenType: String, $periodSeconds: Int, $capAmount: String, $scheduledAt: String) {
    createPayrollRun(items: $items, tokenType: $tokenType, periodSeconds: $periodSeconds, capAmount: $capAmount, scheduledAt: $scheduledAt) {
      success
      errors
      run {
        id
        runId
        status
        tokenType
        grossTotal
        netTotal
        feeTotal
      }
    }
  }
`;

// Check users by phone numbers
export const CHECK_USERS_BY_PHONES = gql`
  query CheckUsersByPhones($phoneNumbers: [String!]!) {
    checkUsersByPhones(phoneNumbers: $phoneNumbers) {
      phoneNumber
      userId
      username
      firstName
      lastName
      isOnConfio
      activeAccountId
      activeAccountAlgorandAddress
      statusTier
      isReferralVerified
    }
  }
`;

export const CHECK_USERS_BY_USERNAMES = gql`
  query CheckUsersByUsernames($usernames: [String!]!) {
    checkUsersByUsernames(usernames: $usernames) {
      # No phoneNumber: a username is a guessable handle, so asking for the
      # phone behind one is an enumeration oracle. The server returns null
      # regardless; not selecting it keeps the intent visible here too.
      userId
      username
      isOnConfio
      activeAccountId
      activeAccountAlgorandAddress
    }
  }
`;

// Test mutation to create users (only in DEBUG mode)
export const CREATE_TEST_USERS = gql`
  mutation CreateTestUsers($phoneNumbers: [String!]!) {
    createTestUsers(phoneNumbers: $phoneNumbers) {
      success
      error
      createdCount
      usersCreated {
        phoneNumber
        userId
        username
        firstName
        lastName
        isOnConfio
        activeAccountId
        activeAccountAlgorandAddress
      }
    }
  }
`;

// Business Profile Query
export const GET_BUSINESS_PROFILE = gql`
  query GetBusinessProfile($businessId: ID!) {
    business(id: $businessId) {
      id
      name
      description
      category
      address
      businessRegistrationNumber
      createdAt
      updatedAt
    }
  }
`;

export const GET_USER_ACCOUNTS = gql`
  query GetUserAccounts {
    userAccounts {
      id
      accountType
      accountIndex
      lastLoginAt
      displayName
      avatarLetter
      isEmployee
      employeeRole
      employeePermissions {
        viewBalance
        sendFunds
        acceptPayments
        viewTransactions
        manageEmployees
        viewBusinessAddress
        viewAnalytics
        editBusinessInfo
        manageBankAccounts
        manageP2p
        createInvoices
        manageInvoices
        exportData
      }
      business {
        id
        name
        isVerified
        lastVerifiedDate
        verificationStatus
        category
        description
        address
        businessRegistrationNumber
        createdAt
        updatedAt
      }
    }
  }
`;

// Country Codes
export const GET_COUNTRY_CODES = gql`
  query GetCountryCodes {
    countryCodes {
      name
      code
      flag
    }
  }
`;

// Business Categories
export const GET_BUSINESS_CATEGORIES = gql`
  query GetBusinessCategories {
    businessCategories {
      id
      name
    }
  }
`;

// Legal Documents
export const GET_LEGAL_DOCUMENT = gql`
  query GetLegalDocument($docType: String!, $language: String) {
    legalDocument(docType: $docType, language: $language) {
      title
      content
      version
      lastUpdated
      language
      isLegallyBinding
    }
  }
`;

// zkLogin mutations removed - using Web3Auth mutations from mutations.ts instead






// User Profile Mutations
export const UPDATE_PHONE_NUMBER = gql`
  mutation UpdatePhoneNumber($countryCode: String!, $phoneNumber: String!) {
    updatePhoneNumber(countryCode: $countryCode, phoneNumber: $phoneNumber) {
      success
      error
    }
  }
`;

export const UPDATE_USERNAME = gql`
  mutation UpdateUsername($username: String!) {
    updateUsername(username: $username) {
      success
      error
    }
  }
`;

export const UPDATE_USER_PROFILE = gql`
  mutation UpdateUserProfile($firstName: String!, $lastName: String!) {
    updateUserProfile(firstName: $firstName, lastName: $lastName) {
      success
      error
    }
  }
`;

export const SUBMIT_CONFIO_ICP = gql`
  mutation SubmitConfioIcp($tags: [String!]!, $otherText: String) {
    submitConfioIcp(tags: $tags, otherText: $otherText) {
      success
      error
      user {
        id
        pendingModal
        confioIcpCapturedAt
      }
    }
  }
`;

export const SUBMIT_CONFIO_RATING = gql`
  mutation SubmitConfioRating($stars: Int!, $action: RatingActionEnum!, $feedbackText: String) {
    submitConfioRating(stars: $stars, action: $action, feedbackText: $feedbackText) {
      success
      error
      user {
        id
        pendingModal
        confioRatingPromptedAt
      }
    }
  }
`;

// Their own operations: against an older server only these fail.
export const GET_RAMP_PHONE_STATUS = gql`
  query GetRampPhoneStatus {
    myRampPhoneStatus {
      needed
      contactPhone
      contactPhoneCountry
      addressCountryIso
    }
  }
`;

export const GET_RAMP_ADDRESS_REQUIREMENTS = gql`
  query GetRampAddressRequirements($countryCode: String) {
    rampAddressRequirements(countryCode: $countryCode) {
      requiresAddressNeighborhood
      addressNeighborhoodLabel
      addressNeighborhoodPlaceholder
    }
  }
`;

export const UPSERT_RAMP_USER_ADDRESS = gql`
  mutation UpsertRampUserAddress(
    $addressStreet: String!
    $addressNeighborhood: String
    $addressCity: String!
    $addressState: String!
    $addressZipCode: String!
    $economicActivity: String
    $authEmail: String
    $addressCountry: String
    $contactPhone: String
    $contactPhoneCountry: String
  ) {
    upsertRampUserAddress(
      addressStreet: $addressStreet
      addressNeighborhood: $addressNeighborhood
      addressCity: $addressCity
      addressState: $addressState
      addressZipCode: $addressZipCode
      economicActivity: $economicActivity
      authEmail: $authEmail
      addressCountry: $addressCountry
      contactPhone: $contactPhone
      contactPhoneCountry: $contactPhoneCountry
    ) {
      success
      error
      rampAddress {
        addressStreet
        addressNeighborhood
        addressCity
        addressState
        addressZipCode
        addressCountry
        countryName
        economicActivity
        authEmail
        isComplete
        updatedAt
      }
    }
  }
`;

// Business Mutations
export const CREATE_BUSINESS = gql`
  mutation CreateBusiness($name: String!, $description: String, $category: String!, $businessRegistrationNumber: String, $address: String) {
    createBusiness(name: $name, description: $description, category: $category, businessRegistrationNumber: $businessRegistrationNumber, address: $address) {
      business {
        id
        name
        category
        description
        address
        businessRegistrationNumber
        createdAt
        updatedAt
      }
      account {
        id
        accountId
        accountType
        accountIndex
        business {
          id
          name
          category
        }
      }
      success
      error
    }
  }
`;

export const UPDATE_ACCOUNT_ALGORAND_ADDRESS = gql`
  mutation UpdateAccountAlgorandAddress($algorandAddress: String!, $isV2Wallet: Boolean) {
    updateAccountAlgorandAddress(algorandAddress: $algorandAddress, isV2Wallet: $isV2Wallet) {
      account {
        id
        accountId
        accountType
        accountIndex
      }
      success
      error
      needsOptIn
      optInTransactions
    }
  }
`;

/**
 * The same registration, refused unless expectedCurrentAddress is still the
 * registered one. Apart, so that a server without the argument fails only this.
 */
export const REPLACE_ACCOUNT_ALGORAND_ADDRESS = gql`
  mutation ReplaceAccountAlgorandAddress($algorandAddress: String!, $expectedCurrentAddress: String, $expectedCurrentBscAddress: String) {
    updateAccountAlgorandAddress(algorandAddress: $algorandAddress, expectedCurrentAddress: $expectedCurrentAddress, expectedCurrentBscAddress: $expectedCurrentBscAddress) {
      success
      error
      needsOptIn
      optInTransactions
    }
  }
`;

export const UPDATE_BUSINESS = gql`
  mutation UpdateBusiness($id: ID!, $input: BusinessInput!) {
    updateBusiness(id: $id, input: $input) {
      business {
        id
        name
        category
        description
        address
        businessRegistrationNumber
        createdAt
        updatedAt
      }
      success
      error
    }
  }
`;

// Google Drive Backup Status Reporting
export const REPORT_WALLET_RECOVERY_DIAGNOSTIC = gql`
  mutation ReportWalletRecoveryDiagnostic(
    $code: String!
    $foundAny: Boolean
    $foundDecryptable: Boolean
    $inventory: String
  ) {
    reportWalletRecoveryDiagnostic(
      code: $code
      foundAny: $foundAny
      foundDecryptable: $foundDecryptable
      inventory: $inventory
    ) {
      success
      error
    }
  }
`;

export const REPORT_BACKUP_STATUS = gql`
  mutation ReportBackupStatus($provider: String!, $device_name: String, $isVerified: Boolean!) {
    reportBackupStatus(provider: $provider, deviceName: $device_name, isVerified: $isVerified) {
      success
      error
    }
  }
`;

export const REPORT_CLOUDKIT_BACKUP = gql`
  mutation ReportCloudKitBackup($state: String!, $walletHashes: [String!], $errorCode: String) {
    reportCloudkitBackup(state: $state, walletHashes: $walletHashes, errorCode: $errorCode) {
      success
      error
    }
  }
`;

// Invoice Mutations
export const CREATE_INVOICE = gql`
  mutation CreateInvoice($input: InvoiceInput!) {
    createInvoice(input: $input) {
      invoice {
        id

        internalId
        amount
        tokenType
        description
        status
        expiresAt
        createdAt
        qrCodeData
        isExpired
      }
      success
      errors
    }
  }
`;

export const GET_INVOICE = gql`
  mutation GetInvoice($invoiceId: String!) {
    getInvoice(invoiceId: $invoiceId) {
      invoice {
        id

        internalId
        createdByUser {
          id
          username
          firstName
          lastName
        }
        merchantAccount {
          id
          accountType
          accountIndex
            business {
            id
            name
            category
            address
          }
        }
        amount
        tokenType
        description
        status
        expiresAt
        createdAt
        qrCodeData
        qrCodeData
        isExpired
        merchantType
        merchantDisplayName
        paymentTransactions {
          id
          internalId
          payerUser {
            id
            username
            firstName
            lastName
          }
          payerBusiness {
            id
            name
            category
          }
          payerType
          payerDisplayName
          merchantType
          merchantDisplayName
          amount
          tokenType
          description
          status
          transactionHash
          createdAt
        }
      }
      success
      errors
    }
  }
`;

export const PAY_INVOICE = gql`
  mutation PayInvoice($invoiceId: String!, $idempotencyKey: String) {
    payInvoice(invoiceId: $invoiceId, idempotencyKey: $idempotencyKey) {
      invoice {
        id

        status
        paidAt
      }
      paymentTransaction {
        id
        internalId
        amount
        tokenType
        description
        status
        transactionHash
        blockchainData
        createdAt
      }
      grossAmount
      netAmount
      feeAmount
      success
      errors
    }
  }
`;

// Note: Send mutations moved to mutations.ts (ALGORAND_SPONSORED_SEND and SUBMIT_SPONSORED_GROUP)
// Old Sui-based mutations have been removed

// Queries for send transactions and invoices
export const GET_SEND_TRANSACTIONS = gql`
  query GetSendTransactions {
    sendTransactions {
      id
      senderUser {
        id
        username
        firstName
        lastName
      }
      recipientUser {
        id
        username
        firstName
        lastName
      }
      senderAddress
      recipientAddress
      amount
      tokenType
      memo
      status
      transactionHash
      createdAt
      updatedAt
      idempotencyKey
      isInvitation
      invitationClaimed
      invitationReverted
      invitationExpiresAt
    }
  }
`;


// NEW: Get send transactions with a specific friend
export const GET_SEND_TRANSACTIONS_WITH_FRIEND = gql`
  query GetSendTransactionsWithFriend($friendUserId: ID, $friendPhone: String, $limit: Int) {
    sendTransactionsWithFriend(friendUserId: $friendUserId, friendPhone: $friendPhone, limit: $limit) {
      id
      senderUser {
        id
        username
        firstName
        lastName
      }
      recipientUser {
        id
        username
        firstName
        lastName
      }
      senderBusiness {
        id
        name
        category
      }
      recipientBusiness {
        id
        name
        category
      }
      senderType
      recipientType
      senderDisplayName
      recipientDisplayName
      senderPhone
      recipientPhone
      senderAddress
      recipientAddress
      amount
      tokenType
      memo
      status
      transactionHash
      createdAt
      updatedAt
      idempotencyKey
      isInvitation
      invitationClaimed
      invitationReverted
      invitationExpiresAt
    }
  }
`;


// NEW: Get payment transactions with a specific friend
export const GET_PAYMENT_TRANSACTIONS_WITH_FRIEND = gql`
  query GetPaymentTransactionsWithFriend($friendUserId: ID!, $limit: Int) {
    paymentTransactionsWithFriend(friendUserId: $friendUserId, limit: $limit) {
      id
      internalId
      payerUser {
        id
        username
        firstName
        lastName
      }
      merchantAccountUser {
        id
        username
        firstName
        lastName
      }
      payerBusiness {
        id
        name
        category
      }
      merchantBusiness {
        id
        name
        category
      }
      payerType
      merchantType
      payerDisplayName
      merchantDisplayName
      payerPhone
      payerAddress
      merchantAddress
      amount
      tokenType
      description
      status
      transactionHash
      createdAt
      updatedAt
      invoice {
        id

        description
      }
    }
  }
`;

export const GET_ACCOUNT_BALANCE = gql`
  query GetAccountBalance($tokenType: String!) {
    accountBalance(tokenType: $tokenType)
  }
`;

export const GET_MY_MIGRATION_STATUS = gql`
  query GetMyMigrationStatus {
    userAccounts {
      id
      accountType
      accountIndex
      algorandAddress
      isKeylessMigrated
      business {
        id
      }
    }
  }
`;

/**
 * The caller's own wallet-recovery anchors, in ONE read.
 *
 * ISOLATED on purpose: myWalletAnchors ships in the same release as this
 * query, and one unknown field fails the WHOLE request against an older
 * server — folding it into GET_MY_MIGRATION_STATUS would take the
 * algorandAddress anchor down with it during the deploy window. Callers run
 * this in its own try/catch and fall back to the older query.
 *
 * Both addresses come back together deliberately: fetching them separately let
 * the two anchors come from different wallet generations if a migration landed
 * in between. Server-side this is a self-only resolver, NOT fields on
 * AccountType, which is readable for arbitrary users via user(id:){ accounts }.
 */
export const GET_MY_WALLET_ANCHORS = gql`
  query GetMyWalletAnchors {
    myWalletAnchors {
      algorandAddress
      bscAddress
    }
  }
`;

export const GET_MY_BALANCES = gql`
  query GetMyBalances {
    myBalances {
      algo
      cusd
      confio
      confioPresaleLocked
      confioLocked
      usdc
    }
  }
`;

export const GET_INVOICES = gql`
  query GetInvoices {
    invoices {
      id
      internalId
      amount
      tokenType
      description
      status
      paidByUser {
        id
        username
        firstName
        lastName
      }
      paidAt
      expiresAt
      createdAt
      updatedAt
      isExpired
      createdByUser {
        id
        username
        firstName
        lastName
      }
      merchantAccount {
        id
        accountType
        accountIndex
        business {
          id
          name
          category
          address
        }
      }
      paymentTransactions {
        id
        internalId
        payerUser {
          id
          username
          firstName
          lastName
        }
        payerAccount {
          id
          accountType
          accountIndex
            business {
            id
            name
            category
            address
          }
        }
        merchantAccountUser {
          id
          username
          firstName
          lastName
        }
        merchantAccount {
          id
          accountType
          accountIndex
            business {
            id
            name
            category
            address
          }
        }
        payerBusiness {
          id
          name
          category
        }
        payerType
        payerDisplayName
        merchantType
        merchantDisplayName
        payerAddress
        merchantAddress
        amount
        tokenType
        description
        status
        transactionHash
        createdAt
        updatedAt
      }
    }
  }
`;

// P2P Exchange Queries
export const GET_P2P_OFFERS = gql`
  query GetP2POffers($exchangeType: String, $tokenType: String, $paymentMethod: String, $countryCode: String, $favoritesOnly: Boolean) {
    p2pOffers(exchangeType: $exchangeType, tokenType: $tokenType, paymentMethod: $paymentMethod, countryCode: $countryCode, favoritesOnly: $favoritesOnly) {
      id
      user {
        id
        username
        firstName
        lastName
      }
      offerUser {
        id
        username
        firstName
        lastName
      }
      offerBusiness {
        id
        name
        category
      }
      exchangeType
      tokenType
      rate
      minAmount
      maxAmount
      
      countryCode
      currencyCode
      paymentMethods {
        id
        name
        displayName
        icon
        providerType
        bank {
          id
          name
          country {
            id
            code
            name
            flagEmoji
          }
        }
      }
      terms
      responseTimeMinutes
      status
      userStats {
        totalTrades
        completedTrades
        successRate
        avgResponseTime
        isVerified
        lastSeenOnline
        avgRating
      }
      isFavorite
      createdAt
    }
  }
`;

export const GET_MY_P2P_OFFERS = gql`
  query GetMyP2POffers {
    myP2pOffers {
      id
      exchangeType
      tokenType
      rate
      minAmount
      maxAmount
      
      countryCode
      currencyCode
      paymentMethods {
        id
        name
        displayName
        icon
        providerType
        bank {
          id
          name
          country {
            id
            code
            name
            flagEmoji
          }
        }
      }
      terms
      responseTimeMinutes
      status
      createdAt
      offerType
      offerDisplayName
      offerUser {
        id
        firstName
        lastName
      }
      offerBusiness {
        id
        name
      }
    }
  }
`;

export const GET_MY_P2P_TRADES = gql`
  query GetMyP2PTrades($offset: Int, $limit: Int) {
    myP2pTrades(offset: $offset, limit: $limit) {
      trades {
      id
      internalId
      offer {
        id
        exchangeType
        tokenType
        user {
          id
          username
          firstName
          lastName
        }
        account {
          id
          accountType
          displayName
          business {
            id
            name
            category
          }
        }
        offerUser {
          id
          username
          firstName
          lastName
        }
        offerBusiness {
          id
          name
          category
        }
        userStats {
          totalTrades
          completedTrades
          successRate
          avgResponseTime
          isVerified
          lastSeenOnline
          avgRating
        }
      }
      # NEW: Direct relationship fields
      buyerUser {
        id
        username
        firstName
        lastName
      }
      buyerBusiness {
        id
        name
        category
      }
      sellerUser {
        id
        username
        firstName
        lastName
      }
      sellerBusiness {
        id
        name
        category
      }
      # NEW: Computed helper fields
      buyerType
      sellerType
      buyerDisplayName
      sellerDisplayName
      # OLD: Keep for backward compatibility during transition
      buyer {
        id
        username
        firstName
        lastName
      }
      seller {
        id
        username
        firstName
        lastName
      }
      buyerAccount {
        id
        accountType
        displayName
        business {
          id
          name
          category
        }
      }
      sellerAccount {
        id
        accountType
        displayName
        business {
          id
          name
          category
        }
      }
      cryptoAmount
      fiatAmount
      rateUsed
      paymentMethod {
        id
        name
        displayName
        icon
        isActive
        providerType
        bank {
          id
          name
          country {
            id
            code
            name
            flagEmoji
          }
        }
      }
      status
      expiresAt
      paymentReference
      paymentNotes
      cryptoTransactionHash
      completedAt
      createdAt
      countryCode
      currencyCode
      hasRating
      buyerStats {
        totalTrades
        completedTrades
        successRate
        avgResponseTime
        isVerified
        lastSeenOnline
        avgRating
      }
      sellerStats {
        totalTrades
        completedTrades
        successRate
        avgResponseTime
        isVerified
        lastSeenOnline
        avgRating
      }
      }
      totalCount
      hasMore
      offset
      limit
      activeCount
    }
  }
`;

export const GET_P2P_TRADE = gql`
  query GetP2PTrade($id: ID!) {
    p2pTrade(id: $id) {
      id
      internalId
      offer {
        id
        exchangeType
        tokenType
        countryCode
        currencyCode
        rate
        user {
          id
          username
          firstName
          lastName
        }
        offerUser {
          id
          username
          firstName
          lastName
        }
        offerBusiness {
          id
          name
          category
        }
        userStats {
          totalTrades
          completedTrades
          successRate
          avgResponseTime
          isVerified
          lastSeenOnline
          avgRating
        }
      }
      buyerUser {
        id
        username
        firstName
        lastName
      }
      buyerBusiness {
        id
        name
        category
      }
      sellerUser {
        id
        username
        firstName
        lastName
      }
      sellerBusiness {
        id
        name
        category
      }
      buyerType
      sellerType
      buyerDisplayName
      sellerDisplayName
      cryptoAmount
      fiatAmount
      rateUsed
      paymentMethod {
        id
        name
        displayName
        icon
        isActive
        providerType
        bank {
          id
          name
          country {
            id
            code
            name
            flagEmoji
          }
        }
      }
      status
      expiresAt
      paymentReference
      paymentNotes
      cryptoTransactionHash
      completedAt
      createdAt
      countryCode
      currencyCode
      confirmations {
        id
        confirmationType
        confirmerType
        confirmerDisplayName
        reference
        notes
        proofImageUrl
        createdAt
      }
      buyerStats {
        totalTrades
        completedTrades
        successRate
        avgResponseTime
        isVerified
        lastSeenOnline
        avgRating
      }
      sellerStats {
        totalTrades
        completedTrades
        successRate
        avgResponseTime
        isVerified
        lastSeenOnline
        avgRating
      }
      escrow {
        id
        escrowAmount
        tokenType
        isEscrowed
        isReleased
        escrowTransactionHash
        releaseTransactionHash
        escrowedAt
        releasedAt
      }
      dispute {
        id
        status
        openedAt
        evidenceUrls
        evidences {
          id
          url
          contentType
          sizeBytes
          uploadedAt
        }
      }
      evidenceCount
      hasEvidence
      hasRating
    }
  }
`;

// Check on-chain box existence for P2P trade (escrow sanity)
export const GET_P2P_ESCROW_BOX_EXISTS = gql`
  query GetP2PEscrowBoxExists($tradeId: String!) {
    p2pTradeBoxExists(tradeId: $tradeId)
  }
`;

export const GET_P2P_TRADE_MESSAGES = gql`
  query GetP2PTradeMessages($tradeId: ID!) {
    p2pTradeMessages(tradeId: $tradeId) {
      id
      sender {
        id
        username
        firstName
        lastName
      }
      messageType
      content
      attachmentUrl
      attachmentType
      isRead
      readAt
      createdAt
    }
  }
`;

export const GET_P2P_PAYMENT_METHODS = gql`
  query GetP2PPaymentMethods($countryCode: String) {
    p2pPaymentMethods(countryCode: $countryCode) {
      id
      name
      displayName
      providerType
      icon
      requiresPhone
      requiresEmail
      requiresAccountNumber
      isActive
      bank {
        id
        name
        country {
          id
          code
          name
          flagEmoji
          requiresIdentification
          identificationName
          identificationFormat
        }
      }
      country {
        id
        code
        name
        flagEmoji
        requiresIdentification
        identificationName
        identificationFormat
      }
    }
  }
`;

export const GET_RAMP_PAYMENT_METHODS = gql`
  query GetRampPaymentMethods($countryCode: String, $direction: String) {
    rampPaymentMethods(countryCode: $countryCode, direction: $direction) {
      id
      code
      countryCode
      displayName
      providerType
      description
      icon
      isActive
      displayOrder
      requiresPhone
      requiresEmail
      requiresAccountNumber
      requiresIdentification
      supportsOnRamp
      supportsOffRamp
      fieldSchema
      bank {
        id
        name
        shortName
        code
        country {
          id
          code
          name
          flagEmoji
          requiresIdentification
          identificationName
          identificationFormat
        }
      }
      country {
        id
        code
        name
        flagEmoji
        requiresIdentification
        identificationName
        identificationFormat
      }
    }
  }
`;

// Optional capability: keep separate so older servers can still return methods.
export const GET_RAMP_TEST_IDENTITY = gql`
  query GetRampTestIdentity($countryCode: String) {
    rampAvailability(countryCode: $countryCode) {
      countryCode
      hasTestIdentity
    }
  }
`;

export const GET_RAMP_AVAILABILITY = gql`
  query GetRampAvailability($countryCode: String) {
    rampAvailability(countryCode: $countryCode) {
      countryCode
      countryName
      fiatCurrency
      onRampEnabled
      offRampEnabled
      tokenSymbol
      networkSymbol
      networkDisplay
      assetNote
      quoteDisclaimer
      onRampMethods {
        paymentMethodId
        code
        displayName
        description
        providerType
        icon
        requiresPhone
        requiresEmail
        requiresAccountNumber
        requiresIdentification
        supportsOnRamp
        supportsOffRamp
        fiatCurrency
        onRampMinAmount
        onRampMaxAmount
        offRampMinAmount
        offRampMaxAmount
      }
      offRampMethods {
        paymentMethodId
        code
        displayName
        description
        providerType
        icon
        requiresPhone
        requiresEmail
        requiresAccountNumber
        requiresIdentification
        supportsOnRamp
        supportsOffRamp
        fiatCurrency
        onRampMinAmount
        onRampMaxAmount
        offRampMinAmount
        offRampMaxAmount
      }
    }
  }
`;

// BSC (savings chain) address registration — best-effort after sign-in;
// tolerated to fail against servers that predate the cUSD+ deploy.
export const UPDATE_ACCOUNT_BSC_ADDRESS = gql`
  mutation UpdateAccountBscAddress($bscAddress: String!) {
    updateAccountBscAddress(bscAddress: $bscAddress) {
      success
      error
    }
  }
`;

export const GET_RAMP_QUOTE = gql`
  query GetRampQuote(
    $direction: String!
    $amount: String!
    $countryCode: String
    $fiatCurrency: String
    $paymentMethodCode: String
    $destination: String
  ) {
    rampQuote(
      direction: $direction
      amount: $amount
      countryCode: $countryCode
      fiatCurrency: $fiatCurrency
      paymentMethodCode: $paymentMethodCode
      destination: $destination
    ) {
      direction
      countryCode
      fiatCurrency
      amountIn
      amountOut
      exchangeRate
      feeAmount
      feeCurrency
      networkFeeAmount
      networkFeeCurrency
      rateDisplay
      totalChangeDisplay
      tokenSymbol
      networkSymbol
      networkDisplay
      assetNote
      confioFeeAmount
      confioFeeBps
      grossCryptoAmount
      netCryptoAmount
    }
  }
`;

export const GET_RAMP_ORDER_STATUS = gql`
  query GetRampOrderStatus($orderId: String!, $countryCode: String) {
    rampOrderStatus(orderId: $orderId, countryCode: $countryCode) {
      success
      error
      orderId
      status
      statusDetails
      nextActionUrl
      paymentDetails
    }
  }
`;

export const GET_PENDING_RAMP_TRANSACTION = gql`
  query GetPendingRampTransaction($provider: String!, $direction: String) {
    pendingRampTransaction(provider: $provider, direction: $direction) {
      internalId
      provider
      direction
      status
      providerOrderId
      externalId
      countryCode
      createdAt
    }
  }
`;

// P2P Exchange Mutations
export const CREATE_P2P_OFFER = gql`
  mutation CreateP2POffer($input: CreateP2POfferInput!) {
    createP2pOffer(input: $input) {
      offer {
        id
        exchangeType
        tokenType
        rate
        minAmount
        maxAmount
        status
        createdAt
      }
      success
      errors
    }
  }
`;

export const UPDATE_P2P_OFFER = gql`
  mutation UpdateP2POffer(
    $offerId: ID!
    $status: String
    $rate: Float
    $minAmount: Float
    $maxAmount: Float
    $paymentMethodIds: [ID]
    $terms: String
  ) {
    updateP2pOffer(
      offerId: $offerId
      status: $status
      rate: $rate
      minAmount: $minAmount
      maxAmount: $maxAmount
      paymentMethodIds: $paymentMethodIds
      terms: $terms
    ) {
      offer {
        id
        exchangeType
        tokenType
        rate
        minAmount
        maxAmount
        status
        terms
        paymentMethods {
          id
          name
          displayName
        }
        createdAt
      }
      success
      errors
    }
  }
`;

export const CREATE_P2P_TRADE = gql`
  mutation CreateP2PTrade($input: CreateP2PTradeInput!) {
    createP2pTrade(input: $input) {
      trade {
        id
        offer {
          id
          exchangeType
          tokenType
          user {
            id
            username
            firstName
            lastName
          }
        }
        buyer {
          id
          username
          firstName
          lastName
        }
        seller {
          id
          username
          firstName
          lastName
        }
        cryptoAmount
        fiatAmount
        rateUsed
        status
        expiresAt
        createdAt
        countryCode
        currencyCode
      }
      success
      errors
    }
  }
`;

export const UPDATE_P2P_TRADE_STATUS = gql`
  mutation UpdateP2PTradeStatus($input: UpdateP2PTradeStatusInput!) {
    updateP2pTradeStatus(input: $input) {
      trade {
        id
        status
        paymentReference
        paymentNotes
        completedAt
      }
      success
      errors
    }
  }
`;

export const CONFIRM_P2P_TRADE_STEP = gql`
  mutation ConfirmP2PTradeStep($input: ConfirmP2PTradeStepInput!) {
    confirmP2pTradeStep(input: $input) {
      confirmation {
        id
        confirmationType
        reference
        notes
        createdAt
      }
      trade {
        id
        status
        escrow {
          id
          escrowAmount
          tokenType
          isEscrowed
          isReleased
          escrowedAt
          releasedAt
        }
      }
      success
      errors
    }
  }
`;

export const SEND_P2P_MESSAGE = gql`
  mutation SendP2PMessage($input: SendP2PMessageInput!) {
    sendP2pMessage(input: $input) {
      message {
        id
        sender {
          id
          username
          firstName
          lastName
        }
        messageType
        content
        attachmentUrl
        attachmentType
        createdAt
      }
      success
      errors
    }
  }
`;

export const RATE_P2P_TRADE = gql`
  mutation RateP2PTrade($input: RateP2PTradeInput!) {
    rateP2pTrade(input: $input) {
      rating {
        id
        trade {
          id
          status
        }
        overallRating
        communicationRating
        speedRating
        reliabilityRating
        comment
        tags
        ratedAt
      }
      trade {
        id
        status
        hasRating
      }
      success
      errors
    }
  }
`;

export const TOGGLE_FAVORITE_TRADER = gql`
  mutation ToggleFavoriteTrader($traderUserId: ID, $traderBusinessId: ID, $note: String) {
    toggleFavoriteTrader(traderUserId: $traderUserId, traderBusinessId: $traderBusinessId, note: $note) {
      success
      isFavorite
      message
    }
  }
`;

// Admin dispute resolution mutations
export const RESOLVE_DISPUTE = gql`
  mutation ResolveDispute($disputeId: ID!, $resolutionType: String!, $resolutionNotes: String, $resolutionAmount: Decimal) {
    resolveDispute(disputeId: $disputeId, resolutionType: $resolutionType, resolutionNotes: $resolutionNotes, resolutionAmount: $resolutionAmount) {
      dispute {
        id
        status
        resolutionType
        resolutionNotes
        resolvedAt
        resolvedBy {
          id
          username
        }
      }
      trade {
        id
        status
        completedAt
      }
      success
      errors
    }
  }
`;

export const ESCALATE_DISPUTE = gql`
  mutation EscalateDispute($disputeId: ID!, $escalationNotes: String) {
    escalateDispute(disputeId: $disputeId, escalationNotes: $escalationNotes) {
      dispute {
        id
        status
        priority
        adminNotes
      }
      success
      errors
    }
  }
`;

export const ADD_DISPUTE_EVIDENCE = gql`
  mutation AddDisputeEvidence($disputeId: ID!, $evidenceType: String!, $content: String!, $evidenceUrls: [String]) {
    addDisputeEvidence(disputeId: $disputeId, evidenceType: $evidenceType, content: $content, evidenceUrls: $evidenceUrls) {
      dispute {
        id
        adminNotes
        evidenceUrls
      }
      success
      errors
    }
  }
`;

// Query to get dispute details for admin
export const GET_DISPUTE_DETAILS = gql`
  query GetDisputeDetails($disputeId: ID!) {
    dispute(id: $disputeId) {
      id
      trade {
        id
        buyerUser {
          id
          username
          firstName
          lastName
        }
        sellerUser {
          id
          username
          firstName
          lastName
        }
        buyerBusiness {
          id
          name
        }
        sellerBusiness {
          id
          name
        }
        cryptoAmount
        fiatAmount
        currencyCode
        status
        createdAt
      }
      initiatorUser {
        id
        username
        firstName
        lastName
      }
      initiatorBusiness {
        id
        name
      }
      reason
      status
      priority
      resolutionType
      resolutionAmount
      resolutionNotes
      adminNotes
      evidenceUrls
      resolvedBy {
        id
        username
      }
      openedAt
      resolvedAt
      lastUpdated
    }
  }
`;

// P2P Exchange Subscriptions
export const TRADE_CHAT_MESSAGE_SUBSCRIPTION = gql`
  subscription TradeChatMessage($tradeId: ID!) {
    tradeChatMessage(tradeId: $tradeId) {
      tradeId
      message {
        id
        sender {
          id
          username
          firstName
          lastName
          type
          businessName
          businessId
        }
        content
        messageType
        createdAt
        isRead
      }
    }
  }
`;

// Exchange Rates Queries
export const GET_CURRENT_EXCHANGE_RATE = gql`
  query GetCurrentExchangeRate($sourceCurrency: String, $targetCurrency: String, $rateType: String) {
    currentExchangeRate(sourceCurrency: $sourceCurrency, targetCurrency: $targetCurrency, rateType: $rateType)
  }
`;

export const GET_EXCHANGE_RATE_WITH_FALLBACK = gql`
  query GetExchangeRateWithFallback($sourceCurrency: String, $targetCurrency: String) {
    exchangeRateWithFallback(sourceCurrency: $sourceCurrency, targetCurrency: $targetCurrency)
  }
`;

export const GET_EXCHANGE_RATES = gql`
  query GetExchangeRates($sourceCurrency: String, $targetCurrency: String, $rateType: String, $limit: Int) {
    exchangeRates(sourceCurrency: $sourceCurrency, targetCurrency: $targetCurrency, rateType: $rateType, limit: $limit) {
      id
      sourceCurrency
      targetCurrency
      rate
      rateType
      source
      fetchedAt
      isActive
    }
  }
`;

export const REFRESH_EXCHANGE_RATES = gql`
  mutation RefreshExchangeRates {
    refreshExchangeRates {
      success
      message
      sources
    }
  }
`;

export const TRADE_STATUS_SUBSCRIPTION = gql`
  subscription TradeStatus($tradeId: ID!) {
    tradeStatusUpdate(tradeId: $tradeId) {
      tradeId
      status
      updatedBy
      trade {
        id
        status
        cryptoAmount
        fiatAmount
        rateUsed
      }
    }
  }
`;

export const TYPING_INDICATOR_SUBSCRIPTION = gql`
  subscription TypingIndicator($tradeId: ID!) {
    typingIndicator(tradeId: $tradeId) {
      tradeId
      userId
      username
      isTyping
    }
  }
`;

// Bank Info Queries
export const GET_COUNTRIES = gql`
  query GetCountries($isActive: Boolean) {
    countries(isActive: $isActive) {
      id
      code
      name
      flagEmoji
      currencyCode
      currencySymbol
      requiresIdentification
      identificationName
      identificationFormat
      accountNumberLength
      supportsPhonePayments
      isActive
      displayOrder
    }
  }
`;

export const GET_BANKS = gql`
  query GetBanks($countryCode: String) {
    banks(countryCode: $countryCode) {
      id
      code
      name
      shortName
      country {
        id
        code
        name
        flagEmoji
      }
      supportsChecking
      supportsSavings
      supportsPayroll
      isActive
      displayOrder
      accountTypeChoices
    }
  }
`;

export const GET_KOYWE_BANK_INFO = gql`
  query GetKoyweBankInfo($countryCode: String!) {
    koyweBankInfo(countryCode: $countryCode) {
      bankCode
      name
      institutionName
    }
  }
`;

export const GET_USER_BANK_ACCOUNTS = gql`
  query GetUserBankAccounts {
    userBankAccounts {
      id
      account {
        id
        accountId
        displayName
        accountType
      }
      paymentMethod {
        id
        name
        displayName
        providerType
        icon
        requiresPhone
        requiresEmail
        requiresAccountNumber
        bank {
          id
          name
          shortName
          country {
            id
            code
            name
            flagEmoji
            requiresIdentification
            identificationName
          }
        }
        country {
          id
          code
          name
          flagEmoji
          requiresIdentification
          identificationName
        }
      }
      rampPaymentMethod {
        id
        code
        countryCode
        displayName
        providerType
        icon
        requiresPhone
        requiresEmail
        requiresAccountNumber
        requiresIdentification
        supportsOnRamp
        supportsOffRamp
        fieldSchema
        bank {
          id
          name
          shortName
          code
          country {
            id
            code
            name
            flagEmoji
            requiresIdentification
            identificationName
          }
        }
        country {
          id
          code
          name
          flagEmoji
          requiresIdentification
          identificationName
        }
      }
      country {
        id
        code
        name
        flagEmoji
        requiresIdentification
        identificationName
      }
      bank {
        id
        name
        shortName
      }
      accountHolderName
      accountNumber
      maskedAccountNumber
      accountType
      identificationNumber
      phoneNumber
      email
      username
      providerMetadata
      isDefault
      isPublic
      isVerified
      verifiedAt
      fullBankName
      summaryText
      requiresIdentification
      identificationLabel
      paymentDetails
      createdAt
      updatedAt
    }
  }
`;

export const GET_BANK_INFO = gql`
  query GetBankInfo($id: ID!) {
    bankInfo(id: $id) {
      id
      paymentMethod {
        id
        name
        displayName
        providerType
        icon
        requiresPhone
        requiresEmail
        requiresAccountNumber
        bank {
          id
          name
          shortName
          country {
            id
            code
            name
            flagEmoji
            requiresIdentification
            identificationName
            identificationFormat
          }
        }
      }
      rampPaymentMethod {
        id
        code
        countryCode
        displayName
        providerType
        icon
        requiresPhone
        requiresEmail
        requiresAccountNumber
        requiresIdentification
        supportsOnRamp
        supportsOffRamp
        fieldSchema
        bank {
          id
          name
          shortName
          code
          country {
            id
            code
            name
            flagEmoji
            requiresIdentification
            identificationName
            identificationFormat
          }
        }
        country {
          id
          code
          name
          flagEmoji
          requiresIdentification
          identificationName
          identificationFormat
        }
      }
      account {
        id
        accountId
        displayName
        accountType
      }
      country {
        id
        code
        name
        flagEmoji
        requiresIdentification
        identificationName
        identificationFormat
      }
      bank {
        id
        name
        shortName
      }
      accountHolderName
      accountNumber
      maskedAccountNumber
      accountType
      identificationNumber
      phoneNumber
      email
      username
      providerMetadata
      isDefault
      isPublic
      isVerified
      verifiedAt
      fullBankName
      summaryText
      requiresIdentification
      identificationLabel
      paymentDetails
      createdAt
      updatedAt
    }
  }
`;

// Bank Info Mutations
export const CREATE_BANK_INFO = gql`
  mutation CreateBankInfo(
    $paymentMethodId: ID
    $rampPaymentMethodId: ID
    $accountHolderName: String!
    $accountNumber: String
    $phoneNumber: String
    $email: String
    $username: String
    $accountType: String
    $identificationNumber: String
    $providerMetadata: JSONString
    $isDefault: Boolean
  ) {
    createBankInfo(
      paymentMethodId: $paymentMethodId
      rampPaymentMethodId: $rampPaymentMethodId
      accountHolderName: $accountHolderName
      accountNumber: $accountNumber
      phoneNumber: $phoneNumber
      email: $email
      username: $username
      accountType: $accountType
      identificationNumber: $identificationNumber
      providerMetadata: $providerMetadata
      isDefault: $isDefault
    ) {
      success
      error
      bankInfo {
        id
        rampPaymentMethod {
          id
          code
          countryCode
          displayName
          providerType
          icon
          requiresPhone
          requiresEmail
          requiresAccountNumber
          requiresIdentification
          supportsOnRamp
          supportsOffRamp
          fieldSchema
        }
        accountHolderName
        accountNumber
        phoneNumber
        email
        username
        providerMetadata
        accountType
        identificationNumber
        isDefault
        bank {
          id
          name
          country {
            id
            code
            name
            flagEmoji
            requiresIdentification
            identificationName
          }
        }
        country {
          id
          code
          name
          flagEmoji
          requiresIdentification
          identificationName
        }
      }
    }
  }
`;

export const UPDATE_BANK_INFO = gql`
  mutation UpdateBankInfo(
    $bankInfoId: ID!
    $paymentMethodId: ID
    $rampPaymentMethodId: ID
    $accountHolderName: String!
    $accountNumber: String
    $phoneNumber: String
    $email: String
    $username: String
    $accountType: String
    $identificationNumber: String
    $providerMetadata: JSONString
    $isDefault: Boolean
  ) {
    updateBankInfo(
      bankInfoId: $bankInfoId
      paymentMethodId: $paymentMethodId
      rampPaymentMethodId: $rampPaymentMethodId
      accountHolderName: $accountHolderName
      accountNumber: $accountNumber
      phoneNumber: $phoneNumber
      email: $email
      username: $username
      accountType: $accountType
      identificationNumber: $identificationNumber
      providerMetadata: $providerMetadata
      isDefault: $isDefault
    ) {
      success
      error
      bankInfo {
        id
        rampPaymentMethod {
          id
          code
          countryCode
          displayName
          providerType
          icon
          requiresPhone
          requiresEmail
          requiresAccountNumber
          requiresIdentification
          supportsOnRamp
          supportsOffRamp
          fieldSchema
        }
        accountHolderName
        accountNumber
        phoneNumber
        email
        username
        providerMetadata
        accountType
        identificationNumber
        isDefault
        paymentMethod {
          id
          displayName
          providerType
          icon
          requiresPhone
          requiresEmail
          requiresAccountNumber
          bank {
            id
            name
            country {
              id
              code
              name
              flagEmoji
              requiresIdentification
              identificationName
            }
          }
        }
      }
    }
  }
`;

export const DELETE_BANK_INFO = gql`
  mutation DeleteBankInfo($bankInfoId: ID!) {
    deleteBankInfo(bankInfoId: $bankInfoId) {
      success
      error
    }
  }
`;

export const SET_DEFAULT_BANK_INFO = gql`
  mutation SetDefaultBankInfo($bankInfoId: ID!) {
    setDefaultBankInfo(bankInfoId: $bankInfoId) {
      success
      error
      bankInfo {
        id
        isDefault
        summaryText
      }
    }
  }
`;

// NEW: Unified transactions query using database view
export const GET_UNIFIED_TRANSACTIONS = gql`
  query GetUnifiedTransactions($accountType: String!, $accountIndex: Int!, $limit: Int, $offset: Int, $tokenTypes: [String]) {
    unifiedTransactions(accountType: $accountType, accountIndex: $accountIndex, limit: $limit, offset: $offset, tokenTypes: $tokenTypes) {
      id
      transactionType
      createdAt
      updatedAt
      amount
      tokenType
      status
      transactionHash
      errorMessage
      
      # Computed fields from user perspective
      direction
      displayAmount
      # feeAmount is what the recipient did NOT receive; netAmount is what
      # they did. Read these instead of computing a rate client-side — see
      # docs/ledger-amounts.md.
      feeAmount
      feeBps
      netAmount
      displayCounterparty
      displayDescription
      
      # Original transaction data
      senderStatusTier
      senderIsReferralVerified
      counterpartyStatusTier
      counterpartyIsReferralVerified
      senderUser {
        id
        username
        firstName
        lastName
        phoneKey
      }
      senderBusiness {
        id
        name
        category
      }
      senderType
      senderDisplayName
      senderPhone
      senderAddress

      counterpartyUser {
        id
        username
        firstName
        lastName
        phoneKey
      }
      counterpartyBusiness {
        id
        name
        category
      }
      counterpartyType
      counterpartyDisplayName
      counterpartyPhone
      counterpartyAddress
      
      description
      invoiceId
      # Unified Internal ID (32-char UUID) for QR Verification
      internalId
      idempotencyKey
      
      # Invitation fields
      isInvitation
      invitationClaimed
      invitationReverted
      invitationExpiresAt
      
      # Conversion-specific fields
      conversionType
      fromAmount
      toAmount
      fromToken
      toToken
      
      # P2P Trade ID for navigation
      p2pTradeId
      rampDirection
      localTransferId
      localTransferPendingAmount
      rampProvider
    }
  }
`;

// Notifications queries
export const GET_NOTIFICATIONS = gql`
  query GetNotifications($first: Int, $after: String, $notificationType: NotificationTypeEnum, $isRead: Boolean, $deskFilter: String) {
    notifications(first: $first, after: $after, notificationType: $notificationType, isRead: $isRead, deskFilter: $deskFilter) {
      pageInfo {
        hasNextPage
        endCursor
      }
      totalCount
      unreadCount
      edges {
        node {
          id
          notificationType
          title
          message
          isRead
          createdAt
          data
          relatedObjectType
          relatedObjectId
          actionUrl
          isBroadcast
          broadcastTarget
          account {
            id
            accountType
          }
          business {
            id
            name
          }
          # Minimal related payment data for richer fallback display
          relatedPaymentTransaction {
            id
            internalId
            amount
            tokenType
            status
            transactionHash
            createdAt
            payerAddress
            merchantAddress
            description
            merchantBusiness {
              id
              name
              address
            }
          }
          # Optional: Fetch fresh related data if needed
          # Uncomment these fields if you want to fetch fresh data instead of using cached data
          # relatedSendTransaction {
          #   id
          #   amount
          #   tokenType
          #   status
          #   senderDisplayName
          #   recipientDisplayName
          #   createdAt
          # }
          # relatedP2pTrade {
          #   id
          #   cryptoAmount
          #   fiatAmount
          #   status
          # }
        }
      }
    }
  }
`;

export const GET_NOTIFICATION_PREFERENCES = gql`
  query GetNotificationPreferences {
    notificationPreferences {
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
`;

export const GET_UNREAD_NOTIFICATION_COUNT = gql`
  query GetUnreadNotificationCount($contextKey: String) {
    unreadNotificationCount(contextKey: $contextKey)
  }
`;

export const GET_MESSAGE_INBOX = gql`
  query GetMessageInbox($contextKey: String) {
    messageInbox(contextKey: $contextKey) {
      totalUnreadCount
      channels {
        id
        name
        subtitle
        preview
        time
        unreadCount
        isMuted
        messages {
          id
          type
          isPinned
          occurredAt
          tag
          title
          body
          text
          time
          link
          platforms
          platformLinks {
            platform
            url
          }
          imageUrl
          poll { id question closed totalVotes viewerOptionId options { id label count } }
          reactionSummary {
            emoji
            count
          }
          viewerReaction
          canReact
          senderType
          senderName
        }
      }
    }
  }
`;

export const GET_MESSAGE_CHANNEL_THREAD = gql`
  query GetMessageChannelThread($channelId: String!, $offset: Int, $limit: Int, $contextKey: String) {
    messageChannelThread(channelId: $channelId, offset: $offset, limit: $limit, contextKey: $contextKey) {
      hasMore
      channel {
        id
        name
        subtitle
        preview
        time
        unreadCount
        isMuted
        messages {
          id
          type
          isPinned
          occurredAt
          tag
          title
          body
          text
          time
          link
          platforms
          platformLinks {
            platform
            url
          }
          imageUrl
          poll { id question closed totalVotes viewerOptionId options { id label count } }
          reactionSummary {
            emoji
            count
          }
          viewerReaction
          canReact
          senderType
          senderName
        }
      }
    }
  }
`;

export const GET_MESSAGE_INBOX_UNREAD_COUNT = gql`
  query GetMessageInboxUnreadCount($contextKey: String) {
    messageInboxUnreadCount(contextKey: $contextKey)
  }
`;

export const GET_DISCOVER_FEED = gql`
  query GetDiscoverFeed($offset: Int, $limit: Int) {
    discoverFeed(offset: $offset, limit: $limit) {
      items {
        id
        type
        tag
        tagColor
        title
        body
        time
        thumbnail
        platformLinks {
          platform
          url
        }
        imageUrl
        poll { id question closed totalVotes viewerOptionId options { id label count } }
        reactionSummary {
          emoji
          count
        }
        viewerReaction
        canReact
      }
      hasMore
    }
  }
`;

// Source-sectioned Descubrir. Kept apart from GET_DISCOVER_FEED until every
// server has `section`/`sourceName`/`isOfficial`: one unknown field fails the
// whole query, so the screen falls back to the legacy query on error.
// Byline fields (channel avatar, publish date) on top of the sectioned feed.
// Its own document so a server without them falls back to the sectioned one.
export const GET_DISCOVER_FEED_CARDS = gql`
  query GetDiscoverFeedCards($offset: Int, $limit: Int, $section: String) {
    discoverFeed(offset: $offset, limit: $limit, section: $section) {
      items {
        id
        type
        tag
        tagColor
        title
        body
        time
        thumbnail
        platformLinks {
          platform
          url
        }
        imageUrl
        poll { id question closed totalVotes viewerOptionId options { id label count } }
        reactionSummary {
          emoji
          count
        }
        viewerReaction
        canReact
        sourceName
        sourceSection
        isOfficial
        sourceAvatarUrl
        sourceAvatarEmoji
        publishedAt
      }
      hasMore
    }
  }
`;

export const GET_DISCOVER_FEED_SECTIONED = gql`
  query GetDiscoverFeedSectioned($offset: Int, $limit: Int, $section: String) {
    discoverFeed(offset: $offset, limit: $limit, section: $section) {
      items {
        id
        type
        tag
        tagColor
        title
        body
        time
        thumbnail
        platformLinks {
          platform
          url
        }
        imageUrl
        poll { id question closed totalVotes viewerOptionId options { id label count } }
        reactionSummary {
          emoji
          count
        }
        viewerReaction
        canReact
        sourceName
        sourceSection
        isOfficial
      }
      hasMore
    }
  }
`;

// Its own document: an older server without these fields fails only the
// source line, never the post itself.
export const GET_DISCOVER_POST_BYLINE = gql`
  query GetDiscoverPostByline($contentItemId: ID!) {
    discoverPost(contentItemId: $contentItemId) {
      id
      sourceName
      isOfficial
      sourceAvatarUrl
      sourceAvatarEmoji
      publishedAt
    }
  }
`;

export const GET_DISCOVER_POST_SOURCE = gql`
  query GetDiscoverPostSource($contentItemId: ID!) {
    discoverPost(contentItemId: $contentItemId) {
      id
      sourceName
      isOfficial
    }
  }
`;

export const GET_DISCOVER_POST = gql`
  query GetDiscoverPost($contentItemId: ID!) {
    discoverPost(contentItemId: $contentItemId) {
      id
      type
      tag
      tagColor
      title
      body
      time
      thumbnail
      platformLinks {
        platform
        url
      }
      imageUrl
      blocks
      poll { id question closed totalVotes viewerOptionId options { id label count } }
      reactionSummary {
        emoji
        count
      }
      viewerReaction
      canReact
    }
  }
`;

export const GET_SEND_TRANSACTION_BY_ID = gql`
  query GetSendTransactionById($id: ID!) {
    sendTransaction(id: $id) {
      id
      senderUser {
        id
        username
        firstName
        lastName
        phoneKey
        statusTier
        isReferralVerified
      }
      recipientUser {
        id
        username
        firstName
        lastName
        phoneKey
        statusTier
        isReferralVerified
      }
      senderBusiness {
        id
        name
      }
      recipientBusiness {
        id
        name
      }
      linkPublicRef
      senderDisplayName
      recipientDisplayName
      senderPhone
      recipientPhone
      senderAddress
      recipientAddress
      amount
      feeAmount
      feeBps
      netAmount
      toToken
      tokenType
      memo
      status
      transactionHash
      createdAt
      idempotencyKey
      isInvitation
      invitationClaimed
      invitationReverted
      invitationExpiresAt
      internalId
    }
  }
`;


export const GET_PAYMENT_TRANSACTION_BY_ID = gql`
  query GetPaymentTransactionById($id: ID!) {
    paymentTransaction(id: $id) {
      id
      internalId
      payerUser {
        id
        username
        firstName
        lastName
        statusTier
        isReferralVerified
      }
      merchantAccountUser {
        id
        username
        firstName
        lastName
        statusTier
        isReferralVerified
      }
      payerBusiness {
        id
        name
        category
      }
      merchantBusiness {
        id
        name
        category
      }
      payerType
      merchantType
      payerDisplayName
      merchantDisplayName
      payerPhone
      payerAddress
      merchantAddress
      amount
      tokenType
      description
      status
      transactionHash
      createdAt
      updatedAt
      invoice {
        id

        description
      }
    }
  }
`;

// NEW: JWT-context-aware transactions query
export const GET_CURRENT_ACCOUNT_TRANSACTIONS = gql`
  query GetCurrentAccountTransactions($limit: Int, $offset: Int, $tokenTypes: [String], $transactionTypes: [String]) {
    currentAccountTransactions(limit: $limit, offset: $offset, tokenTypes: $tokenTypes, transactionTypes: $transactionTypes) {
      id
      transactionType
      createdAt
      updatedAt
      amount
      tokenType
      status
      transactionHash
      errorMessage
      
      # Computed fields from user perspective
      direction
      displayAmount
      # feeAmount is what the recipient did NOT receive; netAmount is what
      # they did. Read these instead of computing a rate client-side — see
      # docs/ledger-amounts.md.
      feeAmount
      feeBps
      netAmount
      displayCounterparty
      displayDescription
      rampDirection
      localTransferId
      localTransferPendingAmount
      rampProvider
      rampFiatAmount
      rampFiatCurrency
      rampStatus
      
      # Original transaction data
      senderStatusTier
      senderIsReferralVerified
      counterpartyStatusTier
      counterpartyIsReferralVerified
      senderUser {
        id
        username
        firstName
        lastName
        phoneKey
      }
      senderBusiness {
        id
        name
        category
      }
      senderType
      senderDisplayName
      senderPhone
      senderAddress

      counterpartyUser {
        id
        username
        firstName
        lastName
        phoneKey
      }
      counterpartyBusiness {
        id
        name
        category
      }
      counterpartyType
      counterpartyDisplayName
      counterpartyPhone
      counterpartyAddress
      
      description
      invoiceId
      internalId
      idempotencyKey
      
      # Invitation fields
      isInvitation
      invitationClaimed
      invitationReverted
      invitationExpiresAt
      
      # Conversion-specific fields
      conversionType
      fromAmount
      toAmount
      fromToken
      toToken
      
      # P2P Trade ID for navigation
      p2pTradeId
    }
  }
`;

export const GET_PENDING_AUTO_SWAP = gql`
  query GetPendingAutoSwap($accountId: ID) {
    pendingAutoSwap(accountId: $accountId) {
      id
      assetType
      amountMicro
      amountDecimal
      status
      errorMessage
      sourceAddress
      sourceTxHash
      createdAt
      updatedAt
    }
  }
`;

// Unified transactions with a specific friend
export const GET_UNIFIED_TRANSACTIONS_WITH_FRIEND = gql`
  query GetUnifiedTransactionsWithFriend($friendUserId: ID, $friendPhone: String, $limit: Int, $offset: Int) {
    unifiedTransactionsWithFriend(friendUserId: $friendUserId, friendPhone: $friendPhone, limit: $limit, offset: $offset) {
      id
      transactionType
      createdAt
      updatedAt
      amount
      tokenType
      status
      transactionHash
      errorMessage
      
      # Computed fields from user perspective
      direction
      displayAmount
      # feeAmount is what the recipient did NOT receive; netAmount is what
      # they did. Read these instead of computing a rate client-side — see
      # docs/ledger-amounts.md.
      feeAmount
      feeBps
      netAmount
      displayCounterparty
      displayDescription
      
      # Original transaction data
      senderStatusTier
      senderIsReferralVerified
      counterpartyStatusTier
      counterpartyIsReferralVerified
      senderUser {
        id
        username
        firstName
        lastName
        phoneKey
      }
      senderBusiness {
        id
        name
        category
      }
      senderType
      senderDisplayName
      senderPhone
      senderAddress

      counterpartyUser {
        id
        username
        firstName
        lastName
        phoneKey
      }
      counterpartyBusiness {
        id
        name
        category
      }
      counterpartyType
      counterpartyDisplayName
      counterpartyPhone
      counterpartyAddress
      
      description
      invoiceId
      internalId
      idempotencyKey
      
      # Invitation fields
      isInvitation
      invitationClaimed
      invitationReverted
      invitationExpiresAt
      
      # Conversion-specific fields
      conversionType
      fromAmount
      toAmount
      fromToken
      toToken
      
      # P2P Trade ID for navigation
      p2pTradeId
    }
  }
`;



// User Query by ID
export const GET_USER_BY_ID = gql`
  query GetUserById($id: ID!) {
    user(id: $id) {
      id
      username
      firstName
      lastName
      phoneNumber
      phoneCountry
      accounts {
        id
        accountType
        accountIndex
        displayName
      }
    }
  }
`;

export const SWITCH_ACCOUNT_TOKEN = gql`
  mutation SwitchAccountToken($accountType: String!, $accountIndex: Int!, $businessId: ID) {
    switchAccountToken(accountType: $accountType, accountIndex: $accountIndex, businessId: $businessId) {
      token
      payload
    }
  }
`;

// Employee queries
export const GET_MY_EMPLOYER_BUSINESSES = gql`
  query GetMyEmployerBusinesses {
    myEmployerBusinesses {
      business {
        id
        name
        category
        description
      }
      employeeRecord {
        id
        role
        isActive
        hiredAt
        shiftStartTime
        shiftEndTime
        dailyTransactionLimit
      }
      role
      permissions
    }
  }
`;

export const GET_BUSINESS_EMPLOYEES = gql`
  query GetBusinessEmployees($businessId: ID!, $includeInactive: Boolean) {
    businessEmployees(businessId: $businessId, includeInactive: $includeInactive) {
      id
      user {
        id
        username
        firstName
        lastName
        phoneNumber
      }
      role
      isActive
      permissions
      effectivePermissions
      isWithinShift
      hiredAt
      shiftStartTime
      shiftEndTime
      dailyTransactionLimit
      notes
    }
  }
`;

export const UPDATE_BUSINESS_EMPLOYEE = gql`
  mutation UpdateBusinessEmployee($input: UpdateBusinessEmployeeInput!) {
    updateBusinessEmployee(input: $input) {
      employee {
        id
        role
        isActive
        permissions
        shiftStartTime
        shiftEndTime
        dailyTransactionLimit
      }
      success
      errors
    }
  }
`;

export const REMOVE_BUSINESS_EMPLOYEE = gql`
  mutation RemoveBusinessEmployee($input: RemoveBusinessEmployeeInput!) {
    removeBusinessEmployee(input: $input) {
      success
      errors
    }
  }
`;

// JWT-context-aware queries for current business (no businessId parameter needed)
export const GET_CURRENT_BUSINESS_EMPLOYEES = gql`
  query GetCurrentBusinessEmployees($includeInactive: Boolean, $first: Int, $after: String) {
    currentBusinessEmployees(includeInactive: $includeInactive, first: $first, after: $after) {
      id
      user {
        id
        username
        firstName
        lastName
        phoneNumber
        phoneCountry
        # id + accountType only. PayrollSetupWizard needs them to create payroll
        # recipients; nothing reads an employee's on-chain address any more.
        # Delegate reconciliation goes through payrollRailStatus, which resolves
        # addresses SERVER-side and returns delegateEmployeeIds — the only way
        # it can work on BSC, where the allowlist holds EVM addresses the client
        # never receives.
        #
        # Seven screens consume this query. All seven were checked before this
        # field was removed; an earlier attempt trimmed it on one consumer's
        # evidence and broke delegate matching.
        accounts {
          id
          accountType
          accountIndex
        }
      }
      role
      isActive
      permissions
      effectivePermissions
      isWithinShift
      hiredAt
      shiftStartTime
      shiftEndTime
      dailyTransactionLimit
      notes
    }
  }
`;

export const GET_CURRENT_BUSINESS_INVITATIONS = gql`
  query GetCurrentBusinessInvitations($status: String) {
    currentBusinessInvitations(status: $status) {
      id
      business {
        id
        name
      }
      invitedBy {
        id
        firstName
        lastName
        username
      }
      role
      status
      employeeName
      displayInvitee
      employeeUsername
      employeePhone
      employeePhoneCountry
      createdAt
      expiresAt
      invitationCode
    }
  }
`;

export const INVITE_EMPLOYEE = gql`
  mutation InviteEmployee($input: InviteEmployeeInput!) {
    inviteEmployee(input: $input) {
      success
      errors
      invitation {
        id
        invitationCode
        expiresAt
      }
    }
  }
`;

export const CANCEL_INVITATION = gql`
  mutation CancelInvitation($invitationId: ID!) {
    cancelInvitation(invitationId: $invitationId) {
      success
      errors
    }
  }
`;

// Achievement System Queries
export const GET_ACHIEVEMENT_TYPES = gql`
  query GetAchievementTypes($category: String) {
    achievementTypes(category: $category) {
      id
      slug
      name
      description
      category
      iconEmoji
      color
      confioReward
      isRepeatable
      requiresManualReview
      isActive
      displayOrder
      rewardDisplay
      createdAt
      updatedAt
    }
  }
`;

export const GET_USER_ACHIEVEMENTS = gql`
  query GetUserAchievements($status: String) {
    userAchievements(status: $status) {
      id
      user {
        id
        username
        firstName
        lastName
      }
      achievementType {
        id
        slug
        name
        description
        category
        iconEmoji
        color
        confioReward
        rewardDisplay
      }
      status
      earnedAt
      claimedAt
      progressData
      earnedValue
      createdAt
      updatedAt
    }
  }
`;

export const GET_ACHIEVEMENT_LEADERBOARD = gql`
  query GetAchievementLeaderboard($achievementSlug: String) {
    achievementLeaderboard(achievementSlug: $achievementSlug) {
      id
      user {
        id
        username
        firstName
        lastName
      }
      achievementType {
        id
        slug
        name
        description
        iconEmoji
        color
      }
      status
      earnedAt
      earnedValue
    }
  }
`;

export const GET_INFLUENCER_STATS = gql`
  query GetInfluencerStats($referrerIdentifier: String!) {
    influencerStats(referrerIdentifier: $referrerIdentifier) {
      totalReferrals
      activeReferrals
      convertedReferrals
      totalVolume
      totalConfioEarned
      isAmbassadorEligible
    }
  }
`;

export const GET_MY_INFLUENCER_STATS = gql`
  query GetMyInfluencerStats {
    myInfluencerStats {
      totalReferrals
      activeReferrals
      convertedReferrals
      totalVolume
      totalConfioEarned
      isAmbassadorEligible
    }
  }
`;

export const GET_MY_CONFIO_BALANCE = gql`
  query GetMyConfioBalance {
    myConfioBalance {
      id
      totalEarned
      totalLocked
      totalUnlocked
      totalSpent
      nextUnlockDate
      nextUnlockAmount
      createdAt
      updatedAt
    }
  }
`;

export const GET_MY_CONFIO_TRANSACTIONS = gql`
  query GetMyConfioTransactions($limit: Int, $offset: Int) {
    myConfioTransactions(limit: $limit, offset: $offset) {
      id
      internalId
      transactionType
      amount
      balanceAfter
      description
      createdAt
    }
  }
`;

export const GET_MY_REFERRAL_REWARDS = gql`
  query GetMyReferralRewards($status: String) {
    myReferralRewards(status: $status) {
      id
      trigger
      actorRole
      rewardStatus
      refereeConfio
      referrerConfio
      claimableConfio
      occurredAt
      rewardTxId
      metadata
      referral {
        id
        rewardClaimedAt
        referredUser {
          id
          username
          phoneKey
          firstName
          lastName
        }
      }
    }
  }
`;

// $CONFIO split by WHEN each pot becomes movable. Its own query, like
// GET_REWARDS_CLAIMS_UNLOCKED and for the same reason: myBalances backs every
// balance surface, so this must be able to fail without taking Home with it.
// pendingBonuses is NOT part of any balance — it is CONFIO the user has not
// earned yet, shown only where we talk about what's still in play.
export const GET_MY_CONFIO_BREAKDOWN = gql`
  query GetMyConfioBreakdown {
    myConfioBreakdown {
      available
      presaleLocked
      earnedBonuses
      pendingBonuses
    }
  }
`;

// Whether earned $CONFIO can leave the DB yet (server mirror of the reward
// vault's one-way unlockClaims). A reward's 'eligible' status means EARNED,
// never claimable — this flag is the only thing that says a claim is possible.
// Its OWN query on purpose: against a server that predates the field, one
// unknown field would fail the whole document, and the referral ledger must
// still render. Treat any failure as locked.
export const GET_REWARDS_CLAIMS_UNLOCKED = gql`
  query GetRewardsClaimsUnlocked {
    rewardsClaimsUnlocked
  }
`;

export const GET_MY_REFERRALS = gql`
  query GetMyReferrals($status: String, $first: Int, $offset: Int) {
    myReferrals(status: $status, first: $first, offset: $offset) {
      id
      referredUser {
        id
        username
        phoneKey
        firstName
        lastName
      }
      referrerUser {
        id
        username
        phoneKey
        firstName
        lastName
      }
      referrerIdentifier
      status
      firstTransactionAt
      rewardRefereeConfio
      rewardReferrerConfio
      refereeRewardStatus
      referrerRewardStatus
      viewerRewardEventId
      rewardClaimedAt
      createdAt
    }
  }
`;

export const GET_USER_INFLUENCER_REFERRALS = gql`
  query GetUserInfluencerReferrals {
    userInfluencerReferrals {
      id
      referredUser {
        id
        username
        firstName
        lastName
      }
      referrerIdentifier
      influencerUser {
        id
        username
        firstName
        lastName
      }
      status
      firstTransactionAt
      totalTransactionVolume
      referrerConfioAwarded
      refereeConfioAwarded
      rewardClaimedAt
      attributionData
      createdAt
      updatedAt
    }
  }
`;

export const GET_USER_TIKTOK_SHARES = gql`
  query GetUserTikTokShares($status: String) {
    userTiktokShares(status: $status) {
      id
      user {
        id
        username
        firstName
        lastName
      }
      achievement {
        id
        achievementType {
          id
          name
          iconEmoji
        }
        status
      }
      tiktokUrl
      tiktokUsername
      hashtagsUsed
      shareType
      status
      viewCount
      likeCount
      shareCount
      baseConfioReward
      viewBonusConfio
      totalConfioAwarded
      verifiedBy {
        id
        username
      }
      verifiedAt
      verificationNotes
      hasRequiredHashtags
      performanceTier
      createdAt
      updatedAt
    }
  }
`;

// Achievement System Mutations
export const CLAIM_ACHIEVEMENT_REWARD = gql`
  mutation ClaimAchievementReward($achievementId: ID!) {
    claimAchievementReward(achievementId: $achievementId) {
      success
      error
      achievement {
        id
        status
        claimedAt
      }
      confioAwarded
    }
  }
`;

export const CREATE_INFLUENCER_REFERRAL = gql`
  mutation CreateInfluencerReferral($referrerIdentifier: String!, $attributionData: JSONString) {
    createInfluencerReferral(referrerIdentifier: $referrerIdentifier, attributionData: $attributionData) {
      success
      error
      referral {
        id
        referrerIdentifier
        status
        refereeConfioAwarded
        createdAt
      }
    }
  }
`;

export const SUBMIT_TIKTOK_SHARE = gql`
  mutation SubmitTikTokShare(
    $tiktokUrl: String!
    $tiktokUsername: String!
    $hashtagsUsed: [String!]!
    $shareType: String!
    $achievementId: ID
  ) {
    submitTiktokShare(
      tiktokUrl: $tiktokUrl
      tiktokUsername: $tiktokUsername
      hashtagsUsed: $hashtagsUsed
      shareType: $shareType
      achievementId: $achievementId
    ) {
      success
      error
      share {
        id
        tiktokUrl
        status
        shareType
        baseConfioReward
        created_at
      }
    }
  }
`;

export const VERIFY_TIKTOK_SHARE = gql`
  mutation VerifyTikTokShare(
    $shareId: ID!
    $viewCount: Int
    $likeCount: Int
    $shareCount: Int
    $verificationNotes: String
  ) {
    verifyTiktokShare(
      shareId: $shareId
      viewCount: $viewCount
      likeCount: $likeCount
      shareCount: $shareCount
      verificationNotes: $verificationNotes
    ) {
      success
      error
      share {
        id
        status
        viewCount
        likeCount
        shareCount
        totalConfioAwarded
        verifiedAt
      }
      confioAwarded
    }
  }
`;

export const UPDATE_INFLUENCER_STATUS = gql`
  mutation UpdateInfluencerStatus($referrerIdentifier: String!, $newStatus: String!) {
    updateInfluencerStatus(referrerIdentifier: $referrerIdentifier, newStatus: $newStatus) {
      success
      error
      updatedCount
    }
  }
`;

export const CHECK_REFERRAL_STATUS = gql`
  mutation CheckReferralStatus {
    checkReferralStatus {
      canSetReferrer
      existingReferrer
    }
  }
`;

// Employee invitation queries (from invitee perspective)
export const GET_MY_INVITATIONS = gql`
  query GetMyInvitations {
    myInvitations {
      id
      business {
        id
        name
      }
      invitedBy {
        id
        firstName
        lastName
        username
      }
      role
      status
      message
      invitationCode
      createdAt
      expiresAt
    }
  }
`;

export const ACCEPT_INVITATION = gql`
  mutation AcceptInvitation($invitationCode: String!) {
    acceptInvitation(invitationCode: $invitationCode) {
      success
      errors
      employee {
        id
        business {
          id
          name
        }
        role
        permissions
      }
    }
  }
`;

// Presale Queries
export const GET_PRESALE_STATUS = gql`
  query GetPresaleStatus {
    isPresaleActive
    isPresaleClaimsUnlocked
    confioCurrentPrice
  }
`;

// Its own query: an older server without presaleAccess fails only this one,
// and the screens fall back to their built-in country rules.
export const GET_PRESALE_ACCESS = gql`
  query GetPresaleAccess {
    presaleAccess {
      access
      message
      usAccess
      notUsAttestationRequired
      waitlistCountry
      waitlistNotice
    }
  }
`;

// Presale spendable funds on BSC: cUSD plus savings. Raw USDT is transient
// and cannot bypass the universal conversion perimeter.
export const GET_BSC_CONFIO_DOLLAR_BALANCE = gql`
  query GetBscConfioDollarBalance {
    cusdPlusSummary {
      cusdBalanceUsd
      balanceUsd
      conversionFeeBps
    }
  }
`;

// The ONE authority on which chain may settle an invoice. 'CONFIO' is the
// same wire value before and after the BSC migration, so the token cannot
// answer this and a wrong guess used to mean both rails could prepare the
// same invoice. Isolated on purpose: against a server that predates the
// field this query fails alone, and the payer falls back to the token
// heuristic instead of losing the whole invoice payload.
export const GET_INVOICE_SETTLEMENT_CHAIN = gql`
  query GetInvoiceSettlementChain($invoiceId: String!) {
    invoice(invoiceId: $invoiceId) {
      id
      settlementChain
    }
  }
`;

// Whether the payer's "Verificado" badge may show: KYB for a business, the
// person's own ID for a personal merchant. Its own query: one unknown field
// fails the whole query against an older server.
export const GET_INVOICE_MERCHANT_VERIFIED = gql`
  query GetInvoiceMerchantVerified($invoiceId: String!) {
    invoice(invoiceId: $invoiceId) {
      id
      merchantVerified
    }
  }
`;

// The payer's BEP-20 CONFIO count, for CONFIO invoices (BSC charge rail,
// 2026-08-01). Deliberately its OWN query rather than a field added to the
// shared portfolio query: one unknown field fails the whole query against an
// older server, and this must never take the Ahorros surfaces down with it.
export const GET_BSC_CONFIO_TOKEN_BALANCE = gql`
  query GetBscConfioTokenBalance {
    cusdPlusSummary {
      confioBalance
    }
  }
`;

export const GET_PRESALE_CURVE_STATS = gql`
  query GetPresaleCurveStats {
    presaleCurveStats {
      currentPrice
      startPrice
      finalPrice
      totalRaisedUsd
      nextMilestoneUsd
      participants
    }
    presaleChain
  }
`;

export const GET_MY_PRESALE_ONCHAIN_INFO = gql`
  query GetMyPresaleOnchainInfo {
    myPresaleOnchainInfo {
      purchased
      claimed
      claimable
      locked
    }
  }
`;

export const GET_ACTIVE_PRESALE = gql`
  query GetActivePresale {
    activePresalePhase {
      phaseNumber
      name
      description
      pricePerToken
      totalRaised
      totalParticipants
      tokensSold
      progressPercentage
      minPurchase
      maxPurchase
      goalAmount
      status
    }
  }
`;

export const GET_ALL_PRESALE_PHASES = gql`
  query GetAllPresalePhases {
    allPresalePhases {
      phaseNumber
      name
      description
      pricePerToken
      totalRaised
      totalParticipants
      tokensSold
      progressPercentage
      minPurchase
      maxPurchase
      goalAmount
      status
      targetAudience
      locationEmoji
      visionPoints
    }
  }
`;

export const PURCHASE_PRESALE_TOKENS = gql`
  mutation PurchasePresaleTokens($cusdAmount: Decimal!) {
    purchasePresaleTokens(cusdAmount: $cusdAmount) {
      success
      message
      purchase {
        id
        confioAmount
        cusdAmount
        status
      }
    }
  }
`;

export const GET_PRESALE_TELEGRAM_GROUP = gql`
  query GetPresaleTelegramGroup {
    presaleTelegramGroup {
      enabled
      url
    }
  }
`;

// Everything the participate screen needs from the presale app, in ONE round
// trip. It used to fire three separate queries on entry (phase + curve +
// telegram) on top of the balance reads; each was a full HTTP request with
// its own auth and middleware pass. Deliberately does NOT absorb myBalances
// or cusdPlusSummary: the first is shared app-wide and already cached, the
// second is an expensive vault read that only the BSC rail needs.
export const GET_PRESALE_PARTICIPATE_DATA = gql`
  query GetPresaleParticipateData {
    activePresalePhase {
      phaseNumber
      name
      description
      pricePerToken
      totalRaised
      totalParticipants
      tokensSold
      progressPercentage
      minPurchase
      maxPurchase
      goalAmount
      status
    }
    presaleCurveStats {
      currentPrice
      startPrice
      finalPrice
      totalRaisedUsd
      nextMilestoneUsd
      participants
    }
    presaleChain
    presaleTelegramGroup {
      enabled
      url
    }
  }
`;

export const INVITE_RECEIPT_FOR_PHONE = gql`
  query InviteReceiptForPhone($phone: String!, $phoneCountry: String) {
    inviteReceiptForPhone(phone: $phone, phoneCountry: $phoneCountry) {
      exists
      statusCode
      assetId
      amount
      timestamp
      invitationId
    }
  }
`;

export const ALL_PENDING_INVITES_FOR_PHONE = gql`
  query AllPendingInvitesForPhone($phone: String!, $phoneCountry: String) {
    allPendingInvitesForPhone(phone: $phone, phoneCountry: $phoneCountry) {
      invitationId
      assetId
      amount
      timestamp
    }
  }
`;

// ============= FINANCIERAS DIRECTORY =============

export const GET_COUNTRY_SUBDIVISIONS = gql`
  query GetCountrySubdivisions($countryCode: String!) {
    countrySubdivisions(countryCode: $countryCode) {
      name
    }
  }
`;

export const GET_FINANCIERA_LOCATION_OPTIONS = gql`
  query GetFinancieraLocationOptions($level: String!, $state: String, $city: String, $countryCode: String) {
    financieraLocationOptions(level: $level, state: $state, city: $city, countryCode: $countryCode)
  }
`;

export const GET_FINANCIERAS = gql`
  query GetFinancieras($state: String, $city: String, $neighborhood: String, $countryCode: String, $sortBy: String, $limit: Int, $offset: Int) {
    financieras(state: $state, city: $city, neighborhood: $neighborhood, countryCode: $countryCode, sortBy: $sortBy, limit: $limit, offset: $offset) {
      id
      name
      countryCode
      state
      city
      neighborhood
      whatsapp
      supportsUsdcAlgorand
      hasPhysicalLocation
      cashUsd
      cashLocal
      digitalLocal
      helpsWithConfio
      homeService
      openWeekends
      isVerified
      avgRating
      reviewCount
      rateReviewCount
      avgReceivedPer100
    }
  }
`;

export const GET_FINANCIERA_COUNTRIES = gql`
  query GetFinancieraCountries {
    financieraCountries {
      countryCode
      count
    }
  }
`;

export const GET_FINANCIERA = gql`
  query GetFinanciera($id: ID!) {
    financiera(id: $id) {
      id
      name
      countryCode
      state
      city
      neighborhood
      whatsapp
      supportsUsdcAlgorand
      hasPhysicalLocation
      cashUsd
      cashLocal
      digitalLocal
      helpsWithConfio
      homeService
      openWeekends
      isVerified
      avgRating
      reviewCount
      rateReviewCount
      avgReceivedPer100
      reviews {
        id
        rating
        direction
        sentToken
        sentUsdc
        receivedUsd
        comment
        createdAt
      }
    }
  }
`;

export const REGISTER_FINANCIERA = gql`
  mutation RegisterFinanciera(
    $name: String!
    $countryCode: String!
    $state: String!
    $city: String!
    $neighborhood: String
    $whatsapp: String!
    $supportsUsdcAlgorand: Boolean!
    $hasPhysicalLocation: Boolean
    $cashUsd: Boolean
    $cashLocal: Boolean
    $digitalLocal: Boolean
    $helpsWithConfio: Boolean
    $homeService: Boolean
    $openWeekends: Boolean
  ) {
    registerFinanciera(
      name: $name
      countryCode: $countryCode
      state: $state
      city: $city
      neighborhood: $neighborhood
      whatsapp: $whatsapp
      supportsUsdcAlgorand: $supportsUsdcAlgorand
      hasPhysicalLocation: $hasPhysicalLocation
      cashUsd: $cashUsd
      cashLocal: $cashLocal
      digitalLocal: $digitalLocal
      helpsWithConfio: $helpsWithConfio
      homeService: $homeService
      openWeekends: $openWeekends
    ) {
      success
      error
      financiera {
        id
      }
    }
  }
`;

export const SUBMIT_FINANCIERA_REVIEW = gql`
  mutation SubmitFinancieraReview(
    $financieraId: ID!
    $rating: Int!
    $receivedUsd: Decimal!
    $comment: String
    $sendTransactionId: ID
    $usdcWithdrawalId: ID
  ) {
    submitFinancieraReview(
      financieraId: $financieraId
      rating: $rating
      receivedUsd: $receivedUsd
      comment: $comment
      sendTransactionId: $sendTransactionId
      usdcWithdrawalId: $usdcWithdrawalId
    ) {
      success
      error
      review {
        id
      }
    }
  }
`;

export const GET_MY_REVIEWABLE_USDC_SENDS = gql`
  query GetMyReviewableUsdcSends {
    myReviewableUsdcSends {
      id
      kind
      direction
      token
      amountUsdc
      destination
      createdAt
    }
  }
`;

export const REPORT_FINANCIERA = gql`
  mutation ReportFinanciera($financieraId: ID!, $reason: String!) {
    reportFinanciera(financieraId: $financieraId, reason: $reason) {
      success
      error
    }
  }
`;

export const GET_MY_FINANCIERAS = gql`
  query GetMyFinancieras {
    myFinancieras {
      id
      name
      countryCode
      state
      city
      neighborhood
      whatsapp
      supportsUsdcAlgorand
      hasPhysicalLocation
      cashUsd
      cashLocal
      digitalLocal
      helpsWithConfio
      homeService
      openWeekends
      isActive
      isVerified
      avgRating
      reviewCount
      rateReviewCount
      avgReceivedPer100
    }
  }
`;

export const UPDATE_FINANCIERA = gql`
  mutation UpdateFinanciera(
    $financieraId: ID!
    $name: String
    $state: String
    $city: String
    $neighborhood: String
    $whatsapp: String
    $hasPhysicalLocation: Boolean
    $cashUsd: Boolean
    $cashLocal: Boolean
    $digitalLocal: Boolean
    $helpsWithConfio: Boolean
    $homeService: Boolean
    $openWeekends: Boolean
  ) {
    updateFinanciera(
      financieraId: $financieraId
      name: $name
      state: $state
      city: $city
      neighborhood: $neighborhood
      whatsapp: $whatsapp
      hasPhysicalLocation: $hasPhysicalLocation
      cashUsd: $cashUsd
      cashLocal: $cashLocal
      digitalLocal: $digitalLocal
      helpsWithConfio: $helpsWithConfio
      homeService: $homeService
      openWeekends: $openWeekends
    ) {
      success
      error
      financiera {
        id
      }
    }
  }
`;

export const SET_FINANCIERA_ACTIVE = gql`
  mutation SetFinancieraActive($financieraId: ID!, $isActive: Boolean!) {
    setFinancieraActive(financieraId: $financieraId, isActive: $isActive) {
      success
      error
      financiera {
        id
        isActive
      }
    }
  }
`;

export const DELETE_FINANCIERA = gql`
  mutation DeleteFinanciera($financieraId: ID!) {
    deleteFinanciera(financieraId: $financieraId) {
      success
      error
    }
  }
`;

// Local payment accounts (payment_accounts app: Cobre Bre-B, Infinia virtual
// accounts). Kept as its OWN query, never merged into a shared one: an app
// build that ships a field before every server has it fails the WHOLE query
// it sits in, so a new surface must not be able to blank out Home. Callers
// use errorPolicy 'all' — `myPaymentAccounts` returns an empty list for
// users with no accounts, which is currently everyone.
export const GET_MY_PAYMENT_ACCOUNTS = gql`
  query GetMyPaymentAccounts {
    myPaymentAccounts {
      internalId
      provider
      country
      asset
      status
      ownershipStructure
      availableBalance
      fundingInstructions {
        internalId
        kind
        status
        displayValue
        holderDisplayName
      }
      capabilities {
        capability
        status
      }
    }
  }
`;

// Comunidad: each its own query, so a server without them fails only these
// (the compose button and post actions hide) and never the feed.
export const GET_COMMUNITY_POSTING_STATUS = gql`
  query GetCommunityPostingStatus {
    communityPostingStatus {
      canPost
      blockCode
      blockMessage
      maxChars
    }
  }
`;

export const GET_MY_COMMUNITY_POST = gql`
  query GetMyCommunityPost($contentItemId: ID!) {
    myCommunityPost(contentItemId: $contentItemId) {
      id
      status
      reason
    }
  }
`;

export const GET_COMMUNITY_POST_VIEWER = gql`
  query GetCommunityPostViewer($contentItemId: ID!) {
    communityPostViewer(contentItemId: $contentItemId) {
      isCommunity
      isOwn
      canReport
      viewerReported
      canComment
      commentBlockMessage
      commentMaxChars
      commentBlockCode
      authorId
      authorName
    }
  }
`;

export const GET_MY_COMMUNITY_POSTS = gql`
  query GetMyCommunityPosts($offset: Int, $limit: Int) {
    myCommunityPosts(offset: $offset, limit: $limit) {
      id
      body
      imageUrl
      hasImage
      status
      reason
      createdAt
      publishedAt
      commentCount
    }
  }
`;

const COMMUNITY_COMMENT_FIELDS = `
  id
  parentId
  body
  authorId
  authorName
  isPostAuthor
  isOwn
  canDelete
  canReport
  status
  reason
  time
  authorAvatarUrl
  viewerReaction
  reactionSummary {
    emoji
    count
  }
  mentions {
    id
    name
  }
`;

export const GET_COMMUNITY_COMMENTS = gql`
  query GetCommunityComments($contentItemId: ID!, $offset: Int, $limit: Int, $expandedThreadIds: [ID!]) {
    communityComments(
      contentItemId: $contentItemId
      offset: $offset
      limit: $limit
      expandedThreadIds: $expandedThreadIds
    ) {
      hasMore
      totalCount
      items {
        ${COMMUNITY_COMMENT_FIELDS}
        replyCount
        replies {
          ${COMMUNITY_COMMENT_FIELDS}
        }
      }
    }
  }
`;

export const GET_COMMUNITY_POST_PARTICIPANTS = gql`
  query GetCommunityPostParticipants($contentItemId: ID!) {
    communityPostParticipants(contentItemId: $contentItemId) {
      id
      name
      isPostAuthor
      avatarUrl
    }
  }
`;

export const GET_COMMUNITY_COMMENT_COUNTS = gql`
  query GetCommunityCommentCounts($contentItemIds: [ID!]!) {
    communityCommentCounts(contentItemIds: $contentItemIds) {
      contentItemId
      count
    }
  }
`;

// Own query: an older server rejects it and the avatar stays an initial.
export const GET_MY_PROFILE_PICTURE = gql`
  query GetMyProfilePicture {
    myProfilePicture {
      url
      latestStatus
      latestReason
      blockMessage
      rulesRequired
    }
  }
`;

export const GET_COMMUNITY_RULES = gql`
  query GetCommunityRules {
    communityRules {
      version
      accepted
      rules
    }
  }
`;

export const GET_MY_BLOCKED_MEMBERS = gql`
  query GetMyBlockedMembers {
    myBlockedMembers {
      id
      name
      avatarUrl
    }
  }
`;

// Activity shares and follows. Each is its own query: an older server
// rejects an unknown field and would fail any shared query carrying it.
const ACTIVITY_SHARE_FIELDS = `
  kind
  date
  amountUsd
  ticker
  name
  rail
  country
  minutes
  merchant
  local
  pnlUsd
  pnlPct
  position
  headline
`;

export const GET_COMMUNITY_POST_EXTRAS = gql`
  query GetCommunityPostExtras($contentItemIds: [ID!]!) {
    communityPostExtras(contentItemIds: $contentItemIds) {
      contentItemId
      authorId
      note
      activity {
        ${ACTIVITY_SHARE_FIELDS}
      }
    }
  }
`;

export const GET_SHAREABLE_ACTIVITY = gql`
  query GetShareableActivity($unifiedTransactionId: ID, $group: String, $reference: String) {
    shareableActivity(unifiedTransactionId: $unifiedTransactionId, group: $group, reference: $reference) {
      unifiedTransactionId
      canShare
      blockCode
      blockMessage
      noteMaxChars
      activity {
        ${ACTIVITY_SHARE_FIELDS}
      }
    }
  }
`;

// Bitcoin & gold posts add `category`. On its own query: an older server
// rejects the unknown field, and only this read fails (the cards still
// render from the kind).
export const GET_COMMUNITY_POST_CATEGORIES = gql`
  query GetCommunityPostCategories($contentItemIds: [ID!]!) {
    communityPostExtras(contentItemIds: $contentItemIds) {
      contentItemId
      activity {
        kind
        category
      }
    }
  }
`;

export const COMMUNITY_MEMBER_PROFILE_FIELDS = `
  id
  username
  avatarUrl
  followerCount
  followingCount
  isSelf
  isFollowing
  notify
`;

export const GET_COMMUNITY_MEMBER_PROFILE = gql`
  query GetCommunityMemberProfile($userId: ID!) {
    communityMemberProfile(userId: $userId) {
      ${COMMUNITY_MEMBER_PROFILE_FIELDS}
    }
  }
`;

export const GET_COMMUNITY_MEMBER_POSTS = gql`
  query GetCommunityMemberPosts($userId: ID!, $offset: Int, $limit: Int) {
    communityMemberPosts(userId: $userId, offset: $offset, limit: $limit) {
      hasMore
      items {
        id
        type
        tag
        tagColor
        title
        body
        time
        thumbnail
        imageUrl
        blocks
        reactionSummary {
          emoji
          count
        }
        viewerReaction
        canReact
        sourceName
        sourceSection
        isOfficial
        sourceAvatarUrl
        sourceAvatarEmoji
        publishedAt
        platformLinks {
          platform
          url
        }
      }
    }
  }
`;

// The profile's "Oro y Bitcoin" value. Its own root field and query: an
// older server rejects it alone, and the profile simply has no such row.
export const GET_COMMUNITY_MEMBER_CRYPTO_USD = gql`
  query GetCommunityMemberCryptoUsd($userId: ID!) {
    communityMemberCryptoUsd(userId: $userId)
  }
`;

// The profile's "Futuros" value (on iOS, part of "Otros"). Its own query for
// the same reason.
export const GET_COMMUNITY_MEMBER_PERPS_USD = gql`
  query GetCommunityMemberPerpsUsd($userId: ID!) {
    communityMemberPerpsUsd(userId: $userId)
  }
`;

// Perfil inversor header (bio, cover, who can see what): its own query, so an
// older server only loses the new header, never the profile.
export const GET_INVESTOR_PROFILE = gql`
  query GetInvestorProfile($userId: ID!) {
    investorProfile(userId: $userId) {
      userId
      isSelf
      bio
      coverUrl
      access
      mutualCount
      mutuals {
        userId
        username
        avatarUrl
      }
      canMessage
      canTip
      tipsReceivedUsd
    }
  }
`;

// Investment-sleeve return for one range ('24h' | '7d' | 'month'; '30d' for older builds).
export const GET_INVESTOR_RETURNS = gql`
  query GetInvestorReturns($userId: ID!, $range: String!) {
    investorReturns(userId: $userId, range: $range) {
      range
      pct
      gainUsd
      asOf
      points {
        at
        pct
      }
    }
  }
`;

// ── Mensajes (direct messages): own operations, so an older server only loses the chat.
const DIRECT_MESSAGE_FIELDS = `
  id
  body
  kind
  tipAmount
  fromMe
  status
  reason
  clientKey
  createdAt
`;

const DIRECT_CONVERSATION_FIELDS = `
  id
  status
  isIncomingRequest
  unreadCount
  clearedAt
  sendBlock
  sendBlockMessage
  other {
    userId
    username
    avatarUrl
  }
  lastMessage {
    ${DIRECT_MESSAGE_FIELDS}
  }
`;

export const GET_DIRECT_CONVERSATIONS = gql`
  query GetDirectConversations($folder: String, $offset: Int, $limit: Int) {
    directConversations(folder: $folder, offset: $offset, limit: $limit) {
      ${DIRECT_CONVERSATION_FIELDS}
    }
  }
`;

export const GET_DIRECT_CONVERSATION = gql`
  query GetDirectConversation($conversationId: ID!) {
    directConversation(conversationId: $conversationId) {
      ${DIRECT_CONVERSATION_FIELDS}
    }
  }
`;

export const GET_DIRECT_CONVERSATION_WITH = gql`
  query GetDirectConversationWith($userId: ID!) {
    directConversationWith(userId: $userId) {
      ${DIRECT_CONVERSATION_FIELDS}
    }
  }
`;

export const GET_DIRECT_MESSAGES = gql`
  query GetDirectMessages($conversationId: ID!, $beforeId: ID, $limit: Int, $changedSince: DateTime) {
    directMessages(conversationId: $conversationId, beforeId: $beforeId, limit: $limit, changedSince: $changedSince) {
      hasMore
      serverTime
      messages {
        ${DIRECT_MESSAGE_FIELDS}
      }
    }
  }
`;

export const GET_DIRECT_UNREAD_SUMMARY = gql`
  query GetDirectUnreadSummary {
    directUnreadSummary {
      unreadMessages
      requests
      dmsEnabled
    }
  }
`;

// ── Equipos + Liga Confío: own operations (an older server only loses these screens).
const TEAM_FIELDS = `
  id
  name
  description
  emoji
  color
  joinMode
  country
  memberCount
  captainId
  isMember
  isCaptain
  isFollowing
  joinRequest
  joinBlock
  joinBlockMessage
  access
  returnPct
  leagueRank
  championMonths
  pendingRequests
  goal {
    kind
    target
    progress
    percent
    deadline
    reached
  }
`;

export const GET_TEAM = gql`
  query GetTeam($teamId: ID!, $range: String) {
    team(teamId: $teamId, range: $range) {
      ${TEAM_FIELDS}
    }
  }
`;

export const GET_MY_TEAM = gql`
  query GetMyTeam {
    myTeam {
      ${TEAM_FIELDS}
    }
  }
`;

export const GET_TEAMS_LOOKING = gql`
  query GetTeamsLooking($offset: Int, $limit: Int) {
    teamsLooking(offset: $offset, limit: $limit) {
      ${TEAM_FIELDS}
    }
  }
`;

export const GET_TEAM_MEMBERS = gql`
  query GetTeamMembers($teamId: ID!, $range: String) {
    teamMembers(teamId: $teamId, range: $range) {
      userId
      username
      avatarUrl
      role
      returnPct
    }
  }
`;

export const GET_TEAM_POSITIONS = gql`
  query GetTeamPositions($teamId: ID!) {
    teamPositions(teamId: $teamId) {
      symbol
      asset
      ticker
      name
      holders
    }
  }
`;

export const GET_TEAM_PLAYS = gql`
  query GetTeamPlays($teamId: ID!) {
    teamPlays(teamId: $teamId) {
      id
      userId
      username
      avatarUrl
      side
      symbol
      asset
      ticker
      name
      at
      copyable
    }
  }
`;

export const GET_TEAM_JOIN_REQUESTS = gql`
  query GetTeamJoinRequests($teamId: ID!) {
    teamJoinRequests(teamId: $teamId) {
      id
      userId
      username
      avatarUrl
      createdAt
    }
  }
`;

// Friend invites: their own query (an older server has none).
export const GET_TEAM_INVITE = gql`
  query GetTeamInvite($token: String!) {
    teamInvite(token: $token) {
      teamId
      teamName
      emoji
      color
      inviterUsername
      skipsApproval
    }
  }
`;

// All time: days still needed to rank (its own query: an older server has none).
export const GET_LEAGUE_DAYS_TO_RANK = gql`
  query GetLeagueDaysToRank($kind: String!) {
    leagueDaysToRank(kind: $kind)
  }
`;

export const GET_LEAGUE_BADGES = gql`
  query GetLeagueBadges($userId: ID!) {
    leagueBadges(userId: $userId)
  }
`;

// A team's dollars per member: its own query (an older server lacks the field).
export const GET_TEAM_PNL = gql`
  query GetTeamPnl($teamId: ID!, $range: String) {
    team(teamId: $teamId, range: $range) {
      id
      returnPnlUsd
    }
  }
`;

const LEAGUE_ROW_FIELDS = `
        rank
        pct
        members
        userId
        username
        avatarUrl
        team {
          id
          name
          emoji
          color
          memberCount
        }`;

/** For a server without the dollar ranking fields (leagueTable falls back to it). */
export const GET_LEAGUE_TABLE_LEGACY = gql`
  query GetLeagueTableLegacy($kind: String!, $range: String!, $offset: Int, $limit: Int) {
    leagueTable(kind: $kind, range: $range, offset: $offset, limit: $limit) {
      access
      hasMore
      myRank
      myPct
      rows {${LEAGUE_ROW_FIELDS}
      }
    }
  }
`;

export const GET_LEAGUE_TABLE = gql`
  query GetLeagueTable($kind: String!, $range: String!, $offset: Int, $limit: Int) {
    leagueTable(kind: $kind, range: $range, offset: $offset, limit: $limit) {
      access
      hasMore
      myRank
      myPct
      myPnlUsd
      rows {${LEAGUE_ROW_FIELDS}
        pnlUsd
        avgLeverage
        liquidations
      }
    }
  }
`;

// The member's own cover image and its review state (myProfilePicture, kind cover).
export const GET_MY_COVER_PICTURE = gql`
  query GetMyCoverPicture {
    myProfilePicture(kind: "cover") {
      url
      latestStatus
      latestReason
      blockMessage
      rulesRequired
    }
  }
`;

// Asset profile: its own query (an older server rejects the unknown field).
export const GET_COMMUNITY_MEMBER_PORTFOLIO = gql`
  query GetCommunityMemberPortfolio($userId: ID!) {
    communityMemberPortfolio(userId: $userId) {
      userId
      isSelf
      hidden
      totalUsd
      dollarsUsd
      stocksUsd
      stocksChange24hUsd
      presaleConfio
      presaleInvestedUsd
      tradeCount
      avgHoldSeconds
      memberSince
      openPositions {
        symbol
        ticker
        name
        units
        valueUsd
        investedUsd
        avgEntryUsd
        pnlUsd
        pnlPct
        dayChangePct
      }
      closedPositions {
        ticker
        name
        investedUsd
        proceedsUsd
        pnlUsd
        pnlPct
        closedOn
      }
    }
  }
`;

// The global share sheet: a preview at success time, while the activity may
// still be settling (allowPending). Own query: older servers reject it.
export const GET_SHARE_SHEET_ACTIVITY = gql`
  query GetShareSheetActivity($group: String!, $reference: String!) {
    shareableActivity(group: $group, reference: $reference, allowPending: true) {
      unifiedTransactionId
      pending
      canShare
      blockCode
      blockMessage
      noteMaxChars
      activity {
        ${ACTIVITY_SHARE_FIELDS}
      }
    }
  }
`;

// The same sheet for a Bitcoin or gold trade (group 'crypto'): only servers
// that know that group, and so `category`, are ever asked.
export const GET_SHARE_SHEET_CRYPTO_ACTIVITY = gql`
  query GetShareSheetCryptoActivity($group: String!, $reference: String!) {
    shareableActivity(group: $group, reference: $reference, allowPending: true) {
      unifiedTransactionId
      pending
      canShare
      blockCode
      blockMessage
      noteMaxChars
      activity {
        ${ACTIVITY_SHARE_FIELDS}
        category
      }
    }
  }
`;

// Bitcoin & gold posts open the asset's page: the post carries the ticker,
// this maps it to the market symbol (read once, from cache after that).
export const GET_CRYPTO_TICKERS = gql`
  query CryptoTickers {
    cryptoMarket {
      assets {
        symbol
        ticker
        name
      }
    }
  }
`;

// Total since the first trade (its own query: an older server only loses the tab).
export const GET_INVESTOR_TOTAL_RETURN = gql`
  query GetInvestorTotalReturn($userId: ID!) {
    investorTotalReturn(userId: $userId) {
      pct
      gainUsd
      investedUsd
      since
    }
  }
`;
