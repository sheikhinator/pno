"""What the AI may do: read P&O's numbers (never change them) and propose changes that the user confirms.

6.0: every number comes from the master sheet, scored exactly as the Review screen scores it (agent/facts.py).
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from .facts import KEYS, Facts

ROLE_ENUM = ["store", "deputy", "dept", "section", "tl"]
CRIT_ENUM = ["score", "sales", "productivity", "shrink", "stock_days", "leavers", "da", "nps", "rating", "name", "time_in_role"]

TOOLS: list[dict] = [
    {"name": "person", "description": "EVERYTHING about one leader (use for any question naming a person, even part of a name): designation, "
     "store, department, grade, joining date, time with the company and in the current role, who they report to, every result in the "
     "master sheet (sales vs budget, productivity, shrink, stock days, leavers, DA cases, NPS, rating) with its status, points and the "
     "benchmark, their score out of 10, category, rank among the same level, ratings by year, what is not filled yet, history.",
     "parameters": {"type": "object", "properties": {"who": {"type": "string", "description": "name (or part of it) or employee number"}},
                    "required": ["who"]}},
    {"name": "people", "description": "List and rank leaders with their score and results. Filter by store, department (Consumer Goods, "
     "Fresh Food, Heavy Household, Non Food…), section, role, format (Hypermarket / Supermarket), category (High / Good / Low / Not scored) "
     "or a name. Sort by score or by one criterion (best first; ascending=true for worst first). Use for top / bottom / who is below / lists.",
     "parameters": {"type": "object", "properties": {
         "query": {"type": "string"}, "store": {"type": "string"}, "dept": {"type": "string"}, "section": {"type": "string"},
         "role": {"type": "string", "enum": ROLE_ENUM, "description": "store managers, deputy managers, department heads, section managers, team leaders"},
         "format": {"type": "string", "enum": ["Hypermarket", "Supermarket"]}, "category": {"type": "string", "enum": ["High", "Good", "Low", "Not scored"]},
         "sort": {"type": "string", "enum": CRIT_ENUM}, "ascending": {"type": "boolean"}, "limit": {"type": "integer"}}}},
    {"name": "store", "description": "One store: its store manager, the store's results against the benchmarks, what is strong / weak / the "
     "focus, each department's results, and every leader in the store with their score and gaps.",
     "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "stores", "description": "All stores side by side (store league): store manager, their score and the store's results, leaders and "
     "their average score. Use to compare or rank stores.", "parameters": {"type": "object", "properties": {}}},
    {"name": "overview", "description": "The country picture for the period: country results, what is strong / weak / the focus, how many "
     "leaders are High / Good / Low, average score by level, periods loaded. Start here for general questions.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "review", "description": "The Review screen for any slice: a store, a department (Consumer Goods, Fresh Food, Heavy Household, "
     "Light Household, Textile, Non Food), a section (Bakery, Grocery…) and optionally a role. Returns each criterion with its value and "
     "green/amber/red status, strong / weak / focus notes, the level below and the people table.",
     "parameters": {"type": "object", "properties": {"store": {"type": "string"}, "dept": {"type": "string"}, "section": {"type": "string"},
                    "role": {"type": "string", "enum": ["store", "dept", "section", "tl"]}}}},
    {"name": "data_health", "description": "How complete the master sheet is: filled % per criterion and per store, and who is missing what. "
     "Use for 'what is missing', 'is the data complete', 'why has X no score'.", "parameters": {"type": "object", "properties": {}}},
    {"name": "sql", "description": "One read-only SQL SELECT over table leaders(emp, name, designation, level, role, store, format, city, "
     "department, section, grade, joined, role_since, months_in_role, manager, sales, productivity, shrink, stock_days, leavers, da, nps, "
     "rating, rating_2023, rating_2024, rating_2025, score, category) for questions the other tools cannot answer (counts, averages, "
     "custom filters). Percent columns are numbers (−7.9 means −7.9%).",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "internal_candidates", "description": "Who inside the company could fill a role (store_manager, department_head, "
     "section_manager, team_leader) in a store and department: fit with reasons and what their move leaves behind.",
     "parameters": {"type": "object", "properties": {"role": {"type": "string", "enum": ["store_manager", "department_head", "section_manager", "team_leader"]},
                    "store": {"type": "string"}, "department": {"type": "string"}, "section": {"type": "string"}}, "required": ["role"]}},
    {"name": "hiring", "description": "Hiring: open vacancies, ranked CVs for a vacancy, the talent bank and hiring analytics.",
     "parameters": {"type": "object", "properties": {"vacancy": {"type": "string"}, "search": {"type": "string"}, "skill": {"type": "string"},
                    "city": {"type": "string"}}}},
    {"name": "learning", "description": "Learning: list the courses, or make a new course for a role and topic with the hours wanted.",
     "parameters": {"type": "object", "properties": {"make": {"type": "boolean"}, "topic": {"type": "string"}, "role": {"type": "string"},
                    "hours": {"type": "number"}}}},
    {"name": "kpis", "description": "Show 3-5 headline figures as cards at the top of the answer.",
     "parameters": {"type": "object", "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
         "label": {"type": "string"}, "value": {"type": "string"}, "sub": {"type": "string"},
         "tone": {"type": "string", "enum": ["good", "warn", "bad", ""]}}, "required": ["label", "value"]}}}, "required": ["items"]}},
    {"name": "chart", "description": "Show a chart under the answer: hbar for rankings, line for trends, donut for shares, bar for comparisons.",
     "parameters": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["bar", "hbar", "line", "donut"]}, "title": {"type": "string"},
         "labels": {"type": "array", "items": {"type": "string"}},
         "series": {"type": "array", "items": {"type": "object", "properties": {
             "name": {"type": "string"}, "values": {"type": "array", "items": {"type": "number"}}}}}},
         "required": ["kind", "title", "labels", "series"]}},
    {"name": "propose_note", "description": "Prepare a note on a person's profile for the user to confirm.",
     "parameters": {"type": "object", "properties": {"who": {"type": "string"}, "text": {"type": "string"}}, "required": ["who", "text"]}},
]
WRITE_TOOLS = {"propose_note"}


def openai_tools() -> list[dict]:
    return [{"type": "function", "function": t} for t in TOOLS]


class Toolbox:
    def __init__(self, service, month: str | None = None, scope: dict | None = None, anonymise: bool = False):
        self.svc = service
        self.db = service.api.db
        self.month = month
        self.scope = dict(scope or {})
        self.anon = anonymise
        self.blocks: list[dict] = []        # tables and charts shown under the answer
        self.actions: list[dict] = []       # changes waiting for Confirm
        self.used: list[str] = []
        self.results: list[tuple[str, Any]] = []     # (tool, output) of the data tools, for the visuals safety net
        self._facts: Facts | None = None

    @property
    def facts(self) -> Facts:
        if self._facts is None:
            self._facts = Facts(self.svc.api)
        return self._facts

    def _hide(self, out):
        """Anonymised mode: names are replaced by employee numbers before anything leaves the PC."""
        if not self.anon:
            return out
        names = {p["name"]: f"Employee {p['emp']}" for p in self.facts.leaders if p["emp"]}

        def walk(x):
            if isinstance(x, str):
                return names.get(x, x)
            if isinstance(x, list):
                return [walk(y) for y in x]
            if isinstance(x, dict):
                return {k: walk(v) for k, v in x.items()}
            return x
        return walk(out)

    # ---------------------------------------------------------------- tools
    def run(self, name: str, args: dict) -> Any:
        self.used.append(name)
        fn = getattr(self, f"t_{name}", None)
        if not fn:
            return {"error": f"unknown tool {name}"}
        try:
            out = fn(**(args or {}))
        except TypeError as e:
            return {"error": f"bad arguments: {e}"}
        except Exception as e:  # noqa: BLE001 - the model gets the reason and can try another way
            return {"error": str(e)}
        if name not in ("kpis", "chart") and isinstance(out, dict):
            self.results.append((name, out))
        return self._hide(out) if name not in ("kpis", "chart") else out

    # ---------------------------------------------------------------- visuals safety net
    def ensure_visuals(self) -> None:
        """Every data answer shows KPI tiles and a chart. When the AI did not draw them itself, build them here from the
        same tool results it used (the real master-sheet figures, never made up)."""
        has_kpi = any(b.get("type") == "kpis" for b in self.blocks)
        has_chart = any(b.get("type") == "chart" for b in self.blocks)
        if has_kpi and has_chart:
            return
        kpis, charts = [], []
        tone = lambda v: {"good": "good", "warn": "warn", "bad": "bad"}.get((re.search(r"\((good|warn|bad)\)", str(v)) or [None, ""])[1], "")  # noqa: E731
        val = lambda v: re.sub(r"\s*\((good|warn|bad|neutral)\)\s*$", "", str(v))  # noqa: E731
        num = lambda v: float(m.group(0)) if (m := re.search(r"[-+]?\d+(\.\d+)?", str(v).replace(",", ""))) else None  # noqa: E731
        for name, o in reversed(self.results):
            try:
                if name == "overview" and "country_results" in o:
                    kpis = [{"label": "Leaders", "value": str(o.get("leaders", "")), "sub": f"{o.get('stores', '')} stores · {o.get('period', '')}"}]
                    if o.get("average_score") is not None:
                        a = o["average_score"]
                        kpis.append({"label": "Average score", "value": f"{a:.1f}/10", "sub": f"{o.get('high', 0)} High · {o.get('low', 0)} Low",
                                     "tone": "good" if a >= 7 else "warn" if a >= 5 else "bad"})
                    kpis += [{"label": k, "value": val(v), "tone": tone(v)} for k, v in list(o["country_results"].items())[:4]]
                    lg = [s for s in self.facts.league()["stores"] if s.get("store_manager_score") is not None]
                    charts.append({"type": "chart", "kind": "hbar", "title": "Store manager score by store", "labels": [s["store"] for s in lg],
                                   "series": [{"name": "Score", "values": [s["store_manager_score"] for s in lg]}]})
                elif name == "stores" and o.get("stores"):
                    st = o["stores"]
                    sc = [s for s in st if s.get("store_manager_score") is not None]
                    kpis = [{"label": "Stores", "value": str(len(st)), "sub": o.get("period", "")}]
                    if sc:
                        best, worst = max(sc, key=lambda s: s["store_manager_score"]), min(sc, key=lambda s: s["store_manager_score"])
                        kpis += [{"label": "Best store", "value": f"{best['store_manager_score']:.1f}/10", "sub": best["store"], "tone": "good"},
                                 {"label": "Weakest store", "value": f"{worst['store_manager_score']:.1f}/10", "sub": worst["store"], "tone": "bad" if worst["store_manager_score"] < 5 else "warn"}]
                        charts.append({"type": "chart", "kind": "hbar", "title": "Store manager score by store", "labels": [s["store"] for s in sc],
                                       "series": [{"name": "Score", "values": [s["store_manager_score"] for s in sc]}]})
                    sv = [(s["store"], num(s.get("Sales vs budget"))) for s in st if num(s.get("Sales vs budget")) is not None]
                    if sv:
                        charts.append({"type": "chart", "kind": "hbar", "tone": "signed", "title": "Sales vs budget % by store", "labels": [x[0] for x in sv],
                                       "series": [{"name": "Sales vs budget %", "values": [x[1] for x in sv]}]})
                elif name == "store" and "store_results" in o:
                    sm = o.get("store_manager") or {}
                    kpis = ([{"label": "Store manager", "value": f"{sm['score']:.1f}/10" if sm.get("score") is not None else "—", "sub": sm.get("name", ""),
                              "tone": "good" if (sm.get("score") or 0) >= 7 else "warn" if (sm.get("score") or 0) >= 5 else "bad"}] if sm else [])
                    kpis += [{"label": k, "value": val(v), "tone": tone(v)} for k, v in list(o["store_results"].items())[:4]]
                    lead = [p for p in o.get("leaders", []) if p.get("score") is not None][:15]
                    if lead:
                        charts.append({"type": "chart", "kind": "hbar", "title": f"{o['store']} · leader scores", "labels": [p["name"] for p in lead],
                                       "series": [{"name": "Score", "values": [p["score"] for p in lead]}]})
                elif name == "person" and "results" in o:
                    s = o.get("score_out_of_10")
                    kpis = [{"label": "Score", "value": f"{s}/10" if s is not None else "—", "sub": o.get("category") or "", "tone": "good" if (s or 0) >= 7 else "warn" if (s or 0) >= 5 else "bad"},
                            {"label": "Rank", "value": str(o.get("rank_among_same_level") or "—"), "sub": o.get("designation", "")}]
                    kpis += [{"label": r["criterion"], "value": r["result"], "tone": r["status"] if r["status"] in ("good", "warn", "bad") else ""} for r in o["results"][:3]]
                    pts = [r for r in o["results"] if r.get("points_out_of_10") is not None]
                    if pts:
                        charts.append({"type": "chart", "kind": "hbar", "title": f"{o['name']} · points out of 10 per result", "labels": [r["criterion"] for r in pts],
                                       "series": [{"name": "Points", "values": [r["points_out_of_10"] for r in pts]}]})
                elif name == "people" and o.get("people"):
                    pp = [p for p in o["people"] if p.get("score") is not None][:15]
                    cats = {}
                    for p in o["people"]:
                        cats[p.get("category") or "Not scored"] = cats.get(p.get("category") or "Not scored", 0) + 1
                    kpis = [{"label": "Leaders", "value": str(o.get("total_matching", len(o["people"]))), "sub": o.get("period", "")}]
                    kpis += [{"label": k, "value": str(v), "tone": {"High": "good", "Good": "warn", "Low": "bad"}.get(k, "")} for k, v in cats.items()][:4]
                    if pp:
                        charts.append({"type": "chart", "kind": "hbar", "title": "Score out of 10", "labels": [p["name"] for p in pp],
                                       "series": [{"name": "Score", "values": [p["score"] for p in pp]}]})
                elif name == "review" and o.get("scorecard"):
                    kpis = [{"label": k, "value": val(v), "tone": tone(v)} for k, v in list(o["scorecard"].items())[:5]]
                    nl = o.get("next_level") or {}
                    for crit in list(o["scorecard"])[:2]:
                        pts = [(g, num(c.get(crit))) for g, c in nl.items() if num(c.get(crit)) is not None]
                        if len(pts) >= 2:
                            charts.append({"type": "chart", "kind": "hbar", "tone": "signed" if "vs" in crit else "", "title": f"{o.get('view', '')} · {crit}", "labels": [x[0] for x in pts],
                                           "series": [{"name": crit, "values": [x[1] for x in pts]}]})
                elif name == "data_health" and o.get("by_criterion"):
                    fp = o.get("filled_pct")
                    kpis = [{"label": "Results filled", "value": f"{fp}%", "sub": f"{o.get('people', '')} leaders · {o.get('period', '')}",
                             "tone": "good" if (fp or 0) >= 90 else "warn" if (fp or 0) >= 70 else "bad"}]
                    pc = [(k, num(re.search(r"\((\d+)%\)", v).group(1)) if re.search(r"\((\d+)%\)", str(v)) else None) for k, v in o["by_criterion"].items()]
                    pc = [x for x in pc if x[1] is not None]
                    if pc:
                        low = min(pc, key=lambda x: x[1])
                        kpis.append({"label": "Least filled", "value": f"{low[1]:.0f}%", "sub": low[0], "tone": "bad" if low[1] < 70 else "warn"})
                        charts.append({"type": "chart", "kind": "hbar", "title": "Filled % by result", "labels": [x[0] for x in pc],
                                       "series": [{"name": "Filled %", "values": [x[1] for x in pc]}]})
            except (KeyError, TypeError, ValueError):
                continue
            if kpis or charts:
                break
        if not has_kpi and kpis:
            self.blocks.insert(0, {"type": "kpis", "items": [{"label": str(k["label"])[:40], "value": str(k["value"])[:24],
                                                              "sub": str(k.get("sub") or "")[:60], "tone": k.get("tone") or ""} for k in kpis[:5]]})
        if not has_chart and charts:
            self.blocks.extend(charts[:2])

    def _no_data(self):
        return {"note": "No master sheet has been uploaded yet (Data → Master sheet)."} if self.facts.empty else None

    def t_person(self, who: str = "", **kw) -> dict:
        if self._no_data():
            return self._no_data()
        f = self.facts
        if self.anon:
            m = re.search(r"Employee (\d+)", who or "")
            who = m.group(1) if m else who
        p, cands = f.find(who)
        if not p:
            return {"not_found": who, "did_you_mean": [f"{c['name']} ({c['designation']}, {c['store']})" for c in cands],
                    "note": "Ask which one they mean." if cands else "Nobody with that name is in the master sheet for " + f.period_label + "."}
        return f.person(p)

    def t_people(self, query: str = "", store: str = "", dept: str = "", section: str = "", role: str = "", format: str = "",
                 category: str = "", sort: str = "score", ascending: bool = False, limit: int = 30, **kw) -> dict:
        if self._no_data():
            return self._no_data()
        r = self.facts.people(query, store, dept, section, role, format, category, "", sort or "score", bool(ascending), limit)
        for p in r.get("people", []):
            p.pop("_values", None)
            p.pop("_status", None)
        return r

    def t_store(self, name: str = "", **kw) -> dict:
        if self._no_data():
            return self._no_data()
        return self.facts.store_view(name)

    def t_stores(self, **kw) -> dict:
        if self._no_data():
            return self._no_data()
        return self.facts.league()

    def t_overview(self, **kw) -> dict:
        if self._no_data():
            return self._no_data()
        return self.facts.overview()

    def t_data_health(self, **kw) -> dict:
        if self._no_data():
            return self._no_data()
        return self.facts.health()

    def t_review(self, store: str = "", dept: str = "", section: str = "", role: str = "", **kw) -> dict:
        from .. import review
        from ..po import canon
        if self._no_data():
            return self._no_data()
        api = self.svc.api
        if store:
            store = self.facts.find_store(store) or store
        names = {v.casefold(): k for k, v in review.SHORT.items()} | {k.casefold(): k for k in review.SHORT}
        dept = names.get((dept or "").casefold(), dept)
        if section:
            section = canon.section(section) or section
        r = api.api_review(store=store or None, dept=dept or None, section=section or None, role=role or None)
        if r.get("empty"):
            return {"note": "No data for that view."}
        C = r["criteria"]
        show = lambda cells, keys: {C[c["key"]]["label"]: f"{review.fmt(c['key'], c['value'])} ({c['status']})" for c in cells if c["key"] in keys and c["value"] is not None}  # noqa: E731
        return {"view": r["label"], "period": self.facts.period_label, "scorecard": show(r["tiles"], [t["key"] for t in r["tiles"]]), "notes": r["notes"],
                "next_level": {g["name"]: show(g["cells"], r["grid_keys"]) for g in r["grid"]},
                "people": [{"name": p["name"], "store": p["store"], "role": p["role"], "area": p["area"], **show(p["cells"], r["people_keys"])} for p in r["people"][:40]]}

    def t_sql(self, query: str = "", **kw) -> dict:
        q = (query or "").strip().rstrip(";")
        if not re.match(r"^\s*(WITH|SELECT)\b", q, re.I) or ";" in q:
            return {"error": "Only one SELECT statement is allowed."}
        con = self.sql_connection()
        try:
            cur = con.execute(q)
            cols = [c[0] for c in cur.description or []]
            rows = cur.fetchmany(200)
            return {"columns": cols, "rows": [list(r) for r in rows], "truncated": len(rows) == 200}
        except sqlite3.Error as e:
            return {"error": f"SQL error: {e}"}
        finally:
            con.close()

    def sql_connection(self) -> sqlite3.Connection:
        con = sqlite3.connect(":memory:")
        cols = ["emp", "name", "designation", "level", "role", "store", "format", "city", "department", "section", "grade", "joined",
                "role_since", "months_in_role", "manager", *KEYS, "rating_2023", "rating_2024", "rating_2025", "score", "category"]
        con.execute(f"CREATE TABLE leaders({', '.join(cols)})")
        rows = []
        for p in self.facts.leaders:
            yr = p["ratings"] if isinstance(p["ratings"], dict) else {}
            rows.append((p["emp"], f"Employee {p['emp']}" if self.anon else p["name"], p["designation"], p["level"], p["role"], p["store"],
                         p["format"], p["city"], p["department"], p["section"], p["grade"], p["joined"], p["role_since"], p["in_role_months"],
                         p["manager"], *[p["values"][k] for k in KEYS], yr.get("2023"), yr.get("2024"), yr.get("2025"), p["score"], p["category"]))
        con.executemany(f"INSERT INTO leaders VALUES({','.join('?' * len(cols))})", rows)
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", 33)}
        con.set_authorizer(lambda action, *a: sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY)
        return con

    def t_internal_candidates(self, role: str = "section_manager", store: str = "", department: str = "", section: str = "", **kw) -> dict:
        from ..hiring import internal
        st = self.facts.find_store(store) if store else ""
        r = internal.search(self.svc.api, {"role": role, "store": st or "", "department": department, "section": section,
                                           "title": role.replace("_", " ").title()}, limit=6)
        return {"verdict": r["verdict"], "notes": r.get("notes", []), "candidates": [
            {k: c.get(k) for k in ("name", "designation", "store", "experience", "move", "fit", "recommend", "why", "watch")} |
            {"backfill": {k: c["backfill"].get(k) for k in ("summary", "risk", "status")},
             "chain": [f"{s['seat']} ← {s['by'] or 'hire from outside'}" for s in c["backfill"].get("steps", [])]} for c in r["candidates"]]}

    def t_learning(self, make: bool = False, topic: str = "", role: str = "", hours: float = 3, **kw) -> dict:
        L = self.svc.api.learning
        if make:
            r = (role or "").lower()
            level = 6 if "store manager" in r else 4 if "department" in r or "head" in r else 3 if "section" in r else 1 if "associate" in r or "cashier" in r else 2
            c = L.build(level=level, hours=float(hours or 3), lecture_min=25, focus=topic)
            ct = c["content"]
            return {"made": True, "course_id": c["id"], "title": ct["title"], "summary": ct["summary"], "modules": [m["title"] for m in ct["modules"]],
                    "notes": ct.get("notes", []), "where": "Open Learning to read, present or export it (PDF, PowerPoint, Word, Excel)."}
        d = L.courses()
        return {"courses": [{"title": c["title"], "audience": c["audience"], "hours": c["hours"], "assigned": c["assigned"], "completed": c["completed"],
                             "avg_score": c["avg_score"]} for c in d["rows"]][:20], "stats": L.stats(), "topics": [t["title"] for t in d["topics"]]}

    def t_hiring(self, vacancy: str = "", search: str = "", skill: str = "", city: str = "", **kw) -> dict:
        h = self.svc.api.hiring
        vacs = h.vacancies()["rows"]
        out: dict = {"open_vacancies": [{"title": v["title"], "store": v["store"], "cvs": v["cvs"], "strong": v["strong"], "days_open": v["days_open"],
                                         "status": v["status"]} for v in vacs][:20], "analytics": {k: v for k, v in h.analytics().items()
                                                                                                   if k in ("open", "time_to_hire", "offer_acceptance", "hires", "bank", "funnel")}}
        words = [w for w in vacancy.lower().split() if len(w) > 2]
        hit = next((v for v in vacs if words and all(w in f"{v['title']} {v['store']}".lower() for w in words)), None) or \
            next((v for v in vacs if words and any(w in v["title"].lower() for w in words)), None)
        if hit:
            d = h.vacancy(hit["id"], blind=self.anon)
            out["vacancy"] = {"title": d["title"], "store": d["store"], "bands": d["bands"], "candidates": [
                {"name": a["name"], "score": a["score"], "recommendation": a["band_label"], "highest_role": a["level"], "years": a["years"],
                 "retail_years": a["retail_years"], "city": a["city"], "stage": a["stage"], "checks": a["flags"] + a["knockouts"] + a["tags"]}
                for a in d["apps"][:15]], "internal_candidates": d["internal"][:5]}
            top = d["apps"][:8]
            if top:
                self.blocks.append({"type": "chart", "kind": "hbar", "title": f"{d['title']} · match score", "labels": [a["name"] for a in top],
                                    "series": [{"name": "Score", "values": [a["score"] for a in top]}]})
        if search or skill or city:
            b = h.bank(search, skill, city)
            out["talent_bank"] = [{"name": r["name"], "years": r["years"], "level": r["level"], "city": r["city"], "skills": r["skills"]} for r in b["rows"][:15]]
        return out

    def t_kpis(self, items=None, **kw) -> dict:
        clean = [{"label": str(k.get("label", ""))[:40], "value": str(k.get("value", ""))[:24], "sub": str(k.get("sub", "") or "")[:60],
                  "tone": k.get("tone") if k.get("tone") in ("good", "warn", "bad") else ""} for k in (items or [])[:6] if isinstance(k, dict)]
        if clean:
            self.blocks.insert(0, {"type": "kpis", "items": clean})
        return {"ok": True, "shown": len(clean)}

    def t_chart(self, kind="bar", title="", labels=None, series=None, **kw) -> dict:
        labels = [str(x) for x in (labels or [])][:40]
        clean = []
        for s in (series or [])[:4]:
            vals = []
            for v in (s.get("values") or [])[:len(labels)]:
                try:
                    vals.append(None if v is None else float(v))
                except (TypeError, ValueError):
                    vals.append(None)
            clean.append({"name": str(s.get("name", "")), "values": vals})
        self.blocks.append({"type": "chart", "kind": kind if kind in ("bar", "hbar", "line", "donut") else "bar", "title": str(title),
                            "labels": labels, "series": clean})
        return {"shown": True}

    def t_propose_note(self, who: str = "", text: str = "", **kw) -> dict:
        p, cands = self.facts.find(who)
        if not p:
            return {"not_found": who, "did_you_mean": [c["name"] for c in cands]}
        act = self.svc.new_action("note", f"Add a note to {p['name']}'s profile", [{"emp": p["emp"], "name": p["name"], "text": text}])
        self.actions.append(act)
        return {"prepared": 1, "note": "Waiting for the user to click Confirm."}
