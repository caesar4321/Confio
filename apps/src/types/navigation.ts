import type { TransactionDetailParams, TransactionReceiptParams, TransactionDetailData } from './transactionReceipt';
import { NavigatorScreenParams } from '@react-navigation/native';

// Auth Stack - Handles authentication flow
export type AuthStackParamList = {
  Login: undefined;
  BackupCompletion: undefined;
  Registration: undefined;
  LegalDocument: { docType: 'terms' | 'privacy' | 'deletion' };
  BiometricSetup: { origin?: 'login' | 'phoneVerification' } | undefined;
  // Ban flow, reachable pre-Main: sign-in mutations pass the security
  // middleware unauthenticated, so a banned user's ban lands mid-auth-flow
  // (first authenticated call 403s). Both screens exist in this stack so
  // the error link's navigate() resolves whichever stack is focused —
  // same dual-registration precedent as LegalDocument.
  BlockedAccount: undefined;
  EmergencyExit: undefined;
};

// Bottom Tab Navigator - Main app tabs
export type BottomTabParamList = {
  Home: undefined;
  Invest: { segment?: 'invest' | 'community'; at?: number } | undefined;
  Comprar: undefined;
  Scan: { mode?: 'cobrar' | 'pagar' };
  Charge: undefined;
  Exchange: {
    showMyOffers?: boolean;
    refreshData?: boolean;
  };
  Profile: undefined;
};

type OfferUser = { id: string; firstName?: string; lastName?: string };
export type P2POffer = {
  id: string;
  name: string;
  rate: string;
  limit: string;
  available?: string;
  paymentMethods: Array<{
    id: string;
    name: string;
    displayName: string;
    icon?: string;
    providerType?: string;
    bank?: { country?: { flagEmoji?: string; name?: string } };
  }>;
  responseTime: string;
  completedTrades: number;
  successRate: number;
  verified: boolean;
  isOnline: boolean;
  lastSeen: string;
  terms?: string;
  countryCode?: string;
  isFavorite?: boolean;
  offerBusiness?: { id: string; name: string };
  offerUser?: OfferUser;
  user?: OfferUser;
  userStats?: {
    id?: string;
    successRate?: number | string;
    avgRating?: number | string;
    completedTrades?: number;
    totalTrades?: number;
    avgResponseTime?: number;
    isVerified?: boolean;
  };
};

export type ActiveTradeDetails = {
  id: string;
  internalId?: string;
  internal_id?: string;
  createdAt?: string;
  completedAt?: string;
  trader: {
    name: string;
    isOnline: boolean;
    verified: boolean;
    lastSeen: string;
    responseTime: string;
    completedTrades?: number;
    successRate?: number;
    avgRating?: number;
  };
  amount: string;
  crypto: string;
  totalBs: string;
  paymentMethod: string;
  rate: string;
  step: number;
  timeRemaining: number;
  tradeType: 'buy' | 'sell';
  countryCode?: string;
  currencyCode?: string;
  status?: string;
  hasRating?: boolean;
};

// Main Stack - Handles main app navigation including modals
export type MainStackParamList = {
  Employees: undefined;
  BottomTabs: NavigatorScreenParams<BottomTabParamList>;
  LegalDocument: { docType: 'terms' | 'privacy' | 'deletion' };
  // Didit's browser redirect (confio://verification?verificationSessionId=…&status=…).
  Verification: { verificationSessionId?: string; status?: string } | undefined;
  Memberships: { provider?: string; token?: string; obligationId?: string } | undefined;
  AgentApiKey: undefined;
  FuturosAgent: { revokeKey?: string } | undefined;
  InfiniaPayment: { direction?: 'to_bank' | 'to_wallet' } | undefined;
  CobrePayment: { direction?: 'to_bank' | 'to_wallet' } | undefined;
  LocalAccountFunding: undefined;
  LocalSend: { methodId: string; scannedQr?: string; destinationId?: string };
  LocalReceive: { methodId: string };
  Receive: undefined;
  Send: undefined;
  Discover: undefined;
  LocalTransferStatus: { journeyId?: string } | undefined;
  PendingIncoming: undefined;
  LocalLimitIncrease: undefined;
  AdditionalDocument: { idCountry?: string; documentTypes?: string[]; reason?: string } | undefined;
  LocalAccountApplication: { methodId: string };
  BrebLocationCheck: undefined;
  PayoutMethods: undefined;
  Agenda: undefined;
  RampAddress: undefined;
  AgentStores: undefined;
  ConfioAddress: undefined;
  Notification: undefined;
  LinkClaim: { publicRef: string; keyHex: string };
  HomeMessages: {
    initialChannelId?: 'julian' | 'confio' | 'soporte';
  } | undefined;
  DiscoverPostDetail: {
    contentItemId: number;
  };
  CommunityCompose: { initialBody?: string; fioStory?: boolean } | undefined;
  MarketProduct: { productId: string };
  MarketStore: { storeId: string };
  MarketCheckout: { productId: string; resumeOrderId?: string };
  MarketOrders: { role?: 'buyer' | 'merchant' } | undefined;
  MarketOrder: { orderId: string; justPaid?: boolean };
  MyMarketStore: undefined;
  MarketProductEdit: { productId?: string };
  MyCommunityPosts: undefined;
  CommunityMemberProfile: { userId: string };
  DirectInbox: { folder?: 'inbox' | 'requests' } | undefined;
  DirectChat: { conversationId?: string; userId?: string; username?: string };
  SendTip: { userId: string; username: string; fromChat?: boolean };
  League: { kind?: 'teams' | 'investors' } | undefined;
  Team: { teamId: string; inviteToken?: string };
  TeamInvite: { teamId: string; teamName: string };
  TeamJoinInvite: { token: string };
  TeamEdit: { teamId?: string } | undefined;
  TeamsBrowse: undefined;
  BlockedMembers: undefined;
  CreateBusiness: undefined;
  EditBusiness: undefined;
  EditProfile: undefined;
  UpdateUsername: undefined;
  TraderProfile: {
    offer?: P2POffer;
    tradeType?: 'buy' | 'sell';
    trader?: {
      id: string;
      name: string;
      completedTrades: number;
      successRate: number;
      responseTime: string;
      isOnline: boolean;
      verified: boolean;
      lastSeen: string;
      avgRating?: number;
      userId?: string;
      businessId?: string;
    };
    crypto?: 'cUSD' | 'CONFIO';
  };
  TradeConfirm: {
    offer: P2POffer;
    crypto: 'cUSD' | 'CONFIO';
    tradeType: 'buy' | 'sell';
  };
  TradeChat: {
    allowAccountSwitch?: boolean;
    offer: P2POffer;
    crypto: 'cUSD' | 'CONFIO';
    amount: string;
    tradeType: 'buy' | 'sell';
    tradeId: string;
    selectedPaymentMethodId?: string;
    tradeCountryCode?: string;
    tradeCurrencyCode?: string;
    initialStep?: number;
    tradeStatus?: string;
  };
  ActiveTrade: {
    allowAccountSwitch?: boolean;
    // Push notifications carry only the identifier. The screen fetches the rest.
    trade: ActiveTradeDetails | Pick<ActiveTradeDetails, 'id' | 'internalId' | 'internal_id'>;
  };
  AccountDetail: {
    accountType: 'cusd' | 'confio' | 'usdc' | 'cusd_plus';
    accountName: string;
    accountSymbol: string;
    accountBalance: string;
    accountAddress?: string;
    refreshTimestamp?: number;
  };
  // amount + amountCurrency: a top-up started from the chat, with the amount
  // the person wrote (filled in only when the screen is in that currency).
  TopUp: { destination?: 'cusd' | 'cusd_plus'; amount?: string; amountCurrency?: string } | undefined;
  Sell: { destination?: 'cusd' | 'cusd_plus'; amount?: string } | undefined;
  ConvertSavings: undefined;
  WithdrawSavings: undefined;
  ReceiveSavings: { destination?: 'cusd_plus' | 'usdt' | 'confio' } | undefined;
  SendUsdt: { token?: 'usdt' | 'cusd_plus' | 'confio'; prefilledAddress?: string } | undefined;
  OndoStocksInfo: undefined;
  StocksList: undefined;
  StockDetail: { ticker: string };
  BuyStock: { ticker: string };
  SellStock: { ticker: string };
  // Bitcoin & gold (ConfioSwapRouter): keyed by the catalog symbol (BTCB, XAUT).
  CryptoDetail: { symbol: string };
  BuyCrypto: { symbol: string };
  SellCrypto: { symbol: string };
  // Futuros (Hyperliquid perps): keyed by the Hyperliquid coin ('BTC', 'xyz:GOLD').
  FuturesMarkets: undefined;
  FuturesMarket: { coin: string };
  FuturesOrder: { coin: string; side: 'long' | 'short' };
  FuturesPosition: { positionId: string };
  Financieras: undefined;
  FinancieraDetail: { financieraId: string };
  FinancieraReview: { financieraId: string };
  MyFinancieras: undefined;
  RegisterFinanciera: {
    edit?: {
      financieraId: string;
      name: string;
      countryCode: string;
      state: string;
      city: string;
      neighborhood: string;
      whatsapp: string;
      hasPhysicalLocation: boolean;
      cashUsd: boolean;
      cashLocal: boolean;
      digitalLocal: boolean;
      helpsWithConfio: boolean;
      homeService: boolean;
      openWeekends: boolean;
    };
  } | undefined;
  RampHistory: {
    initialFilter?: 'all' | 'on_ramp' | 'off_ramp';
  } | undefined;
  RampInstructions: {
    direction: 'ON_RAMP' | 'OFF_RAMP';
    orderId: string;
    countryCode?: string;
    paymentMethodCode?: string;
    paymentMethodDisplay?: string;
    amountOut?: string;
    fiatCurrency?: string;
    // Unit of amountOut on an on-ramp — `US$` on the savings rail, else cUSD.
    assetUnit?: string;
    destinationSummary?: string;
    nextActionUrl?: string;
    paymentDetails?: any;
  };
  USDCDeposit: { tokenType?: 'usdc' | 'cusd' | 'confio' };
  USDCManage: undefined;
  USDCWithdraw: undefined;
  USDCHistory: undefined;
  USDCConversion: {
    direction?: 'usdc_to_cusd' | 'cusd_to_usdc';
    rampProvider?: 'guardarian' | 'koywe';
    providerOrderId?: string;
  } | undefined;
  SendWithAddress: {
    tokenType: 'cusd' | 'confio' | 'usdc';
    prefilledAddress?: string;
    prefilledAmount?: string;
  };
  EmergencyExit: undefined;
  BlockedAccount: undefined;
  SendToFriend: {
    friend: {
      id?: string;
      userId?: string;
      name: string;
      avatar: string;
      isOnConfio: boolean;
      phone: string;
      normalizedPhones?: string[];
      contactRecordId?: string;
      confioUsername?: string;
      confioFirstName?: string;
      confioLastName?: string;
      confioMatchedPhone?: string;
      confioMatchWasInferred?: boolean;
      phoneWasInferred?: boolean;
    };
    tokenType?: 'cusd' | 'confio' | 'cusd_plus';
  };
  FriendDetail: {
    friendId: string;
    friendName: string;
    friendAvatar: string;
    friendPhone?: string;
    isOnConfio: boolean;
    friendContactRecordId?: string | null;
    friendConfioUsername?: string | null;
    friendConfioFirstName?: string | null;
    friendConfioLastName?: string | null;
    friendConfioMatchedPhone?: string | null;
    friendConfioMatchWasInferred?: boolean;
    friendPhoneWasInferred?: boolean;
    friendStatusTier?: string | null;
    friendIsReferralVerified?: boolean;
  };
  EmployeeDetail: {
    employeeId: string;
    employeeName: string;
    employeePhone: string;
    employeeRole: string;
    isActive: boolean;
    employeeData: any; // Full employee object from GraphQL
  };
  EmployeeEdit: {
    employeeId: string;
    employeeData?: any;
    name?: string;
    phone?: string;
    role?: string;
    isActive?: boolean;
  };
  PayeeDetail: {
    recipientId: string;
    displayName?: string;
    username?: string;
    accountId: string;
    onDeleted?: () => void;
    employeeRole?: string;
    employeePermissions?: any;
  };
  PayrollHistory: {
    accountId: string;
    displayName?: string;
    username?: string;
  };
  PayrollRunsHistory: undefined;
  PayrollRun: undefined;
  // "Tu mes": month summary and the movement lists behind each number
  MonthSummary: { year?: number; month?: number; masked?: boolean } | undefined;
  // Cuenta inteligente (docs/designs/cuenta-inteligente-spec.md, section 8.2).
  // No account id or address travels in a route: the JWT names the viewer, and
  // designationId / inheritedAccountId are opaque ids the server issued.
  SmartAccountOffer: { door?: 'billeteras' | 'assistant_header' | 'chip'; trigger?: string } | undefined;
  // trigger: the offer's door (a chat order sends the person back to the chat when done, D12).
  SmartAccountFund: { plan: string; trigger?: string };
  // justSubscribed: the subscribe was just signed; the account row appears
  // after async reconciliation, so the screen waits instead of re-offering.
  SmartAccountHome: { justSubscribed?: boolean } | undefined;
  SmartAccountMove: { direction?: 'in' | 'out' } | undefined;
  SmartAccountRules: undefined;
  SmartAccountRuleEdit: {
    ruleId?: string;
    kind?: 'send' | 'payout' | 'buy';
    // Confío IA+ proposal (assistant/ruleProposal.ts): data to prefill the
    // form, never authority. The server's prepare re-validates everything.
    prefill?: {
      amountUsd?: string;
      frequency?: 'daily' | 'weekly' | 'biweekly' | 'monthly';
      firstRunAt?: string;
      payeeHandle?: string;
      payeeName?: string;
      payoutMethodId?: string;
      assetKey?: string;
      assetName?: string;
    };
    /** Open the stop confirmation of `ruleId` (a "detener / pausar" proposal). */
    stop?: boolean;
    /** The proposal in one sentence, shown above the form. */
    proposal?: string;
    /** The Confío IA+ proposal this step came from (assistant message id and
     *  the step's stepIndex), sent with the prepare so a re-opened proposal
     *  skips the steps already signed. A label only, never authority. */
    proposalMessageId?: string;
    proposalStep?: number;
    /** Further steps of the same proposal, signed one after another. */
    next?: Array<Omit<NonNullable<MainStackParamList['SmartAccountRuleEdit']>, 'next'>>;
  } | undefined;
  SmartAccountWatches: undefined;
  SmartAccountBilling: undefined;
  SmartAccountCharges: undefined;
  SmartAccountCancel: undefined;
  BeneficiarySetup: { handle?: string; name?: string; windowDays?: number } | undefined;
  BeneficiaryStatus: undefined;
  BeneficiaryInvite: { designationId: string };
  /** `account`: the device-stored address, when opened without the server. */
  BeneficiaryClaim: { designationId: string; account?: string };
  BeneficiaryClaimStatus: { designationId: string };
  /** Two or more designations: the list, each row opening its own screen. */
  BeneficiaryDesignations: undefined;
  InheritedAccount: { inheritedAccountId?: string; contractAddress?: string } | undefined;
  MonthMovements: {
    year: number;
    month: number;
    filterBy: 'income' | 'spending' | 'category' | 'uncategorized' | 'counterparty' | 'counterparties' | 'own_money' | 'comprar';
    value?: string;
    title: string;
    masked?: boolean;
  };
  TransactionDetail: TransactionDetailParams;
  TransactionProcessing: {
    transactionData: {
      type: 'sent' | 'payment';
      amount: string;
      currency: string;
      recipient?: string;
      merchant?: string;
      action: string;
      isOnConfio?: boolean;
      internalId?: string;
      recipientAddress?: string;
      invoiceId?: string;
    };
  };
  TransactionSuccess: {
    transactionData: {
      type: 'sent' | 'payment';
      amount: string;
      currency: string;
      recipient?: string;
      merchant?: string;
      recipientAddress?: string;
      merchantAddress?: string;
      message?: string;
      location?: string;
      terminal?: string;
      isOnConfio?: boolean;
      internalId?: string;
      invoiceId?: string;
    };
  };
  VerifyTransaction: {
    hash: string;
  };
  PaymentConfirmation: {
    invoiceId?: string;
    invoiceData?: {
      id: string;
      invoiceId: string;
      amount: string;
      tokenType: string;
      description?: string;
      merchantUser: {
        id: string;
        username: string;
        firstName?: string;
        lastName?: string;
      };
      merchantAccount: {
        id: string;
        accountType: string;
        accountIndex: number;
        algorandAddress: string;
        business?: {
          id: string;
          name: string;
          category: string;
          address?: string;
        };
      };
      isExpired: boolean;
    };
  };
  PaymentProcessing: {
    transactionData: {
      type: 'payment';
      amount: string;
      currency: string;
      merchant: string;
      action: string;
    };
  };
  PaymentSuccess: {
    transactionData: TransactionDetailData & {
      type: 'payment';
      amount: string;
      currency: string;
      recipient: string;
      merchant: string;
      recipientAddress?: string;
      merchantAddress?: string;
      message?: string;
      transactionHash?: string;
      location?: string;
      terminal?: string;
      address?: string;
    };
  };
  BusinessPaymentSuccess: {
    paymentData: {
      id: string;
      internalId: string;
      amount: string;
      tokenType: string;
      description?: string;
      payerUser: {
        id: string;
        username: string;
        firstName?: string;
        lastName?: string;
      };
      payerAccount?: {
        id: string;
        accountType: string;
        accountIndex: number;
        algorandAddress: string;
        business?: {
          id: string;
          name: string;
          category: string;
          address?: string;
        };
      };
      payerAddress: string;
      merchantUser: {
        id: string;
        username: string;
        firstName?: string;
        lastName?: string;
      };
      merchantAccount?: {
        id: string;
        accountType: string;
        accountIndex: number;
        algorandAddress: string;
        business?: {
          id: string;
          name: string;
          category: string;
          address?: string;
        };
      };
      merchantAddress: string;
      status: string;
      transactionHash: string;
      createdAt: string;
    };
  };
  Scan: {
    mode?: 'pagar' | 'cobrar';
  };
  // Cobrar for a personal account, pushed from Recibir or the Home header
  // (a business has it as a tab).
  Charge: undefined;
  TraderRating: {
    tradeId: string;
    trader: {
      name: string;
      verified: boolean;
      completedTrades: number;
      successRate: number;
    };
    tradeDetails: {
      amount: string;
      crypto: string;
      totalPaid: string;
      method: string;
      date: string;
      duration: string;
    };
  };
  CreateOffer: {
    editMode?: boolean;
    offerId?: string;
    offerData?: {
      exchangeType: 'BUY' | 'SELL';
      tokenType: 'CUSD' | 'cUSD' | 'CONFIO';
      rate: number;
      minAmount: number;
      maxAmount: number;
      countryCode: string;
      paymentMethods: Array<{ id: string; name: string; displayName: string }>;
      terms?: string;
    };
  } | undefined;
  Achievements: undefined;
  FeeReferralCommissions: undefined;
  /** "Invitar": the invite link and code (menu row, and a line in Perfil). */
  Invite: undefined;
  OfficialChannels: undefined;
  Founder: undefined;
  ConfioTokenInfo: undefined;
  LatamCommunity: undefined;
  FundFlow: undefined;
  StocksActivity: undefined;
  ProtectedSavings: undefined;
  HumanitarianAid: { slug?: string } | undefined;
  ConfioPresale: undefined;
  ConfioPresaleParticipate: undefined;
  ConfioTokenomics: undefined;
  ReferralFriendJoined: { friendName?: string; event?: string };
  ReferralActionPrompt: { event?: string };
  ReferralEventDetail: { event?: string; referralId?: string | number; role?: 'referee' | 'referrer'; friendName?: string };
  ReferralRewardClaim: undefined;
  PayrollPending: undefined;
  PayrollSettings: undefined;
  PayrollTopUp: undefined;
  PayrollHome: undefined;
  PayrollRunDetail: { run: any };
  PayrollReceipt: Omit<TransactionReceiptParams, 'type'> & {type?: 'payroll'};
  TransactionReceipt: TransactionReceiptParams;
  PayrollSetupWizard: undefined;
  PayrollRecipientsManage: undefined;
  PayrollDelegatesManage: undefined;
  // NotificationSettings: undefined;
};

// Root Stack - Top level navigation
export type RootStackParamList = {
  EmergencyRecovery: undefined;
  Auth: NavigatorScreenParams<AuthStackParamList>;
  Main: NavigatorScreenParams<MainStackParamList>;
  AccountDetail: {
    accountType: 'cusd' | 'confio' | 'usdc' | 'cusd_plus';
    accountName: string;
    accountSymbol: string;
    accountBalance: string;
    accountAddress?: string;
  };
}; 
