from users import schema as users_schema
from users.graphql_views import UnifiedTransactionQuery
from users.cashflow_schema import MonthSummaryQuery, CategoryPromptQuery, CategoryMutations
from users import web3auth_schema
from telegram_verification import schema as telegram_verification_schema
from sms_verification import schema as sms_verification_schema
from send import schema as send_schema
from payments import schema as payments_schema
from ramps import schema as ramps_schema
from ramps import ve_pagomovil_schema
from ramps import bolivia_qr_schema
from payment_accounts import schema as payment_accounts_schema
from payment_accounts import pending_payin_schema
from payroll import schema as payroll_schema
from p2p_exchange import schema as p2p_exchange_schema
from exchange_rates import schema as exchange_rates_schema
from conversion import schema as conversion_schema
from cusd_plus import schema as cusd_plus_schema
from cusd_plus import crypto_schema as cusd_plus_crypto_schema
from cusd_plus import perps_schema as cusd_plus_perps_schema
from cusd_plus import trade_export as cusd_plus_trade_export
from usdc_transactions import schema as usdc_transactions_schema
from financieras import schema as financieras_schema
from marketplace import schema as marketplace_schema
from security import schema as security_schema
from presale import schema as presale_schema
from humanitarian import schema as humanitarian_schema
from notifications import schema as notifications_schema
from inbox import schema as inbox_schema
from teams import schema as teams_schema
from assistant import schema as assistant_schema
from assistant import memory_schema as assistant_memory_schema
from assistant import calendar_schema as assistant_calendar_schema
from assistant.gmail import schema as assistant_gmail_schema
from assistant import connections_schema as assistant_connections_schema
from blockchain import schema as blockchain_schema
from agent_tasks import schema as agent_tasks_schema
from agent_api import schema as agent_api_schema
from futuros_agent import schema as futuros_agent_schema
from whatsapp_link import schema as whatsapp_link_schema
from agent_mail import schema as agent_mail_schema
from billing import schema as billing_schema
from smart_account import schema as smart_account_schema
import graphene
import logging

logger = logging.getLogger(__name__)

class Query(ve_pagomovil_schema.Query, bolivia_qr_schema.Query, users_schema.Query, UnifiedTransactionQuery, MonthSummaryQuery, CategoryPromptQuery, send_schema.Query, send_schema.LinkInviteQuery, payments_schema.Query, ramps_schema.Query, payment_accounts_schema.Query, pending_payin_schema.PendingPayinQuery, payroll_schema.Query, p2p_exchange_schema.Query, exchange_rates_schema.Query, conversion_schema.Query, cusd_plus_schema.Query, cusd_plus_crypto_schema.Query, cusd_plus_perps_schema.Query, cusd_plus_trade_export.Query, usdc_transactions_schema.Query, financieras_schema.Query, marketplace_schema.Query, security_schema.Query, presale_schema.PresaleQueries, humanitarian_schema.HumanitarianQueries, notifications_schema.Query, inbox_schema.Query, teams_schema.TeamsQuery, assistant_schema.Query, assistant_memory_schema.Query, assistant_calendar_schema.Query, assistant_gmail_schema.Query, assistant_connections_schema.Query, blockchain_schema.Query, billing_schema.Query, smart_account_schema.Query, agent_tasks_schema.Query, agent_api_schema.Query, futuros_agent_schema.Query, whatsapp_link_schema.Query, agent_mail_schema.Query, web3auth_schema.Web3AuthQuery, graphene.ObjectType):
	# Override the legalDocument field to make it public
	legalDocument = users_schema.Query.legalDocument
	# Expose the user query
	user = users_schema.Query.user

class Mutation(
	users_schema.Mutation,
	CategoryMutations,
	telegram_verification_schema.Mutation,
	sms_verification_schema.Mutation,
	send_schema.Mutation,
	payments_schema.Mutation,
	ramps_schema.Mutation,
	ve_pagomovil_schema.Mutation,
	bolivia_qr_schema.Mutation,
	payment_accounts_schema.Mutation,
	pending_payin_schema.PendingPayinMutation,
	payroll_schema.Mutation,
	p2p_exchange_schema.Mutation,
	exchange_rates_schema.Mutation,
	usdc_transactions_schema.Mutation,
	financieras_schema.Mutation,
	marketplace_schema.Mutation,
	cusd_plus_schema.Mutation,
	cusd_plus_crypto_schema.Mutation,
	cusd_plus_perps_schema.Mutation,
	security_schema.Mutation,
	presale_schema.PresaleMutations,
	humanitarian_schema.HumanitarianMutations,
	notifications_schema.Mutation,
	inbox_schema.Mutation,
	teams_schema.TeamsMutation,
	assistant_schema.Mutation,
	assistant_memory_schema.Mutation,
	assistant_calendar_schema.Mutation,
	assistant_gmail_schema.Mutation,
	assistant_connections_schema.Mutation,
	blockchain_schema.Mutation,
	billing_schema.Mutation,
	smart_account_schema.Mutation,
	agent_tasks_schema.Mutation,
	agent_api_schema.Mutation,
	futuros_agent_schema.Mutation,
	whatsapp_link_schema.Mutation,
	agent_mail_schema.Mutation,
	web3auth_schema.Web3AuthMutation,
	graphene.ObjectType
):
	pass

class Subscription(
	p2p_exchange_schema.Subscription,
	graphene.ObjectType
):
	pass

# Register all types
from users.graphql_views import UnifiedTransactionType
types = [
	users_schema.UserType,
	users_schema.AccountType,
	users_schema.CountryCodeType,
	users_schema.BusinessCategoryType,
	users_schema.LegalDocumentType,
	# Achievement system types
	users_schema.AchievementTypeType,
	users_schema.UserAchievementType,
	users_schema.InfluencerReferralType,
	users_schema.TikTokViralShareType,
	users_schema.InfluencerStatsType,
	UnifiedTransactionType,
	send_schema.SendTransactionType,
	payments_schema.InvoiceType,
	payments_schema.PaymentTransactionType,
	ramps_schema.RampAvailabilityType,
	ramps_schema.RampPaymentMethodCatalogType,
	ramps_schema.RampPaymentMethodType,
	ramps_schema.RampQuoteType,
	ramps_schema.RampOrderType,
	ramps_schema.RampOrderStatusType,
	ramps_schema.RampUserAddressType,
	blockchain_schema.PendingAutoSwapType,
	p2p_exchange_schema.P2POfferType,
	p2p_exchange_schema.P2PTradeType,
	p2p_exchange_schema.P2PTradePaginatedType,
	p2p_exchange_schema.P2PMessageType,
	p2p_exchange_schema.P2PPaymentMethodType,
	p2p_exchange_schema.P2PUserStatsType,
	exchange_rates_schema.ExchangeRateType,
	conversion_schema.ConversionType,
	usdc_transactions_schema.USDCDepositType,
	usdc_transactions_schema.USDCWithdrawalType,
	usdc_transactions_schema.UnifiedUSDCTransactionType,
	# Security types
	security_schema.IdentityVerificationType,
	security_schema.UserDeviceType,
	security_schema.AMLCheckType,
	# Presale types
	presale_schema.PresalePhaseType,
	presale_schema.PresalePurchaseType,
	presale_schema.PresaleStatsType,
	presale_schema.UserPresaleLimitType,
	# Humanitarian aid types
	humanitarian_schema.HumanitarianCampaignType,
	humanitarian_schema.HumanitarianDonationType,
	humanitarian_schema.HumanitarianReleaseType,
	humanitarian_schema.HumanitarianProofLinkType,
	humanitarian_schema.HumanitarianVolunteerApplicationType,
	payroll_schema.PayrollRunType,
	payroll_schema.PayrollItemType,
]

schema = graphene.Schema(
	query=Query,
	mutation=Mutation,
	subscription=Subscription,
	types=types
)

__all__ = ['schema'] 
