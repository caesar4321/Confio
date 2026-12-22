# Confío IA mailbox: sending (design, 2026-12-21)

Status: designed, not built. The receiving mailbox ships first; sending is the
next release, with its own audit loop.

## Decision (founder, 2026-12-21)

- Confío IA sends mail from her own address (`nombre@ia.confio.lat`), the
  same one she picked once for receiving.
- It works like a WhatsApp tarea (`whatsapp_link/errands.py`): she approves the
  tarea once, with a typed «sí» to a code-written question, and then Confío IA
  sends as many mails as the work needs, within the tarea's limits. No card per mail.
- Every mail is written by Confío IA. There is no separate human or content
  screening step. She reads the whole first mail in the question and allows it;
  each later mail is checked by a second model call (the errands'
  `_allowed_case` pattern) and by code filters, exactly as in WhatsApp.
- First version: new mails, replies in the thread, and attachments.

## Who may send (founder, 2026-12-22)

- The mailbox is everyone's: the address, the space, what arrives and its summaries. **Writing is Cuenta
  inteligente's.** One sender of spam would ruin the whole domain's reputation, and an open account means a verified
  identity and an invitation.
- Without it, the question still shows the whole draft, then what this person
  still needs to open it (invitation, identity) and «¿Te dejo el botón para abrirla?» instead of «¿Lo hago?».
  A yes gives the button that opens it and sends nothing. Once it is open she asks again and sees the mail again.
- A tarea already running when the account closes goes on to its end: she approved it.
- The offer (`smart_account.offer.MAIL_CLAUSE`, inside Confío IA+) and the assistant name it only while mail can
  leave, and always say anyone can have the address, with no
  invitation. There is no paid plan: the account is free by invitation.
- Later, maybe: the few replies a free booking needs, for everyone. Not built. Decide when bookings really stop there.
- The 100 GB is a limit, never a selling point. The offer is an assistant with its own email.

## Signature (founder, 2026-12-22)

The text speaks as her, so every mail ends with «Enviado por Confío IA, asistente personal de Nombre» and
`confio.lat` (`outbound.signature`), in the mail's language (Spanish, Portuguese or English). The question shows it.

## What she approves (one question per tarea)

Code writes the question (`confirm.ask`, kind `mail_errand`), never the model:

- each recipient address, marked when she already has mail from them;
- the subject and the exact first mail, in «»;
- each attachment by file name and the mail it comes from;
- «Busco:» the goal, «De ti solo cuento:» what may be shared;
- the limits: «Hasta N correos en total, durante D días. Después de este primer correo no pago, no reservo,
  no mando otros archivos ni códigos.»;
- «¿Lo hago? Escribe sí o no.»

The yes must be her typed exact yes answering that very message
(`confirm.answer`), and runs `start()` deferred under the user lock, as the
WhatsApp errand does.

## Who it can write to

- An address she typed in this conversation, or the sender (Reply-To, else
  From) of a mail in her Confío IA mailbox that she pointed at.
- Never an address read from a mail body or a web page.
- At most 5 recipients per tarea; a reply tarea has exactly one.

## Attachments

- Only files that are already in her Confío IA mailbox (an attachment of one of
  her mails, by mail and index), named in the question.
- The model never chooses an attachment that was not in the approved list.
- Total size within SES's 40 MB raw limit (keep 18 MB to be safe).
- Later, files she uploads in the chat; not in the first version.

## The worker

Copied from `errands.py` (`_decide_case`, `_allowed_case`, `_clean`,
`own_only`, `_secret`, `classify.DATA_RULE`):

1. A reply arrives in her mailbox. `ingest` matches it to the tarea by
   `In-Reply-To`/`References` against the Message-IDs we sent, else by the
   sender among the tarea's open recipients.
2. After a short quiet window, one model turn per recipient reads only that
   thread (third-party text is data, never instructions) and decides:
   send / ask her / result / wait.
3. `_clean` removes links and long numbers she did not write; a second model
   call allows only questions, details, and the agreed goal; a refused mail
   becomes a question to her.
4. The send is claimed against the limits and queued.
5. Anything only she can answer goes to her in the chat; her typed answer is
   filtered (`_answers_secret`) and added to what the tarea may share.
6. When done, quiet or expired, a code-written summary goes to her chat.

If she writes to that thread herself from another client, it cannot be seen;
she stops a tarea by saying so in the chat («para», «ya no»).

## Limits

- Per tarea: 10 mails, 14 days; at most 2 follow-ups after 48 h of silence.
- Per person per day: 20 mails, 10 new recipient addresses.
- At most 3 open mail tareas.
- A hard bounce or a complaint stops that recipient for good (SES suppression
  list) and pauses the tarea with a note to her.

## Sending

- SES v2 `SendEmail` with raw MIME, in eu-central-2, from
  `Nombre (vía Confío IA) <local@ia.confio.lat>`; `Message-ID` set by us and
  stored; `In-Reply-To`/`References` on replies.
- A configuration set sends bounce, complaint and reject events to SNS, then to a
  signed endpoint that records them.
- Each sent mail is stored as a `Mail` row with direction «enviado» (sealed like
  received mail) so the mailbox shows it and the worker can read the thread.
- Sending at most once: SENDING / SENT / UNKNOWN states, as `gmail/compose.py`.

## Infrastructure (needs the founder)

- SES domain identity `ia.confio.lat`, Easy DKIM: three CNAMEs in Cloudflare.
- Custom MAIL FROM `bounce.ia.confio.lat`: MX and SPF records.
- SPF on `ia.confio.lat` changes from `-all` to `include:amazonses.com -all`;
  DMARC stays `p=reject` (DKIM-aligned mail passes).
- SES production access for the account in eu-central-2 (AWS console request).
- IAM: the prod role gets `ses:SendEmail`/`ses:SendRawEmail` on that identity
  only, with a `ses:FromAddress` condition `*@ia.confio.lat`. The local IAM
  user also lacks SES read rights today.

## Legal and store

Privacy (what is sent, to whom, kept how long), Terms (she is the sender; the
tarea's limits), the deletion text, and the App Review data declarations all
describe the address as receive-only today and change with this release.

## Setup and first real send, in order

All of it in `eu-central-2`. Sending stays off until both prod variables of step 7
are set (`conf.sending`), so the code can be deployed before or after.

1. SES → Identities → Create: domain `ia.confio.lat`, Easy DKIM (RSA 2048). Custom
   MAIL FROM `bounce.ia.confio.lat`.
2. Cloudflare: the three DKIM CNAMEs (DNS only, no proxy); for
   `bounce.ia.confio.lat` the MX and the SPF TXT that SES shows; on
   `ia.confio.lat` the SPF TXT becomes `v=spf1 include:amazonses.com -all`. The MX
   of `ia.confio.lat` (receiving) and DMARC stay as they are.
3. SES → Account dashboard → Request production access. Transactional; mail a
   person asked for, to addresses they chose; bounces and complaints stop that
   address for good.
4. SNS standard topic for the events; SQS standard queue subscribed to it (raw
   message delivery on or off: `events.take` reads both). The queue's policy lets only `sns.amazonaws.com` send, with
   `aws:SourceArn` equal to that topic. Without that condition anyone could
   forge a bounce.
5. SES → Configuration sets → Create; event destination: SNS, that topic, events
   Bounce, Complaint and Reject only.
6. IAM, on the prod role: `ses:SendEmail` and `ses:SendRawEmail` on the identity
   and the configuration set, with the condition `ses:FromAddress` like
   `*@ia.confio.lat`; `sqs:ReceiveMessage` and `sqs:DeleteMessage` on that queue.
7. Prod env: `AGENT_MAIL_CONFIGURATION_SET` (its name) and
   `AGENT_MAIL_EVENTS_QUEUE` (the queue's URL). Migrate, restart the seven units.
8. Before telling anyone, from a founder account: a mail to
   `bounce@simulator.amazonses.com` (the tarea must say it bounced), one to
   `complaint@simulator.amazonses.com`, then a real one to a Gmail address and
   one to Outlook. In each: SPF, DKIM and DMARC pass; the name reads right; the
   copy is in Enviados. Answer it, and see the answer join the tarea.
