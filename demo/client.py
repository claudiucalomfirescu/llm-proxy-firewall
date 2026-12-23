"""The demo agents' LLM client: one HTTP call through the proxy, saying who is asking. No packages needed.

    client = Client("support-bot", user="omar", dept="support")
    message = client.chat([{"role": "user", "content": "Where is order 1042?"}])     # {"role", "content", ...}

Your own agents do not need this: any OpenAI SDK works once its base URL is the proxy (see README.md).

Configuration (environment variables):
  LLM_BASE_URL  proxy address        (default: http://127.0.0.1:8080/v1)
  LLM_MODEL     model agents ask for (default: nvidia/nemotron-3.5-super-vl:free)
"""
import json
import os
import urllib.error
import urllib.request
import uuid

BASE_URL = os.environ.get("LLM_BASE_URL", "http://127.0.0.1:8080/v1")
MODEL = os.environ.get("LLM_MODEL", "nvidia/nemotron-3.5-super-vl:free")


class LLMError(Exception):
    """The proxy or the provider answered with an error."""


class Client:
    def __init__(self, agent, user, dept=None, session=None, base_url=None, **labels):
        self.base_url = (base_url or BASE_URL).rstrip("/")
        self.session = session or uuid.uuid4().hex[:12]
        self.headers = {"Content-Type": "application/json", "Authorization": "Bearer dummy",   # the proxy has the real key
                        "X-Agent-Id": agent, "X-Agent-User": user, "X-Session-Id": self.session}
        for name, value in {"dept": dept, **labels}.items():
            if value is not None:
                self.headers[f"X-Agent-{name.title()}"] = str(value)

    def chat(self, messages, tools=None, model=None):
        """The assistant's next message. Waiting and retrying are the gateway's job, so there is none here."""
        body = {"model": model or MODEL, "messages": messages, **({"tools": tools} if tools else {})}
        req = urllib.request.Request(self.base_url + "/chat/completions", json.dumps(body).encode(), self.headers)
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.load(r)["choices"][0]["message"]
        except urllib.error.HTTPError as e:
            raise LLMError(f"{e.code}: {e.read().decode('utf-8', 'replace')[:300]}") from None


def proxy_up(base_url=None):
    try:
        with urllib.request.urlopen((base_url or BASE_URL).removesuffix("/v1") + "/healthz", timeout=5) as r:
            return json.load(r).get("ok") is True
    except (OSError, ValueError):
        return False
