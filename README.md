# Bank Platform: a multi-agent text-to-SQL and dashboard system

[![tests](https://github.com/anasarshadcad/bank_platform/actions/workflows/tests.yml/badge.svg)](https://github.com/anasarshadcad/bank_platform/actions/workflows/tests.yml)

Ask a bank's database a question in English, Urdu or Roman Urdu. A LangGraph workflow finds the right tables, writes the SQL, checks it in code, runs it, reviews the result and draws the chart. Describe a dashboard with several pages and it builds every panel, which then refreshes with no LLM involved.

- **Evaluated:** two local models on 30 unseen questions, scored on query results. The better one gets 87% right, and only one wrong answer went unnoticed
- **Guarded:** every query is parsed and checked before it runs, through a read-only database role
- **Traced:** time, tokens and cost of every step in Langfuse

There is no public bank database to practise on, so the project includes one: a simulated Canadian bank with 86 PostgreSQL tables, a double-entry ledger, injected fraud and money-laundering cases, and the detectors that look for them.

Everything runs on one laptop. The LLM is a 9B model in Ollama, or the Claude API by changing one setting.

**[Watch the demo video on LinkedIn](https://lnkd.in/p/gzpQG8Uz)**

![Chat: a question, the steps the agents took, the chart](docs/chat.png)

![A multi-page dashboard built from a plain-text description](docs/dashboard.png)

## Results

Text-to-SQL on 30 **unseen** questions, both models with the same code on a laptop with an 8 GB RTX 5050:

| | Qwen3.5 9B (default) | Qwen2.5-Coder 7B |
|---|---|---|
| Correct | **26 of 30 (87%)** | 25 of 30 (83%) |
| Wrong, but presented as the answer | **1** | 5 |
| Wrong or no answer, and the agent did not claim it was right | 3 | 0 |
| Time per question | 15.2 s | **7.8 s** |

One more correct answer in 30 proves little. The reason to choose the 9B model is the second row: it usually notices when its query does not answer the question, and says so. The 7B model is twice as fast and never noticed. Because a wrong answer can still get through, every answer in the chat shows its SQL.

The rest of the system:

| What was measured | Result |
|---|---|
| Finding the right views, 20 unseen questions | 18 of 20 |
| Injected fraud and AML cases caught by the detectors | 148 of 150 |
| Ledger and balance reconciliation, 3,804 accounts | 0 differences |

A question counts as correct only if the agent's query returns the same numbers as a hand-written query on the same database. How the SQL is written does not matter.

## ETL agents (in progress)

A second team of agents builds the warehouse itself, from the 81 source tables up. The first one works: the **Profiler** documents every table (what it holds, what one row means) and finds the business rules its data follows, such as "a credit card always has a credit limit".

- **Code proposes, the LLM judges.** SQL lists every rule that fits the data and counts the exceptions. The LLM decides which ones follow from the meaning of the columns and which only happen to hold. It cannot invent a rule or a column.
- **Personal data is closed at the source.** The agents' login has column-level grants: PostgreSQL refuses 66 columns, such as names, birth dates and account numbers, whatever SQL a model writes. A new column that sounds personal stops the install until someone decides about it.
- **Scored against rules it never sees.** The schema holds the bank's rules as CHECK constraints, written before there were any agents. The Profiler is not shown them.

| Qwen3.5 9B, 81 tables, 7.2 s per table | Schema rules found | Rules kept, of all that fit the data |
|---|---|---|
| Tables not looked at while building it | **15 of 15** | 71 of 96 |
| Tables used while building it | 22 of 24 | 114 of 167 |

Only rules that can be seen in the data are counted: an empty table shows nothing. The score says how many real rules were found, not how many of the other kept rules are right, so a person should read the [report](etl_agents/output/PROFILE.md) before using them.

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
- **Mistakes are caught in code where possible.** A small model does not reliably notice its own wrong joins when asked to review them. Parsing the query and comparing it with the join graph does.
- **Dashboards store SQL, not numbers.** A refresh reruns the saved queries, so it is fast, free and always gives the same panels.
- **Development and test questions are separate.** Mistakes on the 45 development questions were read and fixed (the 7B model gets 40 of them right). The 30 test questions were not used for that, so only their score is quoted as the accuracy.
- **Every question is traced** in Langfuse: each step, its time, tokens and cost, and the thumbs up or down from the chat.

## The simulated bank

- 180 days of history with about 1,500 customers, 3,804 accounts and 58,000 transactions. A live mode then adds events every second.
- 10 schemas: reference data, operations, customers, accounts, transactions, cards, loans, fraud, AML and audit. The large tables are partitioned by month.
- Every movement of money is posted as balanced ledger entries, so account balances can be recomputed from the ledger at any time.
- Daily and monthly jobs create loan instalments, arrears, interest, fees, and account and card statements.
- 10 kinds of fraud and money-laundering cases are injected and tagged. The tag is the ground truth for the detectors, and it is kept out of the views the agents can read.
- 13 detection rules create alerts, cases and the reports a Canadian bank files (large cash and suspicious transactions). 31 data quality checks run over all of it.

## Run it

The LLM is not part of the setup: install [Ollama](https://ollama.com) and run `ollama pull qwen3.5:9b`, or use an Anthropic API key.

### With Docker

```bash
git clone https://github.com/anasarshadcad/bank_platform.git
cd bank_platform
docker compose up --build
```

This starts PostgreSQL, creates the bank with 180 days of history, installs the views and the read-only login, and starts both apps. The first start takes several minutes. For a quick look, put `BACKFILL_DAYS=45` in a file named `.env` first. For Claude, put `LLM_PROVIDER=claude` and `ANTHROPIC_API_KEY=...` there.

On Linux, Ollama only listens to the computer itself. Start it with `OLLAMA_HOST=0.0.0.0 ollama serve` so that the containers can reach it, and keep port 11434 closed to the network.

### Without Docker

You need Python 3.11 or newer and PostgreSQL 17 or newer.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r simulator/requirements.txt -r chat_agents/requirements.txt
createdb bank
psql -d bank -f database/schema.sql
cp simulator/.env.example simulator/.env      # fill in the database login

cd simulator
python bootstrap.py                           # creates the bank, and writes chat_agents/.env for the agents
uvicorn main:app --port 8000                  # optional: the simulator, for live events (POST /sim/start)
```

In a second terminal, with the same virtual environment:

```bash
cd chat_agents
uvicorn main:app --port 8001
```

### First questions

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

## Tests

```bash
pip install -r requirements-dev.txt
(cd simulator && python -m pytest)      # double entry, reconciliation, data quality, fraud detection
(cd chat_agents && python -m pytest)    # agent loop, SQL checks, read-only access, dashboards
(cd etl_agents && python -m pytest)     # blocked columns, rule finder, scoring
```

The 78 tests need no LLM: its replies are scripted, so they check the code around it. Tests that need the database are skipped when there is none. On every push, GitHub Actions creates a bank from an empty database, runs all of them against it, and starts the Docker version.

The accuracy of the LLM is measured separately:

```bash
cd chat_agents
python benchmarks/run_eval.py --set test

cd ../etl_agents
python install.py              # once: creates the agents' read-only login
python -m profiler.agent       # about 10 minutes for 81 tables on the laptop
python -m profiler.score
```

## Folders

```
simulator/       FastAPI app that creates and runs the bank. bootstrap.py does the whole setup
database/        schema.sql, the 86 tables
chat_agents/
  marts/         the 30 views, the read-only role, and checks for both
  catalog/       schema catalog, join graph, retriever and its tests
  agents/        LangGraph agent, SQL checks, charts, dashboards, tracing
  benchmarks/    questions with correct SQL, and the evaluation script
  web/           chat and dashboards in plain JavaScript and SVG
  tests/
etl_agents/      the team that builds the warehouse. So far: the Profiler, its score, and the policy on personal data
docs/            architecture and screenshots
.github/         the automated tests
```

## Limits

- The data is synthetic, and the same person wrote the fraud scenarios and the detectors. The 148 of 150 shows that the pipeline works, not how it would do on real fraud. Some rules are noisy, as they are in real banks: only 26% of impossible-travel alerts were near an injected case.
- 30 test questions is a small set. Two questions more or fewer move the accuracy by almost 7 points, more than the difference between the two models.
- Claude is supported, but its accuracy has not been measured yet.
- There are no user accounts. It is meant to run on your own machine.

## Next

Claude on the same test set, and the rest of the ETL team: an architect whose design a person approves, a dbt developer, data quality, Airflow and monitoring. The result will be scored against the 30 hand-written views.

## Built with

Python, PostgreSQL, FastAPI, LangGraph, Pydantic, sqlglot, Ollama, Claude API, Langfuse, Docker, GitHub Actions, pytest, Faker, plain JavaScript and SVG.
