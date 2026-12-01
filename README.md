# PayLink

A simulated peer-to-peer banking application for **CS 5600 Advanced Database Systems, Fall 2026**. Next.js + TypeScript frontend, FastAPI backend, and a twelve-table PostgreSQL schema hosted on Supabase. No real banks or funds.

**Live app:** <https://paylink-radiant690s-projects.vercel.app> — Next.js on Vercel, FastAPI on Render, and private PostgreSQL on Supabase primary-org/paylink. See the [Explore notebook](https://supabase.com/dashboard/project/wktoypofpksgbjwtadrn/explorer/notebook/50bcfa0b-44f5-4903-b231-ed3e7b44553f) and the [read-only coursework queries](docs/adb-final-submission/paylink-queries.sql). Render's free service may need to wake before recording.

Start on macOS with [the local setup guide](docs/local-macos.md). For a new ChatGPT Desktop session, use [the handoff notes](docs/HANDOFF.md).

## Final ADB materials

- [Final report](docs/adb-final-submission/paylink-adb-final-report.pdf) · [Editable Chen diagram](docs/adb-final-submission/paylink-chen-er-diagram.excalidraw)
- [Slide copy](docs/adb-final-submission/paylink-slide-content.md) · [Presentation preparation and SQL walkthrough](docs/adb-final-submission/paylink-presentation-preparation.pdf)

## Midterm materials

Use [the current migrations](database/migrations) for the final ER diagram. The midterm report documents the earlier five-table model.

- [Midterm report](docs/midterm-report.md) · [PDF](docs/midterm-report.pdf) · [Word](docs/midterm-report.docx)
- [Submission guide: responsibilities, four milestones, future milestones, and video script](docs/submission_guide.md)
- [Editable ER diagram](docs/er-diagram.drawio) — open/import in diagrams.net and edit every entity/connector
- [ER diagram SVG](docs/er-diagram.svg) · [PNG](docs/er-diagram.png) · [Mermaid source](docs/er-diagram.mmd)
- [Normalization and data dictionary](docs/database-design.md)
- [SQL demonstrations](docs/queries.sql) · [Actual query-plan evidence](artifacts/query-evidence.txt)
- [Live-browser test evidence](artifacts/browser-results.json) · [Test results](artifacts/test-results.txt)
- [Screenshots and validation scope](docs/validation.md) · [Read-only recording SQL](docs/recording-demo.sql)

## Local development

Requires Python 3.12, Node 24, npm 11, PostgreSQL 16 (native Homebrew on macOS or Docker on Linux), and Chromium for browser checks.
```bash
cd paylink
./scripts/install.sh
./scripts/start.sh
.venv/bin/python -m pytest backend/tests -q
.venv/bin/python scripts/browser_test.py
```

`install.sh` creates ignored `.env` credentials with restrictive permissions, starts an isolated PostgreSQL 16 cluster (native on macOS, Docker on Linux), applies versioned migrations, seeds only synthetic local data, and builds the frontend. Repeating the migrations and seed preserves existing demo records. PostgreSQL is bound to loopback, not the public network. Running `local_db.py` with a hosted admin URL deliberately refuses to create or modify a local container; use the hosted flow instead.

**Quick test profiles:** the sign-in page offers **User 1 · Sai** and **User 2 · Siddhardth**. Click either to open its shared simulated profile without a password. Use separate browser windows (one Incognito) to test both sides of a payment. This explicitly enabled shortcut accepts only `sai` and `siddhardth`; normal registered users still require passwords. `PUBLIC_DEMO_ENABLED=true` enables the API and `NEXT_PUBLIC_DEMO_ENABLED=true` shows the buttons. Local fixtures also retain the published teaching password `PaylinkDemo!2026`; hosted private passwords stay in ignored `.local/recording-users.json` and are never sent to the browser.

## Architecture

Browser → Next.js same-origin `/api/*` proxy → FastAPI → dedicated `paylink_api` PostgreSQL login → private `paylink` schema. The database transaction function owns all transfer balance updates. The browser never holds a database connection or privileged key. Authentication uses Argon2id and signed, HttpOnly, SameSite cookies; HTTPS cookies are enabled for deployment. Supabase is the PostgreSQL host, not the authentication implementation; this deliberately follows the project proposal.

The schema has twelve tables. The core tables cover users, banks, accounts, owners, invitations, transfers, and postings. Five more tables support saved recipients, payment requests, reusable categories, category tags, and monthly budgets. Historical returns link two transfers without a separate history table. The `account_reconciliation` view compares stored balances to opening balances plus postings. Amounts use integer USD cents; the UI sends integers, and the backend rejects fractional cents. Transfers up to $1,000,000 and bounded balances prevent unsafe JSON integer conversion. Joint-account totals are deduplicated by account; do not sum account balances after joining owners.

## Verification

The Mac integration suite runs against a real database and covers atomicity, insufficient funds, same-key concurrent retries, conflicting payloads, overspending, opposing transfers, authorization, inactive accounts, constraints, shared ownership, and post-update rollback. The browser suite uses actual Chromium interactions and independently checks committed database rows and both balance deltas. It cleans up only its synthetic test records. Do not point the seeded integration/browser suite at a live project containing meaningful user data.

`query_evidence.py` temporarily inserts 20,000 plan-fixture rows and drops an index inside a savepoint, then rolls both back. **Run only on the isolated local teaching database**; the generated output is a microbenchmark, not a production latency guarantee.

See the report for known limitations and the AI-assistance disclosure draft. Team contribution assignments are proposed ownership, not a claim about work independently performed by either teammate.

On Accounts, one user sends a joint-owner invitation and the other accepts it from their Accounts page. The resulting holder can spend from the same balance. In Send money, save a recipient for later. In Accounts, request a payment and cancel it while unpaid, or pay or decline a request sent to you. Paying links one transfer to the request. In Activity, categorize outgoing payments and set monthly limits to track spending without blocking transfers. Completed receipts display both postings and stay in history.
