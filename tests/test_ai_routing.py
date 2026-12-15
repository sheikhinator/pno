"""6.1: P&O AI always answers. Offline AI kill switch, fallback in both directions (offline → online keys, online → offline),
a bad key or a stalled service moving on to the next AI, smart routing to the fastest working AI, and the visuals safety net
(KPI tiles and a chart from the real figures even when the AI forgets them). Fake services only: no key or internet needed."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pno.agent import llm, local


class Svc:
    how: dict = {}      # provider -> "ok" | "401" | "slow" | "tools" | "500"
    hits: list = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        who = "gemini" if self.path.startswith("/gemini") else "openrouter" if self.path.startswith("/openrouter") else \
            "offline" if self.path.startswith("/local") else "groq"
        Svc.hits.append(who)
        how = Svc.how.get(who, "ok")
        if how == "slow":
            time.sleep(3)
        if how in ("401", "500"):
            return self._send(int(how), {"error": {"message": "nope"}})
        if how == "tools" and not any(m.get("role") == "tool" for m in body["messages"]):
            return self._send(200, {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "overview", "arguments": "{}"}}]}}]})
        self._send(200, {"choices": [{"message": {"role": "assistant", "content": f"Answer from {who}."}}]})

    def _send(self, status, payload):
        data = json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass


@pytest.fixture
def svc(api, monkeypatch, tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setattr(llm, "GROQ_URL", base + "/v1")
    monkeypatch.setattr(llm, "GEMINI_URL", base + "/gemini/v1")
    monkeypatch.setattr(llm, "OPENROUTER_URL", base + "/openrouter/v1")
    # the offline AI: "installed", answering on the same fake server
    model = tmp_path / "tiny.gguf"
    model.write_bytes(b"GGUF")
    api.db.set_setting("offline_model", str(model))
    monkeypatch.setattr(local, "find_runtime", lambda: tmp_path / "llama-server")
    started = []
    monkeypatch.setattr(local.SERVER, "ensure", lambda path, wait=120: started.append(path) or True)
    real = api.agent._endpoint

    def endpoint(name, c, keys, wait=None):
        if name == "offline":
            local.SERVER.ensure(str(model), wait=wait or 120)
            return base + "/local/v1", "local", ""
        return real(name, c, keys, wait)
    monkeypatch.setattr(api.agent, "_endpoint", endpoint)
    api._admin = True
    for p in ("groq", "gemini", "openrouter"):
        api.dispatch("agent_settings", {"provider": p, "key": f"test-{p}-key"})
    Svc.how, Svc.hits = {}, []
    Svc.started = started
    yield Svc
    srv.shutdown()


def ask(api, q="How are we doing?"):
    r = api.dispatch("agent_ask", {"question": q, "month": "2026-09"})
    assert "error" not in r, r
    return r


def neutral(r):
    blob = json.dumps(r).lower()
    for w in ("groq", "gemini", "openrouter", "offline", "llama", "qwen"):
        assert w not in blob, (w, r["answer"])


def test_offline_first_when_chosen(api, svc):
    api.dispatch("agent_settings", {"mode": "offline"})
    r = ask(api)
    assert r["answer"] == "Answer from offline." and svc.hits == ["offline"] and r["engine_label"] == "P&O AI"


def test_offline_broken_falls_back_to_online_keys(api, svc):
    api.dispatch("agent_settings", {"mode": "offline"})
    svc.how["offline"] = "500"
    r = ask(api)
    assert svc.hits[0] == "offline" and r["answer"].startswith("Answer from ") and "offline" not in r["answer"]
    neutral({k: r[k] for k in ("engine", "engine_label")})
    assert r["engine"] == "ai"
    # the screen never says offline while an online AI answers
    st = api.dispatch("init", {})["ai"]
    assert st["label"] == "P&O AI" and "offline" not in json.dumps(st).lower()


def test_offline_that_fails_to_start_falls_back(api, svc, monkeypatch):
    api.dispatch("agent_settings", {"mode": "offline"})

    def crash(path, wait=120):
        raise RuntimeError("The offline AI could not start: crashed")
    monkeypatch.setattr(local.SERVER, "ensure", crash)
    r = ask(api)
    assert r["answer"].startswith("Answer from ") and r["engine"] == "ai" and "offline" not in svc.hits


def test_offline_too_slow_moves_on(api, svc, monkeypatch):
    api.dispatch("agent_settings", {"mode": "offline"})
    monkeypatch.setattr(type(api.agent), "OFFLINE_SLOW", 1)
    svc.how["offline"] = "slow"
    t = time.time()
    r = ask(api)
    assert r["answer"].startswith("Answer from ") and r["answer"] != "Answer from offline." and time.time() - t < 3


def test_kill_switch_never_touches_offline(api, svc):
    api.dispatch("agent_settings", {"mode": "offline"})
    st = api.dispatch("agent_settings", {"offline_off": True})
    assert st["offline_off"] is True and "offline" not in st["ready"]
    for p in ("groq", "gemini", "openrouter"):
        Svc.how[p] = "ok"
    svc.how["groq"] = svc.how["gemini"] = svc.how["openrouter"] = "500"
    r = ask(api)                          # every online key fails: the built-in assistant answers, never the offline AI
    assert "offline" not in svc.hits and not svc.started and r["engine"] == "basic"
    assert "couldn't give a full answer" in r["answer"]
    svc.how.clear()
    r = ask(api, "Give me the country view")
    assert r["engine"] == "ai" and "offline" not in svc.hits and not svc.started
    # remembered between launches
    from pno.api import Api
    again = Api(api.db)
    assert again.agent._cfg()["offline_off"] is True and "offline" not in again.agent._chain(again.agent._cfg(), again.agent._keys())
    st = api.dispatch("agent_settings", {"offline_off": False})
    assert st["offline_off"] is False and "offline" in st["ready"]


def test_online_keys_fall_back_in_turn(api, svc):
    api.dispatch("agent_settings", {"mode": "auto"})
    svc.how.update({"groq": "401", "gemini": "500"})
    r = ask(api)
    assert r["answer"] == "Answer from openrouter." and svc.hits[:3] == ["groq", "gemini", "openrouter"]
    neutral({k: r[k] for k in ("engine", "engine_label")})
    # the failed ones wait at the back: the next question goes straight to the one that works
    svc.hits.clear()
    r = ask(api, "Top 5 store managers")
    assert svc.hits[0] == "openrouter" and r["answer"] == "Answer from openrouter."


def test_missing_key_is_skipped(api, svc):
    api.dispatch("agent_settings", {"mode": "auto"})
    api.dispatch("agent_settings", {"provider": "groq", "clear_key": True})
    r = ask(api)
    assert "groq" not in svc.hits and r["engine"] == "ai"


def test_online_down_falls_back_to_offline(api, svc):
    api.dispatch("agent_settings", {"mode": "auto"})
    svc.how.update({"groq": "500", "gemini": "500", "openrouter": "500"})
    r = ask(api)
    assert r["answer"] == "Answer from offline." and r["engine"] == "ai" and r["engine_label"] == "P&O AI"


def test_fastest_working_ai_goes_first(api, svc):
    a = api.agent
    a._note("groq", True, 6.0)
    a._note("gemini", True, 3.0)
    a._note("openrouter", True, 1.2)
    assert a._chain(a._cfg(), a._keys())[:3] == ["openrouter", "gemini", "groq"]
    a._note("openrouter", False)
    assert a._chain(a._cfg(), a._keys())[:3] == ["gemini", "groq", "openrouter"]
    # a chosen AI still goes first, the rest stand behind it
    api.dispatch("agent_settings", {"mode": "groq"})
    assert a._chain(a._cfg(), a._keys())[0] == "groq"


def test_probe_measures_every_key_at_once(api, svc):
    svc.how["gemini"] = "401"
    out = api.agent.probe()
    assert set(out) == {"groq", "gemini", "openrouter"} and out["gemini"] is None and out["groq"] is not None
    a = api.agent
    assert a._chain(a._cfg(), a._keys())[2] == "gemini"


def test_visuals_from_the_real_figures(api, svc):
    from pno.agent.facts import Facts
    api.dispatch("agent_settings", {"mode": "auto"})
    svc.how.update({"groq": "tools", "gemini": "tools", "openrouter": "tools"})
    r = ask(api)
    kpis = next(b for b in r["blocks"] if b["type"] == "kpis")["items"]
    o = Facts(api).overview()
    assert kpis[0]["value"] == str(o["leaders"]) and any(k["label"] == "Average score" for k in kpis)
    ch = [b for b in r["blocks"] if b["type"] == "chart"]
    assert ch and ch[0]["labels"] and len(ch[0]["labels"]) == len(ch[0]["series"][0]["values"])
