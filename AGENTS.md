# Confío development review

Apply to manual development requests and automated changes, including fixes, features, UI, product decisions and refactors. Routine checks, reading and explanations do not require a meeting. Respect the user's instructions, existing approvals and release gates.

## Before implementation

Julian requests independent role agents and multi-model review. On the maintainer Mac, run the workflow in the separate sibling Confio-Marketing checkout. Read pipeline/TEAM.md there. Use python3 -I tools/team.py from that checkout. Keep the application checkout separate. Use a unique, non-sensitive stable ticket ID, reusing it on retries.

- Start with start ID product "Anonymous question" for application work or start ID code "Anonymous question" for infrastructure. Append urgent only for an urgent repair. Routine development uses the full panel. Urgent repairs launch Gemini as a background advisor without waiting for it. Keep independent engineering and safety checks.
- Read brief for each requested role and check past outcomes. Give each Codex role its own fresh context. Run review before logging proposals. During design use only anonymous public scenarios and never send code. Source sharing is limited to the post-implementation procedure below. Never share customer data, messages, logs, credentials, private local filesystem paths, identity, financial records or actual user screenshots with external reviewers. Never enable paid fallback or install subscriptions on servers.
- Obtain independent proposals, rebuttals and a decision per TEAM.md. Use the prescribed independent replacement for unavailable subscription seats. Record evidence, minority objections, one measurable outcome and verification. Run gate before implementing. If the companion checkout is unavailable, document the gap and use independent local reviews. Never fabricate participation or approval.
- For any visible change, also give a fresh independent designer anonymized rendered screens before implementation details. Review small Android and iPhone layouts, keyboard, large type, accessibility, ES/PT, loading, empty, error and recovery states. Fix and recheck. Distinguish device, simulation and unverified coverage.

## Before delivery

Reproduce the problem, add regression coverage, check scope, permissions, data integrity, secrets and user flows, run relevant tests and builds, then repeat review after fixes. Preserve unrelated work. Attach product fio to a product decision for contextual monitoring and keep the exact revision and verification in the development record. Marketing repository metrics do not verify application commits. Late advice informs the next review only. A new serious issue needs separate review. Never let a meeting authorize deployment, payments, account changes or store publication.


## Independent source review after implementation

For every code change follow pipeline/SOURCE_REVIEW.md in the sibling checkout after the design gate. Stop for unrelated staged work and preserve it. Stage only the reviewed paths here. From Confio-Marketing run python3 -I tools/source_review.py prepare app index --preview and follow the companion procedure. Stop before transmission if screening flags anything or fails. Send the exact scoped code diff with source context, including private implementation logic, only through the checked subscription adapters after local privacy screening and inspection. Run a fresh Codex review independently. Fix findings, re-stage, retest and repeat on the final tree. Urgent review keeps Gemini advisory. Require separate documented replacements for unavailable required seats. Check the receipt against the exact staged tree and its base before committing and again against the resulting commit before any push. Repeat review after any change to either tree. A receipt grants no permission to commit, push or release. Existing user authorizations and release gates still apply. If the companion or scans are unavailable keep changes local and report the missing review. Never disable existing Git checks.
