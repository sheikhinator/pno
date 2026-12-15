"""Ask PNO: the built-in assistant, the confirm-before-saving flow, the read-only SQL guard and the AI tool loop
(against a fake OpenAI-compatible server, so no key or internet is needed)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from pno.agent import llm


@pytest.fixture(autouse=True)
def _admin(request):
    """These tests set keys and switch AIs: the admin unlock is open for them."""
    if "api" in request.fixturenames:
        request.getfixturevalue("api")._admin = True


def ask(api, q, **kw):
    r = api.dispatch("agent_ask", {"question": q, "month": "2026-09", **kw})
    assert "error" not in r, r
    return r


@pytest.mark.parametrize("q, must", [
    ("bottom 3 department heads", "department heads"),
    ("Top 5 store managers", "store managers"),
    ("Who has NPS below 40?", "Customer NPS"),
    ("Give me an overview", "leaders in"),
    ("What is missing in the data?", "results are filled"),
    ("How is the score worked out?", "weighted average"),
])
def test_basic_assistant_answers(api, q, must):
    r = ask(api, q)
    assert r["engine"] == "basic"
    text = r["answer"] + " " + " ".join(b.get("title", "") for b in r["blocks"])
    assert must.lower() in text.lower()


def test_basic_person_and_store(api):
    """6.0: a named person gets their full sheet from the master sheet (first name alone is enough when it is unique)."""
    from pno.agent.facts import Facts
    f = Facts(api)
    p = next(p for p in f.leaders if p["level"] == 4 and p["score"] is not None)
    r = ask(api, f"Tell me about {p['name']}")
    assert p["name"] in r["answer"] and f"{p['score']}/10" in r["answer"] and "Sales vs budget" in r["answer"]
    first = p["name"].split()[0]
    if sum(1 for q in f.leaders if first.lower() in q["name"].lower()) == 1:
        assert p["name"] in ask(api, f"how is {first} doing")["answer"]
    r = ask(api, "How is Fortress doing?")
    assert "Fortress" in r["answer"] and "Store manager" in r["answer"] or "store manager" in r["answer"]


def test_ai_tools_read_the_master_sheet(api):
    from pno.agent.facts import Facts
    from pno.agent.tools import Toolbox
    f = Facts(api)
    p = next(p for p in f.leaders if p["score"] is not None)
    tb = Toolbox(api.agent)
    d = tb.run("person", {"who": p["name"]})
    assert d["score_out_of_10"] == p["score"] and d["results"] and d["store"] == p["store"]
    assert tb.run("person", {"who": str(p["emp"])})["name"] == p["name"]
    lst = tb.run("people", {"role": "dept", "sort": "sales", "ascending": True, "limit": 3})
    assert len(lst["people"]) == 3 and lst["sorted_by"] == "Sales vs budget"
    assert tb.run("store", {"name": p["store"]})["leaders"]
    assert tb.run("overview", {})["leaders"] == len(f.leaders)
    assert "by_criterion" in tb.run("data_health", {})


def test_sql_sandbox_reads_but_never_writes(api, db):
    from pno.agent.tools import Toolbox
    tb = Toolbox(api.agent)
    ok = tb.t_sql("SELECT role, COUNT(*) FROM leaders GROUP BY role ORDER BY 2 DESC")
    assert ok["rows"] and "error" not in ok
    for bad in ["DELETE FROM leaders", "DROP TABLE leaders", "SELECT 1; DELETE FROM leaders", "UPDATE leaders SET name='x'",
                "WITH x AS (SELECT 1) DELETE FROM leaders", "ATTACH DATABASE 'x.db' AS x", "PRAGMA writable_schema=1"]:
        assert "error" in tb.t_sql(bad), bad
    assert db.val("SELECT COUNT(*) FROM master_rows") > 0


def test_anonymise_hides_names_from_the_ai_and_restores_them(api):
    from pno.agent.tools import Toolbox
    tb = Toolbox(api.agent, anonymise=True)
    rows = tb.t_sql("SELECT name FROM leaders LIMIT 5")["rows"]
    assert all(r[0].startswith("Employee ") for r in rows)
    d = tb.run("people", {"limit": 3})
    assert all(p["name"].startswith("Employee ") for p in d["people"])


# ------------------------------------------------------------------ fake OpenAI-compatible server
class Fake:
    script: list = []
    seen: list = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/gemini"):
            return self._send(200, {"data": [{"id": "models/gemini-2.5-flash"}, {"id": "models/text-embedding-004"}]})
        self._send(200, {"data": [{"id": "llama-3.3-70b-versatile"}, {"id": "whisper-large-v3"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.seen.append({"auth": self.headers.get("Authorization"), "body": body, "path": self.path,
                          "title": self.headers.get("X-Title")})
        status, payload = Fake.script.pop(0)
        self._send(status, payload)

    def _send(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def fake_groq(monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(llm, "GROQ_URL", f"http://127.0.0.1:{srv.server_port}/v1")
    monkeypatch.setattr(llm, "GEMINI_URL", f"http://127.0.0.1:{srv.server_port}/gemini/v1")
    monkeypatch.setattr(llm, "OPENROUTER_URL", f"http://127.0.0.1:{srv.server_port}/openrouter/v1")
    Fake.script, Fake.seen = [], []
    yield Fake
    srv.shutdown()


def msg(content=None, calls=None):
    m = {"role": "assistant", "content": content}
    if calls:
        m["tool_calls"] = [{"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                           for i, (n, a) in enumerate(calls)]
    return 200, {"choices": [{"message": m}]}


def test_groq_tool_loop(api, fake_groq):
    api.dispatch("agent_settings", {"mode": "groq", "key": "gsk_test_key_123456"})
    st = api.dispatch("agent_status", {})
    assert st["active"] == "groq" and st["key_masked"].startswith("gsk_") and "test_key" not in st["key_masked"]
    fake_groq.script = [
        msg(calls=[("people", {"role": "section", "limit": 3}),
                   ("chart", {"kind": "hbar", "title": "Top SMs", "labels": ["a", "b"], "series": [{"name": "Score", "values": [8, 7]}]})]),
        msg("The top section managers are listed below."),
    ]
    r = ask(api, "Who are the best section managers?")
    assert r["engine"] == "ai" and r["answer"].startswith("The top section managers")
    assert r["tools"] == ["people", "chart"]
    assert any(b["type"] == "chart" for b in r["blocks"])
    first, second = fake_groq.seen
    assert first["auth"] == "Bearer gsk_test_key_123456" and first["body"]["tools"]
    tool_msgs = [m for m in second["body"]["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 2 and "people" in tool_msgs[0]["content"]


def test_groq_proposal_still_needs_confirm(api, db, fake_groq):
    from pno.agent.facts import Facts
    p = Facts(api).leaders[0]
    api.dispatch("agent_settings", {"mode": "groq", "key": "gsk_test_key_123456"})
    fake_groq.script = [msg(calls=[("propose_note", {"who": p["name"], "text": "Check stock days"})]), msg("Prepared. Please confirm.")]
    r = ask(api, f"add a note to {p['name']}")
    assert r["actions"] and r["actions"][0]["kind"] == "note"
    assert api.dispatch("agent_confirm", {"action_id": r["actions"][0]["id"]})["ok"]


def test_groq_failure_falls_back_to_built_in(api, fake_groq):
    api.dispatch("agent_settings", {"mode": "groq", "key": "gsk_bad_key_123456"})
    fake_groq.script = [(401, {"error": {"message": "Invalid API Key"}})]
    r = ask(api, "Give me an overview")
    assert r["engine"] == "basic" and "couldn't give a full answer" in r["answer"] and "Groq" not in r["answer"] and "leaders in" in r["answer"]


def test_groq_test_button(api, fake_groq):
    api.dispatch("agent_settings", {"mode": "auto", "key": "gsk_test_key_123456"})
    fake_groq.script = [msg("OK")]
    r = api.dispatch("agent_test", {})
    assert r["ok"] and "llama-3.3-70b-versatile" in r["models"] and "whisper-large-v3" not in r["models"]


def test_key_can_be_cleared(api):
    api.dispatch("agent_settings", {"key": "gsk_test_key_123456"})
    api.dispatch("agent_settings", {"clear_key": True})
    assert api.dispatch("agent_status", {})["active"] in ("basic", "offline")


def test_master_sheet_dropped_in_chat(api, tmp_path):
    from pno import demo
    p = tmp_path / "Master YTD Sep.tsv"
    p.write_bytes(demo.master_tsv("2026-09", True))
    r = api.dispatch("agent_ask", {"question": "", "month": "2026-09", "attachments": [str(p)]})
    assert "is a master sheet" in r["answer"] and "Data → Master sheet" in r["answer"]


# ------------------------------------------------------------------ offline AI (a stand-in llama-server on this PC)
FAKE_LLAMA = r'''#!{py}
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
assert "--jinja" in sys.argv and "-m" in sys.argv
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, obj):
        d = json.dumps(obj).encode(); self.send_response(200); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)
    def do_GET(self): self._send({{"status": "ok"}})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if any(m["role"] == "tool" for m in body["messages"]):
            m = {{"role": "assistant", "content": "Offline answer from the tools."}}
        else:
            m = {{"role": "assistant", "content": None, "tool_calls": [{{"id": "a", "type": "function",
                 "function": {{"name": "overview", "arguments": "{{}}"}}}}]}}
        self._send({{"choices": [{{"message": m}}]}})
print("server is listening", flush=True)
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


def test_offline_ai_starts_and_answers(api, tmp_path, monkeypatch):
    import sys

    from pno.agent import local
    exe = tmp_path / ("llama-server.exe" if sys.platform == "win32" else "llama-server")
    exe.write_text(FAKE_LLAMA.format(py=sys.executable))
    exe.chmod(0o755)
    if sys.platform == "win32":
        pytest.skip("the stand-in server is a script; the Windows build checks the real llama-server instead")
    monkeypatch.setattr(local, "find_runtime", lambda: exe)
    monkeypatch.setattr(local, "PORT", 18299)
    model = tmp_path / "tiny.gguf"
    model.write_bytes(b"GGUF")
    api.dispatch("agent_settings", {"mode": "offline", "clear_key": True})
    assert api.agent.offline_link(str(model))["model"] == str(model)
    assert api.dispatch("agent_status", {})["active"] == "offline"
    try:
        r = ask(api, "How are we doing?")
        assert r["engine"] == "ai" and r["answer"] == "Offline answer from the tools." and r["tools"] == ["overview"]
        assert local.SERVER.ready()
    finally:
        local.SERVER.stop()
    assert not local.SERVER.ready()


def test_runtime_asset_picker_handles_renamed_releases():
    from pno.agent.local import pick_runtime_asset

    def rel(tag, *names):
        return {"tag_name": tag, "assets": [{"name": n, "browser_download_url": "u/" + n} for n in names]}
    old = rel("b6000", "llama-b6000-bin-win-cuda-12.4-x64.zip", "llama-b6000-bin-win-cpu-x64.zip", "llama-b6000-bin-win-cpu-arm64.zip")
    assert pick_runtime_asset([old], "Windows")[1]["name"] == "llama-b6000-bin-win-cpu-x64.zip"
    new = rel("v0.6.0", "llama-v0.6.0-windows-x64-vulkan.zip", "llama-v0.6.0-windows-arm64-cpu.zip", "llama-v0.6.0-windows-x64-cpu.zip")
    assert pick_runtime_asset([new, old], "Windows")[1]["name"] == "llama-v0.6.0-windows-x64-cpu.zip"
    none = rel("v0.7.0", "llama-v0.7.0-src.tar.gz", "llama-v0.7.0-windows-x64-cuda.zip")
    r, a = pick_runtime_asset([none, old], "Windows")
    assert r["tag_name"] == "b6000"
    assert pick_runtime_asset([none], "Windows") == (None, None)
    assert pick_runtime_asset([old], "Linux") == (None, None)


# ------------------------------------------------------------------ Gemini, OpenRouter and switching between AIs
def test_gemini_key_alone_answers(api, fake_groq):
    st = api.dispatch("agent_settings", {"provider": "gemini", "key": "AIza_test_key_123456", "model": "gemini-2.5-pro"})
    assert st["active"] == "gemini" and st["label"].startswith("Gemini") and st["gemini"] and not st["groq"]
    g = next(p for p in st["providers"] if p["id"] == "gemini")
    assert g["has_key"] and g["model"] == "gemini-2.5-pro" and "test_key" not in g["key_masked"]
    fake_groq.script = [msg("Sales are on budget.")]
    r = ask(api, "How are sales?")
    assert r["engine"] == "ai" and r["engine_label"] == "P&O AI"
    assert fake_groq.seen[0]["path"].startswith("/gemini/") and fake_groq.seen[0]["body"]["model"] == "gemini-2.5-pro"


def test_failed_ai_switches_to_the_next_on_the_fly(api, fake_groq):
    api.dispatch("agent_settings", {"provider": "groq", "key": "gsk_test_key_123456"})
    api.dispatch("agent_settings", {"provider": "openrouter", "key": "sk-or-test-123456", "model": "anthropic/claude-sonnet-4"})
    assert api.dispatch("agent_status", {})["active"] == "groq"
    fake_groq.script = [(429, {"error": {"message": "rate limit"}}), msg("Turnover is highest in Karachi.")]
    r = ask(api, "Where is turnover highest?")
    assert r["engine"] == "ai" and "Turnover is highest" in r["answer"]
    assert "Groq" not in r["answer"] and "OpenRouter" not in r["answer"]
    second = fake_groq.seen[1]
    assert second["path"].startswith("/openrouter/") and second["title"] == "P&O" and second["auth"] == "Bearer sk-or-test-123456"


def test_switching_ai_is_instant_and_per_question(api, fake_groq):
    api.dispatch("agent_settings", {"provider": "groq", "key": "gsk_test_key_123456"})
    api.dispatch("agent_settings", {"provider": "gemini", "key": "AIza_test_key_123456"})
    st = api.dispatch("agent_settings", {"mode": "gemini"})
    assert st["mode"] == "gemini" and st["active"] == "gemini"
    assert {c["id"]: c["ready"] for c in st["choices"]} == {"auto": True, "groq": True, "gemini": True, "openrouter": False,
                                                            "offline": api.agent.offline_ready(), "basic": True}
    fake_groq.script = [msg("From Groq.")]
    r = api.dispatch("agent_ask", {"question": "hello", "month": "2026-09", "engine": "groq"})
    assert r["engine"] == "ai" and fake_groq.seen[0]["path"].startswith("/v1")
    assert api.dispatch("agent_status", {})["mode"] == "gemini"          # a one-question switch does not change the setting
    api.dispatch("agent_settings", {"mode": "basic"})
    assert ask(api, "How is attendance?")["engine"] == "basic"


def test_gemini_test_button_loads_models(api, fake_groq):
    fake_groq.script = [msg("OK")]
    r = api.dispatch("agent_test", {"provider": "gemini", "key": "AIza_unsaved_123456"})
    assert r["ok"] and r["models"] == ["gemini-2.5-flash"] and "Gemini is working" in r["message"]
    assert not api.dispatch("agent_status", {})["gemini"]          # testing a typed key does not save it
    r = api.dispatch("agent_test", {"provider": "openrouter"})
    assert not r["ok"] and "openrouter.ai/keys" in r["message"]


def test_settings_from_older_versions_still_work(api, db):
    from pno.agent.secrets import protect
    db.set_setting("ai", {"mode": "groq", "key": protect("gsk_old_key_123456"), "model": "openai/gpt-oss-120b", "anonymise": True})
    st = api.dispatch("agent_status", {})
    assert st["active"] == "groq" and st["model"] == "openai/gpt-oss-120b" and st["anonymise"]
    api.dispatch("agent_settings", {"provider": "groq", "clear_key": True})
    assert not api.dispatch("agent_status", {})["groq"]
