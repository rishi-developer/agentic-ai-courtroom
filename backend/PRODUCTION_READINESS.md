# Production readiness notes (Module 13)

What the backend now does to stay reliable, how to configure it, and what it
still cannot do. All settings are environment variables (or `.env`); every
default keeps the application's previous behaviour.

## Configuration

| Setting | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite+aiosqlite:///./courtroom.db` | Application database |
| `CHECKPOINT_DATABASE` | `./courtroom_checkpoints.db` | LangGraph checkpoints |
| `DATABASE_ECHO` | `false` | Log every SQL statement. Was always on; off because it logs bound parameters (evidence, prompts) |
| `SQLITE_BUSY_TIMEOUT_SECONDS` | `5` | Wait on a lock before "database is locked" |
| `SQLITE_JOURNAL_MODE` | `WAL` | Readers (SSE polling) no longer block writers. Empty = leave unchanged |
| `DB_RETRY_ATTEMPTS` / `DB_RETRY_BASE_DELAY_SECONDS` / `DB_RETRY_MAX_DELAY_SECONDS` | `3` / `0.1` / `2.0` | Retry of transient DB errors |
| `OPENAI_MAX_RETRIES` / `OPENAI_TIMEOUT_SECONDS` | `2` / `30` | Same values as before, now configurable |
| `OPENAI_MAX_COMPLETION_TOKENS` | unset | Optional cap on output tokens per request |
| `LLM_MAX_CONCURRENCY` | `4` | Concurrent LLM requests per process |
| `LLM_MAX_INPUT_TOKENS` | `120000` | Requests estimated above this are rejected (never truncated) |
| `OPENAI_INPUT_COST_PER_1M_TOKENS` / `OPENAI_OUTPUT_COST_PER_1M_TOKENS` | unset | Cost is estimated only when both are set. No pricing is assumed |
| `LOG_LEVEL` / `LOG_FORMAT` | `INFO` / `text` | `json` for machine-readable logs |
| `CORS_ORIGINS` | `["http://localhost:5173"]` | JSON list |
| `MAX_REQUEST_BODY_BYTES` | `1048576` | Larger bodies get 413 |
| `METRICS_API_KEY` | unset | Enables `GET /api/metrics` (header `X-Metrics-Key`) |
| `MARK_ORPHANED_TRIALS_FAILED_ON_STARTUP` | `false` | See "Restarts" |
| `CLEANUP_ORPHANED_CHECKPOINTS_ON_STARTUP` | `false` | See "Two databases" |

## Errors

Every error response keeps FastAPI's `detail` (existing clients read it) and
adds `error: {code, message, request_id}`. Library messages, SQL, stack traces
and prompts are logged server-side only. FastAPI's debug mode is no longer
enabled by `DEBUG`, because it returned stack traces to clients.

| Situation | Status | `error.code` |
|---|---|---|
| Validation | 422 | `validation_error` |
| Database locked/busy | 503 + `Retry-After` | `database_busy` |
| Other database error | 500 | `database_error` |
| LLM rate limited (after SDK retries) | 503 + `Retry-After` | `llm_rate_limited` |
| LLM timeout / unreachable | 504 / 503 | `llm_timeout` / `llm_unavailable` |
| LLM credentials rejected | 502 | `llm_provider_configuration_error` |
| Request too large for the model | 422 | `llm_token_limit_exceeded` |
| New trial ID already has a checkpoint | 409 | `checkpoint_conflict` |
| Checkpoint database cannot be inspected | 503 | `checkpoint_store_unavailable` |
| LangGraph failure / anything else | 500 | `trial_execution_error` / `internal_error` |

Existing endpoint contracts are unchanged: for example `/resume` still answers
400 "Trial is not waiting for user interaction". `/resume`, `/questions` and
`/evidence` return 400 only for those trial-state checks (`TrialRequestError`).
Any other failure while the trial runs, including `ValueError`s raised by
libraries such as pydantic validation of model output or LangChain output
parsing, is logged and returned as a generic error with a request ID; it is
never echoed to the client. The trial is still marked `failed`.

## Retries (one layer per kind of failure)

* **LLM calls**: the OpenAI SDK retries connection errors, 408, 409, 429 and
  5xx with exponential backoff (0.5 s doubling to 8 s, 0-25 % jitter) and honours
  `Retry-After` up to 2 minutes. 400/401/403/404/422 are never retried.
  Nothing else retries LLM calls, so budgets do not multiply. Retries are
  counted (`llm.retries` in metrics) and logged.
* **Database**: `app/core/retry.py` retries lock/busy/IO errors only, each
  attempt in a fresh transaction (status updates, event publishing).
* **Whole trials are never re-run automatically.**

## Duplicate prevention

| Operation | Protection |
|---|---|
| Trial execution | Atomic `UPDATE ... WHERE status='pending'`; a second start does nothing |
| Resume / ask judge | Atomic `waiting_for_user -> running`; concurrent duplicates get 400 and the running trial is not affected |
| Trial creation | Optional `Idempotency-Key` header: same key + same body returns the original trial (`Idempotent-Replayed: true`); same key + different body returns 409. Unique constraint makes concurrent duplicates safe. The frontend does not send it yet (its button is disabled while a request is in flight) |
| Verdict | Unique `trial_id` + upsert, inside the same transaction that completes the trial |
| Events | Sequence number computed inside the INSERT (atomic) |
| Deletion | Status re-checked inside the delete transaction; the trial's idempotency keys are deleted in the same transaction |
| Reused trial ID | Creation refused if the new ID already has a checkpoint (see "Two databases") |

These are database-level checks, so they hold across several worker processes.

## Restarts and in-process execution

Trials run inside the API process: execution is a FastAPI `BackgroundTask`,
and `/resume` and `/questions` run the graph until the next pause within the
request. LangGraph saves a checkpoint after every node, but nothing restarts
a trial on its own.

* **Graceful shutdown** that cancels a running task: the trial is marked
  `failed` with `error_code: execution_interrupted`.
* **Crash, kill or power loss**: the trial stays `running`/`in_progress`.
  The next startup logs it as orphaned. With
  `MARK_ORPHANED_TRIALS_FAILED_ON_STARTUP=true` it is marked `failed`. This is
  off by default because, with several workers, another process might really
  be running it. Trials `waiting_for_user` are never touched; they can still
  be resumed from their checkpoint.
* There is currently **no API to restart a failed trial** from its checkpoint.

Durable execution that survives restarts would need a job runner outside the
API process (a worker reading a jobs table, or a queue). That is new
infrastructure and is not included.

## Two databases

The application DB and the checkpoint DB cannot share a transaction. Deletion
therefore runs in this order:

1. Delete the trial and all dependent rows in **one** app-DB transaction (rolled
   back entirely on failure).
2. Then delete the checkpoint thread.

This is a sequence, not an atomic operation, and checkpoint cleanup is not
guaranteed. If step 2 fails the trial is still gone and the response reports
`"checkpoint_cleanup": "failed"`.

**A leftover checkpoint is not harmless.** The `trials` table has no
`AUTOINCREMENT`, so SQLite reuses the ID of the most recently created trial
once it is deleted, and the checkpoint thread ID is the trial ID. A new trial
that received the old ID would start on top of the deleted trial's saved state
(its arguments, testimonies and findings would be added to the new trial's).

Protection: when a trial is created, its ID is checked against the checkpoint
database before the trial is committed. If any checkpoint exists for that
thread, the trial is not created (409 `checkpoint_conflict`, logged with the
trial ID) and the checkpoint is left untouched. If the checkpoint database
cannot be inspected, creation is refused as well (503
`checkpoint_store_unavailable`); a failed check is never treated as "no
checkpoint". Limitations:

* Until an operator removes the leftover thread, every new trial creation is
  refused, because each attempt receives the same reused ID. Removing it is a
  manual decision (the deleted trial cannot be recovered from it anyway).
* While no trial holds the leftover thread's ID, it is reported at every
  startup. `CLEANUP_ORPHANED_CHECKPOINTS_ON_STARTUP=true` deletes such
  threads; it is off by default because pointing the app at a fresh or
  replaced `courtroom.db` would make every checkpoint look orphaned.
* The check covers trials created through the API. It does not detect
  checkpoint state belonging to a different, still-existing trial (that
  cannot happen through the API, since thread IDs are trial IDs).
* Idempotency keys are deleted together with their trial (same transaction),
  so an old key cannot replay a different trial that reused the ID. Keys
  recorded for trials deleted before this was added are not cleaned up.

## Observability

* Every response carries `X-Request-ID` (accepted from the client or generated).
  Background trial execution logs keep the ID of the request that started it,
  plus `trial_id`, so one trial can be followed through the logs.
* Logged: startup/shutdown, each request (method, path, status, duration; no
  bodies or query strings), trial start/pause/complete/fail with duration,
  LLM request count and tokens, node durations, LLM failures (type and status
  only), retries, rejected duplicates, verdict persistence, deletion.
* Logs mask API keys, bearer tokens and secret-like `key=value` pairs.
* `GET /health` (liveness, unchanged), `GET /health/ready` (both databases).
* `GET /api/metrics` (disabled unless `METRICS_API_KEY` is set): counters,
  timings, LLM requests/retries/tokens, estimated cost, per-trial token usage,
  active executions. Values are **per process, in memory, reset on restart**.
  For dashboards they would need to be exported to a monitoring system.

One full trial in testing (four user "continue" steps) made 63 LLM requests
and used about 199 000 input and 15 000 output tokens.

## Security

**There is no authentication or authorization.** Anyone who can reach the API
can create, read, resume and delete any trial, and trial IDs are sequential,
so they can be enumerated (OWASP API1, broken object-level authorization).
This was not changed: there is no user identity or trial ownership in the data
model to authorize against.

In place: all queries use the ORM (parameterized); request parameters and
bodies are validated; request bodies are size-limited; errors do not expose
internals; secrets come from the environment (`.env` is git-ignored and has
never been committed); CORS is restricted to configured origins; the metrics
endpoint is key-protected. There are no file uploads.

Proposed smallest compatible step (not implemented, needs a decision):

1. Interim: a shared API key checked by a FastAPI dependency on `/api/*`,
   sent by the frontend from build configuration. Stops anonymous access.
   It does not separate users, and a key shipped to a browser is visible to
   that browser's user.
2. Per-user access: an identity provider (e.g. OIDC/JWT), a nullable
   `trials.owner_id` column (`ALTER TABLE trials ADD COLUMN owner_id`, so
   existing trials stay readable to administrators), and an ownership check in
   every `/api/trials/{id}*` handler, including the SSE stream.

## Performance notes

* History and details use a fixed number of queries (no N+1). Indexes were
  added for `trials.status` and `trials.created_at` (history filter and
  sort), created with `IF NOT EXISTS` at startup, so existing data is untouched.
* Graph compilation costs about 8 ms and was left as is.
* The SSE endpoint polls the database every second per open stream. That is
  fine for a few viewers; many concurrent viewers would need push-based events.
* SQLite allows one writer at a time. WAL and the busy timeout cover this
  application's load; many concurrent trials or several hosts would need a
  server database.
