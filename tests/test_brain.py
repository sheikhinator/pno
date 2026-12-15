"""2.7: People Brain, corrections that win over imports, profile sheets, AI routing."""

from __future__ import annotations

import pytest

from pno import importers
from pno.api import Api
from pno.db import Database

from po_fixture import make_po_workbook


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("PNO_HOME", str(tmp_path / "home"))
    db = Database(tmp_path / "pno.sqlite3")
    a = importers.analyze_path(make_po_workbook(tmp_path / "po.xlsx"))
    importers.commit(db, a, {"*": {"month": "2026-09", "as_of": "2026-09-30"}})
    return Api(db)


def test_brain_pages(api):
    s = api.dispatch("brain_search", {"q": ""})
    assert s["rows"] and s["people"] >= 15
    emp = s["rows"][0]["emp"]
    p = api.dispatch("brain_person", {"emp": emp})
    assert "error" not in p, p
    assert p["facts"] and all(f["source"] for f in p["facts"]) and p["timeline"] is not None
    assert set(p["insights"]) >= {"strengths", "risks", "next_steps"}
    st = api.dispatch("brain_store", {"store": p["store"]})
    assert any(r["emp"] == emp for r in st["people"])
    g = api.dispatch("brain_graph", {})
    ids = {n["id"] for n in g["nodes"]}
    assert g["nodes"] and all(e["a"] in ids and e["b"] in ids for e in g["edges"])


def test_profile_export(api, tmp_path):
    emp = api.dispatch("brain_search", {"q": "DEMO0001"})["rows"][0]["emp"]
    for fmt in ("pdf", "docx"):
        out = tmp_path / f"p.{fmt}"
        r = api.dispatch("profile_export", {"emp": emp, "fmt": fmt, "save_as": str(out), "open_after": False})
        assert "error" not in r, r
        assert out.stat().st_size > 3000


def test_ai_routes(api):
    api._admin = True
    r = api.dispatch("agent_settings", {"routes": {"learning": "gemini", "chat": "offline", "bogus": "groq"}})
    st = api.dispatch("agent_status", {})
    t = {x["id"]: x["engine"] for x in st["tasks"]}
    assert t["learning"] == "gemini" and t["chat"] == "offline" and "bogus" not in t
    c = api.agent._cfg()
    assert api.agent._for_task(c, "learning")["mode"] == "gemini" and api.agent._for_task(c, "policy")["mode"] == c["mode"]
    api.dispatch("agent_settings", {"routes": {"learning": "auto"}})
    assert {x["id"]: x["engine"] for x in api.dispatch("agent_status", {})["tasks"]}["learning"] == "auto"
