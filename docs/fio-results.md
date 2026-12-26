# Fío results and invitations

Release the server with assistant migration 0021 before the mobile build. Restart the web and worker processes that write assistant messages. Existing Cuenta inteligente invitation eligibility and consumption stay with smart_account.invitations. The feature uses the existing invite worker and requires no public result endpoint. No historical message backfill runs.

## Product checks

* Use personal accounts in Spanish and Brazilian Portuguese. With a recent result, tap Fío and check the recent list. Open a task from a new chat. A chat suggestion fills the composer for review.
* Split 1,140 between five with 240 excluded for person one. Expect 180 and four amounts of 240. Add itinerary stops and check that an overnight itinerary is rejected. Only the headcount or stop count and numeric parameters travel to the calculation. The ledger keeps the outcome type, owner, timestamp and deduplication key.
* Preview a card. Verify the image and text on physical iOS and Android devices before release. Group details are editable, off by default and limited to the latest reply excerpt. Review truncated text before inclusion. Confirm that closing an unsent preview records no tap. Verify the invite QR without posting publicly. At three results in seven days the weekly card is available, with a Sunday shortcut. There is no automatic public sharing.
* On a second device, follow a link, complete onboarding, check referral attribution, then complete a task. An existing signed-in user can try a task without counting as a new signup. Attribution relies on existing invite links and install matching. Dedupe, privacy settings and lost tags can leave unmatched visits.

## Measurement

See the admin Share cards section or run `python manage.py fio_funnel --days 28`. The summary counts previews and distinct tapped share tokens. A tap records intent before the system sheet opens. A token may lead to more than one signup. Clicks include anonymous visits, so a test recipient cannot always be identified before login. Matched referrals require the original sharer and token, task campaign, a tap within 30 days before signup and referral attachment within seven days. The click subset only indicates a click on the same share token.

First work counts a recorded non-brief operation within seven days of joining. It includes calculations and successful supported tool lookups. It does not imply a payment, completed purchase or confirmed saving. A reshare is another share tap by a referred member. D7 uses complete La Paz calendar days. Metrics exclude staff, superusers, platform tests and the three founder/official identities. Source deletion can reduce historical totals.
