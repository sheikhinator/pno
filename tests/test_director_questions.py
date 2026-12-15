"""6.1: questions a P&O director asks, at country, department, store and person level. Every answer comes with KPI tiles
and a chart, and every figure shown matches the loaded master sheet."""

import re

import pytest

from pno.agent.facts import Facts


def ask(api, q):
    r = api.dispatch("agent_ask", {"question": q})
    assert "error" not in r, r
    return r


def kpis(r):
    return next(b for b in r["blocks"] if b["type"] == "kpis")["items"]


def charts(r):
    return [b for b in r["blocks"] if b["type"] == "chart"]


QUESTIONS = ["Give me an overview of the country", "How are our stores doing?", "How is Fortress doing?",
             "How is Consumer Goods doing in Fortress?", "Fresh Food review", "Top 5 store managers", "bottom 3 department heads",
             "Who has NPS below 40?", "Compare Fortress and Lucky One", "What is missing in the data?", "Which section managers are Low?"]


@pytest.mark.parametrize("q", QUESTIONS)
def test_every_answer_is_visual(api, q):
    r = ask(api, q)
    assert r["answer"].strip() and kpis(r) and charts(r), q
    for c in charts(r):
        assert c["labels"] and all(len(s["values"]) == len(c["labels"]) for s in c["series"]), q


def test_country_figures_match(api):
    f = Facts(api)
    o = f.overview()
    k = kpis(ask(api, "Give me an overview of the country"))
    assert k[0]["value"] == str(o["leaders"]) == str(len(f.leaders))
    assert any(x["label"] == "Average score" and x["value"] == f"{o['average_score']:.1f}/10" for x in k)
    for x in k[2:]:
        assert o["country_results"][x["label"]].startswith(x["value"])


def test_person_figures_match(api):
    f = Facts(api)
    p = next(p for p in f.leaders if p["score"] is not None and p["role"] == "Store Manager")
    r = ask(api, f"Tell me about {p['name']}")
    k = kpis(r)
    assert k[0]["value"] == f"{p['score']}/10" and k[0]["sub"] == p["category"]
    d = f.person(p)
    ch = charts(r)[0]
    pts = {x["criterion"]: x["points_out_of_10"] for x in d["results"] if x["points_out_of_10"] is not None}
    assert dict(zip(ch["labels"], ch["series"][0]["values"])) == pts


def test_ranking_and_filter_figures_match(api):
    f = Facts(api)
    sm = sorted((p for p in f.leaders if p["role"] == "Store Manager" and p["score"] is not None), key=lambda p: -p["score"])[:5]
    ch = charts(ask(api, "Top 5 store managers"))[0]
    assert ch["series"][0]["values"] == [p["score"] for p in sm]
    ch = charts(ask(api, "Who has NPS below 40?"))[0]
    assert ch["series"][0]["values"] and all(v < 40 for v in ch["series"][0]["values"])


def test_store_and_compare_figures_match(api):
    f = Facts(api)
    st = f.find_store("Fortress")
    v = f.store_view(st)
    k = kpis(ask(api, "How is Fortress doing?"))
    assert k[0]["value"] == f"{v['store_manager']['score']:.1f}/10"
    for x in k[1:]:
        assert v["store_results"][x["label"]].startswith(x["value"])
    r = ask(api, "Compare Fortress and Lucky One")
    ch = charts(r)[0]
    names = [s["name"] for s in ch["series"]]
    assert sorted(names) == sorted(f.stores_in_text("Fortress and Lucky One")) and len(names) == 2
    for s in ch["series"]:
        res = f.store_view(s["name"])["store_results"]
        for lab, val in zip(ch["labels"], s["values"]):
            if val is not None:
                assert float(re.search(r"[-+]?\d+(\.\d+)?", res[lab]).group(0)) == val


def test_store_names_are_read_carefully(api):
    f = Facts(api)
    lucky = [s for s in f.stores() if "Lucky" in s]
    if len(lucky) < 2:
        pytest.skip("demo has no sub-unit")
    assert f.stores_in_text("How is Lucky One doing?") == [min(lucky, key=len)]
    assert f.stores_in_text("How is Lucky One Myli doing?") == [max(lucky, key=len)]
