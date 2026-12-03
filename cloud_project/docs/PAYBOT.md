# How PayBot answers from the database

PayBot does not train or fine-tune a model on PayLink data. It uses tool calling: Bedrock is told it can only answer from the results of six read-only queries the backend runs against the signed-in user's own RDS rows.

1. The user asks a question, for example "How much did I send Dheeraj this month?".
2. The backend checks the session cookie and knows the user's ID. Bedrock never sees or chooses the user ID.
3. Nova Lite on Amazon Bedrock receives the question and a list of tools: `get_accounts`, `search_transfers`, `get_period_totals`, `get_spending_by_category`, `get_monthly_budgets` and `get_top_counterparties`. It replies with which tools to run and with what filters (dates, direction, name, category).
4. The backend runs those tools as SQL in a `READ ONLY` transaction, with every query filtered to the accounts the user holds, and sends Bedrock only the rows and totals it found.
5. Nova Lite writes a short answer from those results. PayBot shows it only if at least one tool result was used, and labels it with the records it came from (for example "Accounts, Transfers").
6. If Bedrock is throttled, fails, or answers without using a tool, PayBot shows its built-in answer computed from the same queries.

So every number in an answer comes from PostgreSQL on RDS, never from the model's general knowledge. The model can't write data, can't see another user's accounts, and can't run SQL of its own.

Code: `ask_with_data_tools` in `backend/app/paybot.py` and `paybot_data_tools` in `backend/app/main.py`.
