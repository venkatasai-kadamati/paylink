# PayLink presentation prep docs

Read in order. Written for someone with no database background.

| # | Doc | Use it for |
|---|---|---|
| 0 | [What PayLink is](00-what-is-paylink.md) | Core idea, features, how to use the UI, future real-bank plan |
| 1 | [ER diagram and tables](01-er-diagram-and-tables.md) | 12 tables, keys, bridge tables, weak vs strong entity |
| 2 | [Constraints](02-constraints.md) | Every rule with SQL and plain meaning |
| 3 | [Dataset](03-dataset.md) | Size, generation, realism |
| 4 | [Indexes](04-indexes.md) | Index basics, every index and why |
| 5 | [Request cycle](05-request-cycle.md) | Click -> API -> SQL transaction, per feature |
| 6 | [Challenges and learning](06-challenges-and-learning.md) | What was hard and lessons |
| 7 | [Cross-questions](07-cross-questions.md) | Likely professor questions with answers |
| 8 | [Normalization](08-normalization.md) | Normal forms, how the 12 tables fit, and what we store twice |

Source of truth: `database/migrations/`, `backend/app/main.py`,
`scripts/seed_coursework.py`. Live counts and index list were checked read-only
on the hosted database on 1 Dec 2026.
