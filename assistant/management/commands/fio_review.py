"""On-demand, read-only. No message text, payment details or phone numbers in output."""
from collections import Counter, defaultdict
from datetime import timedelta
import json
import re

from django.core.management.base import BaseCommand
from django.db.models import F, OuterRef, Subquery
from django.utils import timezone

from achievements.models import UserReferral
from assistant.fio_help import loan, BALANCE, MISSING
from assistant.fio_work import real_people
from assistant.models import AssistantTurn
from ramps.models import RampTransaction
from users.models_analytics import FunnelEvent
from whatsapp_link.models import WhatsAppLink

TOPICS = {
    'balance': r'\bsaldo|balance|dinero|bono|confio dollar',
    'transfer': r'envi|recib|receb|transfer|remesa|remessa',
    'shopping': r'compra|tienda|loja|amazon|mercado ?libre',
    'topup': r'recarg|recarreg|deposit|depósit',
    'connections': r'whatsapp|vincul|correo|conecta',
}


def report(hours=24):
    now = timezone.now()
    since = now - timedelta(hours=hours)
    people = real_people().order_by()
    users, loans, flags, turns, help_counts = {}, set(), defaultdict(set), Counter(), Counter()
    repeats = Counter()
    rows = AssistantTurn.objects.filter(user__in=people, conversation__user_id=F('user_id'),
        conversation__business__isnull=True,conversation__account__account_type='personal',
        user_message_id__isnull=False,created_at__range=(since,now))
    for u, name, cid, body, tools, error, reply, meta in rows.values_list(
            'user_id','user__username','conversation_id','user_message__body','tools','error',
            'reply_message_id','reply_message__metadata').iterator():
        users[u] = (name,cid)
        turns[u] += 1
        text = body or ''
        if loan(text):
            loans.add(u)
        if BALANCE.search(text) and MISSING.search(text):
            flags[u].add('missing_balance')
        if error or not reply:
            flags[u].add('check_reply')
        for tool in tools or ():
            if isinstance(tool,dict) and tool.get('ok') is False:
                flags[u].add('check_tool')
        if (meta or {}).get('fio_help'):
            help_counts[meta['fio_help']] += 1
        for topic, pattern in TOPICS.items():
            if re.search(pattern,text,re.I):
                repeats[u,topic] += 1
                if repeats[u,topic]>=3:
                    flags[u].add('repeat_'+topic)
        if re.search(r'podr[ií]an agregar|deber[ií]an|me gustar[ií]a que|ser[ií]a bueno|sugiero|sugestão|feature request',text,re.I):
            flags[u].add('suggestion')
    sources = {}
    for uid,cohort in UserReferral.objects.filter(referred_user_id__in=loans).order_by('created_at').values_list(
            'referred_user_id','cohort'):
        if cohort:
            sources.setdefault(uid,cohort)
    for uid,source,channel in FunnelEvent.objects.filter(user_id__in=loans,event_name='signup_completed').order_by(
            'created_at').values_list('user_id','source_type','channel'):
        if uid not in sources or sources[uid]=='unknown':
            sources[uid] = source or channel or 'unknown'
    for uid in WhatsAppLink.objects.filter(user__in=people,state='failed',reason='timeout',
            updated_at__gte=since).values_list('user_id',flat=True):
        flags[uid].add('wa_timeout')
    stages=defaultdict(list)
    for uid,props in FunnelEvent.objects.filter(user__in=people,event_name='whatsapp_link_funnel',
            created_at__gte=since-timedelta(minutes=20)).order_by('created_at').values_list('user_id','properties'):
        stage=(props or {}).get('stage')
        if stage=='code_asked':
            stages[uid]=[]
        if stage in ('code_shown','code_copied','whatsapp_opened','open_failed','code_rotated'):
            stages[uid].append(stage)
    personal = RampTransaction.objects.filter(actor_business__isnull=True, direction='on_ramp')
    newest = personal.filter(actor_user_id=OuterRef('actor_user_id')).order_by('-created_at','-pk')
    failures = personal.filter(actor_user__in=people, status='FAILED', updated_at__gte=since,
                               pk=Subquery(newest.values('pk')[:1]))
    for uid, detail in failures.values_list('actor_user_id', 'status_detail'):
        flags[uid].add('cancelled' if detail == 'cancelled_by_user' else 'topup_failed')
    from inbox.models import SupportConversation
    for uid,name,cid in SupportConversation.objects.filter(user_id__in=set(flags)-set(users),
            business__isnull=True,account__account_type='personal',account__account_index=0).values_list(
                'user_id','user__username','pk'):
        users[uid]=(name,cid)
    priorities=[]
    for u in flags:
        if u not in users:
            continue
        level=0 if flags[u]&{'missing_balance','check_reply','topup_failed'} else 1 if flags[u]&{'wa_timeout','check_tool','cancelled'} else 2
        item=dict(priority=level,username=users[u][0],conversation=users[u][1],signals=sorted(flags[u]))
        if 'wa_timeout' in flags[u]:
            item['last_attempt']=dict(Counter(stages[u]))
        priorities.append(item)
    return dict(hours=hours,users=len(turns),turns=sum(turns.values()),loan_users=len(loans),
                signup_source=Counter(sources.get(u,'unknown') for u in loans),
                guidance=help_counts,review=sorted(priorities,key=lambda i:(i['priority'],i['conversation'])))


class Command(BaseCommand):
    help = 'Private Fío review queue and loan intent by signup cohort. No outbound actions.'

    def add_arguments(self, parser):
        parser.add_argument('--hours',type=int,default=24)

    def handle(self,*args,**opts):
        self.stdout.write(json.dumps(report(max(1,min(720,opts['hours']))),ensure_ascii=False))
