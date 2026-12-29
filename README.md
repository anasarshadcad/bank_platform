# Bank Platform: a multi-agent text-to-SQL and dashboard system

Ask a bank's database a question in English, Urdu or Roman Urdu. A LangGraph workflow finds the right tables, writes the SQL, checks it in code, runs it, reviews the result and draws the chart. Describe a dashboard with several pages and it builds every panel, which then refreshes with no LLM involved.

- **Evaluated:** 83% on 30 unseen questions with a local 7B model, scored on query results
- **Guarded:** every query is parsed and checked before it runs, through a read-only database role
- **Traced:** time, tokens and cost of every step in Langfuse

There is no public bank database to practise on, so the project includes one: a simulated Canadian bank with 86 PostgreSQL tables, a double-entry ledger, injected fraud and money-laundering cases, and the detectors that look for them.

Everything runs on one laptop. The LLM is a 7B model in Ollama, or the Claude API by changing one setting.

**[Watch the demo video on LinkedIn](https://lnkd.in/p/gzpQG8Uz)**

![Chat: a question, the steps the agents took, the chart](docs/chat.png)

![A multi-page dashboard built from a plain-text description](docs/dashboard.png)

## Results

| What was measured | Result |
|---|---|
| Text-to-SQL accuracy on 30 **unseen** questions, Qwen2.5-Coder 7B | **25 of 30 (83%)**, 7.5 s per question |
| The same on the 45 questions used during development | 40 of 45 (89%) |
| Finding the right views, 20 unseen questions | 18 of 20 |
| Injected fraud and AML cases caught by the detectors | 148 of 150 |
| Ledger and balance reconciliation, 3,804 accounts | 0 differences |

A question counts as correct only if the agent's query returns the same numbers as a hand-written query on the same database. How the SQL is written does not matter.

All 5 misses on the unseen questions were wrong answers given with confidence, not errors. This is why every answer in the chat shows its SQL.

## Architecture

![Architecture](docs/architecture.svg)

### How a question is answered

1. **Understand** (LLM) turns the message into a clear English question. It uses the earlier questions of the chat, so "only November?" works.
2. **Retrieve** (code) scores 30 views with BM25 against a schema catalog, then adds the views needed to join the best ones. The model sees 1 to 8 views, never the whole schema.
3. **Write SQL** (LLM) gets those views, the allowed joins, and every earlier attempt with what was wrong with it.
4. **Check and run** (code) parses the query with sqlglot before it reaches the database. A wrong join is refused. A suspicious query, such as a filter nobody asked for, goes back to the model once with the reason.
5. **Review** (LLM) reads the result and either answers the question or sends the query back.
6. **Chart** (code and LLM): if the question names a chart, that chart is drawn. Otherwise code works out which charts suit the data and the model picks one. There are 15 kinds, from pie and heatmap to treemap and scatter. If the numbers do not fit the chart that was asked for, the answer says why.

For a dashboard, a **planner** first splits the request into questions. If the request says what goes on which page, code reads that layout instead, so no chart you named is forgotten. Each question goes through steps 2 to 6, and panels that repeat each other are dropped.

### Decisions worth explaining

- **The agents never see the source tables.** They get 30 `mart` views, each with one stated grain and comments on the columns that are easy to misread. The hard part of text-to-SQL is knowing what a row means, so that is solved in SQL, once.
- **Safety is in the database, not in the prompt.** The agents log in as a role that can only read `mart`, in read-only transactions with a 15 second limit. The chat app never holds the admin password.
- **Mistakes are caught in code where possible.** The 7B model does not notice its own wrong joins when asked to review them. Parsing the query and comparing it with the join graph does.
- **Dashboards store SQL, not numbers.** A refresh reruns the saved queries, so it is fast, free and always gives the same panels.
- **Development and test questions are separate.** Mistakes on the 45 development questions were read and fixed. The 30 test questions were not used for that, so only their score is quoted as the accuracy.
- **Every question is traced** in Langfuse: each step, its time, tokens and cost, and the thumbs up or down from the chat.

## The simulated bank

- 180 days of history with about 1,500 customers, 3,804 accounts and 58,000 transactions. A live mode then adds events every second.
- 10 schemas: reference data, operations, customers, accounts, transactions, cards, loans, fraud, AML and audit. The large tables are partitioned by month.
- Every movement of money is posted as balanced ledger entries, so account balances can be recomputed from the ledger at any time.
- Daily and monthly jobs create loan instalments, arrears, interest, fees, and account and card statements.
- 10 kinds of fraud and money-laundering cases are injected and tagged. The tag is the ground truth for the detectors, and it is kept out of the views the agents can read.
- 13 detection rules create alerts, cases and the reports a Canadian bank files (large cash and suspicious transactions). 31 data quality checks run over all of it.

## Run it

You need Python 3.11 or newer, PostgreSQL, and [Ollama](https://ollama.com) (or an Anthropic API key).

**1. Set up**

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r simulator/requirements.txt -r chat_agents/requirements.txt
createdb bank
psql -d bank -f database/schema.sql
cp simulator/.env.example simulator/.env      # fill in the database login
```

**2. Create the bank**

```bash
cd simulator
uvicorn main:app --port 8000
```

Open http://localhost:8000/docs and run these in order:

| Endpoint | What it does |
|---|---|
| `POST /seed/all` | reference data, branches, merchants, rules |
| `POST /system/partitions/ensure` | monthly partitions |
| `POST /jobs/backfill` | 180 days of history, about 10 minutes. Follow it with `GET /jobs/backfill/status` |
| `POST /detect/run` | fraud and AML alerts, cases and reports |
| `POST /audit/run` | reconciliation and data quality checks |
| `POST /sim/start` | optional: live events |

**3. Start the agents** in a second terminal, with the same virtual environment

```bash
ollama pull qwen2.5-coder:7b
cd chat_agents
python marts/install.py        # creates the views and the read-only login, and writes chat_agents/.env
python catalog/build.py        # describes the views for the retriever
uvicorn main:app --port 8001
```

Open http://localhost:8001. Some questions to start with:

- `Total card spending per month`, then `only November 2026?`
- `Which branches have the most active customers?`
- `Pie chart of customers per province`, then `make it a treemap`
- `Make a fraud dashboard`
- `Customers dashboard with a pie chart by province, a heatmap by segment and province, and a line chart of new customers per month`
- `Customers ka dashboard banao`
- A dashboard with pages, where you name every chart. Write it over several lines (Shift+Enter), with **Dashboard** selected:

  ```
  Bank overview
  Page 1 Customers
  Report: Overview
  pie chart of customers per province
  table of the top 10 branches by customers
  Page 2 Loans
  heatmap of loans by product and status
  ```

  A page with only a name is planned by the agent. [docs/example_dashboard.txt](docs/example_dashboard.txt) is a full example with 5 pages and 37 charts, ready to paste. The pages are listed in the sidebar of the dashboard, where you can add pages, add charts by name, rename them and move them.

To use Claude or Langfuse, add their keys to `chat_agents/.env`. The names are in `chat_agents/.env.example`.

**4. Measure it**

```bash
python benchmarks/run_eval.py --set test
```

## Folders

```
simulator/       FastAPI app that creates and runs the bank
database/        schema.sql, the 86 tables
chat_agents/
  marts/         the 30 views, the read-only role, and checks for both
  catalog/       schema catalog, join graph, retriever and its tests
  agents/        LangGraph agent, SQL checks, charts, dashboards, tracing
  benchmarks/    questions with correct SQL, and the evaluation script
  web/           chat and dashboards in plain JavaScript and SVG
docs/            architecture and screenshots
```

## Limits

- The data is synthetic, and the same person wrote the fraud scenarios and the detectors. The 148 of 150 shows that the pipeline works, not how it would do on real fraud. Some rules are noisy, as they are in real banks: only 26% of impossible-travel alerts were near an injected case.
- 30 test questions is a small set. Two questions more or fewer move the accuracy by almost 7 points.
- The last SQL check (counting the wrong rows after a join) was added after the benchmark run above.
- The accuracy is for the 7B model. Claude is supported, but its accuracy has not been measured yet.
- There are no user accounts. It is meant to run on your own machine.

## Next

Larger models on the same test set, Docker and automated evals in CI, then a team of ETL agents (profiling, dbt models, data quality, Airflow) with human approval.

## Built with

Python, PostgreSQL, FastAPI, LangGraph, Pydantic, sqlglot, Ollama, Claude API, Langfuse, Faker, plain JavaScript and SVG.
