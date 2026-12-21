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
  screening step: the model that writes is checked by a second model call (the
  errands' `_allowed_case` pattern) and by code filters, exactly as in WhatsApp.
- First version: new mails, replies in the thread, and attachments.

## What she approves (one question per tarea)

Code writes the question (`confirm.ask`, kind `mail_errand`), never the model:

- each recipient address, marked when she already has mail from them;
- the subject and the exact first mail, in «»;
- each attachment by file name and the mail it comes from;
- «Busco:» the goal, «De ti solo cuento:» what may be shared;
- the limits: «Hasta N correos en total, durante D días. No pago, no reservo,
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
- Total size within SES's 40 MB raw limit (keep 20 MB to be safe).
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
- A configuration set sends bounce and complaint events to SNS, then to a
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
