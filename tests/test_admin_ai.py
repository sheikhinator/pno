"""6.1: P&O AI shows one neutral name; keys and AI settings sit behind an admin PIN."""
import pytest

from pno.api import Api
from pno.db import Database

NAMES = ("groq", "gemini", "openrouter", "llama", "gpt", "offline", "this pc")


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("PNO_HOME", str(tmp_path))
    return Api(Database(tmp_path / "pno.sqlite3"))


def _clean(d):
    text = str(d).lower()
    return not any(n in text for n in NAMES)


def test_public_status_is_neutral(api):
    ai = api.dispatch("init", {})["ai"]
    assert ai["label"] == "P&O AI" and _clean(ai)


def test_settings_need_the_pin(api):
    for m in ("agent_status", "agent_settings", "agent_test", "offline_status"):
        assert "admin unlock" in api.dispatch(m, {}).get("error", "")
    assert not api.dispatch("admin_state", {})["has_pin"]
    assert "error" in api.dispatch("admin_unlock", {"pin": "12"})
    assert "error" in api.dispatch("admin_unlock", {"pin": "2468", "new_pin": "1111"})
    assert api.dispatch("admin_unlock", {"pin": "2468", "new_pin": "2468"})["unlocked"]
    assert "providers" in api.dispatch("agent_status", {})
    api.dispatch("admin_lock", {})
    assert "error" in api.dispatch("agent_status", {})
    assert "Wrong PIN" in api.dispatch("admin_unlock", {"pin": "0000"})["error"]
    assert api.dispatch("admin_unlock", {"pin": "2468"})["unlocked"]


def test_lockout_after_five_tries(api):
    api.dispatch("admin_unlock", {"pin": "2468", "new_pin": "2468"})
    api.dispatch("admin_lock", {})
    for _ in range(5):
        api.dispatch("admin_unlock", {"pin": "1"})
    assert "Too many tries" in api.dispatch("admin_unlock", {"pin": "2468"})["error"]


def test_answer_and_errors_are_neutral(api, monkeypatch):
    from pno.agent import llm
    api.dispatch("admin_unlock", {"pin": "2468", "new_pin": "2468"})
    api.dispatch("agent_settings", {"provider": "groq", "key": "gsk_test"})
    api.dispatch("admin_lock", {})

    def boom(*a, **k):
        raise llm.LLMError("Groq's limit was reached for now.", 429)
    monkeypatch.setattr(llm, "chat", boom)
    r = api.dispatch("agent_ask", {"question": "Give me an overview"})
    assert r["engine_label"] == "P&O AI" and _clean({k: r[k] for k in ("answer", "engine", "engine_label")})
    with pytest.raises(llm.LLMError) as e:
        api.agent.complete("hi")
    assert _clean(str(e.value)) and "P&O AI" in str(e.value)
