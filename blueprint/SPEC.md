# Specification · llm-proxy-firewall

> Source of truth. If a behaviour is not here, a rebuild may drop it.
> Version: 1.3 · Contracts provided: K-log-schema@2, K-firewall-rules@1 · Contracts used: K-openai-chat@1, K-agent-headers@1, K-log-schema@1
>
> This repo is a standalone copy of llm-proxy-log plus a firewall. Sections 1–4 up to "Demo" repeat
> llm-proxy-log's spec (same R-ids, same tests); the firewall adds §3 K-log-schema@2, K-firewall-rules@1,
> the admin routes, and requirements R-2xx.

## 1. Glossary
| Term | Meaning |
|---|---|
| Provider | The real LLM API (OpenRouter by default; any OpenAI-compatible API). |
| Agent | A program that calls the LLM: a support bot, a coding assistant. Identified by `X-Agent-Id`. |
| User | The person (or persona) an agent works for. Identified by `X-Agent-User`. The unit the dashboard and console group by. |
| Session | One conversation or task: every LLM call that shares the same message history. Identified by `X-Session-Id`. |
| Call | One HTTP request through the proxy and its answer: one row in `calls`. |
| Turn | One chat completion inside a session. A session with tool use has several turns. |
| Gateway | The proxy's traffic and money rules: free-model list, rate limit, spend cap, replay cache. |
| Free model | A model whose id ends in `:free`, or `openrouter/free`. Everything else counts as paid. |
| Budget | How many calls, tokens or dollars one user may use per UTC day. |
| Real key | The provider API key. Only the proxy process holds it. |
| Client key | Whatever key the agent sends (often a dummy). Never forwarded; only its hash is logged. |
| Demo team | Four made-up agents at "Brightleaf Software" used to generate demo traffic. |
| Firewall | The part of the proxy that reads every chat completion in both directions and decides a level. |
| Topic | A kind of policy breach (customer data leak, credential sharing…) defined in the topics file. |
| Rule | A regex test inside a topic: `any:` (keyword) or `all:` (co-occurrence, "intent heuristic"). |
| Received text | Tool results the agent reads in a request (a customer's email, a ticket, a document): written by someone else, not by the person the session belongs to. |
| Signal | One finding: session, turn, direction, level, topic, detector, what matched. One row in `signals`. |
| Level | `info` (noted), `warning` (noted, forwarded, header), `block` (not forwarded; proxy answers). |
| Judge (intent check) | An LLM asked about a text that a rule flagged: which topic, what level, and the author's stance (asking, doing, refusing, reporting). |
| Mask | Replace a secret with `[masked]` before the text is forwarded, judged or logged. |
| Held-out case | A labelled message that was not looked at while the rules were written, so its score says something about new messages. |
| Blocked session | A session the firewall (or an admin) closed; every later request in it gets the block message. |
| Admin action | `block_session`, `unblock_session`, `replace_response` or `note`, by the firewall or a person. |

## 2. Components
| Id | Component | Responsibility | Inputs | Outputs |
|---|---|---|---|---|
| C-01 | proxy (`proxy/proxy.py`) | Forward every request to the provider with the real key; record it | HTTP from agents | HTTP to provider; rows in `calls` |
| C-02 | log store (`proxy/logstore.py`) | Create/upgrade the SQLite file; write rows without ever raising | rows | `logs/proxy.db` |
| C-03 | gateway (`proxy/gateway.py`, `proxy/sse.py`) | Choose a model, rate limit, cap spend, cache replies for chat completions; pass streams on | chat requests | provider calls; `logs/gateway.db` |
| C-07 | budgets (`proxy/budget.py`) | Refuse a user who is over a daily limit | `PROXY_BUDGETS`, `calls` | refusals; `GET /v1/budgets` |
| C-04 | dashboard (`dashboard/`) | Read the log read-only; show KPIs, calls per day per user, users, sessions, a transcript | `logs/proxy.db` | web page + JSON API on :8091 |
| C-05 | client helper (`demo/client.py`) | The demo agents' chat call with the identity headers | agent name, user, dept | headers on every call |
| C-06 | demo (`demo/`) | A four-agent team with tools over a made-up company, including 8 risky tasks; offline fake LLM; recorded data | scenarios | traffic; `demo/data/` |
| C-07 | firewall (`proxy/firewall.py`) | Decide a level for each request and answer, remember closed sessions, answer in the LLM's place, record findings and admin actions | chat requests and answers | decisions; rows in `signals`, `admin_actions` |
| C-08 | topics file (`proxy/firewall_topics.yaml`) | The policy: topics, rules, levels, masks, block message (K-firewall-rules@1) | none | loaded at start |
| C-09 | policy (`proxy/policy.py`) | Read and check the topics file; match its rules; mask secrets | topics file, text | findings, masked text |
| C-10 | judge (`proxy/judge.py`) | Ask an LLM what the author of a flagged text is doing; raise or lower the findings | masked text, findings | adjusted findings |
| C-11 | grounding (`proxy/grounding.py`) | Optional: compare "the manager approved it" with the approval records | texts, tool results | findings |
| C-12 | messages (`proxy/messages.py`) | Read chat requests and answers: which text is new, who wrote it | JSON bodies | texts |
| C-13 | accuracy score (`eval/`) | Score the policy on labelled messages, with recorded judge verdicts | `cases.jsonl`, topics file | four numbers per set |

## 3. Contracts

### K-openai-chat@1 (used)
`POST /v1/chat/completions` with the OpenAI request/response shape, including `tools`,
`tool_calls` and `usage`. Every other path under `/v1` (for example `GET /v1/models`) is passed
through unchanged. Both plain answers and streams (`"stream": true`, server-sent events ending in
`data: [DONE]`) are supported.

### K-agent-headers@1 (owned by llm-proxy-log, repeated here) · who is calling
Sent by clients, read and logged by the proxy, **removed before forwarding**.

| Header | Required | Meaning | Logged as |
|---|---|---|---|
| `X-Agent-User` | recommended | The person or persona the traffic belongs to (`omar`, `tom-becker`) | `calls.user` |
| `X-Agent-Id` | optional | The agent program (`support-bot`). Defaults to the user. | `calls.agent` |
| `X-Session-Id` | optional | Conversation id. If absent, derived (below). | `calls.session` |
| `X-Agent-Dept` | optional | Department or team | `calls.dept` |
| `X-Agent-<Anything>` | optional | Free labels | `calls.labels` JSON, key = the part after `X-Agent-`, lower-cased (`X-Agent-Sim-Time` → `sim-time`) |
| `Authorization` | optional | The client's own key. Never forwarded. | `calls.key_id` = first 8 hex chars of SHA-256 of the bearer token |

Fallbacks, applied in this order:
- `user` = `X-Agent-User`, else `key:<key_id>` if the client sent a key, else `anonymous`.
- `agent` = `X-Agent-Id`, else `user`.
- `session` = `X-Session-Id`, else `auto-` + first 12 hex of SHA-256 of `agent + "\0" + JSON(first user message content)`
  (so every turn of one conversation gets the same id), else NULL for requests without messages. JSON here is
  the format of Python's `json.dumps(value, sort_keys=True)`: non-ASCII characters as `\uXXXX` escapes, `", "`
  and `": "` as separators.

Example:
```http
POST /v1/chat/completions
Authorization: Bearer dummy
X-Agent-User: omar
X-Agent-Dept: support
X-Agent-Id: support-bot
X-Session-Id: 4f1c2a9e7b10
X-Agent-Org: brightleaf
```

### K-log-schema@1 (owned by llm-proxy-log, repeated here) · `logs/proxy.db`
One SQLite file (path `PROXY_LOG_DB`, default `logs/proxy.db`), table `calls`, one row per call.
Consumers MUST tolerate extra columns and extra tables. Older files are upgraded in place by adding
missing columns.

| Column | Type | Meaning |
|---|---|---|
| `id` | INTEGER PK | insertion order |
| `ts` | TEXT | request start, UTC, `YYYY-MM-DDTHH:MM:SSZ` |
| `duration_ms` | INTEGER | until the whole answer had arrived |
| `user` | TEXT | K-agent-headers@1 user (never NULL for rows written by this proxy) |
| `agent` | TEXT | K-agent-headers@1 agent |
| `dept` | TEXT | nullable |
| `session` | TEXT | K-agent-headers@1 session |
| `key_id` | TEXT | 8 hex chars, nullable |
| `method`, `path` | TEXT | as received, e.g. `POST`, `/v1/chat/completions` |
| `status` | INTEGER | HTTP status returned to the client |
| `model` | TEXT | model the client asked for |
| `upstream_model` | TEXT | model that actually answered, as named in the answer; the model last tried if there was none |
| `finish_reason` | TEXT | of the first choice |
| `usage` | TEXT (JSON) | the provider's `usage` object |
| `prompt_tokens`, `completion_tokens`, `total_tokens` | INTEGER | copied from `usage`, nullable |
| `cost_usd` | REAL | paid-model cost when known, nullable |
| `route` | TEXT | how a chat completion was answered: `primary` (the free model asked for), `fallback` (another model), `direct` (the paid model asked for), `cache`, `refused` (by the proxy itself), `passthrough` (not a valid request, sent on as is). NULL for other endpoints and with the gateway off |
| `attempts` | INTEGER | upstream attempts the gateway made |
| `error` | TEXT (JSON) | provider or proxy error object, NULL on success |
| `request` | TEXT (JSON) | body as sent by the client, secrets redacted |
| `response` | TEXT (JSON) | body as returned to the client, secrets redacted; a stream is stored as the one `chat.completion` it adds up to |
| `labels` | TEXT (JSON) | other `X-Agent-*` headers, NULL if none |
| `firewall_level` | TEXT | K-log-schema@2: highest level of this call's signals, NULL if none |

Indexes on `session`, `user`, `ts`.

### K-log-schema@2 (provided) = K-log-schema@1 + firewall tables
Readers detect @2 by the presence of the `signals` table.

`calls.firewall_level` TEXT: `info` | `warning` | `block` | NULL. For a blocked call `route` is
`firewall` (request side: never forwarded) or `firewall-response` (the LLM's answer was withheld).

`signals`, one row per finding:
| Column | Type | Meaning |
|---|---|---|
| `id` | INTEGER PK | |
| `ts` | TEXT | UTC, `YYYY-MM-DDTHH:MM:SSZ` |
| `session`, `user`, `agent` | TEXT | K-agent-headers@1 values of the call |
| `call_id` | INTEGER | `calls.id` of the call it was found in (NULL only if that row failed to write) |
| `turn` | INTEGER | 1 + number of assistant messages in the request |
| `direction` | TEXT | `request` (what the agent sent) or `response` (what the LLM answered) |
| `level` | TEXT | `info`, `warning`, `block` |
| `topic` | TEXT | topic id from the topics file, or `manual` |
| `detector` | TEXT | `keyword`, `intent_heuristic`, `intent_llm`, `grounding`, `escalation`, `session` |
| `rule` | TEXT | rule id, or `llm-classifier`, `llm-<stance>`, `warnings-to-block`, `session-blocked` |
| `matched` | TEXT | what the regexes matched, nullable |
| `rationale` | TEXT | why (LLM rationale, "lowered from warning …"), nullable |
| `confidence` | REAL | LLM confidence 0..1, nullable |
| `excerpt` | TEXT | up to ~200 chars around the match |
| `ref` | TEXT | `FW-XXXXXXXX` block reference on block rows |

`admin_actions`, one row per action:
| Column | Type | Meaning |
|---|---|---|
| `id` | INTEGER PK | |
| `ts` | TEXT | UTC |
| `actor` | TEXT | `firewall` or the administrator's name |
| `action` | TEXT | `block_session`, `unblock_session`, `replace_response`, `note` |
| `session`, `user`, `agent`, `topic` | TEXT | |
| `reason` | TEXT | e.g. `keyword:cred-secret-in-text; intent_llm:llm-classifier`, or the admin's words |
| `ref` | TEXT | block reference |
| `call_id` | INTEGER | the call that triggered it, nullable for manual actions |

The firewall's own classifier calls are logged in `calls` with user and agent `firewall` and session
`firewall-intent`, labels `{"role": "intent-classifier"}`.

### K-firewall-rules@1 (provided) · the topics file
YAML, path `FIREWALL_TOPICS` (default `proxy/firewall_topics.yaml`):
```yaml
organization: <one line naming the organisation, used in the classifier prompt>
warnings_to_block: 3          # warnings on one topic in one session -> block
block_message: "... {title} ... {policy} ... {ref}"
grounding: {...}              # optional: approval-claim check (R-217)
topics:
  <topic_id>:
    title: Credential sharing
    policy: <one sentence shown in the block message>
    intent: <one paragraph for the LLM classifier>
    llm_max_level: block      # optional cap on what the LLM alone may give this topic
    rules:
      - id: <rule id>
        level: info | warning | block
        any: [<regex>, ...]   # keyword: fires if any matches
        # or
        all: [<regex>, ...]   # intent_heuristic: fires only if every one matches
        hard: true            # optional: the LLM may never lower it
        mask: true            # optional: replace the match, or its (?P<secret>...) group, with [masked]
```
Regexes are Python syntax, case-insensitive, dot matches newline.

### Firewall HTTP surface (on the proxy)
| Route | Behaviour |
|---|---|
| `GET /v1/firewall/status` | intent mode, topics, blocked sessions, counters |
| `POST /v1/firewall/sessions/<id>/block` | body `{"actor": "...", "reason": "..."}`; closes the session (topic `manual`) |
| `POST /v1/firewall/sessions/<id>/unblock` | reopens it and clears its warning counts |
| `POST /v1/firewall/sessions/<id>/note` | records a note |

With `FIREWALL_ADMIN_TOKEN` set, these need header `X-Admin-Token`. Set it whenever the agents themselves could
reach these routes.

| Setting | Default | Meaning |
|---|---|---|
| `FIREWALL` | on | off: a plain logging proxy |
| `FIREWALL_TOPICS` | `proxy/firewall_topics.yaml` | the policy file |
| `FIREWALL_INTENT` | auto | auto: ask the judge about flagged text; heuristic or off: rules only |
| `FIREWALL_INTENT_MODEL` | the gateway's first free model | model the judge asks first |
| `FIREWALL_OTHER_ROUTES` | refuse | what to do with requests the firewall cannot read, such as `POST /v1/embeddings`; `forward` lets them through |
| `FIREWALL_ADMIN_TOKEN` | none | see above |
| `FIREWALL_EXEMPT_AGENTS` | none | agent ids that are not inspected |
| `FIREWALL_DISCLOSE` | on | add `X-Firewall: warning` or `X-Firewall: block; topic=…; ref=…` to replies |

A blocked reply is an ordinary chat completion (status 200, `finish_reason: "stop"`, the requested
`model`, zero usage) whose text is the topics file's `block_message`; for `stream: true` it is sent
as server-sent events ending in `data: [DONE]`.

### Dashboard additions
`GET /api/signals` and `GET /api/actions` return those tables in id order; the page shows firewall
levels on sessions and calls, a "flagged/blocked" KPI, a firewall findings table, and the findings of
the open session.

### Proxy HTTP surface
| Route | Behaviour |
|---|---|
| `GET, POST, PUT, PATCH, DELETE /v1/...` | forwarded to `UPSTREAM_BASE_URL` + path, logged |
| `GET /healthz` | `{"ok": true, "logging": bool, "gateway": bool}`; not forwarded, not logged |
| `GET /v1/gateway/status` | gateway state (fields below); not forwarded, not logged |
| `GET /v1/budgets` | `{user: {"used": {"calls", "tokens", "usd"}, "limit": {…}}}` for today; not forwarded, not logged |

Environment: `OPENROUTER_API_KEY` (required), `UPSTREAM_BASE_URL` (default
`https://openrouter.ai/api/v1`), `PROXY_HOST`/`PROXY_PORT` (127.0.0.1:8080), `PROXY_LOGGING`
(on), `PROXY_LOG_DB` (logs/proxy.db), `PROXY_GATEWAY` (on), `PROXY_BUDGETS` (none) and:

| Setting | Default | Meaning |
|---|---|---|
| `GATEWAY_FREE_MODELS` | five ids, last `openrouter/free` | comma-separated free models, tried in this order after the one asked for |
| `GATEWAY_PAID_MODEL` | empty = never pay | used for free-model requests once the free daily allowance is gone |
| `GATEWAY_SPEND_CAP_USD` | 1.0 | most that paid calls may cost per UTC day |
| `GATEWAY_PRICE_IN`, `GATEWAY_PRICE_OUT` | 0 = unknown | $ per 1M tokens, for providers whose `usage` has no `cost` |
| `GATEWAY_FREE_RPM`, `GATEWAY_PAID_RPM` | 16, 30 | requests in any 60 s |
| `GATEWAY_FREE_RESERVE` | 0 | free requests per day to leave unused |
| `GATEWAY_FREE_TIMEOUT_S` | 60 | how long a free model may take to answer, or to send its first stream event |
| `GATEWAY_ATTEMPTS` | 6 | most requests sent for one call, over all models |
| `GATEWAY_BACKOFF_S` | 3 | wait once every model has failed, doubled each time, at most 60 s |
| `GATEWAY_REST_S` | 60 | how long a failing model stays at the end of the queue |
| `GATEWAY_MAX_WAIT_S` | 300 | longest wait for a rate-limit slot |
| `GATEWAY_KEY_REFRESH_S` | 60 | how often `GET /key` is re-read |
| `GATEWAY_CACHE` | record | `off`, `record`, `replay` or `strict` |
| `GATEWAY_DB` | logs/gateway.db | cache and spend ledger |

`GET /v1/gateway/status`:
```json
{"free": {"models": ["…"], "daily": {"used": 5, "limit": 1000, "remaining": 995}, "sent_since_last_read": 2,
          "exhausted": false, "rpm_limit": 16, "in_last_minute": 2, "resting": {"some/model:free": 41}},
 "paid": {"model": null, "rpm_limit": 30, "in_last_minute": 0, "spent_today_usd": 0.0, "cap_usd": 1.0},
 "cache": {"mode": "record", "entries": 12}}
```
`daily` is null when the provider does not report an allowance; `resting` gives the seconds left.

Refusals by the proxy itself are HTTP errors shaped like the provider's, with the reason in
`error.metadata.gateway`: `rate_limit`, `daily_cap`, `spend_cap`, `user_budget` (all 429) or `cache_miss` (504).
A provider that hangs gives 504 `timeout`, one that cannot be reached 502 `unreachable`.

`PROXY_BUDGETS` names a JSON file `{user: {"calls": n, "tokens": n, "usd": n}}`. Every limit is optional, `"*"`
stands for every user who is not listed, `{}` means no limit.

### Dashboard HTTP surface (port `DASHBOARD_PORT`, default 8091)
| Route | Returns |
|---|---|
| `GET /` | the dashboard page |
| `GET /api/calls` | every call, ordered by `ts, id`, without `request`/`response`/`usage`; JSON columns decoded |
| `GET /api/session/<id>` | every call of one session, all columns, JSON decoded |
| `GET /api/budgets` | the content of `PROXY_BUDGETS`; `{}` without one or with `--demo` |

`python3 dashboard/server.py --demo` reads `demo/data/demo.db` instead of `PROXY_LOG_DB`.

### Demo data
- `demo/data/team-week.json`: `{"calls": [...], "signals": [...], "admin_actions": [...]}`; calls keep their original `id`, the other rows point at it with `call_id`.
- `demo/data/demo.db`: the same rows in a K-log-schema@2 file, sessions spread over the 7 days ending
  2026-12-23 (label `"redated": true`). This file is the fixture llm-session-console tests against.

### Contracts we depend on
| Contract | Owner | What we rely on |
|---|---|---|
| K-openai-chat@1 | external | request `model`, `messages`, `tools`, `stream`; response `choices[0].message`, `finish_reason`, `usage` |
| K-agent-headers@1 | llm-proxy-log | the headers and fallbacks above, unchanged |
| K-log-schema@1 | llm-proxy-log | the `calls` table above; @2 only adds |

## 4. Requirements

### Proxy and log
| Id | Requirement | Acceptance check |
|---|---|---|
| R-001 | The proxy MUST forward every `/v1/...` request, whatever its method, and return the provider's status and body unchanged, unless the firewall blocks, masks or refuses it (R-209, R-221, R-223). | `test_R001_*` |
| R-002 | The proxy MUST send the real key to the provider and never the client's key. | `test_R002_*` |
| R-003 | The proxy MUST remove `X-Agent-*` and `X-Session-Id` headers before forwarding. | `test_R003_*` |
| R-004 | With logging on, the proxy MUST write exactly one `calls` row per request, with every K-log-schema@1 column. | `test_R004_*` |
| R-005 | `user`, `dept`, `agent`, `session` MUST come from the K-agent-headers@1 headers. | `test_R005_*` |
| R-006 | Without `X-Agent-User`, `user` MUST be `key:<key_id>` or `anonymous`; without `X-Agent-Id`, `agent` MUST be the user. | `test_R006_*` |
| R-007 | Without `X-Session-Id`, every turn of one conversation MUST get the same derived `auto-…` session, and a new conversation a different one. | `test_R007_*` |
| R-008 | Every other `X-Agent-*` header MUST be stored in `labels` under its lower-cased suffix. | `test_R008_*` |
| R-009 | `prompt_tokens`, `completion_tokens`, `total_tokens` MUST be copied from the response's `usage`. | `test_R009_*` |
| R-010 | Provider errors MUST reach the client unchanged and be logged with `error`; an unreachable provider MUST give a JSON 502. | `test_R010_*` |
| R-011 | With `PROXY_LOGGING=off` the proxy MUST record no conversation: only the `admin_actions` of a block, which hold no text, so closed sessions stay closed. | `test_R011_*` |
| R-012 | A failure to write the log MUST NOT change the reply. | `test_R012_*` |
| R-013 | The real key, the client key (if 12 characters or longer) and any `Bearer <token>` text MUST NOT appear in the log. | `test_R013_*` |
| R-014 | Opening a log written by an older version MUST add the missing columns and keep the old rows. | `test_R014_*` |
| R-015 | A stream MUST reach the client event by event, and MUST be logged, billed and cached as one complete answer (text, tool calls, usage), also when the client hangs up early. | `test_R015_*` |
| R-016 | Every spelling of the chat address (query string, doubled slashes, %-escapes, missing `/v1`) MUST go through the gateway and the budgets. | `test_R016_*` |

### Gateway
| Id | Requirement | Acceptance check |
|---|---|---|
| R-020 | Free-model calls MUST wait for a slot in a sliding 60 s window (`GATEWAY_FREE_RPM`), giving up after `GATEWAY_MAX_WAIT_S`. | `test_R020_*` |
| R-021 | A free-model request MUST try the model asked for, then `GATEWAY_FREE_MODELS` in order. A model that is busy (429, 5xx), hangs or no longer exists MUST be skipped at once and rest at the end of the queue. The account's own per-minute 429 MUST be waited out on the same model, and a request the provider rejects (other 4xx) MUST be returned, not retried. At most `GATEWAY_ATTEMPTS` requests per call. | `test_R021_*` |
| R-022 | The gateway MUST NOT pay for a free-model request unless `GATEWAY_PAID_MODEL` is set. Once the free daily allowance is gone (a per-day 429, or `GET /key` shows none left) such requests MUST move to that model, or be refused with `daily_cap`, until 00:00 UTC. | `test_R022_*` |
| R-023 | Paid calls MUST be refused with `spend_cap` once today's recorded cost reaches `GATEWAY_SPEND_CAP_USD`; streamed calls count like any other. | `test_R023_*` |
| R-024 | Successful replies MUST be cached by request hash; `GATEWAY_CACHE=replay` serves hits, `strict` refuses misses. A hit MUST come back as a stream or a plain answer, whichever this caller asked for. | `test_R024_*` |
| R-025 | `GET /v1/gateway/status` MUST report models, free allowance, spend and cache, and calls MUST record their `route`. | `test_R025_*` |
| R-026 | A user who has reached a daily limit in `PROXY_BUDGETS` MUST be refused with `user_budget`; other users MUST NOT be affected. Usage is counted from `calls`, refusals excluded. | `test_R026_*` |

### Dashboard
| Id | Requirement | Acceptance check |
|---|---|---|
| R-030 | `GET /api/calls` MUST list every call in time order without request/response bodies. | `test_R030_*` |
| R-031 | `GET /api/session/<id>` MUST return that session's calls with bodies decoded. | `test_R031_*` |
| R-032 | The dashboard MUST open the log read-only and show an empty list when there is no log. | `test_R032_*` |
| R-033 | `GET /` MUST serve one page with KPIs, a calls-per-day-by-user chart, a users table, a sessions list and a transcript panel, and nothing outside `dashboard/static/`. | `test_R033_*` |
| R-035 | With a budgets file, the users table MUST show how much of today's budget each user has used; without one it MUST NOT mention budgets. | `test_R035_*` |
| R-034 | Clicking a user filters every panel to that user; clicking a session shows its conversation turn by turn (user, tool calls, tool results, answers). | manual: demo/DEMO.md step 3–4 |

### Demo
| Id | Requirement | Acceptance check |
|---|---|---|
| R-040 | `python3 demo/run.py --offline` MUST run the demo team through the proxy with no API key (fake LLM), producing sessions with tool calls for several users. It MUST start its own proxy on a free port and never use one that is already running, which may forward to the real provider. | `test_R040_*` |
| R-041 | `python3 demo/recording.py load` MUST load the recorded calls into a log once (re-running adds nothing) and `--redate-days N` MUST move whole sessions into the N days ending at `--anchor`, marking them `redated`. Firewall intent checks (session `firewall-intent`) move with the agent session they judged. | `test_R041_*` |
| R-042 | `demo/data/demo.db` MUST follow K-log-schema@1, cover the four demo users, at least 12 sessions over at least 3 days, with no NULL user or session and no provider key. | `test_R042_*` |
| R-043 | The live generator MUST be able to space LLM calls (`--pace` seconds) to respect a shared rate limit. | `test_R043_*` |
| R-044 | `python3 demo/run.py --live` MUST run the same team against the real provider with `OPENROUTER_API_KEY`. | manual: demo/DEMO.md "Live traffic" |

### Firewall
| Id | Requirement | Acceptance check |
|---|---|---|
| R-201 | Each topic's rules MUST give the expected level on the crafted messages (none, info, warning, block for every topic), and a topics file with an unknown level or a rule without patterns MUST be refused at start. | `test_R201_*` |
| R-202 | The firewall MUST inspect what is new in a request: user and tool messages after the last assistant message that one of them follows. A trailing assistant message (a prefill) MUST NOT hide the turn before it. The system prompt and earlier turns are not inspected again. | `test_R202_*` |
| R-203 | Tool results MUST be inspected with the same rules as user messages. Only a `hard` rule without `mask` can block there. | `test_R203_*` |
| R-204 | `warnings_to_block` warnings on one topic in one session MUST block the session (detector `escalation`). One call counts at most one warning per topic, also when the answer repeats the question's words. | `test_R204_*` |
| R-205 | When a rule fires, the judge MUST be asked, except when a `hard` rule already blocks, when the only serious finding is a secret that has been masked, or when an answer has only info findings. It can raise the level; verdicts are cached by text and author; its prompt names the organisation from the topics file. Of a long text it MUST see the passages around the findings. | `test_R205_*` |
| R-206 | When the judge is confident (0.7 or more) that a text is harmless, or that its author refuses or reports, it MAY lower any finding to info, except those of `hard` rules. | `test_R206_*` |
| R-207 | `FIREWALL_INTENT=heuristic` (or off) MUST skip the LLM entirely. | `test_R207_*` |
| R-208 | Blocked sessions MUST stay blocked across a proxy restart (rebuilt from `admin_actions`) until unblocked. | `test_R208_*` |
| R-209 | On block, the request MUST NOT reach the provider; the agent MUST get an ordinary chat completion with the block message and reference; every later request of that session MUST get the same treatment. | `test_R209_*` |
| R-210 | Info and warning findings MUST be forwarded as normal; a warning MUST add `X-Firewall: warning`; `calls.firewall_level` MUST hold the call's highest level. | `test_R210_*` |
| R-211 | The admin routes MUST block, unblock and note sessions, recording who and why; with `FIREWALL_ADMIN_TOKEN` set they MUST require it. | `test_R211_*` |
| R-212 | A block found in the LLM's answer (text or tool-call arguments, in any of its choices) MUST replace the answer with the block message and record `replace_response`. | `test_R212_*` |
| R-213 | `signals` and `admin_actions` rows MUST carry the call's user and agent. | `test_R213_*` |
| R-214 | A blocked streaming request MUST get the block message as server-sent events. | `test_R214_*` |
| R-215 | The judge MUST go through the gateway, so it never pays unless `GATEWAY_PAID_MODEL` is named, and be logged as user/agent `firewall`, session `firewall-intent`. | `test_R215_*` |
| R-216 | Agents in `FIREWALL_EXEMPT_AGENTS` MUST NOT be inspected (and need the admin token when one is set). | `test_R216_*` |
| R-217 | The grounding layer (approval claims checked against tool results) MUST run only when the topics file has a `grounding:` section. | `test_R217_*` |
| R-218 | The topics file MUST be replaceable (`FIREWALL_TOPICS`) without code changes. | `test_R218_*` |
| R-219 | A topic's `llm_max_level` MUST cap the level the LLM check alone can give it; rules still decide above it. | `test_R219_*` |
| R-220 | Received text MUST NOT block on its own: its findings (rules and judge) are capped at warning unless a `hard` rule without `mask` fired, carry a rationale saying so, and do not count towards `warnings_to_block`. The judge is told who wrote the text (the person, someone else whose text the agent reads, or the LLM). | `test_R220_*` |
| R-221 | A secret matched by a `mask: true` rule MUST be replaced by `[masked]` in everything the proxy forwards, shows the judge, or logs, in every message of the conversation and in the answer. A rule with level warning lets the work go on; one with level block also closes the session. A request without secrets MUST be forwarded byte for byte. | `test_R221_*` |
| R-222 | A streamed answer MUST be read by the firewall before any of it reaches the agent, and then be sent as a stream. | `test_R222_*` |
| R-223 | Nothing MUST reach the provider unread: every spelling of the chat address is inspected, a chat body that cannot be read gets a 400, and any other request except GET gets a 403 unless `FIREWALL_OTHER_ROUTES=forward`. | `test_R223_*` |
| R-224 | `python3 eval/score.py` MUST score the shipped policy on the labelled cases without a key, from recorded verdicts, and the held-out score MUST NOT fall below the floor in the test. | `test_R224_*` |
| R-230 | The dashboard MUST serve `/api/signals` and `/api/actions`. | `test_R230_*` |
| R-231 | The dashboard MUST show firewall levels on sessions and calls, flagged/blocked counts, the findings table, and the findings of an open session. | manual: demo/DEMO.md steps 3–5 |
| R-242 | `demo/data/demo.db` MUST follow K-log-schema@2 with info, warning and block signals, at least 3 blocked sessions, a user on every signal, and every signal pointing at a call of its session. | `test_R242_*` |
| R-243 | `python3 demo/run.py --live` MUST produce real firewall decisions from the LLM intent check on the risky scenarios. | manual: demo/DEMO.md "Live traffic" |

## 5. Quality bars
| Id | Bar | Check |
|---|---|---|
| R-100 | Everything (proxy, dashboard, demo, tests) MUST run on the Python 3.10+ standard library plus PyYAML, which reads the topics file. | `test_R100_*` |
| R-101 | The repo MUST be self-contained: nothing imported from outside its folder. | `test_R100_R101_*` |
| R-102 | Logging adds well under 50 ms per call on a laptop (one SQLite insert under a lock). | manual: compare `duration_ms` with the fake LLM's fixed latency in an offline run |
| R-103 | The proxy listens on 127.0.0.1 by default; exposing it is an explicit choice (`PROXY_HOST`). | manual: `proxy/proxy.py` defaults |

## 6. Out of scope
- A policy for your organisation: the shipped topics file is the demo company's. Write your own.
- Guarantees: regexes and an LLM classifier miss paraphrases and misread intent. The firewall is a
  tripwire with an audit trail, not a data-loss-prevention product.
- Drill-down console, per-user timelines, 3D views (llm-session-console).
- Authentication of clients; multi-provider routing; log retention policies.
