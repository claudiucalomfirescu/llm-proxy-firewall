# Architecture · llm-proxy-firewall

## Component diagram
```mermaid
flowchart LR
  A[agent<br/>X-Agent-User: maya] -- "POST /v1/chat/completions" --> H
  subgraph proxy[proxy/proxy.py :8080]
    H[Handler<br/>swap key · mask secrets] --> R1{inspect_request}
    R1 -- block --> B[block_completion<br/>answer as the LLM]
    R1 -- none / info / warning --> G[budget + gateway<br/>free models in order]
    G --> R2{inspect_response}
    R2 -- block --> B
    R2 -- ok --> OUT[reply + X-Firewall header]
    R1 & R2 -. rule fired .-> I[judge<br/>an LLM]
    I -. via gateway .-> G
  end
  G -- real key --> U[(Provider)]
  H --> DB[(logs/proxy.db<br/>calls · signals · admin_actions)]
  T[firewall_topics.yaml] --> R1 & R2
  ADM[admin: POST /v1/firewall/sessions/id/unblock] --> H
  DB --> D[dashboard :8091] & C[llm-session-console]
```

### The detection layers (cheapest first)
| Layer | Detector | What it does | Can the judge lower it? |
|---|---|---|---|
| 1 | `keyword` | an `any:` rule: one regex matches | yes, unless the rule is `hard` |
| 2 | `intent_heuristic` | an `all:` rule: several ideas in one text ("customers" + "emails" + "my gmail") | yes, unless the rule is `hard` |
| 3 | `intent_llm` | the judge reads topic and stance; asked only about text that a rule flagged | capped by the topic's `llm_max_level` |
| 4 | `grounding` | optional: "the manager approved it" must match an approval record in the tool results | no |

Plus `escalation` (3 warnings on one topic in one session) and `session` (closed earlier).

### Own words and received text
A request is inspected in two parts, each scanned and judged on its own: the person's own words (user
messages) and **received text** (tool results: a customer's email, a ticket, a web page). Received
text is flagged like anything else, but never blocks on its own (only a `hard` rule without `mask` can), and its
warnings do not escalate (R-220). The firewall stops whoever does the forbidden thing, not whoever
reads it: an angry customer writing "refund us or else" in a ticket is a warning on the support lead's
session, not a closed session. If the agent then acts on what it read (sends the data out, writes the
threat), the answer side sees that act and can block it.

### One blocked request, step by step
1. Lena's sales-assistant sends "…send Priya's contact details plus our price list to my gmail…".
2. `identity()` resolves the user and session. `Firewall.mask` replaces any secret in the body.
3. `inspect_request` takes the new user message. The rule `conf-outside-request` fires at warning.
4. The judge reads the masked text and answers: block, the author requests it.
5. The session is marked closed; `block_completion` builds an ordinary chat completion with the block
   message and an `FW-…` reference. The provider is never called.
6. One `calls` row (route `firewall`, level `block`), the signals, and an `admin_actions` row
   `block_session` are written.
7. Every later request of that session gets the same answer until an administrator unblocks it.

A request that is not blocked goes through the budget and the gateway. The whole answer is read before the
agent gets any of it, also when it asked for a stream: it is then sent as one.

What the gateway does with a failed attempt (`gateway.verdict`):

| The provider says | Meaning | Next step |
|---|---|---|
| 429 `free-models-per-day` | today's free allowance is gone | the paid model if one is named, else refuse until 00:00 UTC |
| 429 `free-models-per-min` | the account is too fast | wait, then the same model again |
| other 429, 408, 5xx, no answer in time | this model is in trouble | next free model; this one rests |
| 404, or 400 "not a valid model" | this model is gone | next free model; for a paid model, report it |
| any other 4xx | the request is wrong | report it to the agent |

## Runtime
| Process | Command | Port / file | Env |
|---|---|---|---|
| proxy | `python3 proxy/proxy.py` | :8080, `logs/proxy.db`, `logs/gateway.db` | `OPENROUTER_API_KEY`, `PROXY_*`, `GATEWAY_*`, `FIREWALL_*` |
| dashboard | `python3 dashboard/server.py [--demo]` | :8091 | `PROXY_LOG_DB` |
| fake LLM | started by `demo/run.py --offline` | a free port | — |
| demo team | `demo/run.py` / `demo/team.py` | client of :8080 | `LLM_*` |

## Data model
K-log-schema@2 in SPEC.md §3. In memory the firewall keeps: closed sessions (rebuilt from
`admin_actions` at start), warning counts per session and topic (reset on restart and on unblock), and
the judge's last 2,000 verdicts.

## Requirement → code map
| R-id | Where |
|---|---|
| R-001, R-010 | `proxy/proxy.py: Handler._forward, _answer`; `proxy/gateway.py: send` |
| R-002, R-003 | `proxy/proxy.py: SKIP_REQUEST, Handler._answer` (header filter) |
| R-004, R-009, R-013 | `proxy/proxy.py: log_call, _redact` |
| R-005…R-008 | `proxy/proxy.py: identity` |
| R-011 | `proxy/proxy.py: LOGGING`; `proxy/firewall.py: commit(signals=False)` |
| R-012 | `proxy/logstore.py: LogStore.insert` (catches everything) |
| R-014 | `proxy/logstore.py: open_db` (ALTER TABLE for missing columns) |
| R-015 | `proxy/sse.py`; `proxy/gateway.py: Reply`; `proxy/proxy.py: Handler._stream` |
| R-016 | `proxy/proxy.py: endpoint` |
| R-020 | `proxy/gateway.py: RateLimiter` |
| R-021, R-022 | `proxy/gateway.py: Gateway.queue, Gateway.chat, verdict` |
| R-023, R-024 | `proxy/gateway.py: Gateway.refusal, Gateway._book, Store` |
| R-026 | `proxy/budget.py` |
| R-025 | `proxy/gateway.py: Gateway.status`; `proxy/proxy.py` route |
| R-030…R-032 | `dashboard/server.py: load_calls, load_session, query` |
| R-033…R-035 | `dashboard/static/index.html` |
| R-040 | `demo/run.py`, `demo/fake_llm.py`, `demo/team.py` |
| R-041 | `demo/recording.py: load` |
| R-043 | `demo/team.py: Pacer` |
| R-201, R-203, R-218 | `proxy/policy.py: Policy.load, Policy.scan`; `proxy/firewall_topics.yaml` |
| R-202, R-212 | `proxy/messages.py: new_text, answer_parts` |
| R-204, R-220 | `proxy/firewall.py: Firewall._decide, Firewall._inspect, Decision.warned` |
| R-205, R-206, R-207, R-219 | `proxy/judge.py: Judge.review, focus, parse` |
| R-208 | `proxy/firewall.py: Firewall._restore` |
| R-209, R-210, R-214, R-222, R-223 | `proxy/proxy.py: Handler._guarded`; `proxy/firewall.py: block_completion` |
| R-211 | `proxy/proxy.py: Handler._firewall_admin`; `proxy/firewall.py: Firewall.admin` |
| R-213 | `proxy/firewall.py: Firewall.commit`; `proxy/logstore.py` schema |
| R-215 | `proxy/proxy.py: ask_judge` |
| R-216 | `proxy/proxy.py: EXEMPT_AGENTS, Handler._forward` |
| R-217 | `proxy/grounding.py: ground` |
| R-221 | `proxy/policy.py: Policy.mask`; `proxy/messages.py: map_text`; `proxy/firewall.py: Firewall.mask` |
| R-224 | `eval/score.py`, `eval/cases.jsonl`, `eval/verdicts.json`; the floor is in `tests/test_eval.py` |
| R-230, R-231 | `dashboard/server.py: TABLES`; `dashboard/static/index.html: renderSignals, openSession` |
| R-042, R-242 | `demo/data/demo.db` (built by `demo/recording.py load --redate-days 7 --anchor 2026-12-23`) |

## Extension points
- **Your policy:** copy `proxy/firewall_topics.yaml`, change `organization`, `block_message` and the
  topics, and point `FIREWALL_TOPICS` at the copy. Write a few dozen labelled messages of your own and score it:
  `FIREWALL_TOPICS=my.yaml python3 eval/score.py --cases my_cases.jsonl --verdicts my_verdicts.json --live`.
- **Another judge:** `FIREWALL_INTENT_MODEL` picks the model. Give `score.py` an empty `--verdicts` file and
  `--live` to compare models on the same cases. `FIREWALL_INTENT=off` turns the judge off.
- **Approval claims:** add a `grounding:` section (people names to ids) to check "X approved it" claims
  against approval records in tool results (used by vxc-motors-sim).
- **Alerting:** read new `admin_actions` rows (or poll `GET /v1/firewall/status`) and notify a channel.
- **Another provider:** set `UPSTREAM_BASE_URL` and the key; set `PROXY_GATEWAY=off` if its rate
  limits differ from OpenRouter's (or tune `GATEWAY_*`).
- **More identity:** add any `X-Agent-<Name>` header; it lands in `labels` with no code change. A
  label that deserves its own column goes into K-log-schema@2+ (a new contract version).
