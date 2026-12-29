# ⚖️ Agentic AI Courtroom

A multi-agent courtroom simulation where AI agents argue a case from start to verdict. A **Prosecutor**, **Defense Attorney**, **Witnesses**, an **Evidence Analyst** and a **Judge** each run as their own LLM agent with their own tools, coordinated by a [LangGraph](https://github.com/langchain-ai/langgraph) state machine.


## ✨ Features

- **Five agents, one trial.** Prosecutor, Defense, Witness, Evidence Analyst and Judge agents, each with a role-specific prompt and tool set.
- **A full trial flow.** Evidence analysis, opening statements, witness examination and cross-examination, closing arguments, judicial evaluation and a final verdict.
- **Human in the loop.** When the judge pauses the trial, you can ask the judge a question, submit more evidence, or let the trial continue.
- **Live proceedings.** Trial events stream to the browser over Server-Sent Events, shown on an animated courtroom stage and a timeline.
- **Persistent and resumable.** Trials, arguments, testimonies, events and verdicts are stored in SQLite. LangGraph checkpoints are saved after every step, so a paused trial can be resumed.
- **Trial history.** Search, filter, view and delete past trials.
- **Built for reliability.** Structured error responses, request IDs, retries for database and LLM calls, an LLM concurrency limit, idempotent trial creation, health and metrics endpoints, and JSON logging.


```mermaid
flowchart TD
    A[Initialize trial] --> B[Evidence analysis]
    B --> C[Prosecutor opening]
    C --> D[Defense opening]
    D --> E{Select witness}
    E -->|Next witness| F[Prosecutor questions]
    F <--> G[Witness responds]
    G <--> H[Defense cross-examines]
    H --> I[Advance witness]
    I --> E
    E -->|All witnesses done| J[Prosecutor argument]
    J --> K[Defense argument]
    K --> L{Judge evaluation}
    L -->|Needs input| M[User interaction]
    L -->|Ready| Z[Final verdict]
    M -->|Ask the judge| N[Judge answers] --> M
    M -->|New evidence| O[Additional evidence analysis] --> J
    M -->|Clarification| P[Clarification] --> L
    M -->|Another round| Q[Next debate round] --> J
    M -->|Continue| Z
```

## 🧱 Tech stack

| Layer | Technology |
|---|---|
| Agents and orchestration | LangGraph, LangChain, OpenAI (default model `gpt-4.1-mini`) |
| Backend API | FastAPI, Uvicorn, Pydantic v2 |
| Persistence | SQLAlchemy 2 (async) + aiosqlite, LangGraph SQLite checkpointer |
| Frontend | React 19, Vite |
| Testing | pytest, pytest-asyncio |


### Prerequisites

- Python 3.10 or newer
- Node.js 20.19 or newer (needed by Vite)
- An OpenAI API key


## ⚙️ Configuration

All settings are read from environment variables or `backend/.env`. The most useful ones:

| Variable | Default | Description |
|---|---|---|
| `OPENAI_API_KEY` | *(required)* | Your OpenAI API key |
| `OPENAI_MODEL` | `gpt-4.1-mini` | Model used by every agent |
| `DATABASE_URL` | `sqlite+aiosqlite:///./courtroom.db` | Application database |
| `CHECKPOINT_DATABASE` | `./courtroom_checkpoints.db` | LangGraph checkpoint database |
| `LLM_MAX_CONCURRENCY` | `4` | Concurrent LLM requests per process |
| `OPENAI_TIMEOUT_SECONDS` | `30` | Timeout per LLM request |
| `LOG_LEVEL` / `LOG_FORMAT` | `INFO` / `text` | Use `json` for machine-readable logs |
| `CORS_ORIGINS` | `["http://localhost:5173"]` | Allowed frontend origins (JSON list) |
| `METRICS_API_KEY` | *(unset)* | Turns on `/api/metrics` |


## 🤝 Contributing

Contributions are welcome. Open an issue to discuss a change, or fork the repository and send a pull request.
