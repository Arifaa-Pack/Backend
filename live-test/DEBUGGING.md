# Debugging a local end-to-end test: full step-by-step logs (8 Dec 2026)

For Hamthan, testing the whole product on this PC with the `kxuser` stack (`live-test/RUN_FROM_SCRATCH.md`).
Every command is typed in **Windows PowerShell** in your `F:\kairox-user` folder, after `$dc` is set (section 2
of RUN_FROM_SCRATCH). Built on branch `Debug_Logs` (work packages WP-G1 … WP-G7, `docs/V1_CHANGE_PLAN.md`).

## 1. What you get

With the debug add-on on, **every step of every flow writes one log line**, and every line carries the ids of
its story, so you can filter one deal and read what happened, in order:

```
2026-12-08T10:02:11Z [info ] message.received   channel=email deal_ref=0b1c… message_ref=7f2a… sender_verified=True text='Can you do 0.19?'
2026-12-08T10:02:11Z [info ] event.published    deal_ref=0b1c… event_type=message.received.v1 subscribers=agents.event,crm.event
2026-12-08T10:02:14Z [info ] turn.routed        deal_ref=0b1c… action=answer graph=deal role=negotiation reason=stage
2026-12-08T10:02:16Z [info ] llm.done           deal_ref=0b1c… model=… ms=1840 tokens_in=5120 tokens_out=96
2026-12-08T10:02:16Z [info ] deal.verdict       deal_ref=0b1c… kind=needs_manager
2026-12-08T10:02:16Z [warning] turn.handover    deal_ref=0b1c… why=price_guard
2026-12-08T10:02:17Z [info ] turn.finished      deal_ref=0b1c… outcome=handoff reply='Let me check with my manager…'
2026-12-08T10:02:17Z [info ] outbound.queued    deal_ref=0b1c… kind=reply send_at=now
2026-12-08T10:02:19Z [info ] outbound.sent      deal_ref=0b1c… kind=reply provider_id=… ms=820
```

Four places show the same story, from different sides:

| Where | What it shows | When to use it |
|---|---|---|
| `docker logs` (or the saved file) | every step, readable, with texts | always first |
| `kx debug deal <id>` | the deal's rows from the databases, in time order, and **what it waits for** | "it froze, why?" |
| SigNoz (http://localhost:8080) | the same log lines, searchable, linked to traces | long runs, many deals |
| Phoenix (http://localhost:36006) | each AI model call: the full prompt and the answer | "why did the AI say that?" |

## 2. Turn debug mode on

The code is on branch `Debug_Logs`. Take it into your clone and rebuild the image once:

| Command | What it does |
|---|---|
| `git fetch` then `git checkout Debug_Logs` | Takes the branch with the new logging. |
| `docker build -t kxlive/app:local .` | Rebuilds the backend image with the new code. |
| `docker @dc -f live-test/compose/debug.yml up -d --force-recreate api worker worker-ai beat` | Restarts the four app containers in debug mode. Add `-f live-test/compose/claude.yml` / `telegram.yml` before `up` if you use them. |
| `docker @dc up -d --force-recreate api worker worker-ai beat` | Back to normal logging (the same command without `debug.yml`). |

What `debug.yml` switches on:

- `KX_LOG_LEVEL=DEBUG`: every step of our code (libraries stay at INFO, so no noise from them)
- `KX_LOG_JSON=false`: readable lines instead of JSON
- `KX_LOG_CONTENT=true`: the buyer's text, the AI's answer and every field of a state change (figures too),
  cut at 2,000 characters
- `KX_LOG_MASK=false`: phones and e-mails as written, no `*****`
- `KX_LOG_LOCALS=true`: under a stack trace, the value of every variable in each function, so you see
  exactly which value broke it
- `KX_APP_OTLP_LIBRARY_LOG_LEVEL=INFO`: uvicorn / Celery / SQLAlchemy info lines reach SigNoz too

`KX_LOG_CONTENT`, `KX_LOG_MASK=false` and `KX_LOG_LOCALS` are **local only**: a production server refuses to
start with any of them. Error and warning messages are always shown in full, with or without `debug.yml`.

## 3. Follow one deal

**Find the deal id** (or use the number the CRM shows, e.g. `D-2026-00042`):

```
docker exec kxuser-api-1 kx debug recent
```

**Its story and what it waits for** (add `--texts` for the messages; `--since-hours 2` for the last 2 hours):

```
docker exec kxuser-api-1 kx debug deal D-2026-00042 --texts
```

It ends with **"Waiting for:"**, for example:

```
Waiting for:
  - The AI is paused (below_range) since 08 Dec 14:02:16: a person resumes it.
  - Approval 'counter' waits for the manager since 08 Dec 14:02:16 (deadline 08 Dec 15:02:16).
```

**The logs of that deal, live** (Ctrl+C stops):

```
docker @dc logs -f api worker worker-ai beat | Select-String 0b1c2d3e-...
```

**Save a whole test run** (all four containers merged in time order) and that deal's lines on their own:

```
powershell -File live-test\scripts\capture_logs.ps1 -Name email-negotiation -Deal 0b1c2d3e-... -Since 1h
```

The files go to `live-test\results\logs\` (git-ignored: they hold the test buyer's texts).

## 4. Errors and warnings

### How they look

Every line, ours and the libraries' (Celery, uvicorn, SQLAlchemy), starts with its time and its **level in
brackets**. An error is followed by its **stack trace**: the file and line where it broke, and in debug mode
the value of every variable in each function.

```
2026-12-09T10:02:16Z [warning  ] outbound.refused   deal_ref=0b1c… kind=reply reason=kill_switch
2026-12-09T10:02:19Z [warning  ] job.retry          deal_ref=0b1c… task=agents.event tries=1 error_type=KeyError error='unit_price'
Traceback (most recent call last):
  File "/app/packages/kx-agent-framework/src/kx/agents/runtime/service.py", line 512, in _execute
    ...
    qty = 5000
KeyError: 'unit_price'
2026-12-09T10:02:44Z [error    ] job.failed_final   deal_ref=0b1c… task=agents.event tries=5 error='unit_price'
Traceback (most recent call last):
  ...
2026-12-09T10:03:01Z [error    ] Task kx.run_job raised unexpected [celery.app.trace] deal_ref=0b1c…
Traceback (most recent call last):
  ...
```

- **`[warning  ]`** = something was refused, held, retried or handed over; the flow may go on. The line says
  why: `reason=`, `why=`, `error=`.
- **`[error    ]`** = a step failed for good. The stack trace under it says where.
- A library line names its source at the end of the message: `[celery.app.trace]`, `[uvicorn.error]`,
  `[sqlalchemy.pool]`. It carries the same `deal_ref` / `job_id` as ours when it happens inside a job.
- Error messages (`error=`, `detail=`) are always in the line, debug mode or not.

### See only errors and warnings

**After a run (the easiest):** `capture_logs.ps1` always writes a third file with only the warnings and errors,
each with its stack trace, and prints a count:

```
powershell -File live-test\scripts\capture_logs.ps1 -Name email-negotiation -Since 1h

ERRORS: 2   WARNINGS: 1   -> ...\2026-12-09_1405_email-negotiation_errors.log
     1 x celery.app.trace: Task kx.run_job raised unexpected  [worker]
     1 x job.failed_final  [worker-ai]
     1 x outbound.refused  [worker]
```

**Live, while you test** (each error with the 20 lines under it, i.e. its stack trace):

```
docker @dc logs -f api worker worker-ai beat | Select-String -Pattern '\[(warning|error|critical)' -Context 0,20
```

**In SigNoz:** Logs → `severity_text IN (WARNING, ERROR)`; add `deal_ref = <id>` for one deal. Click a line to
see `exception.type`, `exception.message` and `exception.stacktrace`.

**From the database:** `kx debug deal <id>` lists the deal's failed jobs with their last error, and the
messages that were blocked or not sent ("Jobs still open or failed", "Waiting for").

### Which lines are errors, which are warnings

| Level | Line | Means |
|---|---|---|
| **ERROR** | `job.failed_final` | A background job gave up after all its tries. Stack trace under it; also in `scheduled_jobs.last_error`. |
| **ERROR** | `api.unhandled`, `http.request status=500` | An API call crashed. Stack trace under it. |
| **ERROR** | `outbound.failed` (with a stack trace) | Sending crashed inside our code. |
| **ERROR** | `agents.all_models_failed`, `agents.turn_failed_last_resort` | Every AI model failed / the turn failed for good: the buyer got the safe reply, the deal went to the salesperson. |
| **ERROR** | `jobs.unknown_task`, `periodic.unknown` | A job name with no handler (a wiring mistake). |
| **ERROR** | `… [celery.app.trace]`, `… [uvicorn.error]` | A crash a library caught (outside our job runner). |
| WARNING | `job.retry` | A job failed and will run again: `error=` and the stack trace. |
| WARNING | `http.refused` (409 / 422) | The API refused a business rule: `reason=`, `detail=` (what the caller was told). |
| WARNING | `outbound.refused`, `outbound.blocked`, `outbound.cancelled` | A message was not sent: kill switch, opt-out, 24-hour WhatsApp window, no send grant … |
| WARNING | `outbound.retry`, `outbound.failed` (no stack trace) | WhatsApp, Telegram or the mail server refused or timed out: `error=` is their answer. |
| WARNING | `vendor.http status=4xx/5xx`, `vendor.retry` | An outside service answered with an error, or is retried. |
| WARNING | `turn.handover` | The AI stopped on this deal: `why=` (price_guard, circuit_open, spend_cap …). |
| WARNING | `guard.price action=blocked` | The price guard blocked the AI's reply (`refused=` the figures). |
| WARNING | `llm.error`, `llm.standby_answered` | A model call failed (`error=` the vendor's message) / the standby model answered. |
| WARNING | `agents.no_reply_address` | The AI answered but there is no address to send it to. |
| WARNING | `… [sqlalchemy.pool]` and other library warnings | A library warns (a slow or dropped database connection …). |

## 5. SigNoz on this PC (optional, about 4–8 GB of memory)

| Command | What it does |
|---|---|
| `powershell -File live-test\signoz\start.ps1` | Downloads SigNoz v0.129.0 (the server's release) to `F:\signoz` the first time, then starts it. `-Dir D:\signoz` puts it elsewhere. |
| open http://localhost:8080 | **Create the admin account first.** Until then SigNoz does not open port 4318 and nothing arrives. |
| `powershell -File live-test\signoz\start.ps1 -Stop` | Stops it (the data stays). |

The stack already sends to it (`KX_APP_OTLP_ENDPOINT=http://host.docker.internal:4318` in `live.yml`). In SigNoz:

- **Logs** → filter `deal_ref = <deal id>`: one deal's whole story across api, worker and worker-ai.
- **Logs** → `severity_text IN (WARNING, ERROR)`: every refusal and every failure.
- **Logs** → `body = turn.finished`: one line per AI turn (outcome, tokens, tools, guard results).
- A row of `audit_events` (or a log line) has a `trace_id`: **Traces** → paste it to see the request or job
  that made the change, step by step with timings.

## 6. The log lines, in the order a buyer message goes through

| Line | Level | Means |
|---|---|---|
| `http.request` | info | One API call: route, status, ms. Its `request_id` is on every line the call wrote (and in the `X-Request-Id` answer header). |
| `http.refused` | warning (409/422) / info | The API refused: `code`, `reason`, and the text the caller got (`detail`). |
| `http.invalid` | info | 422 from bad input: the names of the bad fields. |
| `email.parsed` | info | An e-mail was read from the mailbox: `sender_verified` (False = no AI reply), attachments. |
| `email.feedback` | info | A bounce or complaint report. |
| `message.received` | info | A buyer message stored: channel, deal, verified, the text. **Start of every story.** |
| `message.duplicate` | debug | The same message again (webhook retry): ignored. |
| `optout.rule_stop` | info | The words were a stop: that channel (or all) stops now. |
| `event.published` | info | An event and the jobs it starts (`subscribers=none` = nobody listens: a wiring problem). |
| `job.started` / `job.done` | debug | A background job ran (ms). |
| `job.retry_later` | info | The job waits and tries again (e.g. the buyer is not matched yet). |
| `job.retry` | warning | The job failed and will retry: `error_type`, `error`. |
| `job.failed_final` | **error** | The job gave up: the stack trace says where. Also in `scheduled_jobs.last_error`. |
| `deal.resolved` | info | Which deal the buyer's message joins: `current`, `newest_open` or `created`. |
| `agents.message_skipped` | info | No AI turn: `reason=no_deal` or `empty_text`. |
| `agents.unverified_sender_no_reply` / `agents.opted_out_no_reply` | info | No AI turn: forged sender / stopped buyer. |
| `agents.merged_into_newer_message` | info | The buyer wrote again quickly: the newer message answers both. |
| `turn.started` | info | An AI turn starts: the buyer's text. |
| `turn.context` | debug | What the router decides from: stage, AI on, quiet / fallback channels, open request. |
| `turn.routed` | info | **The router's decision**: `action` (answer / hold / silent / acknowledge), role, `reason`. A `hold` or `silent` is on purpose, not a freeze. |
| `llm.start` / `llm.done` | debug / info | One model call: model, ms, tokens, the answer. |
| `llm.error` | warning | A model call failed (the standby or the safe reply follows). |
| `tool.call` | info | A tool the AI used: name, ok / error / denied, ms, the result. |
| `deal.ask` / `deal.verdict` | info | What the AI read from the buyer (counter, accept …) and the CRM's answer (accept / counter / needs manager / change request). |
| `guard.price` | info / warning | The price guard rewrote (info) or blocked (warning) the AI's reply. |
| `turn.handover` | warning | The AI hands the deal to a person: `why` (price_guard, circuit_open, spend_cap …). |
| `turn.finished` | info | **The turn's result**: outcome, tokens, tools, guards, the reply. |
| `agents.no_reply_address` | warning | The AI answered but there is no address to send to. |
| `state.changed` | info | A CRM change: stage, approval, grant, AI pause, takeover … (`changes=stage: A -> B`). |
| `quote.needs_person` | info | No quote draft: a person prices it, or a quantity change request. |
| `followup.scheduled` / `followup.on_hold` | info | A follow-up planned, or not (taken over / open request). |
| `outbound.requested` | info | A message to send: kind, who asked, the text. |
| `outbound.queued` | info | Accepted: `send_at=now`, or **a later time** (contact hours, weekly cap, rate limit). |
| `outbound.refused` / `outbound.blocked` | warning | Not sent and why (`kill_switch`, `opt_out`, `window_closed`, `no_grant` …). |
| `outbound.sent` | info | Handed to the provider (WhatsApp, e-mail, Telegram): its id, ms. |
| `outbound.retry` / `outbound.failed` | warning | The provider refused or timed out. |
| `vendor.http` | debug / warning | One call to a vendor: host, path, status, ms (warning from 400 up). |
| `alerts.ladder_step` / `alerts.ladder_waiting` | info | The approval reminder ladder: the step sent, or waiting for office hours. |

## 7. "The negotiation froze": the checklist

1. `kx debug deal <id>`: read **Waiting for:** first. Most "freezes" are a pause, a takeover, an open approval
   or a reply held until office hours.
2. No line names the problem? Look for the buyer's message: `docker @dc logs worker-ai | Select-String <deal id>`.
   - no `message.received` → the message never arrived (e-mail: Stalwart; Telegram: the forwarder script).
   - `message.received` but no `turn.started` → see `agents.*` lines (skipped, unverified, stopped, merged) and
     `job.retry` / `job.failed_final`.
   - `turn.routed action=hold / silent` → on purpose (open request, takeover). `reason` says which.
   - `turn.finished outcome=handoff` → `turn.handover why=…` says why the AI stopped.
   - a reply but no `outbound.sent` → `outbound.queued send_at=<later>` (held) or `outbound.refused / blocked`.
3. "Why did the AI say that?" → Phoenix, project `pack`, filter `kx.deal_ref`.

## 8. What the logs hide: local test vs the server

| | Local test with `debug.yml` | Server (production) |
|---|---|---|
| Buyer texts, AI answers | shown in full | not shown |
| Phones, e-mails | as written | masked (`+971*****67`) |
| State changes (`state.changed`) | every field, figures included | allow-listed fields only: never a price, cost, markup, minimum price or ladder step |
| Stack traces | with every function's variables | without the variables |
| Error and warning messages | shown in full | shown in full |
| Tokens, API keys, passwords | never printed by our lines; the Telegram bot token is cut out of vendor paths. **But** a stack trace's variables (`KX_LOG_LOCALS`) can hold one, e.g. the Telegram URL | never printed |

The server refuses to start with `KX_LOG_CONTENT`, `KX_LOG_MASK=false`, `KX_LOG_LOCALS` or `KX_LOG_SQL`
(`check_debug_logging` in `packages/kx-core-db/src/kx/core/logging.py`). The saved files in
`live-test\results\logs\` are git-ignored; never send a debug log file to anyone outside the team.
