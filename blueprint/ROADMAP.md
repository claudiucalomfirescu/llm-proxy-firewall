# Roadmap · llm-proxy-firewall

Status: ✅ done · 🔜 in progress · ⏳ planned · 💤 parked

| Milestone | Delivers | Status |
|---|---|---|
| M1 · Everything in llm-proxy-log M1–M6 | R-001…R-044 | ✅ (copied 2026-10-30) |
| M2 · Detection: keywords and co-occurrence, signals table | R-201…R-204, R-213 | ✅ (learning project lesson 8) |
| M3 · Enforcement: answer as the LLM, blocked sessions, admin routes | R-208…R-212, R-214, R-216 | ✅ (lesson 9) |
| M4 · LLM intent check with stance, through the gateway | R-205…R-207, R-215 | ✅ (lesson 9 tuning, 2026-10-28) |
| M5 · Generic policy file, organisation in the prompt, optional grounding, LLM caps | R-217…R-219 | ✅ 2026-10-30 |
| M6 · Dashboard firewall view, demo with incidents, K-log-schema@2 fixture | R-230, R-231, R-242, R-243 | ✅ 2026-10-30 |
| M7 · Prax Systems Silver | docs, explainer | ✅ 2026-10-30 |
| M8 · Published as its own GitHub repo | — | ✅ 2026-11-01 |
| M8b · Received text never blocks on its own; spend cap since start; judge bake-off; demo re-recorded on the free model | R-220, R-023 | ✅ 2026-11-13 |
| M9 · Accuracy score on labelled messages, with recorded judge verdicts | R-224 | ✅ 2026-12-23 |
| M10 · Secrets masked; streams, other routes and odd request shapes covered; new gateway; code split into small modules | R-221…R-223, R-015, R-016, R-026 | ✅ 2026-12-23 |

## Next
- Re-record the demo week: the recording in `demo/data/` dates from 2026-11-13 and shows the policy of that day.
- Labelled messages written by several people, or taken from real traffic. All current ones have one author (D-127).
- Notifications: a webhook on `block_session`.

## Ideas, not commitments
- Per-user or per-department topic sets (sales may discuss discounts, support may not).
- A second opinion: two different judges must agree before a block that no rule asked for.
- A separate decision model that reads each rule hit on its own and answers only "breach or not", next to today's
  judge, which reads the whole text once.
