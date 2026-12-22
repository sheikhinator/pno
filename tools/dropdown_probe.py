"""Open PNO on demo data in a real window, click dropdowns with real OS mouse input, record whether a popup list opens.

    python tools/dropdown_probe.py OUTDIR
Env: PROBE_FLAGS (extra chromium flags), PROBE_NO_PASSTHROUGH=1, QT_SCALE_FACTOR etc.
"""
import json, os, subprocess, sys, tempfile, time, faulthandler
faulthandler.dump_traceback_later(200, exit=True)
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = os.environ.get("PROBE_PY") or sys.executable   # inside a packaged exe, clicks go through the system Python
sys.path.insert(0, str(ROOT / "src"))
OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
os.environ["PNO_HOME"] = tempfile.mkdtemp(prefix="pno-probe-")

from pno.app import _qt_env
_qt_env()
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] += " " + os.environ.get("PROBE_FLAGS", "")
from PySide6 import __version__ as PSV
from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication
if not os.environ.get("PROBE_NO_PASSTHROUGH"):
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
app = QApplication(sys.argv[:1])
from pno.api import load_demo
from pno.db import Database
from pno.window import MainWindow

LOG = open(OUT / "probe.log", "w", encoding="utf-8")
def out(m):
    LOG.write(m + "\n"); LOG.flush(); print(m, flush=True)

out(f"frozen={getattr(sys, 'frozen', False)}, PySide6 {PSV}, platform {QGuiApplication.platformName()}, flags={os.environ['QTWEBENGINE_CHROMIUM_FLAGS']!r}, "
    f"scale={os.environ.get('QT_SCALE_FACTOR','')}, passthrough={not os.environ.get('PROBE_NO_PASSTHROUGH')}")
db = Database(Path(os.environ["PNO_HOME"]) / "pno.sqlite3"); load_demo(db)
db.set_setting("tour_done", True) if hasattr(db, "set_setting") else None
win = MainWindow(db)
win.move(20, 20); win.resize(1400, 860); win.show(); win.raise_(); win.activateWindow()

TARGETS = [  # (page, css selector, name)
    ("home", 'select[data-scope="store_id"]', "Store, typing to find"),
    ("home", 'select[data-scope="city"]', "City"),
    ("home", 'select[data-scope="store_id"]', "Store"),
    ("home", 'select[data-scope="dept"]', "Dept"),
    ("home", "#month", "Month"),
    ("org", '.page select[data-scope]', "Org page store"),
    ("data", "#dx-pick", "Data sheet picker"),
    ("hiring", "#hv-dept", "Department in the New vacancy window"),
]
PREP = {"Store, typing to find": "(document.querySelector('[data-act=\"scope-clear\"]') || {click(){}}).click(); 1",
        "Department in the New vacancy window": "(document.querySelector('[data-act=\"h-new\"]') || {click(){}}).click(); 1"}
TYPE = {"Store, typing to find": "fort"}
results = []
SEL = {n: sel for _, sel, n in TARGETS}

def click(x, y):
    # a separate process, like a person's mouse: the app's own window loop keeps running while the click happens
    subprocess.Popen([PY, "-c", "import pyautogui as p; p.FAILSAFE=False; "
                      f"p.moveTo({x},{y},duration=0.15); p.click()"])

def key_escape():
    subprocess.Popen([PY, "-c", "import pyautogui as p; p.FAILSAFE=False; p.press('esc')"])

def shot(name):
    scr = QGuiApplication.primaryScreen()
    scr.grabWindow(0).save(str(OUT / f"{name}.png"))

def windows():
    return [f"{type(w).__name__}:{w.objectName() or '-'}:{w.flags().value if hasattr(w.flags(),'value') else int(w.flags())}:"
            f"{w.geometry().x()},{w.geometry().y()},{w.geometry().width()}x{w.geometry().height()}"
            for w in QGuiApplication.topLevelWindows() if w.isVisible()]

def js(code, cb):
    win.page.runJavaScript(code, 0, cb)

HOOK = """(() => { if (window.__probe) return 1; window.__probe = [];
 ['mousedown','mouseup','click','focus','blur','change','pointerdown'].forEach(t => document.addEventListener(t, e => {
   const el = e.target || {}; window.__probe.push(t + ':' + (el.tagName||'?') + (el.id ? '#' + el.id : '') + (el.className && typeof el.className === 'string' ? '.' + el.className.split(' ')[0] : '') + (e.defaultPrevented ? '(prevented)' : ''));
 }, true)); return 1; })()"""

queue = list(enumerate(TARGETS))

def wait_ready(then, n=0):
    js("JSON.stringify({r: !!window.PNO_ready, busy: !!document.querySelector('.page .loading')})",
       lambda r: then() if (json.loads(r or "{}").get("r") and not json.loads(r or "{}").get("busy")) or n > 120
       else QTimer.singleShot(250, lambda: wait_ready(then, n + 1)))

def next_target():
    if not queue:
        return finish()
    i, (page, sel, name) = queue.pop(0)
    def at_page():
        if name in PREP:
            return js(PREP[name], lambda _: QTimer.singleShot(2500, lambda: wait_ready(lambda: js(HOOK, lambda _: QTimer.singleShot(400, lambda: locate(i, sel, name))))))
        js(HOOK, lambda _: QTimer.singleShot(400, lambda: locate(i, sel, name)))
    js(f"go('{page}'); 1", lambda _: QTimer.singleShot(800, lambda: wait_ready(at_page)))

def locate(i, sel, name):
    code = f"""JSON.stringify((() => {{ const s = document.querySelector('{sel}'); if (!s) return null;
      s.scrollIntoView({{block:'center'}}); const r = s.getBoundingClientRect(); window.__probe.length = 0; window.__el = s;
      const c = document.elementFromPoint(r.left + r.width/2, r.top + r.height/2);
      return {{on_top: c === s ? 'the dropdown itself' : (c ? c.tagName + '.' + c.className : null), x: r.left + r.width/2, y: r.top + r.height/2, w: r.width, h: r.height, n: s.options.length, dpr: devicePixelRatio,
               zoom: (window.visualViewport||{{}}).scale}}; }})())"""
    js(code, lambda r: do_click(i, name, json.loads(r or "null")))

def do_click(i, name, r):
    if not r:
        results.append({"name": name, "found": False}); out(f"{name}: not found on page"); return next_target()
    before = windows()
    shot(f"{i:02d}-{name.replace(' ','_')}-before")
    gp = win.view.mapToGlobal(QPoint(round(r["x"]), round(r["y"])))
    dpr = win.view.devicePixelRatioF() if sys.platform == "win32" else 1
    x, y = round(gp.x() * dpr), round(gp.y() * dpr)
    out(f'{name}: clicking at {x},{y}')
    click(x, y)
    out(f'{name}: clicked')
    if name in TYPE:   # type into the list's find box with the real keyboard
        QTimer.singleShot(2000, lambda: subprocess.Popen([PY, "-c", f"import pyautogui as p; p.FAILSAFE=False; p.write({TYPE[name]!r}, interval=0.08)"]))
        QTimer.singleShot(4500, lambda: after(i, name, r, before, (x, y)))
    else:
        QTimer.singleShot(2500, lambda: after(i, name, r, before, (x, y)))

def after(i, name, r, before, xy):
    out(f'{name}: checking')
    shot(f"{i:02d}-{name.replace(' ','_')}-after")
    now = windows()
    drawn = []
    for w in QGuiApplication.topLevelWindows():   # is the popup actually painted (text on it), or an empty box?
        if w.isVisible() and w is not win.windowHandle():
            g = w.geometry(); img = QGuiApplication.primaryScreen().grabWindow(0, g.x(), g.y(), g.width(), g.height()).toImage()
            cols = {img.pixel(x, y) for x in range(0, img.width(), 3) for y in range(0, img.height(), 3)}
            drawn.append(len(cols))
    new = [w for w in now if w not in before]
    def got(res):
        st = json.loads(res or "{}")
        rec = {"name": name, "found": True, "options": r["n"], "click_at": xy, "new_windows": new, **st}
        rec["native_popup_window"] = bool(new); rec["popup_colours"] = drawn
        rec["list_opened"] = bool(st.get("pdd"))
        if not st.get("pdd") or not st.get("target"):
            results.append(rec); out(json.dumps(rec)); key_escape(); return QTimer.singleShot(500, next_target)
        t = st["target"]
        gp = win.view.mapToGlobal(QPoint(round(t["x"]), round(t["y"])))
        dpr = win.view.devicePixelRatioF() if sys.platform == "win32" else 1
        click(round(gp.x() * dpr), round(gp.y() * dpr))
        def picked(res2):
            st2 = json.loads(res2 or "{}")
            rec["picked"] = t["text"]; rec["value_after"] = st2.get("val"); rec["list_closed"] = not st2.get("pdd")
            rec["pick_worked"] = st2.get("val") == t["text"] and not st2.get("pdd")
            shot(f"{i:02d}-{name.replace(' ','_')}-picked")
            results.append(rec); out(json.dumps(rec))
            js("(document.querySelector('.modal [data-act=modal-close]') || {click(){}}).click(); 1", lambda _: QTimer.singleShot(800, next_target))
        QTimer.singleShot(2500, lambda: js(f"JSON.stringify((() => {{ const s = document.querySelector('{SEL[name]}'); "
            "return {val: s && s.selectedOptions[0] && s.selectedOptions[0].textContent.trim(), pdd: !!document.querySelector('.pdd')}; })())", picked))
    js("""JSON.stringify((() => { const b = document.querySelector('.pdd'); let target = null;
        if (b) { const its = [...b.querySelectorAll('.pdd-i')].filter(e => !e.hidden && !e.classList.contains('off'));
          const it = its.find(e => !e.classList.contains('sel')) || its[0]; window.__shown = its.map(e => e.textContent.trim());
          if (it) { const r = it.getBoundingClientRect(); target = {x: r.left + r.width/2, y: r.top + r.height/2, text: it.textContent.trim()}; } }
        return {events: window.__probe, active: (document.activeElement||{}).tagName, same_node: document.contains(window.__el),
                pdd: !!b, pdd_items: b ? b.querySelectorAll('.pdd-i').length : 0, pdd_filter: !!(b && b.querySelector('.pdd-f input')), typed: b && b.querySelector('.pdd-f input') ? b.querySelector('.pdd-f input').value : null, shown: window.__shown, target}; })())""", got)

def finish():
    (OUT / "results.json").write_text(json.dumps(results, indent=1))
    ok = sum(1 for r in results if r.get("list_opened")); good = sum(1 for r in results if r.get("pick_worked"))
    out(f"LISTS OPENED: {ok}/{len(results)}; PICKS WORKED: {good}/{len(results)}")
    app.exit(0)

QTimer.singleShot(1500, lambda: wait_ready(lambda: QTimer.singleShot(1500, next_target)))
QTimer.singleShot(240000, lambda: (out("TIMEOUT"), finish()))
app.exec()
