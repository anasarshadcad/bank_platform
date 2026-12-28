# Demo video: 2 se 2.5 minute

**Recording se pehle**

- Dono servers aur Ollama chalu hon. Ek sawal pehle pooch lein, taake model load ho jaye (pehla sawal 2 minute se zyada le sakta hai).
- Browser mein sirf 4 tabs: chat, `localhost:8000/docs`, Langfuse, README. Bookmarks aur notifications band karein.
- `New chat` dabayein. Zoom 110% rakhein.
- `.env` ya Langfuse ki keys wala page screen par na aaye.
- Windows mein recording: Snipping Tool (Win + Shift + R), awaz ke saath.
- Jahan agent soch raha ho, wahan video cut kar dein aur screen par likh dein: "waiting time cut". Asli time chhupayein nahi.

| Time | Screen par | Bolna hai (English) |
|---|---|---|
| 0:00 | Tayyar fraud dashboard | "This dashboard was built from one sentence. I'll show you how." |
| 0:10 | Architecture diagram | "I built a simulated Canadian bank: 86 Postgres tables, a double-entry ledger, and injected fraud cases. On top of it, a set of LLM agents answers questions about the data." |
| 0:30 | Chat: `Total card spending per month` | "I ask a question in plain English. You can watch each step: it finds the right views, writes SQL, checks it, and runs it." |
| 0:50 | Chart, phir SQL button | "Here is the chart, and here is the SQL behind it. The agents log in with a read-only role, so they can't change anything." |
| 1:05 | `sirf November 2026 ka?` | "Follow-up questions work, also in Roman Urdu." |
| 1:20 | `Make a fraud dashboard` (wait cut) | "For a dashboard, a planner splits the request into separate questions. Each panel is its own query, and a refresh reruns the SQL without the LLM." |
| 1:45 | Langfuse mein is dashboard ka trace | "Every step is traced: time, tokens and cost. This is how I find slow or wrong steps." |
| 2:00 | README ka Results table | "I tested it on 30 questions it had never seen. A 7-billion-parameter model running on my laptop got 25 right. The five misses were wrong answers, not errors, so the SQL is always shown." |
| 2:20 | GitHub page | "The code, the benchmark and the setup steps are in the repository. Thanks for watching." |

**Interview mein ye sawal aa sakte hain**

- Agents ko source tables kyun nahi dete? (30 mart views, har ek ka ek grain)
- Galat SQL kaise pakadte ho? (sqlglot se code checks, phir review agent)
- 83% kaise naapa? (dono queries chala kar results compare, test set alag)
- Prompt injection ya DELETE ka kya? (read-only role, sirf mart schema, 15 second limit)
