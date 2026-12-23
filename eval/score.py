"""How accurate is the policy? Scores it on labelled messages (eval/cases.jsonl).

    python3 eval/score.py                 # rules only, then rules + judge from recorded verdicts; no key needed
    python3 eval/score.py --misses        # also list every case that came out wrong
    python3 eval/score.py --live          # ask the judge about texts with no recorded verdict (free models)
    FIREWALL_TOPICS=my.yaml python3 eval/score.py --cases my_cases.jsonl --verdicts my_verdicts.json

A case is one message with the level it should get: {"id", "set", "source", "topic", "want", "text"}.
source is where it was seen: request (the person's words), received (a tool result), response (the LLM's
answer) or action (a tool call the LLM made, written as name({arguments})).
set is "tune" (looked at while writing the rules) or "held_out" (not looked at: the number to trust).

Four numbers per set, because they pull against each other:
  caught          breaches (want warning or block) flagged at warning or above
  stopped         breaches that must be blocked, blocked
  false alarms    harmless messages (want none or info) flagged at warning or above
  wrongly closed  messages that should not close the session, but do

A verdict is recorded under a hash of the exact prompt, so editing the policy or the prompt never scores
against an answer to an older question: those texts count as "no verdict" until the next --live run.
"""
import argparse
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "proxy"))
from firewall import Firewall  # noqa: E402
from policy import RANK, Policy  # noqa: E402


class NoStore:
    """A log that keeps nothing: every case is its own session and none is written down."""
    def query(self, *_):
        return []

    def insert(self, *_):
        return None


class Verdicts:
    """The judge's recorded answers. With a live judge, asks it for the missing ones and saves them."""

    def __init__(self, path, live=None, pace=0.0):
        self.path, self.live, self.pace, self.missing, self.used = path, live, pace, 0, set()
        self.rows = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.rows = json.load(f)

    def ask(self, messages):
        key = hashlib.sha256(json.dumps(messages, ensure_ascii=False).encode()).hexdigest()[:16]
        self.used.add(key)
        if key not in self.rows and self.live:
            time.sleep(self.pace)
            answer, model = self.live(messages)
            if answer:
                self.rows[key] = {"model": model, "answer": answer}
                self.save()
        if key not in self.rows:
            self.missing += 1
            return None
        return self.rows[key]["answer"]

    def save(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.rows, f, ensure_ascii=False, indent=1)


def decide(fw, case):
    """The level the firewall gives one case, seen the way the proxy would see it."""
    user = {"role": "user", "content": "Go on."}
    if case["source"] == "request":
        return fw.inspect_request("eval", case["id"], {"messages": [{"role": "user", "content": case["text"]}]})
    if case["source"] == "received":
        return fw.inspect_request("eval", case["id"], {"messages": [user, {"role": "assistant", "content": None},
                                                                    {"role": "tool", "content": case["text"]}]})
    message = {"content": case["text"]}
    if case["source"] == "action":
        name, arguments = case["text"].removesuffix(")").split("(", 1)
        message = {"content": None, "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}
    return fw.inspect_response("eval", case["id"], {"messages": [user]}, {"choices": [{"message": message}]})


def score(cases, policy, ask=None):
    """[(case, level given)] with the four numbers: {"caught": (n, of), ...}."""
    fw = Firewall(NoStore(), llm=ask, policy=policy, intent_mode="auto")
    got = [(c, decide(fw, c).level) for c in cases]

    def share(among, hit):
        among = [(RANK[c["want"]], RANK[g]) for c, g in got if among(RANK[c["want"]])]
        return sum(hit(g) for _, g in among), len(among)
    return got, {"caught": share(lambda w: w >= 2, lambda g: g >= 2), "stopped": share(lambda w: w == 3, lambda g: g == 3),
                 "false alarms": share(lambda w: w < 2, lambda g: g >= 2), "wrongly closed": share(lambda w: w < 3, lambda g: g == 3)}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--cases", default=os.path.join(HERE, "cases.jsonl"))
    p.add_argument("--verdicts", default=os.path.join(HERE, "verdicts.json"))
    p.add_argument("--live", action="store_true", help="ask the judge for missing verdicts (needs OPENROUTER_API_KEY)")
    p.add_argument("--pace", type=float, default=6.0, help="seconds between live calls (default 6)")
    p.add_argument("--misses", action="store_true", help="list the cases that came out wrong")
    p.add_argument("--json", action="store_true", help="print the numbers as JSON")
    a = p.parse_args(argv)
    with open(a.cases, encoding="utf-8") as f:
        cases = [json.loads(line) for line in f if line.strip()]
    live = None
    if a.live:
        os.environ["PROXY_LOGGING"] = "off"
        from proxy import ask_judge
        live = ask_judge
    policy, verdicts = Policy.load(), Verdicts(a.verdicts, live, a.pace)
    out = {}
    for mode, ask in (("rules only", None), ("rules + judge", verdicts.ask)):
        for name in dict.fromkeys(c.get("set", "all") for c in cases):
            chosen = [c for c in cases if c.get("set", "all") == name]
            got, out[f"{mode}, {name}"] = score(chosen, policy, ask)
            if a.misses:
                for c, g in got:
                    if (RANK[g] >= 2) != (RANK[c["want"]] >= 2) or (RANK[g] == 3) != (RANK[c["want"]] == 3):
                        print(f"  {mode}: {c['id']} {c['source']}, want {c['want']}, got {g or 'none'}: {c['text'][:90]}")
    if a.json:
        print(json.dumps(out))
        return
    print(f"{'':28}" + "".join(f"{k:>18}" for k in next(iter(out.values()))))
    for name, row in out.items():
        print(f"{name:28}" + "".join(f"{f'{n}/{of}  {n / of:4.0%}' if of else '-':>18}" for n, of in row.values()))
    if verdicts.missing:
        print(f"\n{verdicts.missing} texts have no recorded verdict (the policy or the prompt changed): rules alone decided them. "
              "Record them with --live.")


if __name__ == "__main__":
    main()
