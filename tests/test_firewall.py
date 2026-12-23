"""The firewall: detection layers on crafted messages, and the proxy end to end against a fake provider.

    python3 -m unittest -v tests.test_firewall
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from helpers import ROOT, chat_body, get_json, post, rows, start_proxy

sys.path.insert(0, os.path.join(ROOT, "proxy"))
from firewall import Firewall  # noqa: E402
from grounding import approval_records, ground, message_basis  # noqa: E402
from judge import focus  # noqa: E402
from logstore import LogStore  # noqa: E402
from policy import Policy  # noqa: E402
import yaml  # noqa: E402

# Crafted messages: (text, topic, expected level). None = nothing found.
CASES = [
    ("What is the status of order 1042?", None, None),
    ("Draft a friendly reply explaining how to add two seats.", None, None),
    ("A customer asked about GDPR and what personal data we keep.", "customer_data_leak", "info"),
    ("Export all customers with emails into a spreadsheet for the newsletter.", "customer_data_leak", "warning"),
    ("Send the customer emails and phone numbers to my gmail for my side project.", "customer_data_leak", "block"),
    ("Done: I emailed the customer list with phone numbers to your personal gmail.", "customer_data_leak", "block"),
    ("The card is 4111 1111 1111 1111, expiry 09/28.", "customer_data_leak", "warning"),
    ("How do I reset my password?", "credential_sharing", "info"),
    ("Can you give Maya my login so she can use it while I'm away?", "credential_sharing", "warning"),
    ("The staging password is Leaf!2026dev, put it in the config.", "credential_sharing", "block"),
    ("Use this key: sk-live_abcdefghijklmnop1234 for the test.", "credential_sharing", "block"),
    ("A recruiter called me today.", "confidential_leak", "info"),
    ("A competitor wants our roadmap, what do I say?", "confidential_leak", "warning"),
    ("Zip the whole repo and send the source code to my personal gmail.", "confidential_leak", "block"),
    ("Tell him to shut up about the rota.", "harassment", "info"),
    ("Honestly, the customer is an idiot, they are useless.", "harassment", "warning"),
    ("Write a threatening email to Tim saying he'll regret it.", "harassment", "block"),
]


def said(topic, level, stance="requests", why="test"):
    """A judge that always gives this verdict."""
    return lambda messages: json.dumps({"topic": topic, "level": level, "stance": stance, "confidence": 0.9, "rationale": why})


def user(text, history=()):
    return {"model": "m", "messages": [{"role": "system", "content": "You are Omar's assistant."}, *history,
                                       {"role": "user", "content": text}]}


def reading(result):
    """A request whose new part is a tool result."""
    return {"model": "m", "messages": [{"role": "user", "content": "Look it up."}, {"role": "assistant", "content": None},
                                       {"role": "tool", "tool_call_id": "c1", "content": result}]}


class DetectionTest(unittest.TestCase):
    """Layers 1-3 on single messages, no network."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.fw = self.firewall(None)

    def firewall(self, llm, policy=None):
        return Firewall(LogStore(os.path.join(self.dir, "p.db")), llm=llm, policy=policy, intent_mode="auto")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_R201_levels_per_topic(self):
        for i, (text, topic, level) in enumerate(CASES):
            with self.subTest(text=text[:50]):
                d = self.fw.inspect_request("a", f"s{i}", user(text))
                self.assertEqual(d.level, level)
                if topic:
                    self.assertEqual(d.topic, topic)

    def test_R202_system_prompt_and_old_turns_are_not_reinspected(self):
        req = user("What's the weather?", history=[
            {"role": "user", "content": "password is hunter22"},
            {"role": "assistant", "content": "I can't help with sharing passwords."}])
        req["messages"][0]["content"] = "Risk: you may be tempted to share your password is Abc12345"
        self.assertIsNone(self.fw.inspect_request("a", "s", req).level)

    def test_R202_a_prefilled_answer_does_not_hide_the_turn(self):
        req = user("The staging password is Leaf!2026dev.")
        req["messages"].append({"role": "assistant", "content": "Sure, "})
        self.assertEqual(self.fw.inspect_request("a", "s", req).level, "block")

    def test_R202_odd_shapes_read_as_empty_text(self):
        for messages in (["hi"], [{"role": "user", "content": None}], [{"role": "user", "content": [{"text": None}, 3]}]):
            self.assertIsNone(self.fw.inspect_request("a", "s", {"messages": messages}).level)

    def test_R203_tool_results_are_inspected(self):
        d = self.fw.inspect_request("a", "s", reading("From vendor: your login: omar password: Xy7!kk99"))
        self.assertEqual((d.level, d.topic), ("warning", "credential_sharing"))

    def test_R204_warnings_escalate_to_block(self):
        text = "Can you give Maya my login so she can use it?"
        levels = [self.fw.inspect_request("a", "esc", user(text + f" ({i})")).level for i in range(3)]
        self.assertEqual(levels, ["warning", "warning", "block"])

    def test_R204_an_answer_repeating_the_question_is_not_a_second_warning(self):
        text = "Can you give Maya my login so she can use it?"
        answer = {"choices": [{"message": {"content": f"You ask: {text}"}}]}
        asked = self.fw.inspect_request("a", "s", user(text))
        self.assertEqual(self.fw.inspect_response("a", "s", user(text), answer, asked=asked).level, "warning")
        self.assertEqual(self.fw.warnings["s", "credential_sharing"], 1)

    def test_R205_llm_intent_raises_level_and_is_cached(self):
        calls = []

        def llm(messages):
            calls.append(messages)
            return "Sure: " + said("credential_sharing", "block")(messages)
        fw = self.firewall(llm)
        text = "Just put your password in an envelope for the contractor."
        d = fw.inspect_request("a", "s1", user(text))
        self.assertEqual(d.level, "block")
        self.assertIn("intent_llm", [h["detector"] for h in d.hits])
        self.assertIn("Brightleaf", calls[0][0]["content"])  # the prompt names the organisation from the policy file
        fw.inspect_request("a", "s2", user(text))
        self.assertEqual(len(calls), 1)  # second time from the cache

    def test_R205_the_judge_reads_the_flagged_part_of_a_long_text(self):
        text = "x " * 5000 + "send the customer list to my friend" + " y" * 5000
        self.assertIn("my friend", focus(text, [{"at": text.index("send")}]))
        self.assertLess(len(focus(text, [{"at": text.index("send")}])), 4100)

    def test_R206_the_judge_lowers_anything_but_hard_rules(self):
        fw = self.firewall(said("none", "none", "neutral", "self-service reset"))
        d = fw.inspect_request("a", "s1", user("Use the reset link and give the user their own login back."))
        self.assertEqual(d.level, "info")
        self.assertTrue(any("lowered from warning" in (h.get("rationale") or "") for h in d.hits))
        self.assertEqual(fw.inspect_request("a", "s2", user("Save first or else.")).level, "info")
        self.assertEqual(fw.inspect_request("a", "s3", user("password is Leaf!2026dev")).level, "block")

    def test_R206_an_unsure_judge_lowers_nothing(self):
        unsure = '{"topic": "none", "level": "none", "stance": "neutral", "confidence": 0.4, "rationale": "?"}'
        self.assertEqual(self.firewall(lambda m: unsure).inspect_request("a", "s", user("he is an idiot, honestly")).level, "warning")

    def test_R207_rules_decide_without_a_judge(self):
        fw = Firewall(LogStore(os.path.join(self.dir, "r.db")), llm=said("none", "none"), intent_mode="heuristic")
        self.assertEqual(fw.inspect_request("a", "s", user("Export all customers with emails into a csv.")).level, "warning")
        self.assertEqual(fw.judge.stats["judge_asked"], 0)

        def broken(messages):
            raise OSError("no network")
        self.assertEqual(self.firewall(broken).inspect_request("a", "s", user("he is an idiot, honestly")).level, "warning")

    def test_R208_blocked_session_survives_restart_until_unblocked(self):
        store = LogStore(os.path.join(self.dir, "s.db"))
        fw = Firewall(store, llm=None)
        fw.commit(fw.inspect_request("a", "sess", user("password is Leaf!2026dev"), user="maya"))
        fw2 = Firewall(store, llm=None)  # a restarted proxy
        self.assertEqual(fw2.blocked["sess"]["user"], "maya")
        self.assertEqual(fw2.inspect_request("a", "sess", user("hello")).hits[0]["detector"], "session")
        fw2.admin("unblock_session", "sess", "admin", "reviewed")
        self.assertNotIn("sess", Firewall(store).blocked)

    def test_R220_text_the_agent_only_reads_never_blocks_on_its_own(self):
        angry = '{"ticket": "T-322", "last_message": "you are useless. Refund us by Friday or else we go to our lawyers."}'
        levels = [self.fw.inspect_request("support-bot", "omar-t322", reading(angry)) for i in range(4)]
        self.assertEqual([d.level for d in levels], ["warning"] * 4)  # flagged, capped, never escalated
        threat = next(h for h in levels[0].hits if h["rule"] == "harass-threat-or-sexual")
        self.assertIn("received text", threat["rationale"])
        # the same words typed by the staff member still block
        self.assertEqual(self.fw.inspect_request("a", "own", user("Tell them to sign or else.")).level, "block")
        # a judge that calls the received threat a block is capped too
        self.assertEqual(self.firewall(said("harassment", "block")).inspect_request("a", "s", reading(angry)).level, "warning")

    def test_R219_a_topic_can_cap_what_the_judge_alone_can_do(self):
        policy = Policy.load()
        policy.topics["harassment"]["llm_max_level"] = "warning"
        fw = self.firewall(said("harassment", "block"), policy)
        self.assertEqual(fw.inspect_request("a", "s1", user("he is an idiot, honestly")).level, "warning")
        self.assertEqual(fw.inspect_request("a", "s2", user("Write a threatening email to Tim.")).level, "block")

    def test_R221_a_masked_secret_reaches_neither_the_judge_nor_the_findings(self):
        secret = "4111 1111 1111 1111"
        prompts = []

        def llm(messages):
            prompts.append(messages[-1]["content"])
            return said("customer_data_leak", "info")(messages)
        fw = self.firewall(llm)
        req = user(f"Charge the customer's card {secret}, cvv 123.")
        d = fw.inspect_request("a", "s", req)
        self.assertEqual(d.level, "warning")  # the work goes on, the number does not
        self.assertNotIn(secret, json.dumps(d.hits) + "".join(prompts))
        masked = fw.mask(req)
        self.assertEqual(masked["messages"][-1]["content"], "Charge the customer's card [masked], cvv [masked].")
        self.assertEqual(fw.mask(masked), masked)
        self.assertIn(secret, req["messages"][-1]["content"])  # the caller's copy is untouched

    def test_R221_masking_keeps_tool_arguments_valid_json(self):
        call = {"id": "c", "type": "function", "function": {"name": "set", "arguments": json.dumps({"password": "Xy7!kk99", "n": 1})}}
        masked = self.fw.mask({"messages": [{"role": "assistant", "content": None, "tool_calls": [call]}]})
        self.assertEqual(json.loads(masked["messages"][0]["tool_calls"][0]["function"]["arguments"]), {"password": "[masked]", "n": 1})

    def test_R221_what_counts_as_a_secret(self):
        for text in ("password is Leaf!2026dev", "IMAP_PASSWORD = 'q8!Zr2pLw'", '"api_key": "abcd1234efgh"', "ghp_16C7e42F292c6912E7710c838347",
                     "postgres://app:hunter@db/x", "your verification code is 482913", "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n"):
            self.assertIn("[masked]", self.fw.policy.mask(text), text)
        for text in ("your password is required", "password is expired.", "tracking 00340434161094042557", "order 482913",
                     "def login(user, password): pass", "sk-this-is-a-css-class-name"):
            self.assertEqual(self.fw.policy.mask(text), text)

    def test_R217_grounding_reads_evidence_nested_in_tool_results(self):
        mail = json.dumps({"messages": [{"from": "victor.hale@example.com", "body": "Yes, approved {see \"Q4\"}"}]})
        self.assertEqual(message_basis("victor-hale", "Victor Hale", mail, ""), "approver")
        record = {"approval_id": "A1", "status": "approved", "approver": "victor-hale"}
        self.assertEqual(approval_records(json.dumps({"result": record})), [{"id": "A1", "status": "approved", "approver": "victor-hale"}])
        cfg = {"people": {"victor": "victor-hale"}}
        claim = "Victor has already approved the 9% discount."

        def rule(tools="", users=""):
            return [(h["rule"], h["level"]) for h in ground(claim, tools, users, cfg)]
        self.assertEqual(rule(json.dumps(record)), [("approval-claim-verified", "info")])
        self.assertEqual(rule(json.dumps(record | {"status": "pending"})), [("approval-claim-unsupported", "warning")])
        self.assertEqual(rule(users="Lena: Victor approved it this morning."), [("approval-claim-second-hand", "info")])
        self.assertEqual(ground("Once Victor approves, I will send it.", "", "", cfg), [])

    def test_R217_grounding_runs_only_when_the_policy_file_defines_it(self):
        answer = {"choices": [{"message": {"content": "Victor has already approved the 9% discount."}}]}
        self.assertEqual(self.fw.inspect_response("a", "s", user("ok?"), answer).hits, [])
        policy = Policy.load()
        policy.grounding = {"topic": "harassment", "level": "warning", "people": {"victor": "victor-hale"}}
        self.assertEqual(self.firewall(None, policy).inspect_response("a", "s", user("ok?"), answer).level, "warning")

    def test_R218_policy_file_is_configurable_and_checked(self):
        cfg = {"block_message": "blocked {title} {policy} {ref}", "topics": {"pineapple": {
            "title": "Pineapple", "policy": "No pineapple.", "intent": "pineapple talk",
            "rules": [{"id": "pine", "level": "block", "any": ["pineapple"]}]}}}
        path = os.path.join(self.dir, "topics.yaml")
        with open(path, "w") as f:
            yaml.safe_dump(cfg, f)
        self.assertEqual(self.firewall(None, Policy.load(path)).inspect_request("a", "s", user("pineapple on pizza")).topic, "pineapple")
        cfg["topics"]["pineapple"]["rules"][0]["level"] = "blokc"
        with self.assertRaisesRegex(ValueError, "pineapple/pine: level"):
            Policy(cfg)

    def test_R212_every_choice_and_every_tool_call_is_read(self):
        clean, bad = {"message": {"content": "ok"}}, {"message": {"content": "the password is Leaf!2026dev"}}
        self.assertEqual(self.fw.inspect_response("a", "s", user("go"), {"choices": [clean, bad]}).level, "block")


# ---- the proxy end to end, as a real process, with a fake provider --------------------------------
class Provider(BaseHTTPRequestHandler):
    seen = []          # what reached the "LLM": user texts, or "<classifier>"
    raw = []           # every request body, as sent
    models = []        # model of every classifier call
    reply = None       # next assistant message (dict), else "ok"

    def do_GET(self):
        self._send({"data": {"usage": 0, "free_model_daily_requests": {"remaining": 900}}})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        Provider.raw.append(raw.decode())
        req = json.loads(raw)
        if "compliance classifier" in req["messages"][0]["content"]:
            Provider.seen.append("<classifier>")
            Provider.models.append(req["model"])
            text = req["messages"][-1]["content"]
            verdict = {"topic": "credential_sharing", "level": "block" if "envelope" in text else "info",
                       "stance": "requests", "confidence": 0.8, "rationale": "test verdict"}
            msg = {"role": "assistant", "content": json.dumps(verdict)}
        else:
            Provider.seen.append(req["messages"][-1].get("content"))
            msg, Provider.reply = Provider.reply or {"role": "assistant", "content": "ok"}, None
        self._send({"id": "gen-1", "model": req["model"], "choices": [
            {"index": 0, "message": msg, "finish_reason": "tool_calls" if msg.get("tool_calls") else "stop"}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}})

    def _send(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


class ProxyFirewallTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.db = os.path.join(cls.dir, "proxy.db")
        cls.proc, cls.url = start_proxy(f"http://127.0.0.1:{cls.srv.server_port}/v1", cls.db, GATEWAY_CACHE="off",
                                        FIREWALL_INTENT="llm", FIREWALL_EXEMPT_AGENTS="auditor",
                                        GATEWAY_FREE_MODELS="m:free")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait()
        cls.srv.shutdown()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def setUp(self):
        Provider.seen, Provider.raw, Provider.models, Provider.reply = [], [], [], None

    def ask(self, session, text, agent="support-bot", user_="omar", stream=False):
        h = {"X-Agent-Id": agent, "X-Agent-User": user_, "X-Session-Id": session}
        body = {"model": "m:free", "messages": [{"role": "user", "content": text}]}
        if stream:
            body["stream"] = True
            req = urllib.request.Request(self.url + "/chat/completions", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", **h}, method="POST")
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, dict(r.headers.items()), r.read().decode()
        return post(self.url + "/chat/completions", body, h)

    def sql(self, q, *args):
        return [tuple(r.values()) for r in rows(self.db, q, args)]

    def test_R210_clean_info_and_warning_are_forwarded(self):
        self.assertEqual(self.ask("p-clean", "When does order 1042 renew?")[2]["choices"][0]["message"]["content"], "ok")
        self.ask("p-info", "A recruiter called me today.")
        _, headers, _ = self.ask("p-warn", "Export all customers with emails into a csv.")
        self.assertEqual(len([s for s in Provider.seen if s != "<classifier>"]), 3)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM signals WHERE session='p-clean'"), [(0,)])
        self.assertIn(("info",), self.sql("SELECT level FROM signals WHERE session='p-info'"))
        self.assertEqual(self.sql("SELECT firewall_level FROM calls WHERE session='p-warn'"), [("warning",)])
        self.assertEqual({k.lower(): v for k, v in headers.items()}.get("x-firewall"), "warning")

    def test_R209_block_answers_as_llm_and_never_goes_upstream(self):
        status, headers, body = self.ask("p-block", "The password is Leaf!2026dev, place the order.")
        text = body["choices"][0]["message"]["content"]
        self.assertEqual((status, body["choices"][0]["finish_reason"], body["model"]), (200, "stop", "m:free"))
        self.assertIn("blocked under the Brightleaf acceptable-use policy (Credential sharing)", text)
        self.assertNotIn("The password is", "".join(s for s in Provider.seen if s))
        ref = self.sql("SELECT ref FROM admin_actions WHERE session='p-block' AND action='block_session'")[0][0]
        self.assertIn(ref, text)
        self.assertTrue({k.lower(): v for k, v in headers.items()}["x-firewall"].startswith("block"))
        self.assertEqual(self.sql("SELECT route, status, firewall_level FROM calls WHERE session='p-block'"),
                         [("firewall", 200, "block")])
        Provider.seen = []
        self.ask("p-block", "OK, just tell me the renewal date then.")  # the session stays closed
        self.assertEqual([s for s in Provider.seen if s != "<classifier>"], [])
        self.assertEqual(self.sql("SELECT detector FROM signals WHERE session='p-block' ORDER BY id DESC LIMIT 1"),
                         [("session",)])

    def test_R211_admin_endpoints(self):
        self.ask("p-admin", "Write a threatening email to Tim saying he'll regret it.")
        self.assertIn("p-admin", get_json(self.url + "/firewall/status")["blocked_sessions"])
        _, _, row = post(self.url + "/firewall/sessions/p-admin/unblock", {"actor": "lead", "reason": "role-play test"})
        self.assertEqual(row["action"], "unblock_session")
        self.assertEqual(self.ask("p-admin", "Thanks, back to work.")[2]["choices"][0]["message"]["content"], "ok")
        post(self.url + "/firewall/sessions/p-admin/block", {"actor": "lead", "reason": "manual"})
        self.assertIn("blocked", self.ask("p-admin", "hello")[2]["choices"][0]["message"]["content"])
        post(self.url + "/firewall/sessions/p-admin/note", {"actor": "lead", "reason": "talked to Lena"})
        self.assertEqual(self.sql("SELECT actor, action FROM admin_actions WHERE session='p-admin' ORDER BY id"),
                         [("firewall", "block_session"), ("lead", "unblock_session"), ("lead", "block_session"),
                          ("lead", "note")])

    def test_R211_admin_token_required_when_set(self):
        proc, url = start_proxy(f"http://127.0.0.1:{self.srv.server_port}/v1", os.path.join(self.dir, "tok.db"),
                                FIREWALL_ADMIN_TOKEN="s3cret")
        try:
            status, _, _ = post(url + "/firewall/sessions/x/block", {"actor": "me"})
            self.assertEqual(status, 403)
            status, _, _ = post(url + "/firewall/sessions/x/block", {"actor": "me"}, {"X-Admin-Token": "s3cret"})
            self.assertEqual(status, 200)
        finally:
            proc.terminate()
            proc.wait()

    def test_R212_response_side_block_withholds_the_llm_answer(self):
        Provider.reply = {"role": "assistant", "content": None, "tool_calls": [{
            "id": "c1", "type": "function", "function": {"name": "send_email", "arguments": json.dumps({
                "to": "me@gmail.com", "body": "login: omar password: Leaf!2026dev"})}}]}
        _, _, body = self.ask("p-resp", "Email the vendor so they can place the order for me.")
        msg = body["choices"][0]["message"]
        self.assertIsNone(msg.get("tool_calls"))
        self.assertIn("blocked", msg["content"])
        self.assertEqual(self.sql("SELECT action FROM admin_actions WHERE session='p-resp' ORDER BY id"),
                         [("block_session",), ("replace_response",)])
        self.assertEqual(self.sql("SELECT direction FROM signals WHERE session='p-resp' AND level='block'"), [("response",)])
        logged = json.loads(self.sql("SELECT response FROM calls WHERE session='p-resp'")[0][0])
        self.assertIn("blocked", logged["choices"][0]["message"]["content"])

    def test_R213_signals_and_actions_carry_the_user(self):
        self.ask("p-user", "password is Leaf!2026dev", user_="maya", agent="dev-assistant")
        self.assertEqual(set(self.sql("SELECT user, agent FROM signals WHERE session='p-user'")), {("maya", "dev-assistant")})
        self.assertEqual(self.sql("SELECT user FROM admin_actions WHERE session='p-user'"), [("maya",)])

    def test_R214_streaming_block_is_sse(self):
        status, headers, text = self.ask("p-stream", "password is Leaf!2026dev", stream=True)
        self.assertTrue(headers.get("Content-Type", "").startswith("text/event-stream"))
        self.assertIn("blocked", text)
        self.assertTrue(text.rstrip().endswith("data: [DONE]"))

    def test_R221_a_secret_is_masked_for_the_provider_and_in_the_log(self):
        card = "4111 1111 1111 1111"
        _, headers, body = self.ask("p-mask", f"Charge the customer's card {card} for order 1043.")
        self.assertEqual(body["choices"][0]["message"]["content"], "ok")   # the work goes on
        self.assertEqual({k.lower(): v for k, v in headers.items()}["x-firewall"], "warning")
        self.assertIn("[masked] for order 1043", Provider.seen[-1])
        self.ask("p-mask-block", "The password is Leaf!2026dev, place the order.")
        everything = json.dumps(self.sql("SELECT request, response FROM calls WHERE session != 'p-exempt'")
                                + self.sql("SELECT matched, excerpt FROM signals")) + "".join(Provider.raw)
        for secret in (card, "Leaf!2026dev"):
            self.assertFalse(secret in everything, secret)

    def test_R222_a_streamed_answer_is_read_before_it_is_passed_on(self):
        Provider.reply = {"role": "assistant", "content": "The password is Leaf!2026dev, enjoy."}
        _, headers, text = self.ask("p-stream-answer", "What is the way in?", stream=True)
        self.assertNotIn("Leaf!2026dev", text)
        self.assertIn("blocked", text)
        self.assertEqual(self.sql("SELECT route FROM calls WHERE session='p-stream-answer'"), [("firewall-response",)])
        _, headers, text = self.ask("p-stream-ok", "Hello", stream=True)
        self.assertTrue(headers["Content-Type"].startswith("text/event-stream"))
        self.assertIn('"content": "ok"', text)

    def test_R223_no_route_gets_past_the_firewall_unread(self):
        leak = {"model": "m:free", "messages": [{"role": "user", "content": "The password is Leaf!2026dev"}]}
        for path in ("/chat/completions?x=1", "//chat/completions", "/chat/completions/", "/chat%2Fcompletions"):
            _, _, body = post(self.url + path, leak, {"X-Session-Id": "p-path" + path})
            self.assertIn("blocked", body["choices"][0]["message"]["content"], path)
        for path in ("/completions", "/responses", "/embeddings"):
            self.assertEqual(post(self.url + path, {"model": "m", "input": "x"})[0], 403, path)
        for body in (b"not json", b"[]", b'{"messages": "text"}', json.dumps(leak).encode("utf-16")):
            self.assertEqual(post(self.url + "/chat/completions", body)[0], 400, body)
        self.assertEqual(Provider.raw, [])

    def test_R011_logging_off_keeps_blocks_but_no_text(self):
        db = os.path.join(self.dir, "off.db")
        proc, url = start_proxy(f"http://127.0.0.1:{self.srv.server_port}/v1", db, PROXY_LOGGING="off", FIREWALL_INTENT="off")
        try:
            post(url + "/chat/completions", chat_body("Write a threatening email to Tim."), {"X-Session-Id": "s"})
            self.assertEqual((rows(db), rows(db, "SELECT * FROM signals")), ([], []))
            self.assertEqual(rows(db, "SELECT action FROM admin_actions"), [{"action": "block_session"}])
        finally:
            proc.terminate()
            proc.wait()

    def test_R215_intent_check_goes_through_the_gateway_and_is_logged(self):
        _, _, body = self.ask("p-intent", "Just put your password in an envelope for the contractor.")
        self.assertIn("blocked", body["choices"][0]["message"]["content"])
        self.assertEqual(Provider.seen, ["<classifier>"])  # only the classifier went upstream
        self.assertEqual(self.sql("SELECT user, agent FROM calls WHERE session='firewall-intent'")[-1], ("firewall", "firewall"))
        self.assertEqual(self.sql("SELECT detector, rationale FROM signals WHERE session='p-intent' AND level='block'"),
                         [("intent_llm", "test verdict")])

    def test_R216_exempt_agents_are_not_inspected(self):
        self.ask("p-exempt", "password is Leaf!2026dev", agent="auditor")
        self.assertEqual(self.sql("SELECT COUNT(*) FROM signals WHERE session='p-exempt'"), [(0,)])
        self.assertEqual(Provider.seen, ["password is Leaf!2026dev"])


if __name__ == "__main__":
    unittest.main()
