# Fío full-body scenes

The app uses the same studio rig as the florist film, extended with hind legs, feet and a tail. The renderer lives in Confio-Marketing under `fio/app_motion.py`. From that project run `bash fio/pack_app.sh` to produce the transparent 4 × 3 sheets. Copy the 11 PNGs in `build/fio-life/assets` to `apps/src/assistant/fio/body` together. The app does not run Blender.

| Scene | Source of truth | Behavior |
| --- | --- | --- |
| welcome | First assistant meeting, guide step meet | Run into the greeting |
| brief | Most recent server-authored daily brief under 12 hours old | Carry a calendar |
| listen | Held voice note or unmuted listening call | Raise the ear |
| search | Successful WhatsApp history tool event during a pending answer | Sniff for clues |
| negotiate | Active quote errand with an open target, valid grant and consent | Put on glasses and focus |
| deal | Latest completed quote summary, under one hour old, with explicit lower price | Wag and wave |
| wait | Open or unsigned payment, payment confirmation, recipient claim | Sit and wait |
| paid | Confirmed, completed or paid receipt or paid payment intent | Two hops |
| alert | Wrong network, transfer in review or uncertain payment result | Look around |
| failed | Task error, failed or reverted payment | Lower ears with the existing recovery text |
| sleep | Typing with the keyboard open or assistant docked during another task | Rest quietly |

The client asks for `fioActivity` separately from the thread. Roll out the Django code before the app. No database migration is needed. Only authenticated personal contexts can return activity. The search indicator is a five-second per-user event in Django cache, sampled while a request is pending. Fast answers may skip the pose. A shared cache is needed across workers. Negotiation and latest-message notices refresh with the active chat. A contact's final quote must contain a complete same-currency price reduction, such as “Antes MXN 550, ahora MXN 490”. Generic marketing text, conditional offers, and model summaries alone do not count. No additional language model calls are involved.

These signals control presentation only. Keep prompts, review warnings and receipt status visible. Never initiate payments, resend messages or change risk decisions from a scene. The alert is a prompt for review and makes no fraud determination.

For release, verify with a signed-in test build on a small phone. Check reduced motion, foreground recovery, account switching, the busy keyboard and human handoff. Exercise notices with the server change present and with an older server. Use sandbox recipients and never trigger real transfers just to see a pose.
