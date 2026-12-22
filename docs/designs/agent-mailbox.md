# Design: a mailbox for Confío IA (agent mailbox)

Date: 2026-12-20
Status: DECIDED (founder, 2026-12-20). Zurich receiving tested and working; the test setup was deleted. Nothing is
built or deployed.
Related: `assistant-mail-calendar.md` (Gmail pilot), `agent-task-cards.md` (server-filled cards),
`comprar-marketplace.md`, the hands-off account and the best-effort bookings.

The repository is public. This document holds no user data, addresses of real people or mail content, and
none may be added.

---

## 0. Summary

Confío IA already does work for people on other websites. It books stays and tables, buys in stores, and pays by
Pago Móvil, SPEI or QR. The confirmations, receipts, codes and replies for that work go to the person's own
mail, where the agent cannot see them. The only exception is the up to 100 Gmail pilot users. That is why many
of the agent's own notes end with "revisa tu correo" (`agent_tasks/notes.py`).

**Decision:** every person gets a real mailbox that belongs to their assistant, at
`maria.perez@ia.confio.lat`. The agent uses it when it signs up, books or buys for them. Mail that arrives is
**kept as mail**: the person can open their mailbox in the app and read it, and the assistant can search it and
tell what matters in the chat. Each person has a storage quota. When it is full, the oldest mail is deleted
first. Their own Gmail stays as it is. Nothing moves from Gmail; the new address is for work the agent does.

This is the same idea as Pickle's own mail. Pickle added «피클 메일» to its Terms, effective 2026-12-11: its own
address and mailbox, with the AI reading, sorting and sending, and mail sent by the AI counting as the user's
act. It fits Confío better than Pickle, because our agent already does the tasks that produce the mail.

**Why now:** it needs no Google verification, no CASA and no 100-person cap. It can be live for everyone.

| Decision | Chosen |
|---|---|
| Subdomain | `ia.confio.lat` |
| Address format | Picked by her once in the app, never changed |
| Sending in v1 | Receive only |
| Sign-in codes | Used only when a task is waiting for that code; what the code unlocks is governed by actions, not by a domain list (section 7) |
| Storage | Full mail kept, per-person quota, oldest deleted first (section 8) |
| Region fallback | Not needed: Mail Manager receives in Zurich (tested 2026-12-20) |

---

## 1. The gap today (from the code)

| Where | What happens now | With the mailbox |
|---|---|---|
| `reserve.guest_details` | The booking form gets the login email. Apple private-relay and `.invalid` addresses are dropped, so those people book with no email | The form gets the Confío address. Everyone has one |
| `notes.py`: `unpaid`, `request_unclear`, `ACCOUNT_NOT_PAID`, `ACCOUNT_PAUSED`, `ACCOUNT_WAIT_EXPIRED`, `ACCOUNT_UNREAD`, `REPORT_UNCLEAR` | "Revisa tu correo" whenever the page did not show the confirmation | The agent reads the confirmation itself and says whether the booking exists, waits for payment or was cancelled |
| Store orders (`agent_tasks/manage.py`) | Shipping and delivery mails go to the person; the agent learns nothing after checkout | The order follows itself: "Tu pedido salió", "Llega mañana" |
| `otp` card (`service.py` reason `otp`) | The person must find the code and type it | For accounts opened with the Confío address, the code arrives where the waiting task can use it (section 7) |
| Gmail pilot | Reads the person's whole inbox; capped at 100, verification and CASA pending | Unchanged. The two coexist |

---

## 2. What it is and is not

It is:
- a real mailbox per person: an address, the mails, a list to read them in the app, a quota;
- read by the assistant for that person only: matched to tasks, searchable, told in the chat when it matters;
- used by the agent on forms it fills for a task the person started. The person may also give the address out
  themselves.

It is not, in v1:
- a sending service. Receive only (section 6);
- a mail client with folders, labels or compose;
- a place to move a bank or work address to. Nothing stops it, but the app does not suggest it.

---

## 3. Addresses

**Subdomain, never the main domain.** Mail under `confio.lat` itself carries the reputation of our login, legal
and support mail. `ia.confio.lat` gets its own MX, SPF, DKIM and DMARC, so its reputation can fall without
dragging the main domain along.

**Format: she picks it, once** (founder 2026-12-21), e.g. `maria.perez@ia.confio.lat`, so she can remember and
hand it out herself. 3–30 characters: letters, digits and single `.`, `-` or `_` between them, with at least one
letter; accents are dropped and case ignored. `maria.perez`, `maria_perez` and `mariaperez` count as one name, so
nobody gets a look-alike of someone else's. Role and Confío names are reserved (`agent_mail/addresses.RESERVED`,
and anything containing confio, admin, soporte, support, seguridad, security, oficial or official). The app
suggests free names from her verified name. It never changes once taken: sites she gave it to keep writing to it.
(Superseded: the first design generated `name.k7m2` with a random suffix.)

**Lifecycle.** Nothing is made until she picks her address on the mailbox screen; the agent's forms use her
account email until then, and the assistant tells her where to pick one. It is not created at sign-up. It never moves to another person: after account
closure it is retired and mail to it bounces, like retired wallet addresses. Confío can pause an address for
abuse; mail to a paused address is refused at the door.

---

## 4. Receiving: AWS in Zurich

Checked on 2026-12-20:
- **Classic SES receiving is not available in `eu-central-2`.** `ses describe-active-receipt-rule-set` returns
  `InvalidAction` there, and `inbound-smtp.eu-central-2.amazonaws.com` has no DNS record. Frankfurt
  (`eu-central-1`) and Ireland (`eu-west-1`) have one.
- **SES Mail Manager receives mail in `eu-central-2`: verified 2026-12-20.** An open ingress point
  (`*.mail-manager-smtp.eu-central-2.amazonaws.com`) took a test mail from Gmail to a test subdomain. The mail
  was written to an S3 bucket in `eu-central-2` with SPF checked (`Received-SPF: pass`). The test set (bucket
  `confio-agent-mail-test-eu-central-2`, role `confio-mailmanager-test-s3`, traffic policy, rule set, ingress
  point, MX `mailtest.confio.lat`) was deleted the same day.
- SES sending launched in Zurich in 2025-06, for later.

**Plan, all in `eu-central-2`:**

```
MX ia.confio.lat → Mail Manager ingress point (Zurich)
  → traffic policy: refuse if SPF and DKIM both fail, refuse over 25 MB, refuse to paused/retired addresses
  → rule set: write raw MIME to S3 under in/ (SSE-KMS, own key)
  → Celery `agent_mail.poll` every 20 s: file it in the person's mailbox, index it, match to tasks, enforce the quota
```

**If Zurich ingress fails: no mail server of our own.** Running our own MX means owning spam filtering, TLS
certificates, uptime (mail bounces while it is down), patching and IP reputation, on a team of one. That cost is
out of proportion to the feature. The options left are:

| Option | What it means | Cost |
|---|---|---|
| A. Mail Manager in Frankfurt, store in Zurich | Mail passes through Frankfurt on its way in and is written to the Zurich S3 bucket. At rest it is only in Zurich. Whether a Frankfurt rule can write straight to a Zurich bucket is **not verified**; if not, a small Lambda moves it and deletes the Frankfurt copy | A region-rule exception for transit only. Founder's call |
| B. Wait | Ship nothing until Mail Manager ingress works in Zurich | Time |

Recommended, if needed: A. It is the only exception to the `eu-central-2` rule in this design, it covers transit
only, and it is for the founder to grant.

---

## 5. Reading, searching and telling

Reuse the Gmail pilot instead of a second pipeline:
- text extraction (`assistant/gmail/text.py`), the case classifier (`assistant/gmail/cases.py`) and the chat
  tells and push caps (`assistant/gmail/chat.py`);
- third-party content stays data: a mail never gives the agent instructions, changes a payee or approves
  anything. Same guard as for pages (`agent_tasks/guard.py`).

**Matching to a task first.** A mail is matched to the person's open or recent agent tasks by DKIM-signed
sender domain (the task's site), references seen on the site's pages, and time. A matched mail updates that
task: confirmed, payment due, shipped, cancelled. The task's card or note changes accordingly. That replaces
"revisa tu correo" with an answer.

**Unmatched mail** goes through the Gmail classifier. It is told only if it matters (a due payment, a change to
something booked).

**Search.** The assistant gets a mailbox search tool, like the WhatsApp search tool, so "¿llegó la factura del
hostal?" is answered from the mailbox.

---

## 6. Sending (later, not v1)

v1 receives only. When sending is added:
- only a reply in a thread a task started, or a new mail to a business the person names for an open task;
- always through a server-filled confirmation card (`agent-task-cards.md`) with recipient, subject and full
  text, plus a `binding` digest so the tap sends exactly what was shown. The agent never sends on its own;
- From: `María Pérez (vía Confío IA) <maria.perez@ia.confio.lat>`;
- per-person and per-domain daily limits, the SES suppression list, and a pause on bounces and complaints;
- SES in `eu-central-2`, DKIM on `ia.confio.lat`, DMARC `p=quarantine` from day one;
- no bulk, no cold outreach, no marketing.

---

## 7. Sign-in codes: by action, not by domain list

A domain blocklist (like `_NEVER` in `agent_tasks/sites.py`) is the wrong tool here. A bank or exchange domain
is not dangerous in itself. A person may well want the agent to pay a bill on their bank's site. What is
dangerous is an action: money leaving, or someone else taking over an account. So the rule is about the code's
moment and about what it unlocks, not about who sent it.

**When a code may be used (all must hold):**
1. A task the person started is waiting for a code right now: its state is `needs_person` with reason `otp`,
   because the site's page asked for one.
2. The mail's DKIM-signed domain belongs to that task's site. The display name and `From` text do not count.
3. It arrived after the page asked, within 10 minutes, and is used once.

Any other code is just a mail in the mailbox. It is told to the person if it looks unexpected ("Llegó un código
de {site} que no pedí yo") and never used.

**What a code unlocks is governed by the action rules that already bind the agent, for any site:**
- money leaves only by the owner's confirmation or signature, on a card whose `binding` pins the payee and the
  amount (`agent-task-cards.md`). The hands-off account pays only within the owner's Card rule;
- security changes are never made by the agent without a card the person approves for exactly that change:
  password, the account's email or phone, adding a device, 2FA settings, adding a payee. The judge
  (`agent.judge`) classifies a press as one of these from the page. Code checks facts only, no word lists.
- password-reset mail is never acted on unless the person asked for that reset in the chat.

**Out of scope here:** whether the agent may drive bank sites at all. Today `sites._NEVER` blocks banks,
exchanges, mail providers and the state for browsing as a whole. Opening banks to the agent under the same
action rules is a separate design (bank sign-in, the bank's terms, liability). The part of `_NEVER` that blocks
internal and private hosts (`.local`, `.internal`, `nip.io`…) is network security against SSRF and stays
either way.

---

## 8. Storage: a mailbox with a quota

| Data | Where | Kept |
|---|---|---|
| Each mail, raw MIME with attachments | S3 `eu-central-2`, SSE-KMS | Until the person deletes it, the quota pushes it out, or the account is closed |
| Its index (sender, subject, date, size, case, amounts, references, task link) | Postgres, encrypted fields as in `assistant/gmail/crypto.py` | Exactly as long as the mail. Deleted with it |
| What the assistant told in chat | The conversation | As the conversation (answers are context) |
| Address ↔ person | Postgres | Life of the account, then retired, never reassigned |

**Quota:** 100 GB per person (1 GB until 2026-12-22), one server setting (`AGENT_MAIL_QUOTA_BYTES`), not an app release.
The legal texts never state the number (founder, 2026-12-22), so it can change without a new policy version. Size is the raw MIME size.
When a new mail would pass the quota, the oldest mails are deleted, mail and index together, until it fits.
A single mail over 25 MB is refused at the door. The mailbox screen shows how much is used. There is no push
or warning row about it.

The person can delete any mail, or all of them. Account deletion deletes every mail and index row and retires
the address. Mail content is never logged, never sent to ops alerts (Telegram) and never used to train models.
Each mail is read by the model once on arrival, and again only when the person or a task asks about it, by the
providers the Privacy Policy already names for Confío IA.

---

## 9. Legal and store declarations

All published text in Spanish. Drafts go to `docs/drafts/` for review before publishing.

**Terms, new section «Correo de Confío IA»:**
- Confío gives you an address and mailbox for your assistant; mail you or your assistant give it to is yours to
  manage;
- when sending exists: mail the assistant sends from it after you confirm is sent in your name and is your act;
- prohibited: spam, impersonation, illegal content, using it to avoid a ban or limit;
- storage is limited; when full, the oldest mail is deleted;
- Confío may pause or retire an address for abuse, and retires it when the account is closed; addresses are not
  reassigned.

**Privacy Policy, new section:** that mail arriving at the address is stored and read by our systems to carry
out your tasks and answer you; that it stays until you delete it, the quota pushes it out or you close the
account; the providers; storage in Switzerland (`eu-central-2`) (and transit through Frankfurt if option 4A is
taken); how to delete. Kept apart from the Gmail section: Google's Limited Use policy does not apply here.

**Deletion page:** the mailbox is in what account deletion removes.

**Stores:** App Store privacy "Emails or Text Messages" and Play Data safety "Emails", for app functionality,
not tracking. Review the Gmail declarations (still owed) at the same time.

---

## 10. The app

Server only (works on today's builds):
- the agent uses the address on forms;
- matched mail updates task cards and notes;
- chat tells and the search tool.

Next app release:
- in Confío IA → «WhatsApp, correo y calendario», a «Correo de Confío IA» row. It opens the mailbox: the address
  with a copy button, used space, and a list of mails, newest first;
- a mail opens read-only, as plain text with attachments to download. HTML is rendered without remote images or
  scripts, so senders cannot track opens;
- delete one mail or all.

Old builds still work; the mailbox is simply not shown there.

---

## 11. Build order

1. ~~Test Mail Manager ingress in Zurich.~~ Done 2026-12-20: works.
2. DNS for `ia.confio.lat` (MX, SPF, DKIM, DMARC). Needs the founder's Cloudflare access.
3. `agent_mail` app: address and mail models, ingest webhook, index, quota, task matching, search tool. Admin
   registered on `confio_admin_site`, without mail content in admin.
4. `reserve.guest_details` and store sign-ups use the address. The `otp` path reads the mailbox under section
   7. `notes.py` texts that say "revisa tu correo" get a mailbox-aware version.
5. Terms, Privacy and Deletion drafts → counsel → publish.
6. App mailbox screen (next release).
7. Codex audit-and-fix loop, then deploy live for everyone (no waitlist, no default-off flag).
8. Later, separately: sending (section 6).

---

## 11a. Production infrastructure (created 2026-12-21, eu-central-2)

- Bucket `confio-agent-mail`: public access blocked, owner-enforced, SSE-S3 by default (AES256, bucket key), HTTPS-only
  policy. The bucket policy grants the prod instance role `ConfioS3PresignRole` get/put/delete/list; its IAM is unchanged.
- Role `ConfioAgentMailWriter`: trusted by `ses.amazonaws.com` for this account's rule sets; may only `PutObject` under `in/`.
- Mail Manager: traffic policy `confio-agent-mail` (default DENY, ALLOW recipient ENDS_WITH `@ia.confio.lat`, max 25 MiB),
  rule set `confio-agent-mail` (WriteToS3 `in/`), open ingress point `confio-agent-mail`. Its ids and SMTP host are in AWS,
  not here.
- Key: SSM SecureString `/confio/secrets/agent-mail`, `{"key": <Fernet>}`, generated in place and never printed.
- DNS for `ia.confio.lat` (Cloudflare, by hand): MX to the ingress point's host, SPF `v=spf1 -all`, DMARC `p=reject`
  (receive-only domain).
- Prod env, set only at deploy: `AGENT_MAIL_DOMAIN=ia.confio.lat`, `AGENT_MAIL_BUCKET=confio-agent-mail`,
  `AGENT_MAIL_SECRET_NAME=agent-mail`.

## 11b. Built (server, 2026-12-21, not deployed)

`agent_mail/`: models `Mailbox` and `Mail`, `addresses`, `mime`, `ingest`, `codes`, `react`, `search`, `sweep`,
`schema`, `tasks`, `admin`. Wired into `config/settings.py`, `config/schema.py`, `config/admin_dashboard.py`,
`assistant/engine.py` (tool `ask_my_confio_mail`), `agent_tasks/reserve.py` (booking email),
`agent_tasks/operate.py` (mailed code before asking her) and `assistant/gmail/text.py` (`code_spans` split out of
`mask_codes`, same behaviour).

Choices made while building:
- **Intake by polling, not a webhook.** Celery polls `in/` every 20 s on the push worker (oldest first, a 60 s budget a run); reading a mail with a model to tell her runs apart on analytics. There is no public
  endpoint and no SNS signature to verify. A mail leaves `in/` only once it is kept or refused.
- **Recipient** comes from the top `Received: … for <…>` line (the envelope, Bcc included), then
  `Delivered-To`, `To` and `Cc`. **Verified 2026-12-21** with a Bcc'd Gmail test on the production ingress point:
  Mail Manager's own top `Received` line carries `for <prueba.test@ia.confio.lat>`, and `mime.recipients` found it.
- **DKIM** is read only from the topmost `Authentication-Results` written by `amazonses.com`. The test mail showed
  that header exists. **Verified 2026-12-21:** it reads `Authentication-Results: amazonses.com; spf=pass … dkim=pass
  header.i=@gmail.com; dmarc=pass …`, and `mime.dkim_domains` returned `gmail.com`.
- **The agent gives the address on forms only after her app has shown her the mailbox** (`Mailbox.shown_at`, set by
  a build that sends `X-Confio-Mailbox: 1`). Before that, the booking gets her own email, as today. No mail lands
  where she cannot read it.
- **The app shows mail as plain text** (HTML reduced to text), so no remote image, script or tracking pixel loads.
- **Tells:** at most 6 a day in the chat, one push an hour with fixed words. Mail with a code nobody waited for is
  told without being read by a model. Newsletters are kept and not told.
- **Banned or deactivated:** the mailbox is paused (mail refused) and reopened when that ends. **Closed:** mail
  deleted, address retired, never reassigned.
- **App (built, next release):** `apps/src/assistant/mailbox/`. It adds a «Correo de Confío IA» row on the WhatsApp,
  correo y calendario screen. That row opens a screen with the address (copy), the space used, a paginated list,
  each mail as plain text with its files (opened through the share sheet), and delete one or all. Under a mail told
  in the chat there is «Ver correo». The build sends `X-Confio-Mailbox: 1`.
- **Legal drafts:** `docs/drafts/agent-mailbox-legal.md` (Privacy 1.26.0 §10, Terms 1.13.0 §16, Deletion §2, store
  declarations). Not published.
- **Not done yet:** the `notes.py` texts that say "revisa tu correo"; the Terms, Privacy
  and Deletion texts; store declarations; the infrastructure (section 11).

## 11c. Decisions 2026-12-21: Gmail linking closed, forwarding instead

- **Gmail linking is closed** (founder): no new links, no sign-up list, no «Próximamente». The server reports the
  Gmail state `off` once `GMAIL_PILOT_USER_IDS` is empty (`assistant/connections._gmail_state`); asking to link is
  refused with a pointer to forwarding. The new app shows the Gmail block only to someone already linked. The links
  that existed at the switch are disconnected and erased at deploy (`assistant/gmail/oauth.disconnect`: Google revoke,
  token and saved answers deleted).
- **Forwarding is the way in for her own mail.** The mailbox has a guide (`apps/src/assistant/mailbox/ForwardGuide.tsx`)
  for Gmail (web settings, confirmation link that lands in this mailbox) and iCloud (iCloud.com, no confirmation). A
  mail whose own To/Cc do not name her address is flagged `forwarded` (counts only). Forwarded mail is never a sign-in
  code for a task: codes need her address in To and a Date within the window.
- **No server gate on the screen.** A build with the mailbox always shows its card; the release is the gate.
- **The chat is a way in.** `ask_my_confio_mail` gives her address and an «Abrir mi correo» chip, and is offered to a
  capable build before the mailbox exists (asking makes it).
- **Admin dashboard** counts mailboxes (active, address seen, receiving, forwarding, 10+ mails), mails (forwarded, about
  an errand, code typed, told, opened) and paused ones, instead of linked Gmail.

## 12. Not verified

- Mail Manager and S3 prices for our volume. Not looked up yet.
- How often stores and booking sites refuse subdomain or random-looking addresses. To be measured on the
  agent's real sites in step 4.
- Counsel's view on the Terms clauses.
