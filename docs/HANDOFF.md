# PayLink midterm handoff (October 2026)

This is the handoff for the five-table midterm release. For the current feature set, see the [README](../README.md); for hosted setup, see [deployment](deployment.md).

The starting source was b860fd9; the midterm release added immediate equal joint ownership and verified Mac/hosted setup. Preserve ignored .env, .env.hosted, .local data and recording credentials.

The public app is https://paylink-radiant690s-projects.vercel.app. Next.js runs on Vercel, FastAPI on Render, and PostgreSQL 17.11 on Supabase primary-org/paylink (wktoypofpksgbjwtadrn). Hosted database connections use a restricted role, the IPv4 session pooler, and TLS verify-full with the official CA. Render is on a free plan and can sleep; warm health/login before recording.

Current Mac evidence: 26 real database/API tests, 13 local Chromium groups, and nine hosted browser groups passed. Both local and hosted reconciliation found zero discrepancies. Local PostgreSQL 16.15 is an isolated native Homebrew cluster for integration tests, not the recording destination. Linux results are historical.

Read docs/validation.md for scope, deployment.md for destinations/configuration, submission_guide.md for the four milestones and complete video script, and recording-demo.sql for read-only live SQL. The representative receipt and exact before/after snapshot are in artifacts/hosted-browser-results.json; later transfers change current balances.

Private synthetic Sai/Siddhardth passwords are in .local/recording-users.json, excluded from Git. The login page now exposes explicitly public quick-test buttons for Sai (User 1) and Siddhardth (User 2). PUBLIC_DEMO_ENABLED=true on Render enables only these two usernames; NEXT_PUBLIC_DEMO_ENABLED=true on Vercel shows the buttons. No password entry or reseeding is needed; existing balances/history remain. Do not seed the published local password into Supabase, expose credentials in screenshots, or run local admin fixtures/plan benchmarks remotely.

The five domain tables remain users, banks, bank_accounts, account_holders and transfers. Joint-owner addition uses one bridge row, locks target user before account, enforces the four-account limit, and grants equal visibility/spending immediately. Invitations and removal are future work. Existing transfer functions retain UUID-ordered row locks, actor-scoped idempotency, atomic debit/credit/event, and rollback.

Documents and ER sources are in docs/ with matching PDF/Word/HTML exports. Sai/Siddhardth ownership is a proposed split for review and explanation, not verified historical contribution. Preserve the accurate Codex disclosure. Actual team contribution statements and course AI-policy compliance remain the team's responsibility; do not invent them.

Registration creates a default $200 checking account and ownership atomically. Additional accounts also open with $200. PayBot offers signed-in users read-only answers about their accounts and activity without moving funds or making account changes.
