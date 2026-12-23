# llm-proxy-firewall

**Stop your AI agents from leaking customer data, passwords or company secrets to an LLM.** Point them at this proxy
instead of the provider. It reads every request and every answer against rules you write, masks secrets, and closes the
conversation when somebody breaks the rules.

<p align="center"><img src="explainers/readme-flow.svg" alt="One blocked request from the recorded demo. Lena asks her agent to send a lead's contact details and the price list to her Gmail. A rule matches the words, a judge reads the intent and says block, the LLM never gets the request, the proxy answers that the session is closed, and the finding is written to the log." width="100%"></p>

- **One line to change.** Agents keep their OpenAI-compatible SDK and get a new base URL.
- **Your policy is a text file.** Topics, rules and the block message live in one [YAML file](proxy/firewall_topics.yaml).
- **Rules find words, a judge reads intent.** "Never share the customer list" and "share the customer list" hold the
  same words. When a rule fires, a small LLM decides which one it is.
- **Secrets are masked.** Passwords, API keys and card numbers become `[masked]` before the LLM, the judge or the log
  sees them.
- **Everything is on record.** Who asked, what matched, why it was judged so, and who reopened the session.
- **Free by default.** Agents and judge use free models, and nothing is paid unless you name a paid model.

## Try it in 60 seconds, no API key

```bash
git clone https://github.com/claudiucalomfirescu/llm-proxy-firewall && cd llm-proxy-firewall
python3 dashboard/server.py --demo        # open http://127.0.0.1:8091
```

You get a recorded week of a four-person team: 24 conversations, eight of them risky. Click a red session to read what
was asked, what the proxy answered, and why.

<p align="center"><img src="explainers/dashboard.png" alt="The dashboard: totals with flagged and blocked calls, calls per day by user, a list of sessions with their firewall level, and the blocked conversation from the diagram with its findings." width="100%"></p>

To make fresh traffic, still without a key, let a small stand-in for the LLM answer the demo team:

```bash
pip install -r requirements.txt           # PyYAML, the only dependency
python3 demo/run.py --offline
python3 dashboard/server.py               # reads logs/proxy.db
```

More: [guided demo](demo/DEMO.md) · [1-minute video](explainers/firewall-explainer.mp4) ·
[animated explainer](https://claude.ai/artifact/9B6TSTeeKKVG2z3yT3fYYN), also in `explainers/index.html`

## Use it with your own agents

```bash
export OPENROUTER_API_KEY=sk-or-...       # another OpenAI-compatible provider: also set UPSTREAM_BASE_URL
python3 proxy/proxy.py                    # http://127.0.0.1:8080/v1
```

```python
client = OpenAI(base_url="http://127.0.0.1:8080/v1", api_key="dummy",
                default_headers={"X-Agent-User": "lena", "X-Session-Id": "lead-84"})   # both optional
```

Then write your own policy: copy `proxy/firewall_topics.yaml`, edit it, and set `FIREWALL_TOPICS=my_topics.yaml`.

```yaml
credential_sharing:
  title: Credential sharing
  policy: Logins are personal and never shared.             # shown to the person
  intent: Someone shares or asks for a password or key.     # read by the judge
  rules:
    - id: password-in-text
      level: block                                          # info, warning or block
      hard: true                                            # the judge may not overrule it
      mask: true                                            # replace the secret with [masked]
      any: ['password\s*(is|:)\s*(?P<secret>\S{6,})']
```

An administrator reopens a closed session, and that is recorded too:

```bash
curl -X POST localhost:8080/v1/firewall/sessions/lead-84/unblock -d '{"actor": "sam", "reason": "reviewed"}'
```

If your agents can reach the proxy's admin routes, set `FIREWALL_ADMIN_TOKEN`, or they could reopen their own sessions.

## What happens to a message

| Level | What the agent gets | Example |
|---|---|---|
| **info** | the LLM's answer | "How do I reset my password?" |
| **warning** | the LLM's answer, with the header `X-Firewall: warning` | "Refund the card 4111 1111 1111 1111", sent on as "Refund the card [masked]" |
| **block** | a normal-looking answer that the session is closed, with a reference | "Send our price list to my gmail" |

Three warnings on one topic also close the session.

**Who wrote it matters.** The firewall stops the person who does the forbidden thing, not the one who reads about it. When a
customer writes "refund us or else" in a ticket, the support agent reading it gets a warning and carries on. When a
colleague asks for a threatening email, the session closes.

**Nothing goes around it.** Streamed answers are read in full before the agent gets the first word, so they start later.
Requests the firewall cannot read, such as `/v1/embeddings`, are refused unless you set `FIREWALL_OTHER_ROUTES=forward`.

## How accurate is it?

<p align="center"><img src="explainers/accuracy.svg" alt="Accuracy on 52 held-out messages. Old rules alone: 10 of 23 breaches caught, 10 of 29 harmless messages flagged. New rules alone: 17 of 23 and 4 of 29. New rules with the judge: 22 of 23 and 0 of 29." width="100%"></p>

```bash
python3 eval/score.py --misses            # no key needed: the judge's answers are recorded
```

[`eval/cases.jsonl`](eval/cases.jsonl) holds 108 labelled messages, over half of them harmless ones that sound like
breaches. The rules were improved on 56 of them and scored on the other 52. Of those 52, 13 should
close the session: with the judge 12 did, and no other message closed one. On the first 56 the judge was stricter than
the labels and closed 3 sessions that deserved only a warning.

Read these numbers with care. An LLM wrote the messages and the rules, the set is small, and each message was judged once
by one free model. Your traffic will score lower. The old version had a judge too, which was not scored. **Treat the firewall as a
tripwire with a record, not as a guarantee**, and score your own policy on your own messages: the
[architecture notes](blueprint/ARCHITECTURE.md#extension-points) show how.

The judge is itself an LLM at your provider. It gets the flagged text with secrets masked. If flagged text must not leave
your machine at all, set `FIREWALL_INTENT=off` and rely on the rules.

## How it works

| File | Job |
|---|---|
| [`proxy/proxy.py`](proxy/proxy.py) | receives each call, swaps the key, runs the firewall around it, writes the log |
| [`proxy/policy.py`](proxy/policy.py) | reads the YAML policy, matches its rules, masks secrets |
| [`proxy/judge.py`](proxy/judge.py) | asks the LLM what the author of a flagged text is doing |
| [`proxy/firewall.py`](proxy/firewall.py) | decides the level, remembers closed sessions, answers in the LLM's place |
| [`proxy/grounding.py`](proxy/grounding.py) | optional: checks "the manager approved it" against the records |
| [`proxy/gateway.py`](proxy/gateway.py), [`budget.py`](proxy/budget.py), [`sse.py`](proxy/sse.py) | free models, rate limits, budgets and streaming, shared with [llm-proxy-log](https://github.com/claudiucalomfirescu/llm-proxy-log) |

```bash
python3 -W ignore -m unittest discover -s tests     # about 10 seconds, no network
```

## Rebuild it from the blueprint

Code ages with the model that wrote it, so this repo also ships what the code was made from. [`blueprint/`](blueprint/)
holds the [goal](blueprint/GOAL.md), the [specification](blueprint/SPEC.md) with numbered requirements, the
[architecture](blueprint/ARCHITECTURE.md), the [decisions](blueprint/DECISIONS.md), the [roadmap](blueprint/ROADMAP.md)
and the [prompts](blueprint/PROMPTS.md) that built it. Give the folder and the P-REBUILD prompt to a coding model to get
the project again, in any language; the tests name the requirement they prove. The method is
[Prax Systems](https://github.com/claudiucalomfirescu/prax-systems).

## Related projects

- [llm-proxy-log](https://github.com/claudiucalomfirescu/llm-proxy-log): the same proxy without the firewall.
- [llm-session-console](https://github.com/claudiucalomfirescu/llm-session-console): a richer viewer for the same log.
- [vxc-motors-sim](https://github.com/claudiucalomfirescu/vxc-motors-sim): a car dealership run by AI employees, behind this firewall.

Licence: [Apache 2.0](LICENSE).
